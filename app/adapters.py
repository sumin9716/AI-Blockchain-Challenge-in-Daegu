"""체인 어댑터 경계 — World 가 체인에 기대는 것과, 그 자리에 꽂을 수 있는 구현체.

구현체는 지금 하나뿐이다: `app.chain.Chain` (EVM: 로컬 EVM · Polygon Amoy · EVM 호환 대구체인).
세 경우는 코드가 아니라 설정(NETWORK 프로필 + deployments/<network>.json)만 다르다.

대구체인은 대구시의 블록체인 플랫폼으로, 제안서의 다음 단계(봉사·지역화폐 확장)에서 D마일 마일리지와 연동한다.
아직 RPC·API 명세를 받지 못했으므로 여기서는 **EVM 호환(JSON-RPC + Solidity 컨트랙트 배포 가능)** 을 가정한다.
명세가 확보되면 DAEGUCHAIN_* 환경변수를 채우고 배포 스크립트를 돌리는 것으로 끝난다 — docs/ADAPTERS.md.
가정이 틀리면(비 EVM) `ChainAdapter` 를 새 클래스로 구현한다. 아래 DaeguChainAdapter 설명 참고.
"""
from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable

from .chain import DAEGUCHAIN_ENV, DEPLOY_COMMAND, Chain, ChainError, TxResult, profile_for_settings


class AdapterNotConfigured(ChainError):
    """어댑터가 필요한 설정이 비어 있다. 메시지에 채울 환경변수와 배포 명령을 그대로 적는다."""

    def __init__(self, message: str):
        super().__init__("ADAPTER_NOT_CONFIGURED", message)


@runtime_checkable
class ChainAdapter(Protocol):
    """World 가 체인 객체에 요구하는 전부. 이 밖의 것은 쓰지 않는다.

    속성
      w3        읽기 전용 노드 접근 — eth.chain_id · block_number · get_block · get_logs · contract 호출
      roles     역할 → 서명 주소 {"governor", "issuer", "operator"}
      registry  CredentialRegistry 컨트랙트 객체 (.address · .functions · .events · .abi)
      voucher   PurposeVoucher 컨트랙트 객체
      network   프로필 이름 ("local" · "amoy" · "daeguchain")
      explorer  트랜잭션 링크의 탐색기 URL (없으면 None)
      log       보낸 트랜잭션 기록 [{label, hash, block, gas_used, events, at, explorer}]
      deploy_block  이벤트를 읽기 시작할 블록
    메서드
      transact(label, fn, role) -> TxResult   먼저 call 로 시뮬레이션해 거부 사유(ChainError.code)를 이름으로 돌려주고, 보낸다
      payment_typed_data(beneficiary, merchant, amount, deadline, receipt_ref) -> dict   EIP-712 결제 의사 (nonce 포함)

    비 EVM 체인이라면 이 목록이 곧 구현해야 할 연산이다: 발급기관 신뢰 목록(registerIssuer · rotateKey · retireKey ·
    isTrustedKey · revoke · isRevoked), 지원금(grant · rebind · payWithSig · burnExpired · balanceOf · spendableBalanceOf ·
    nullifierOwner · grantRef · nonces · expiredTotal), 가맹점(setMerchant · setMerchants · merchants), 이벤트 조회(Transfer · Paid).
    """

    w3: object
    roles: dict
    registry: object
    voucher: object
    network: str
    explorer: Optional[str]
    log: list
    deploy_block: int

    def transact(self, label: str, fn, role: str) -> TxResult: ...

    def payment_typed_data(self, beneficiary: str, merchant: str, amount: int, deadline: int, receipt_ref: bytes) -> dict: ...


