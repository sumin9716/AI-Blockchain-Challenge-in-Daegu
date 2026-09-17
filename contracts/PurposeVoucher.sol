// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./CredentialRegistry.sol";

/// @title 목적성 지원금 토큰
/// @notice 지정 가맹점에서만 쓸 수 있고, 사람 간 이전·현금화가 불가능한 지원금 잔액.
///         수급자는 가스비를 내지 않는다 — 결제 의사를 서명만 하고, 집행기관이 대신 제출한다.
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

    error NotOperator();
    error LengthMismatch();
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
    error SignatureExpired();
    error BadSignature();

    constructor(
        string memory programName,
        CredentialRegistry registry_,
        address operator_,
        uint256 maxPerPayment_,
        uint64 validUntil_
    ) {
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
        merchants[merchant] = Merchant(active, category);
        emit MerchantUpdated(merchant, merchantRef, category, active);
    }

    /// @notice 검증을 통과한 수급자에게 지원금을 지급한다.
    ///         폐기된 증명이거나, 같은 가명 번호로 이미 지급했으면 컨트랙트가 직접 거부한다.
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
    function rebind(bytes32 nullifier, address newBeneficiary, uint256 newStatusIndex, bytes32 newKeyThumbprint)
        external
        onlyOperator
    {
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
        if (block.timestamp > deadline) revert SignatureExpired();
        if (block.timestamp > validUntil) revert ProgramEnded();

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
    function settle(address merchant) external onlyOperator {
        uint256 amount = receivable[merchant];
        receivable[merchant] = 0;
        emit Settled(merchant, amount);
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
