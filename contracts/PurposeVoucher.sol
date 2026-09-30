// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./CredentialRegistry.sol";

/// @title 목적성 지원금 토큰
/// @notice 지정 가맹점에서만 쓸 수 있고, 사람 간 이전·현금화가 불가능한 지원금 잔액.
///         수급자는 가스비를 내지 않는다 — 결제 의사를 서명만 하고, 집행기관이 대신 제출한다.
///         사업 기간(validUntil)이 끝나면 지급·연결·결제가 모두 멈추고, 남은 잔액은 누구나 소각(반납)할 수 있다.
///
/// @dev 거부 사유는 전부 이름 있는 custom error 로 드러난다(빈 revert 없음).
///      NotOperator            집행기관이 아닌 계정이 관리 함수를 호출
///      LengthMismatch         일괄 등록 배열 길이 불일치
///      ZeroAddress            수급자·가맹점 주소가 0, 또는 배포 인자의 집행기관·레지스트리 주소가 0
///      ZeroAmount             지급·결제 금액이 0, 또는 배포 인자의 1회 한도가 0
///      AlreadyGranted         같은 가명 번호로 이미 지급됨(가구 중복 수령)
///      UnknownGrant           연결할 기존 지급이 없음
///      BeneficiaryInUse       새 주소가 이미 다른 지급에 연결됨
///      UntrustedIssuerKey     근거 증명의 서명키가 신뢰 목록에 없음(유출 폐기 등)
///      IssuerInactive         발급기관이 정지됨
///      CredentialRevoked      근거 증명이 폐기됨
///      MerchantNotAllowed     화이트리스트 밖이거나 정지된 가맹점
///      ExceedsPerPaymentLimit 1회 결제 한도 초과
///      InsufficientBalance    잔액 부족
///      ProgramEnded           사업 기간 종료 후 지급·연결·결제, 또는 이미 지난 종료 시각으로 배포
///      ProgramNotEnded        사업 기간이 끝나기 전에 소각 시도
///      NothingToSettle        정산 대기액이 0인 가맹점을 정산(빈 Settled 기록이 남지 않게)
///      SignatureExpired       결제 의사의 유효시간 경과
///      BadSignature           서명자가 수급자가 아니거나 형식 불량(high-s, v)
contract PurposeVoucher {
    string public name;
    string public constant symbol = "DGMEAL";
    uint8 public constant decimals = 0; // 1 토큰 = 1원

    CredentialRegistry public immutable registry;
    address public immutable operator; // 집행기관 (금고은행·구청)
    uint256 public immutable maxPerPayment;
    uint64 public immutable validUntil;

    struct GrantRef {
        bytes32 issuerId;
        uint256 statusIndex;
        bytes32 keyThumbprint; // 이 지급의 근거가 된 증명에 서명한 발급기관 키 — 키가 폐기되면 잔액 사용도 멈춘다
        bool exists;
    }

    struct Merchant {
        bool active;
        bytes32 category;
    }

    uint256 public totalSupply;
    /// @notice 사업 종료 후 소각·반납된 총액. 집행기관이 예산 반납액을 대조할 때 쓴다.
    uint256 public expiredTotal;
    mapping(address => uint256) public balanceOf;
    mapping(address => uint256) public nonces;
    mapping(address => uint256) public receivable; // 가맹점 정산 대기액
    mapping(address => GrantRef) public grantRef;
    mapping(address => Merchant) public merchants;
    /// @dev 발급기관이 넣은 사업·기간 전용 가명 번호 → 지원금을 받은 주소. 같은 가구의 중복 수령을 막는다.
    mapping(bytes32 => address) public nullifierOwner;

    bytes32 private constant _PAYMENT_TYPEHASH = keccak256(
        "Payment(address beneficiary,address merchant,uint256 amount,uint256 nonce,uint256 deadline,bytes32 receiptRef)"
    );
    uint256 private constant _HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event MerchantUpdated(address indexed merchant, bytes32 merchantRef, bytes32 category, bool active);
    event Granted(address indexed beneficiary, uint256 amount, bytes32 indexed issuerId);
    event Rebound(address indexed from, address indexed to, uint256 balance);
    event Paid(address indexed merchant, uint256 amount, bytes32 receiptRef);
    event Settled(address indexed merchant, uint256 amount);
    /// @notice 사업 종료 후 미사용 잔액이 소각(반납)됨
    event Expired(address indexed beneficiary, uint256 amount);

    error NotOperator();
    error LengthMismatch();
    error ZeroAddress();
    error ZeroAmount();
    error AlreadyGranted();
    error UnknownGrant();
    error BeneficiaryInUse();
    error UntrustedIssuerKey();
    error IssuerInactive();
    error CredentialRevoked();
    error MerchantNotAllowed();
    error ExceedsPerPaymentLimit();
    error InsufficientBalance();
    error ProgramEnded();
    error ProgramNotEnded();
    error SignatureExpired();
    error BadSignature();
    error NothingToSettle();

    /// @dev 배포 인자가 잘못되면 immutable 이라 고칠 수 없고 컨트랙트 전체가 굳는다 — 여기서 이름 있는 사유로 막는다.
    constructor(
        string memory programName,
        CredentialRegistry registry_,
        address operator_,
        uint256 maxPerPayment_,
        uint64 validUntil_
    ) {
        if (operator_ == address(0) || address(registry_) == address(0)) revert ZeroAddress();
        if (maxPerPayment_ == 0) revert ZeroAmount();
        if (validUntil_ <= block.timestamp) revert ProgramEnded();
        name = programName;
        registry = registry_;
        operator = operator_;
        maxPerPayment = maxPerPayment_;
        validUntil = validUntil_;
    }

    modifier onlyOperator() {
        if (msg.sender != operator) revert NotOperator();
        _;
    }

    /// @param merchantRef 공공데이터 가맹점 식별자의 해시 — 저장하지 않고 이벤트로만 남긴다
    function setMerchant(address merchant, bytes32 merchantRef, bytes32 category, bool active) external onlyOperator {
        _setMerchant(merchant, merchantRef, category, active);
    }

    /// @notice 공공데이터 가맹점 목록을 한 번에 반영한다(폐업 가맹점은 active=false).
    function setMerchants(address[] calldata list, bytes32[] calldata refs, bytes32[] calldata categories, bool active)
        external
        onlyOperator
    {
        if (list.length != refs.length || list.length != categories.length) revert LengthMismatch();
        for (uint256 i = 0; i < list.length; i++) {
            _setMerchant(list[i], refs[i], categories[i], active);
        }
    }

    function _setMerchant(address merchant, bytes32 merchantRef, bytes32 category, bool active) private {
        if (merchant == address(0)) revert ZeroAddress();
        merchants[merchant] = Merchant(active, category);
        emit MerchantUpdated(merchant, merchantRef, category, active);
    }

    /// @notice 검증을 통과한 수급자에게 지원금을 지급한다.
    ///         폐기된 증명이거나, 같은 가명 번호로 이미 지급했으면 컨트랙트가 직접 거부한다.
    /// @dev 같은 주소에 다른 가명 번호(예: 다음 달)로 다시 지급하면 grantRef 는 최신 증명으로 덮어쓰인다 — 의도한 동작이다.
    ///      잔액은 합산되고, 이후 결제는 최신 증명의 폐기·키 신뢰 여부만 본다. 그 증명이 폐기되면 이전 달 잔액까지 함께 멈추며,
    ///      재발급 후 rebind 로 다시 연결하면 풀린다. 주소 하나에 증명 하나만 두는 것이 운영 원칙이다.
    /// @param nullifier 발급기관이 증명에 넣은 사업·기간 전용 가명 번호. 가구를 식별하지 않는다.
    /// @param keyThumbprint 검증에 쓴 발급기관 서명키 지문. 나중에 이 키가 유출로 폐기되면 잔액 사용이 멈춘다.
    function grant(
        address beneficiary,
        uint256 amount,
        bytes32 issuerId,
        uint256 statusIndex,
        bytes32 nullifier,
        bytes32 keyThumbprint
    ) external onlyOperator {
        if (block.timestamp > validUntil) revert ProgramEnded();
        if (beneficiary == address(0)) revert ZeroAddress();
        if (amount == 0) revert ZeroAmount();
        if (!registry.isActiveIssuer(issuerId)) revert IssuerInactive();
        if (!registry.isTrustedKey(issuerId, keyThumbprint)) revert UntrustedIssuerKey();
        if (registry.isRevoked(issuerId, statusIndex)) revert CredentialRevoked();
        if (nullifierOwner[nullifier] != address(0)) revert AlreadyGranted();

        nullifierOwner[nullifier] = beneficiary;
        grantRef[beneficiary] = GrantRef(issuerId, statusIndex, keyThumbprint, true);
        balanceOf[beneficiary] += amount;
        totalSupply += amount;
        emit Transfer(address(0), beneficiary, amount);
        emit Granted(beneficiary, amount, issuerId);
    }

    /// @notice 재발급된 증명에 기존 지원금을 다시 연결한다. 추가 지급은 없다.
    ///         지갑을 잃어버려 주소가 바뀐 경우 남은 잔액을 새 주소로 옮긴다.
    ///         사업 기간이 끝난 뒤에는 연결도 막는다 — 남은 잔액은 소각(반납) 대상이다.
    /// @dev 컨트랙트는 이전 증명이 폐기됐는지 확인하지 않는다. 집행기관 절차(world.py)가 재발급 시 이전 증명을 먼저 폐기하고
    ///      연결한다 — 폐기를 여기서 강제하면 발급기관 관리 계정이 아닌 집행기관은 폐기할 수 없어 절차가 막히기 때문이다.
    function rebind(bytes32 nullifier, address newBeneficiary, uint256 newStatusIndex, bytes32 newKeyThumbprint)
        external
        onlyOperator
    {
        if (block.timestamp > validUntil) revert ProgramEnded();
        if (newBeneficiary == address(0)) revert ZeroAddress();
        address old = nullifierOwner[nullifier];
        if (old == address(0)) revert UnknownGrant();
        bytes32 issuerId = grantRef[old].issuerId;
        if (!registry.isActiveIssuer(issuerId)) revert IssuerInactive();
        if (!registry.isTrustedKey(issuerId, newKeyThumbprint)) revert UntrustedIssuerKey();
        if (registry.isRevoked(issuerId, newStatusIndex)) revert CredentialRevoked();

        uint256 bal = balanceOf[old];
        if (newBeneficiary != old) {
            if (grantRef[newBeneficiary].exists) revert BeneficiaryInUse();
            balanceOf[old] = 0;
            balanceOf[newBeneficiary] += bal;
            delete grantRef[old];
            emit Transfer(old, newBeneficiary, bal);
        }
        grantRef[newBeneficiary] = GrantRef(issuerId, newStatusIndex, newKeyThumbprint, true);
        nullifierOwner[nullifier] = newBeneficiary;
        emit Rebound(old, newBeneficiary, bal);
    }

    /// @notice 수급자가 서명한 결제 의사를 누구나 제출할 수 있다(보통 집행기관이 가스비를 대납).
    /// @dev 사업 종료(ProgramEnded)를 서명 유효시간(SignatureExpired)보다 먼저 확인한다 —
    ///      둘 다 지났을 때 단말에 "다시 결제해 주세요"가 아니라 "사업이 끝났다"가 떠야 한다.
    function payWithSig(
        address beneficiary,
        address merchant,
        uint256 amount,
        uint256 deadline,
        bytes32 receiptRef,
        uint8 v,
        bytes32 r,
        bytes32 s
    ) external {
        if (block.timestamp > validUntil) revert ProgramEnded();
        if (block.timestamp > deadline) revert SignatureExpired();
        if (amount == 0) revert ZeroAmount();

        bytes32 digest = keccak256(
            abi.encodePacked(
                "\x19\x01",
                domainSeparator(),
                keccak256(
                    abi.encode(
                        _PAYMENT_TYPEHASH, beneficiary, merchant, amount, nonces[beneficiary], deadline, receiptRef
                    )
                )
            )
        );
        if (uint256(s) > _HALF_ORDER || (v != 27 && v != 28)) revert BadSignature();
        address signer = ecrecover(digest, v, r, s);
        if (signer == address(0) || signer != beneficiary) revert BadSignature();

        if (!merchants[merchant].active) revert MerchantNotAllowed();
        if (amount > maxPerPayment) revert ExceedsPerPaymentLimit();
        if (amount > balanceOf[beneficiary]) revert InsufficientBalance();

        GrantRef storage g = grantRef[beneficiary];
        if (registry.isRevoked(g.issuerId, g.statusIndex)) revert CredentialRevoked();
        if (!registry.isTrustedKey(g.issuerId, g.keyThumbprint)) revert UntrustedIssuerKey();

        nonces[beneficiary] += 1;
        balanceOf[beneficiary] -= amount;
        totalSupply -= amount;
        receivable[merchant] += amount;
        emit Transfer(beneficiary, address(0), amount);
        emit Paid(merchant, amount, receiptRef);
    }

    /// @notice 집행기관이 원화로 정산한 뒤 호출한다.
    ///         사업 종료 후에도 호출할 수 있다 — 가맹점이 이미 제공한 급식 대금은 여전히 갚아야 할 돈이다.
    function settle(address merchant) external onlyOperator {
        uint256 amount = receivable[merchant];
        if (amount == 0) revert NothingToSettle();
        receivable[merchant] = 0;
        emit Settled(merchant, amount);
    }

    /// @notice 사업 기간이 끝난 뒤 남은 지원금을 소각(예산 반납)한다.
    ///         권한 검사가 없다 — 집행기관뿐 아니라 keeper·누구나 호출할 수 있어 "자동" 소각이 된다.
    ///         잔액이 0인 주소는 조용히 건너뛰므로 여러 번 호출해도 안전하다(멱등).
    ///         validUntil 이후에는 결제 자체가 막혀 있으므로, 소각 전이라도 이 잔액은 이미 쓸 수 없는 돈이다.
    function burnExpired(address[] calldata beneficiaries) external {
        if (block.timestamp <= validUntil) revert ProgramNotEnded();
        for (uint256 i = 0; i < beneficiaries.length; i++) {
            address b = beneficiaries[i];
            uint256 bal = balanceOf[b];
            if (bal == 0) continue;
            balanceOf[b] = 0;
            totalSupply -= bal;
            expiredTotal += bal;
            emit Transfer(b, address(0), bal);
            emit Expired(b, bal);
        }
    }

    /// @notice 지금 실제로 쓸 수 있는 잔액. 사업 종료 후에는 소각 전이라도 0이다.
    /// @dev balanceOf 는 장부(아직 소각되지 않은 액수)이고, spendableBalanceOf 는 지갑·단말이 보여줄 값이다.
    ///      소각 트랜잭션이 아직 안 들어갔을 때 지갑이 "쓸 수 있는 돈"으로 잘못 보여주는 일을 막는다.
    function spendableBalanceOf(address beneficiary) external view returns (uint256) {
        if (block.timestamp > validUntil) return 0;
        return balanceOf[beneficiary];
    }

    /// @notice EIP-5267 — 외부 지갑이 서명 도메인을 스스로 알아낼 수 있게 한다. domainSeparator() 와 같은 값에서 나온다.
    /// @return fields 0x0f = name·version·chainId·verifyingContract 네 필드만 쓴다(salt·extensions 없음)
    function eip712Domain()
        external
        view
        returns (
            bytes1 fields,
            string memory name_,
            string memory version,
            uint256 chainId,
            address verifyingContract,
            bytes32 salt,
            uint256[] memory extensions
        )
    {
        return (hex"0f", "DaeguPurposeVoucher", "1", block.chainid, address(this), bytes32(0), new uint256[](0));
    }

    function domainSeparator() public view returns (bytes32) {
        return keccak256(
            abi.encode(
                keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"),
                keccak256(bytes("DaeguPurposeVoucher")),
                keccak256(bytes("1")),
                block.chainid,
                address(this)
            )
        );
    }
}
