"""체인 연결 계층.

local(기본) — 프로세스 안에서 EVM을 띄운다. 설치·가스비·테스트 코인 없이 바로 시연된다.
rpc        — 실제 노드. NETWORK 프로필(amoy · daeguchain)의 RPC 에 붙고 deployments/<network>.json 의 주소를 쓴다.

세 프로필 모두 같은 `Chain` 구현을 쓴다(EVM 호환 가정). World 가 체인에 기대는 것은 app/adapters.py 의
`ChainAdapter` 프로토콜이 전부이며, 대구체인이 EVM 호환이 아니면 그 프로토콜을 다른 클래스로 구현한다.
"""
from __future__ import annotations

import ast
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from eth_account import Account
from eth_utils import keccak
from web3 import Web3
from web3.exceptions import ContractCustomError, ContractLogicError
from web3.logs import DISCARD

try:
    from eth_tester.exceptions import TransactionFailed
except ImportError:  # rpc 전용 설치
    TransactionFailed = ContractLogicError

_REVERT_ERRORS = (ContractCustomError, ContractLogicError, TransactionFailed)

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "contracts" / "build"
log = logging.getLogger("daegu-wallet")

# 네트워크 프로필. 대구체인은 공개된 RPC·chain id 가 아직 없어 환경변수(DAEGUCHAIN_*)로 채운다 — network_profile() 참고.
NETWORKS = {
    "amoy": {
        "name": "Polygon Amoy 테스트넷", "chain_id": 80002,
        "rpc_url": "https://rpc-amoy.polygon.technology", "explorer_url": "https://amoy.polygonscan.com",
        "native": "POL", "faucet": "https://faucet.polygon.technology", "kind": "public-evm", "status": "사용 가능",
    },
    "daeguchain": {
        "name": "대구체인", "chain_id": None, "rpc_url": "", "explorer_url": "",
        "native": None, "faucet": None, "kind": "permissioned-evm", "status": "API 확보 대기",
    },
}
DAEGUCHAIN_ENV = ("DAEGUCHAIN_RPC_URL", "DAEGUCHAIN_CHAIN_ID", "DAEGUCHAIN_EXPLORER_URL")
DEPLOY_COMMAND = ".venv/bin/python scripts/deploy_amoy.py --network {network}"
# Amoy 우선순위 수수료(gwei). 노드 하한(≈25) 바로 위에 고정한다 — 노드 제안값은 빈 블록에서도 30→95 gwei 로 널뛴다.
AMOY_PRIORITY_GWEI = 30
# 시험망에서 서구청(발급기관) 관리 계정을 운영 계정과 떼어 낼 때 쓰는 유도 꼬리표 — scripts/amoy_reinforce.py.
ISSUER_CONTROLLER_TAG = b"daegu-issuer-controller-v1"


def derived_account(private_key: "str | bytes", tag: bytes) -> Account:
    """운영 키에서 결정적으로 유도한 보조 계정: 개인키 = keccak256(운영 키 32바이트 || tag).

    시험망 시연용이다 — 따로 보관할 비밀이 생기지 않고, 운영 키를 가진 서버가 같은 계정을 다시 찾을 수 있다.
    실제 운영에서는 서구청이 자기 키를 따로 보관한다(유도하지 않는다).
    """
    return Account.from_key(keccak(bytes(Account.from_key(private_key).key) + bytes(tag)))


def network_profile(name: str, env: Optional[Mapping] = None) -> dict:
    """프로필 사본. 대구체인은 호출 시점의 env(기본 os.environ)에서 DAEGUCHAIN_* 를 읽어 채운다.

    알 수 없는 이름은 kind="unknown" 프로필로 돌려주고, 연결 단계(Chain.connect)에서 거부한다.
    """
    import os

    env = os.environ if env is None else env
    base = NETWORKS.get(name)
    if base is None:
        return {"name": name, "chain_id": None, "rpc_url": "", "explorer_url": "", "native": None, "faucet": None,
                "kind": "unknown", "status": "알 수 없는 네트워크"}
    p = dict(base)
    if name == "daeguchain":
        p["rpc_url"] = (env.get("DAEGUCHAIN_RPC_URL") or "").strip()
        p["explorer_url"] = (env.get("DAEGUCHAIN_EXPLORER_URL") or "").strip()
        raw = (env.get("DAEGUCHAIN_CHAIN_ID") or "").strip()
        p["chain_id"] = int(raw) if raw else None
        p["status"] = "설정됨" if p["rpc_url"] and p["chain_id"] else "API 확보 대기"
    return p


