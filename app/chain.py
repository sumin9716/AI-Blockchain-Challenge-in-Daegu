"""체인 연결 계층.

local(기본) — 프로세스 안에서 EVM을 띄운다. 설치·가스비·테스트 코인 없이 바로 시연된다.
rpc        — Polygon Amoy 같은 실제 테스트넷. deployments/<network>.json 의 주소에 붙는다.
"""
from __future__ import annotations

import ast
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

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


def merchant_address(merchant_ref: str) -> str:
    """가맹점 식별자에서 결정적으로 주소를 만든다(데모용 정산 계정)."""
    return Web3.to_checksum_address(keccak(text=f"merchant:{merchant_ref}")[-20:])


class Chain:
    def __init__(self, w3: Web3, roles: dict, registry, voucher, network: str, explorer: Optional[str] = None,
                 signer: Optional[Account] = None):
        self.w3 = w3
        self.roles = roles
        self.registry = registry
        self.voucher = voucher
        self.network = network
        self.explorer = explorer
        self._signer = signer
        self._errors: dict[str, str] = {}
        self.log: list[dict] = []
        if registry is not None and voucher is not None:
            self._index_errors()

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
        chain.registry = chain._deploy("CredentialRegistry", [], governor)
        chain.voucher = chain._deploy(
            "PurposeVoucher",
            [program_name, chain.registry.address, operator, max_per_payment, valid_until],
            operator,
        )
        chain._index_errors()
        return chain

    @classmethod
    def rpc(cls, *, rpc_url: str, private_key: str, deployment_file: Path, explorer: Optional[str]) -> "Chain":
        w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
        acct = Account.from_key(private_key)
        roles = {"governor": acct.address, "issuer": acct.address, "operator": acct.address}
        dep = json.loads(deployment_file.read_text(encoding="utf-8"))
        registry = w3.eth.contract(address=dep["CredentialRegistry"], abi=load_artifact("CredentialRegistry")["abi"])
        voucher = w3.eth.contract(address=dep["PurposeVoucher"], abi=load_artifact("PurposeVoucher")["abi"])
        return cls(w3, roles, registry, voucher, network=dep.get("network", "rpc"), explorer=explorer, signer=acct)

    def _deploy(self, name: str, args: list, sender: str):
        art = load_artifact(name)
        factory = self.w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
        tx = self._send(factory.constructor(*args), sender)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx, timeout=180)
        self._record(f"{name} 배포", tx, receipt, [])
        return self.w3.eth.contract(address=receipt.contractAddress, abi=art["abi"])

    # ── 트랜잭션 ────────────────────────────────────────

    def transact(self, label: str, fn, role: str) -> TxResult:
        sender = self.roles[role]
        try:
            fn.call({"from": sender})  # 먼저 시뮬레이션해서 거부 사유를 받아낸다
        except _REVERT_ERRORS as exc:
            raise self._decode_error(exc) from exc
        tx = self._send(fn, sender)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx, timeout=120)
        if receipt.status != 1:
            raise ChainError("REVERTED", "트랜잭션이 거부됐습니다.")
        events = self._decode_events(receipt)
        return self._record(label, tx, receipt, events)

    def _send(self, fn, sender: str):
        if self._signer is None:
            return fn.transact({"from": sender})
        # Polygon은 우선순위 수수료 하한(약 25 gwei)이 있어 기본 추정값이면 거부될 수 있다.
        priority = max(self.w3.eth.max_priority_fee, Web3.to_wei(30, "gwei"))
        base = self.w3.eth.get_block("latest").get("baseFeePerGas", 0)
        tx = fn.build_transaction({
            "from": sender,
            "nonce": self.w3.eth.get_transaction_count(sender, "pending"),
            "chainId": self.w3.eth.chain_id,
            "maxPriorityFeePerGas": priority,
            "maxFeePerGas": base * 2 + priority,
        })
        signed = self._signer.sign_transaction(tx)
        return self.w3.eth.send_raw_transaction(signed.raw_transaction)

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