class DaeguChainAdapter:
    """대구체인 구현 슬롯(설명용 이름 공간). 실제 객체는 `daeguchain()` 이 돌려주는 `Chain` 이다.

    가정: 대구체인은 EVM 호환이다. 그러면 필요한 것은 설정 세 가지와 배포 한 번뿐이다.
      DAEGUCHAIN_RPC_URL       JSON-RPC 끝점 (허가형이면 접근 토큰이 포함된 URL 이거나 VPN 안 주소)
      DAEGUCHAIN_CHAIN_ID      EIP-155 chain id (결제 서명 도메인·트랜잭션 서명에 들어간다)
      DAEGUCHAIN_EXPLORER_URL  (선택) 탐색기. 없으면 화면에 해시만 보인다
      OPERATOR_PRIVATE_KEY     그 체인에서 가스(또는 허가)를 가진 집행기관 계정
      → `scripts/deploy_amoy.py --network daeguchain` 이 deployments/daeguchain.json 을 만든다.

    가정이 틀리면(비 EVM · 자체 SDK): 이 클래스를 ChainAdapter 를 만족하는 실제 클래스로 바꾼다.
    `registry` · `voucher` 는 `.functions.<name>(...).call()` 과 `.address` 를 흉내 내는 얇은 객체면 되고,
    `transact` 는 SDK 호출 뒤 TxResult(hash, block, gas_used, events) 를 돌려주며, `payment_typed_data` 는
    그 체인의 서명 규격으로 바꾼다. World 는 그 밖의 어떤 것도 요구하지 않는다(ChainAdapter 설명의 연산 목록).
    """

    network = "daeguchain"
    assumption = "EVM 호환 (JSON-RPC · Solidity 컨트랙트 그대로 배포)"


def daeguchain(settings, *, w3=None) -> Chain:
    """대구체인 프로필로 Chain.rpc 를 만든다. 설정이 비어 있으면 무엇을 채울지 적힌 AdapterNotConfigured."""
    profile = profile_for_settings(settings)
    missing = []
    if not profile.get("rpc_url"):
        missing.append("DAEGUCHAIN_RPC_URL")
    if not profile.get("chain_id"):
        missing.append("DAEGUCHAIN_CHAIN_ID")
    if not settings.operator_private_key:
        missing.append("OPERATOR_PRIVATE_KEY")
    if missing:
        raise AdapterNotConfigured(
            "대구체인 연결 정보가 아직 없습니다(API 확보 대기). .env 에 다음을 채워 주세요: " + ", ".join(missing)
            + f" (선택: DAEGUCHAIN_EXPLORER_URL). 그다음 `{DEPLOY_COMMAND.format(network='daeguchain')}` 로 배포하고 "
              "CHAIN_MODE=rpc NETWORK=daeguchain 으로 서버를 켭니다. 자세한 절차: docs/ADAPTERS.md")
    if not settings.deployment_file.exists():
        raise AdapterNotConfigured(
            f"대구체인 배포 기록이 없습니다: {settings.deployment_file.name} — "
            f"`{DEPLOY_COMMAND.format(network='daeguchain')}` 를 먼저 실행해 주세요. "
            f"(설정 확인용 환경변수: {', '.join(DAEGUCHAIN_ENV)})")
    return Chain.rpc_from_settings(settings, profile, w3=w3)


def describe_adapters(settings) -> dict:
    """화면·/api/adapters 용 요약. 비밀값(키·URL 토큰)은 넣지 않는다."""
    from .dmile import describe as describe_dmile

    if settings.chain_mode == "local":
        chain = {"mode": "local", "network": "local", "name": "로컬 EVM", "kind": "in-process-evm",
                 "status": "실행 중 (프로세스 안 EVM, 배포 매번 새로)", "configured": True}
    else:
        p = profile_for_settings(settings)
        configured = bool(p.get("rpc_url") and settings.operator_private_key and settings.deployment_file.exists()
                          and p["kind"] != "unknown")
        chain = {"mode": settings.chain_mode, "network": settings.network, "name": p["name"], "kind": p["kind"],
                 "status": p["status"] if configured or settings.network == "daeguchain" else "설정 필요",
                 "configured": configured}
    chain["implementation"] = "app.chain.Chain (EVM)"
    chain["assumption"] = DaeguChainAdapter.assumption if settings.network == "daeguchain" and settings.chain_mode != "local" else None
    return {"chain": chain, "dmile": describe_dmile(settings)}