def profile_for_settings(settings) -> dict:
    """Settings 값으로 프로필을 만든다(환경변수가 아니라 설정 객체를 믿는다 — 테스트에서 Settings 를 직접 만들 수 있게)."""
    env = {
        "DAEGUCHAIN_RPC_URL": settings.daeguchain_rpc_url,
        "DAEGUCHAIN_CHAIN_ID": "" if settings.daeguchain_chain_id is None else str(settings.daeguchain_chain_id),
        "DAEGUCHAIN_EXPLORER_URL": settings.daeguchain_explorer_url,
    }
    p = network_profile(settings.network, env)
    # RPC_URL · EXPLORER_URL 을 채웠으면 프로필보다 우선한다
    if settings.rpc_url:
        p["rpc_url"] = settings.rpc_url
    if settings.explorer_url:
        p["explorer_url"] = settings.explorer_url
    return p

ERROR_MESSAGES = {
    "NotGovernor": "신뢰 목록 관리 권한이 없습니다.",
    "NotIssuerController": "이 발급기관의 폐기 권한이 없습니다.",
    "IssuerAlreadyRegistered": "이미 등록된 발급기관입니다.",
    "IssuerInactive": "신뢰 목록에서 정지된 발급기관입니다.",
    "AlreadyRevoked": "이미 폐기된 증명입니다.",
    "NotOperator": "집행기관 권한이 없습니다.",
    "CredentialRevoked": "폐기된 자격증명입니다. 컨트랙트가 거부했습니다.",
    "MerchantNotAllowed": "지정 가맹점이 아니거나 이용이 정지된 가맹점입니다.",
    "ExceedsPerPaymentLimit": "1회 결제 한도를 넘었습니다.",
    "InsufficientBalance": "지원금 잔액이 부족합니다.",
    "ProgramEnded": "지원 사업 기간이 끝났습니다.",
    "ProgramNotEnded": "사업 기간이 아직 끝나지 않아 소각할 수 없습니다.",
    "SignatureExpired": "결제 요청 유효시간이 지났습니다. 다시 결제해 주세요.",
    "BadSignature": "수급자 서명이 맞지 않습니다.",
    "AlreadyGranted": "이 가구는 이번 기간 지원금을 이미 받았습니다.",
    "UnknownGrant": "연결할 기존 지원금이 없습니다.",
    "BeneficiaryInUse": "새 지갑 주소가 이미 다른 지원금에 연결돼 있습니다.",
    "UntrustedIssuerKey": "이 지원금의 근거가 된 증명의 발급기관 서명키가 신뢰 목록에서 폐기됐습니다. 새 증명으로 재발급받아 주세요.",
    "LengthMismatch": "가맹점 목록의 길이가 맞지 않습니다.",
    "ZeroAddress": "주소가 비어 있습니다(0x0). 수급자·가맹점·관리 계정 주소를 확인해 주세요.",
    "ZeroAmount": "금액이 0원입니다. 지급·결제 금액은 1원 이상이어야 합니다.",
    "UnknownIssuer": "등록된 적 없는 발급기관입니다.",
    "SameKey": "지금 쓰는 키와 같은 지문입니다. 다른 키로 교체해 주세요.",
    "KeyNotTrusted": "신뢰 목록에 없는 키라 폐기할 것이 없습니다.",
    "NothingToSettle": "정산할 금액이 없습니다.",
}


class ChainError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class TxResult:
    hash: str
    block: int
    gas_used: int
    events: list = field(default_factory=list)


def load_artifact(name: str) -> dict:
    return json.loads((BUILD / f"{name}.json").read_text(encoding="utf-8"))


def to_bytes32(text: str) -> bytes:
    return keccak(text=text)


