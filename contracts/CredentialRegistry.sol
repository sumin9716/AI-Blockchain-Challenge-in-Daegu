// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title 발급기관 신뢰 목록 + 자격증명 폐기 상태
/// @notice 개인정보는 한 바이트도 저장하지 않는다.
///         발급기관 공개키의 지문(RFC 7638 JWK thumbprint)과 폐기 비트만 기록한다.
///
/// @dev 거부 사유는 전부 이름 있는 custom error 로 드러난다(빈 revert 없음).
///      NotGovernor              대구시(governor)가 아닌 계정이 신뢰 목록을 고침
///      NotIssuerController      발급기관 관리 계정이 아닌데 폐기·키 교체
///      IssuerAlreadyRegistered  같은 ID로 두 번 등록
///      UnknownIssuer            등록된 적 없는 발급기관을 정지·복구
///      ZeroAddress              관리 계정 주소가 0
///      IssuerInactive           정지된 발급기관이 폐기 시도
///      AlreadyRevoked           이미 켜진 폐기 비트를 다시 켬
contract CredentialRegistry {
    struct Issuer {
        address controller;    // 폐기·키 교체 권한을 가진 발급기관 계정
        bytes32 keyThumbprint; // 현재 발급에 쓰는 서명키(P-256 JWK)의 SHA-256 지문
        bool active;
        string name;
    }

    /// @notice 신뢰 목록 관리 주체 (대구광역시)
    address public immutable governor;

    mapping(bytes32 => Issuer) public issuers;

    /// @dev issuerId => 키 지문 => 신뢰 여부. 정기 교체 후에도 이전 키로 발급한 증명은 유효하다.
    mapping(bytes32 => mapping(bytes32 => bool)) private _trustedKeys;

    /// @dev issuerId => word index => 256비트 폐기 비트맵
    mapping(bytes32 => mapping(uint256 => uint256)) private _statusWords;

    event IssuerRegistered(bytes32 indexed issuerId, address controller, bytes32 keyThumbprint, string name);
    event IssuerKeyAdded(bytes32 indexed issuerId, bytes32 keyThumbprint);
    event IssuerKeyRetired(bytes32 indexed issuerId, bytes32 keyThumbprint);
    event IssuerActiveChanged(bytes32 indexed issuerId, bool active);
    event CredentialRevoked(bytes32 indexed issuerId, uint256 indexed statusIndex);

    error NotGovernor();
    error NotIssuerController();
    error IssuerAlreadyRegistered();
    error UnknownIssuer();
    error ZeroAddress();
    error IssuerInactive();
    error AlreadyRevoked();

    constructor() {
        governor = msg.sender;
    }

    modifier onlyGovernor() {
        if (msg.sender != governor) revert NotGovernor();
        _;
    }

    modifier onlyController(bytes32 issuerId) {
        if (msg.sender != issuers[issuerId].controller) revert NotIssuerController();
        _;
    }

    function registerIssuer(bytes32 issuerId, address controller, bytes32 keyThumbprint, string calldata name)
        external
        onlyGovernor
    {
        if (controller == address(0)) revert ZeroAddress();
        if (issuers[issuerId].controller != address(0)) revert IssuerAlreadyRegistered();
        issuers[issuerId] = Issuer(controller, keyThumbprint, true, name);
        _trustedKeys[issuerId][keyThumbprint] = true;
        emit IssuerRegistered(issuerId, controller, keyThumbprint, name);
    }

    /// @notice 발급기관을 정지하거나 복구한다. 등록된 적 없는 ID는 거부한다(오타로 빈 항목이 생기지 않게).
    function setIssuerActive(bytes32 issuerId, bool active) external onlyGovernor {
        if (issuers[issuerId].controller == address(0)) revert UnknownIssuer();
        issuers[issuerId].active = active;
        emit IssuerActiveChanged(issuerId, active);
    }

    /// @notice 새 서명키로 교체한다.
    /// @param retireCurrent 정기 교체면 false(이전 키로 발급한 증명 유지), 키 유출이면 true(그 증명들 즉시 무효).
    function rotateKey(bytes32 issuerId, bytes32 keyThumbprint, bool retireCurrent) external onlyController(issuerId) {
        Issuer storage i = issuers[issuerId];
        if (retireCurrent) {
            _trustedKeys[issuerId][i.keyThumbprint] = false;
            emit IssuerKeyRetired(issuerId, i.keyThumbprint);
        }
        _trustedKeys[issuerId][keyThumbprint] = true;
        i.keyThumbprint = keyThumbprint;
        emit IssuerKeyAdded(issuerId, keyThumbprint);
    }

    /// @notice 유출된 과거 키를 폐기한다. 그 키로 서명된 증명은 모두 신뢰를 잃는다.
    function retireKey(bytes32 issuerId, bytes32 keyThumbprint) external onlyController(issuerId) {
        _trustedKeys[issuerId][keyThumbprint] = false;
        emit IssuerKeyRetired(issuerId, keyThumbprint);
    }

    /// @notice 폐기는 되돌릴 수 없다. 자격이 회복되면 새 증명을 재발급한다.
    function revoke(bytes32 issuerId, uint256 statusIndex) external onlyController(issuerId) {
        if (!issuers[issuerId].active) revert IssuerInactive();
        (uint256 word, uint256 mask) = _slot(statusIndex);
        uint256 bits = _statusWords[issuerId][word];
        if (bits & mask != 0) revert AlreadyRevoked();
        _statusWords[issuerId][word] = bits | mask;
        emit CredentialRevoked(issuerId, statusIndex);
    }

    function isRevoked(bytes32 issuerId, uint256 statusIndex) public view returns (bool) {
        (uint256 word, uint256 mask) = _slot(statusIndex);
        return _statusWords[issuerId][word] & mask != 0;
    }

    /// @notice 검증자가 호출: 이 지문의 키로 서명한 발급기관이 지금 신뢰 목록에 있는가
    function isTrustedKey(bytes32 issuerId, bytes32 keyThumbprint) external view returns (bool) {
        return issuers[issuerId].active && _trustedKeys[issuerId][keyThumbprint];
    }

    function isActiveIssuer(bytes32 issuerId) external view returns (bool) {
        return issuers[issuerId].active;
    }

    function _slot(uint256 statusIndex) private pure returns (uint256 word, uint256 mask) {
        word = statusIndex >> 8;
        mask = 1 << (statusIndex & 0xff);
    }
}