def http_web3(rpc_url: str, timeout: int = 30) -> Web3:
    """실제 노드용 Web3. Polygon(Amoy·PoS)과 많은 허가형 체인은 PoA 라 블록 extraData 가 32바이트보다 길다 —
    PoA 미들웨어가 없으면 get_block 이 ExtraDataLengthError 로 죽는다(이더리움 계열 노드에서는 미들웨어가 그냥 통과한다)."""
    from web3.middleware import ExtraDataToPOAMiddleware

    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": timeout}))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    return w3


def redact_url(url: str) -> str:
    """오류 메시지용: 경로·쿼리에 든 API 키·접근 토큰을 지우고 scheme://host 만 남긴다."""
    m = re.match(r"^(?:(\w+)://)?(?:[^/?#@]*@)?([^/?#]+)", url or "")
    if not m:
        return "(RPC URL)"
    return f"{m.group(1)}://{m.group(2)}" if m.group(1) else m.group(2)


def merchant_address(merchant_ref: str) -> str:
    """가맹점 식별자에서 결정적으로 주소를 만든다(데모용 정산 계정)."""
    return Web3.to_checksum_address(keccak(text=f"merchant:{merchant_ref}")[-20:])


class Chain:
    """EVM 구현 하나로 로컬 EVM · Polygon Amoy · EVM 호환 대구체인을 모두 다룬다 (adapters.ChainAdapter 를 만족)."""

    def __init__(self, w3: Web3, roles: dict, registry, voucher, network: str, explorer: Optional[str] = None,
                 signer: Optional[Account] = None):
        self.w3 = w3
        self.roles = roles
        self.registry = registry
        self.voucher = voucher
        self.network = network
        self.explorer = explorer or None
        self._signer = signer
        self._signers: dict = {signer.address.lower(): signer} if signer is not None else {}   # 주소 → 서명 계정
        self._errors: dict[str, str] = {}
        self.log: list[dict] = []
        self.deploy_block: int = 0   # 이벤트를 읽기 시작할 블록 (rpc 는 배포 기록에서, 로컬은 0)
        self.valid_until: Optional[int] = None   # 사업 종료 시각 (로컬은 배포 인자, rpc 는 배포 기록)
        if registry is not None and voucher is not None:
            self._index_errors()

    def add_signer(self, account: Account) -> None:
        """역할 하나를 다른 계정이 맡을 때(예: 서구청 관리 계정 분리) 그 계정의 서명키를 더한다. 거래는 보내는 주소의 키로 서명한다."""
        self._signers[account.address.lower()] = account
        if self._signer is None:
            self._signer = account

    def _index_errors(self) -> None:
        for c in (self.registry, self.voucher):
            for item in c.abi:
                if item.get("type") == "error":
                    sig = f"{item['name']}({','.join(i['type'] for i in item['inputs'])})"
                    self._errors["0x" + keccak(text=sig)[:4].hex()] = item["name"]

    # ── 생성 ────────────────────────────────────────────

    @classmethod
    def local(cls, *, program_name: str, max_per_payment: int, valid_until: int) -> "Chain":
        from eth_tester import EthereumTester, PyEVMBackend
        from web3.providers.eth_tester import EthereumTesterProvider

        w3 = Web3(EthereumTesterProvider(EthereumTester(PyEVMBackend())))
        governor, issuer_ctl, operator = w3.eth.accounts[:3]
        roles = {"governor": governor, "issuer": issuer_ctl, "operator": operator}
        chain = cls(w3, roles, None, None, network="local")
        chain.valid_until = valid_until
        chain.registry = chain._deploy("CredentialRegistry", [], governor)
        chain.voucher = chain._deploy(
            "PurposeVoucher",
            [program_name, chain.registry.address, operator, max_per_payment, valid_until],
            operator,
        )
        chain._index_errors()
        return chain

    @classmethod
    def connect(cls, settings, *, w3: Optional[Web3] = None) -> "Chain":
        """설정에 맞는 체인을 고른다. local 이면 프로세스 안 EVM, 아니면 NETWORK 프로필의 RPC 에 붙는다.

        w3 를 주면 그 연결을 쓴다(테스트에서 eth-tester 를 넣는다). 대구체인은 app/adapters.py 가 맡는다.
        """
        if settings.chain_mode == "local":
            return cls.local(program_name=settings.program_name, max_per_payment=settings.max_per_payment,
                             valid_until=int(time.time()) + settings.program_days * 86400)
        if settings.chain_mode != "rpc":
            raise ChainError("BAD_CHAIN_MODE", f"CHAIN_MODE 는 local 또는 rpc 여야 합니다: {settings.chain_mode!r}")
        if settings.network == "daeguchain":
            from .adapters import daeguchain
            return daeguchain(settings, w3=w3)
        profile = profile_for_settings(settings)
        if profile["kind"] == "unknown":
            raise ChainError("UNKNOWN_NETWORK", f"알 수 없는 NETWORK 입니다: {settings.network!r} (가능: {', '.join(NETWORKS)})")
        return cls.rpc_from_settings(settings, profile, w3=w3)

    @classmethod
    def rpc_from_settings(cls, settings, profile: dict, *, w3: Optional[Web3] = None) -> "Chain":
        """프로필이 정해진 뒤의 공통 절차: 키·배포 파일 확인 → Chain.rpc."""
        if not profile.get("rpc_url"):
            raise ChainError("NO_RPC_URL", f"{profile['name']} 의 RPC 주소가 없습니다. RPC_URL 을 설정해 주세요.")
        if not settings.operator_private_key:
            raise ChainError("NO_OPERATOR_KEY", "OPERATOR_PRIVATE_KEY 가 없습니다. 테스트넷 전용 새 지갑의 키를 .env 에 넣어 주세요.")
        dep_file = settings.deployment_file
        if not dep_file.exists():
            raise ChainError("NO_DEPLOYMENT", f"배포 기록이 없습니다: {dep_file.name} — 먼저 "
                                              f"`{DEPLOY_COMMAND.format(network=settings.network)}` 를 실행해 주세요.")
        return cls.rpc(rpc_url=profile["rpc_url"], private_key=settings.operator_private_key, deployment_file=dep_file,
                       explorer=profile.get("explorer_url") or None, w3=w3, expected_chain_id=profile.get("chain_id"))

    @classmethod
    def rpc(cls, *, rpc_url: str, private_key: str, deployment_file: Path, explorer: Optional[str],
            w3: Optional[Web3] = None, expected_chain_id: Optional[int] = None) -> "Chain":
        """기존 배포에 붙는다. 노드의 chain id 가 배포 기록(또는 프로필)과 다르면 WRONG_NETWORK 로 거부한다."""
        if w3 is None:
            w3 = http_web3(rpc_url)
        acct = Account.from_key(private_key)
        roles = {"governor": acct.address, "issuer": acct.address, "operator": acct.address}
        dep = json.loads(deployment_file.read_text(encoding="utf-8"))
        try:
            chain_id = int(w3.eth.chain_id)
        except Exception as exc:  # 연결 거부·시간 초과·DNS 실패 — 종류가 많아 메시지로 구분한다
            raise ChainError("RPC_UNREACHABLE", f"RPC 노드에 연결할 수 없습니다: {redact_url(rpc_url)} ({type(exc).__name__}). "
                                                "주소·네트워크·방화벽을 확인해 주세요.") from exc
        want = dep.get("chain_id")
        if want is None:
            want = expected_chain_id
        if want is not None and int(want) != chain_id:
            raise ChainError("WRONG_NETWORK", f"RPC 노드의 chain id({chain_id})가 배포 기록 {deployment_file.name} 의 "
                                              f"chain id({want})와 다릅니다. RPC_URL 또는 NETWORK 를 확인해 주세요.")
        registry = w3.eth.contract(address=dep["CredentialRegistry"], abi=load_artifact("CredentialRegistry")["abi"])
        voucher = w3.eth.contract(address=dep["PurposeVoucher"], abi=load_artifact("PurposeVoucher")["abi"])
        try:
            voucher.functions.expiredTotal().call()   # 이번 ABI 에서 추가된 함수 — 옛 배포면 여기서 실패한다
        except Exception as exc:
            raise ChainError("STALE_DEPLOYMENT", f"{deployment_file.name} 의 컨트랙트가 현재 ABI 와 맞지 않습니다(옛 배포). "
                                                 "deployments/ 의 파일을 옮기고 다시 배포해 주세요.") from exc
        chain = cls(w3, roles, registry, voucher, network=dep.get("network", "rpc"), explorer=explorer, signer=acct)
        chain._attach_issuer_controller(private_key, dep.get("issuer_kid"))
        chain.deploy_block = int(dep.get("deploy_block") or 0)
        chain.valid_until = int(dep["valid_until"]) if dep.get("valid_until") is not None else None
        return chain

    def _attach_issuer_controller(self, private_key: str, issuer_kid: Optional[str]) -> None:
        """신뢰 목록의 서구청 관리 계정이 운영 키에서 유도한 계정이면(scripts/amoy_reinforce.py 가 분리한 배포) 폐기·키 교체를 그 계정으로 보낸다.

        관리 계정이 운영 계정 그대로면 아무것도 바꾸지 않는다. 둘 다 아니면(구청이 따로 보관한 키) 서버는 폐기할 수 없다 — 그대로 둔다.
        """
        if not issuer_kid:
            return
        try:
            controller = self.registry.functions.issuers(to_bytes32(issuer_kid)).call()[0]
        except Exception as exc:   # 옛 ABI·일시적 RPC 오류 — 붙는 것을 막을 일은 아니지만, 조용히 넘기면 폐기가 왜 안 되는지 알 수 없다
            # 예외 본문은 적지 않는다 — web3 전송 오류 문구에는 RPC 경로(키가 든 /v2/<KEY>)가 들어간다(RPC_UNREACHABLE 과 같은 규칙)
            endpoint = getattr(getattr(self.w3, "provider", None), "endpoint_uri", None)
            log.warning("발급기관 관리 계정을 확인하지 못했습니다(%s · RPC %s) — 운영 계정으로 계속합니다. 신뢰 목록의 관리 계정이 "
                        "유도 계정이면 폐기·키 교체가 거부될 수 있습니다(issuer_kid=%s)",
                        type(exc).__name__, redact_url(endpoint) if isinstance(endpoint, str) and endpoint else "-", issuer_kid)
            return
        derived = derived_account(private_key, ISSUER_CONTROLLER_TAG)
        if str(controller).lower() == derived.address.lower():
            self.add_signer(derived)
            self.roles["issuer"] = derived.address

    def _deploy(self, name: str, args: list, sender: str):
        art = load_artifact(name)
        factory = self.w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
        tx = self._send(factory.constructor(*args), sender)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx, timeout=180)
        self._record(f"{name} 배포", tx, receipt, [])
        return self.w3.eth.contract(address=receipt.contractAddress, abi=art["abi"])

    # ── 트랜잭션 ────────────────────────────────────────

    def _sync_local_clock(self) -> None:
        """로컬 EVM: 다음 블록 시각이 벽시계보다 늦으면 벽시계로 당긴다.

        eth-tester 는 앞 블록을 캔 순간에 다음 블록 시각을 정해 두므로, 한동안 쉬다 보낸 거래가 몇 분 전 시각으로 찍힌다
        (지급이 신청보다 먼저 일어난 것처럼 보인다). 앞으로만 옮기므로 사업 종료 시연으로 앞당긴 시각과는 그대로 공존한다.
        """
        if self.network != "local":
            return
        tester = getattr(self.w3.provider, "ethereum_tester", None)
        if tester is None:
            return
        now = int(time.time())
        if now > int(tester.get_block_by_number("pending")["timestamp"]):
            tester.time_travel(now)

    def transact(self, label: str, fn, role: str) -> TxResult:
        sender = self.roles[role]
        self._sync_local_clock()
        try:
            fn.call({"from": sender})  # 먼저 시뮬레이션해서 거부 사유를 받아낸다
        except _REVERT_ERRORS as exc:
            raise self._decode_error(exc) from exc
        try:
            tx = self._send(fn, sender)
        except _REVERT_ERRORS as exc:   # 가스 추정 단계에서 거부되는 경우
            raise self._decode_error(exc) from exc
        except ChainError:
            raise
        except Exception as exc:        # 노드 오류·잔액 부족·nonce 충돌 등 — 원문은 로그에, 화면에는 한 줄
            raise ChainError("TX_FAILED", f"트랜잭션을 보내지 못했습니다 ({type(exc).__name__}). 노드 상태와 가스비 잔액을 확인해 주세요.") from exc
        try:
            receipt = self.w3.eth.wait_for_transaction_receipt(tx, timeout=120)
        except Exception as exc:
            raise ChainError("TX_TIMEOUT", "트랜잭션이 120초 안에 블록에 담기지 않았습니다. 잠시 뒤 다시 시도해 주세요.") from exc
        if receipt.status != 1:
            raise ChainError("REVERTED", "트랜잭션이 거부됐습니다.")
        events = self._decode_events(receipt)
        return self._record(label, tx, receipt, events)

    def _send(self, fn, sender: str):
        if self._signer is None:
            return fn.transact({"from": sender})
        signer = self._signers.get(str(sender).lower(), self._signer)
        tx = fn.build_transaction({
            "from": sender,
            "nonce": self.w3.eth.get_transaction_count(sender, "pending"),
            "chainId": self.w3.eth.chain_id,
            **self._fee_fields(),
        })
        signed = signer.sign_transaction(tx)
        return self.w3.eth.send_raw_transaction(signed.raw_transaction)

    def _fee_fields(self) -> dict:
        """수수료 필드. EIP-1559 블록(baseFeePerGas 있음)이면 type-2, 아니면(허가형 체인·옛 노드) legacy gasPrice.

        Polygon 은 우선순위 수수료 하한(약 25 gwei)이 있어 기본 추정값이면 거부될 수 있으므로 amoy 에서는 30 gwei 로 고정한다.
        노드의 eth_maxPriorityFeePerGas 는 블록이 비어 있어도 30→95 gwei 로 널뛰어(실측: 같은 시연 안에서 3배) 그대로 쓰면
        가맹점 등록 한 번에 0.5 POL 이 나간다. 빈 블록에서는 30 gwei 로도 다음 블록에 바로 담긴다.
        """
        base = self.w3.eth.get_block("latest").get("baseFeePerGas")
        if base is None:
            return {"gasPrice": self.w3.eth.gas_price}
        priority = Web3.to_wei(AMOY_PRIORITY_GWEI, "gwei") if self.network == "amoy" else self.w3.eth.max_priority_fee
        return {"maxPriorityFeePerGas": priority, "maxFeePerGas": base * 2 + priority}

    def _decode_error(self, exc) -> ChainError:
        name = self._errors.get(_revert_selector(exc) or "")
        if name:
            return ChainError(name, ERROR_MESSAGES.get(name, name))
        return ChainError("REVERTED", f"컨트랙트가 거부했습니다: {exc}")

    def _decode_events(self, receipt) -> list:
        out = []
        for contract in (self.registry, self.voucher):
            if contract is None:
                continue
            for ev in contract.events:
                for log in ev().process_receipt(receipt, errors=DISCARD):
                    if log.address != contract.address:
                        continue
                    out.append({"event": log.event, "args": {k: _jsonable(v) for k, v in log.args.items()}})
        return out

    def _record(self, label: str, tx, receipt, events) -> TxResult:
        h = tx.hex() if isinstance(tx, (bytes, bytearray)) else str(tx)
        if not h.startswith("0x"):
            h = "0x" + h
        result = TxResult(hash=h, block=receipt.blockNumber, gas_used=receipt.gasUsed, events=events)
        self.log.append({
            "label": label, "hash": h, "block": receipt.blockNumber, "gas_used": receipt.gasUsed,
            "events": events, "at": int(time.time()),
            "explorer": f"{self.explorer}/tx/{h}" if self.explorer else None,
        })
        return result

    # ── EIP-712 결제 서명 ────────────────────────────────

    def payment_typed_data(self, beneficiary: str, merchant: str, amount: int, deadline: int, receipt_ref: bytes) -> dict:
        return {
            "domain": {
                "name": "DaeguPurposeVoucher", "version": "1",
                "chainId": self.w3.eth.chain_id, "verifyingContract": self.voucher.address,
            },
            "types": {
                "Payment": [
                    {"name": "beneficiary", "type": "address"},
                    {"name": "merchant", "type": "address"},
                    {"name": "amount", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "receiptRef", "type": "bytes32"},
                ]
            },
            "message": {
                "beneficiary": beneficiary, "merchant": merchant, "amount": amount,
                "nonce": self.voucher.functions.nonces(beneficiary).call(),
                "deadline": deadline, "receiptRef": receipt_ref,
            },
        }


def sign_payment(private_key, typed: dict):
    signed = Account.sign_typed_data(private_key, typed["domain"], typed["types"], typed["message"])
    return signed.v, signed.r.to_bytes(32, "big"), signed.s.to_bytes(32, "big")


def payment_typed_data_json(typed: dict) -> dict:
    """payment_typed_data 결과를 브라우저 지갑(ethers v6 signTypedData)이 받는 JSON 모양으로 바꾼다.

    바이트(receiptRef)는 0x 문자열로, 주소는 EIP-55 로 쓴다. `types` 에는 `Payment` 하나만 둔다 —
    ethers 는 쓰지 않는 타입(EIP712Domain)이 들어 있으면 서명을 거부한다(설계 6.2).
    """
    msg = typed["message"]
    return {
        "domain": dict(typed["domain"]),
        "types": {"Payment": [dict(f) for f in typed["types"]["Payment"]]},
        "primaryType": "Payment",
        "message": {
            "beneficiary": Web3.to_checksum_address(msg["beneficiary"]),
            "merchant": Web3.to_checksum_address(msg["merchant"]),
            "amount": int(msg["amount"]),
            "nonce": int(msg["nonce"]),
            "deadline": int(msg["deadline"]),
            "receiptRef": _jsonable(msg["receiptRef"]) if isinstance(msg["receiptRef"], (bytes, bytearray))
            else str(msg["receiptRef"]),
        },
    }


def recover_payment_signer(typed: dict, signature) -> str:
    """결제 의사(EIP-712)의 서명자 주소를 복원한다. 가스 없이 서명을 먼저 거르는 데 쓴다.

    typed 는 payment_typed_data 의 결과(바이트)나 payment_typed_data_json 의 결과(0x 문자열) 어느 쪽이든 된다 —
    eth-account 는 bytes32 를 두 형식 모두 같은 값으로 인코딩한다. 형식이 잘못된 서명은 ValueError.
    """
    from eth_account.messages import encode_typed_data

    types = {k: v for k, v in typed["types"].items() if k != "EIP712Domain"}
    signable = encode_typed_data(typed["domain"], types, typed["message"])
    try:
        return Account.recover_message(signable, signature=signature)
    except Exception as exc:   # 길이·v 값이 이상한 서명 — 종류가 여럿이라(ValueError·BadSignature 등) 한 가지로 바꾼다
        raise ValueError(f"서명을 해석할 수 없습니다: {type(exc).__name__}") from exc


def _revert_selector(exc: BaseException) -> Optional[str]:
    """RPC 노드는 exc.data에, 로컬 EVM은 원래 예외(__context__)의 인자에 원시 바이트를 남긴다."""
    stack, seen = [exc], set()
    while stack:
        e = stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        data = getattr(e, "data", None)
        if isinstance(data, str) and data.startswith("0x") and len(data) >= 10:
            return data[:10].lower()
        for a in (data, *getattr(e, "args", ())):
            if isinstance(a, str):
                a = _bytes_literal_at_end(a)
            if isinstance(a, (bytes, bytearray)) and len(a) >= 4:
                return "0x" + bytes(a[:4]).hex()
            if isinstance(a, BaseException):
                stack.append(a)
        stack += [e.__context__, e.__cause__]
    return None


def _bytes_literal_at_end(text: str):
    """로컬 EVM은 revert 데이터를 "execution reverted: b'...'" 처럼 bytes의 repr로만 남긴다."""
    m = re.search(r"""(b'(?:[^'\\]|\\.)*'|b"(?:[^"\\]|\\.)*")\s*$""", text)
    if not m:
        return None
    try:
        value = ast.literal_eval(m.group(1))
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, bytes) else None


def _jsonable(v):
    if isinstance(v, (bytes, bytearray)):
        return "0x" + bytes(v).hex()
    return v
