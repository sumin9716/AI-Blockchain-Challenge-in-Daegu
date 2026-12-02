"""시험망 보강 — 기존 Amoy 배포(재배포 없음)에 '구청이 폐기한 증명을 장부가 직접 거절'하는 거래를 블록으로 남긴다.

지금까지의 시험망 기록(testnet_evidence.js 15건)은 한 계정이 대구시·서구청·iM뱅크 역할을 모두 맡았고 전부 성공한 거래라,
장부가 거절하는 장면은 '미리 돌려 본 결과(eth_call)'로만 있었다. 이 스크립트는 같은 배포에 아래 순서로 거래를 보낸다.

  1 서구청 관리 계정에 가스비 송금      운영 계정 → 새 관리 계정 (POL 소량)
  2 서구청 관리 계정 교체               대구시(governor) setIssuerController — 폐기 권한이 운영 계정에서 떨어진다
    (거래 없음) 운영 계정의 폐기 시도    eth_call 로 NotIssuerController 확인
  3 지원금 지급 — 수급자 A             집행기관(operator) grant
  4 지원금 지급 — 수급자 B
  5 증명 폐기                           새 서구청 관리 계정이 A 의 증명을 revoke
  6 폐기된 증명으로 결제 → 장부 거절    A 가 서명한 결제를 가스 한도를 정해 보낸다 — 블록에 실패(CredentialRevoked)로 남는다
  7 정지된 가게로 결제 → 장부 거절      B 가 서명한 결제 — 실패(MerchantNotAllowed)
  8 같은 B 가 정상 가게에 결제 → 성공
  9 그 가게 정산(settle)

새 계정(서구청 관리 계정·합성 수급자 A·B)의 개인키는 운영 키에서 결정적으로 유도한다 — keccak256(운영 키 32바이트 || 꼬리표).
따로 보관할 비밀이 생기지 않고, 서버(CHAIN_MODE=rpc)도 같은 방법으로 관리 계정을 찾는다(app/chain.py derived_account).
그래서 장부 위의 권한(주소)은 나뉘지만 키 보관까지 나뉜 것은 아니다 — 기록의 limits 에 그대로 적는다.
기록(docs/deck/testnet_reinforce.json)에는 주소·해시·블록·상태·거절 사유만 남기고 키·서명 원문은 남기지 않는다.

멈춤: chain id·배포 주소·권한·발급기관·정지 가맹점이 예상과 다르거나, 예상 비용이 예산(0.06 POL)을 넘거나, 잔액이 모자라거나,
미리 돌려 본 결과가 예상과 다르면 거래를 보내지 않고 이유를 기록한다. 중간에 멈추면 status=partial 과 멈춘 단계가 남고,
다시 실행하면 이미 블록에 반영된 단계는 건너뛰고 이어서 한다. 완료된 기록이 있으면 실행하지 않는다.

실행
  .venv/bin/python scripts/amoy_reinforce.py --check           # 점검만 (잔액·예상 비용·상태). 거래를 보내지 않는다
  .venv/bin/python scripts/amoy_reinforce.py                   # 실행 → docs/deck/testnet_reinforce.json
  .venv/bin/python scripts/testnet_evidence.py --reinforce-only   # 덱 기록(testnet_evidence.js)에 보강 회차를 붙인다
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eth_account import Account  # noqa: E402
from web3 import Web3  # noqa: E402
from web3.logs import DISCARD  # noqa: E402

from app import evidence  # noqa: E402
from app.chain import (ERROR_MESSAGES, ISSUER_CONTROLLER_TAG, Chain, _revert_selector, derived_account,  # noqa: E402
                       http_web3, load_artifact, profile_for_settings, redact_url, sign_payment, to_bytes32)
from app.config import ROOT, load_settings  # noqa: E402
from app.world import MerchantDirectory  # noqa: E402

OUT = ROOT / "docs" / "deck" / "testnet_reinforce.json"
EVIDENCE_JS = ROOT / "docs" / "deck" / "testnet_evidence.js"
SCHEMA = "daegu-testnet-reinforce/1"

BENEFICIARY_TAGS = {"A": b"daegu-reinforce-beneficiary-a-v1", "B": b"daegu-reinforce-beneficiary-b-v1"}
FUND_POL = Decimal("0.01")        # 서구청 관리 계정 가스비 — 폐기 1건 ≈ 0.0015 POL(30 gwei), 나머지는 서버 rpc 모드의 폐기용
BUDGET_POL = Decimal("0.06")      # 이번 보강 전체 예상 상한(가스 한도 × 최대 수수료 + 송금액)
GRANT_AMOUNT = 18_000             # 합성 수급자 1명당 지급액(원 = 토큰)
PAY_AMOUNT = 8_000                # 결제 1건(1회 한도 9,000 이하)
FAIL_GAS_LIMIT = 150_000          # 거절될 결제의 가스 한도 — eth_estimateGas 는 거절될 거래를 추정하지 않으므로 직접 정한다
SIG_TTL = 900                     # 결제 의사 서명 유효시간(초)
MERCHANT_CANDIDATES = 40          # 정상 가게를 고를 때 살펴볼 화이트리스트 앞부분

# 단계별 가스 한도 상한(예산 계산용). 로컬 EVM 드라이런 실측(tests/test_amoy_reinforce.py)보다 넉넉하게 잡는다.
GAS_PLAN = {
    "fund_controller": 21_000, "set_controller": 60_000, "grant_a": 300_000, "grant_b": 300_000, "revoke_a": 90_000,
    "pay_revoked": FAIL_GAS_LIMIT, "pay_suspended": FAIL_GAS_LIMIT, "pay_ok": 220_000, "settle": 60_000,
}
STEP_ORDER = list(GAS_PLAN)
EXPECTED_REVERTS = {"pay_revoked": "CredentialRevoked", "pay_suspended": "MerchantNotAllowed"}

ROLE_OPERATOR = "운영 계정(대구시·iM뱅크 역할 겸)"
ROLE_GOVERNOR = "대구시 역할(governor) · 운영 계정"
ROLE_BANK = "iM뱅크 집행 역할(operator) · 운영 계정"
ROLE_CONTROLLER = "서구청 관리 계정(새로 분리)"

LIMITS = [
    "Polygon Amoy 테스트넷 기록이다 — 실제 자산·실제 수급자 없음. 수급자 A·B 는 운영 키에서 유도한 합성 주소다.",
    "서구청 관리 계정의 키는 운영 키에서 유도했다 — 장부 위의 권한(주소)은 나뉘었지만 키 보관은 나뉘지 않았다. "
    "실제 운영에서는 서구청이 자기 키를 따로 보관한다.",
    "대구시(governor)와 iM뱅크 집행(operator)은 여전히 같은 계정이다. 이번 보강이 나눈 것은 서구청 폐기 권한뿐이다.",
    "합의 전 설계다. 은행 단독 재연결(rebind) 구멍은 이 보강으로 막히지 않는다 — 계약을 고쳐야 한다.",
]


def _scrub(text: str, rpc: Optional[str]) -> str:
    """오류 문장에서 RPC 주소를 호스트만 남기고(redact_url), 주소의 경로 조각·쿼리 값·비밀번호 가운데 키 모양(8자 이상)을 ***로 가린다.

    web3 의 오류 문장은 전체 URL 이 아니라 경로("url: /v2/<키>")만 싣기도 해서 전체 치환만으로는 기록(testnet_reinforce.json)에
    키가 남을 수 있다. 자르기([:300]) 전에 불러야 잘린 조각에 키가 남지 않는다.
    """
    text = str(text)
    if not rpc:
        return text
    rpc = str(rpc)
    text = text.replace(rpc, redact_url(rpc))
    parts = urlsplit(rpc)
    secrets = {seg for seg in parts.path.split("/") if len(seg) >= 8}
    secrets |= {v for _, v in parse_qsl(parts.query, keep_blank_values=False) if len(v) >= 8}
    if parts.password:
        secrets.add(parts.password)
    for s in sorted(secrets, key=len, reverse=True):
        text = text.replace(s, "***")
    return text


class Stop(Exception):
    """예상과 다른 상태 — 거래를 더 보내지 않고 이유를 기록한다."""

    def __init__(self, step: str, reason: str):
        super().__init__(reason)
        self.step = step
        self.reason = reason


def pol(wei: int) -> str:
    return format(Decimal(int(wei)) / Decimal(10**18), "f")


def wei(amount: Decimal) -> int:
    return int(amount * Decimal(10**18))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def reinforce_accounts(operator_key) -> dict:
    """운영 키에서 유도한 계정들. 키 원문은 이 dict 밖으로(기록·출력) 내보내지 않는다."""
    return {
        "controller": derived_account(operator_key, ISSUER_CONTROLLER_TAG),
        "A": derived_account(operator_key, BENEFICIARY_TAGS["A"]),
        "B": derived_account(operator_key, BENEFICIARY_TAGS["B"]),
    }


def synthetic_ids(voucher_address: str) -> dict:
    """합성 수급자의 가명 번호(nullifier)·상태 번호. 배포마다 다르고, 다시 실행해도 같다."""
    out = {}
    for who in ("A", "B"):
        seed = f"daegu-reinforce-v1|{voucher_address.lower()}|{who}"
        out[who] = {"nullifier": to_bytes32(seed + "|nullifier"),
                    "status_index": int.from_bytes(to_bytes32(seed + "|status")[:4], "big")}
    return out


def suspended_txs_from_evidence(path: Path = EVIDENCE_JS) -> list:
    """기존 시험망 기록에서 '가맹점 이용 정지' 거래 해시를 찾는다(정지된 가게 주소는 그 영수증에서 읽는다)."""
    if not path.exists():
        return []
    ev = evidence.read_js(path)
    return [r["hash"] for r in ev.get("rows", []) if r.get("kind") == "가맹점 이용 정지"]


def base_evidence_summary(path: Path = EVIDENCE_JS) -> Optional[dict]:
    if not path.exists():
        return None
    s = evidence.read_js(path).get("summary") or {}
    return {"to_block": s.get("to_block"), "tx_count": s.get("tx_count"), "registry": s.get("registry")}


# ── 실행 ────────────────────────────────────────────


class Reinforce:
    def __init__(self, w3, operator: Account, dep: dict, *, out: Path, explorer: Optional[str], rpc_label: str = "",
                 suspended_txs: Optional[list] = None, suspended: Optional[str] = None, base_evidence: Optional[dict] = None,
                 budget_pol: Decimal = BUDGET_POL, wait_timeout: int = 180, say: Callable[[str], None] = print):
        self.w3 = w3
        self.dep = dep
        self.out = Path(out)
        self.explorer = explorer.rstrip("/") if explorer else None
        self.rpc_label = rpc_label
        self.say = say
        self.budget = Decimal(budget_pol)
        self.wait_timeout = wait_timeout
        self.suspended_txs = list(suspended_txs or [])
        self.suspended_override = suspended
        self.base_evidence = base_evidence
        self.operator = operator
        self.acc = reinforce_accounts(bytes(operator.key))
        self.ctl = self.acc["controller"]
        self.ids = synthetic_ids(dep["PurposeVoucher"])
        self.registry = w3.eth.contract(address=dep["CredentialRegistry"], abi=load_artifact("CredentialRegistry")["abi"])
        self.voucher = w3.eth.contract(address=dep["PurposeVoucher"], abi=load_artifact("PurposeVoucher")["abi"])
        roles = {"governor": operator.address, "issuer": self.ctl.address, "operator": operator.address}
        self.chain = Chain(w3, roles, self.registry, self.voucher, network=dep.get("network", "rpc"),
                           explorer=self.explorer, signer=operator)
        self.chain.add_signer(self.ctl)
        self.issuer_id = to_bytes32(dep.get("issuer_kid") or "daegu-seogu")
        self.rec: dict = {}
        self.sent_this_run = 0
        self.thumb = b""

    # ── 기록 ──

    def _new_record(self) -> dict:
        a, b = self.acc["A"], self.acc["B"]
        return {
            "schema": SCHEMA,
            "status": "running",
            "network": self.dep.get("network"),
            "chain_id": int(self.dep.get("chain_id") or self.w3.eth.chain_id),
            "explorer": self.explorer,
            "registry": self.dep["CredentialRegistry"],
            "voucher": self.dep["PurposeVoucher"],
            "issuer_kid": self.dep.get("issuer_kid"),
            "base_evidence": self.base_evidence,
            "started_at": utc_now(),
            "finished_at": None,
            "stopped": None,
            "accounts": {
                "operator": {"address": self.operator.address, "role": ROLE_OPERATOR},
                "issuer_controller": {"address": self.ctl.address, "role": ROLE_CONTROLLER,
                                      "derivation": "keccak256(운영 키 32바이트 || 'daegu-issuer-controller-v1')"},
                "beneficiary_a": {"address": a.address, "role": "합성 수급자 A — 증명이 폐기된다",
                                  "derivation": "keccak256(운영 키 32바이트 || 'daegu-reinforce-beneficiary-a-v1')",
                                  "status_index": self.ids["A"]["status_index"], "nullifier": "0x" + self.ids["A"]["nullifier"].hex()},
                "beneficiary_b": {"address": b.address, "role": "합성 수급자 B — 증명이 유효하다",
                                  "derivation": "keccak256(운영 키 32바이트 || 'daegu-reinforce-beneficiary-b-v1')",
                                  "status_index": self.ids["B"]["status_index"], "nullifier": "0x" + self.ids["B"]["nullifier"].hex()},
            },
            "amounts": {"grant_each": GRANT_AMOUNT, "payment": PAY_AMOUNT, "fund_controller_pol": str(FUND_POL)},
            "merchants": None,
            "preflight": None,
            "checks": [],
            "steps": [],
            "final_state": None,
            "totals": None,
            "limits": LIMITS,
        }

    def _load_prior(self) -> Optional[dict]:
        if not self.out.exists():
            return None
        prior = json.loads(self.out.read_text(encoding="utf-8"))
        if prior.get("schema") != SCHEMA or prior.get("registry", "").lower() != self.dep["CredentialRegistry"].lower():
            raise Stop("preflight", f"{self.out.name} 이 다른 배포·형식의 기록입니다. 파일을 옮긴 뒤 다시 실행하세요.")
        if prior.get("accounts", {}).get("issuer_controller", {}).get("address") != self.ctl.address:
            raise Stop("preflight", f"{self.out.name} 의 서구청 관리 계정이 지금 운영 키에서 유도한 주소와 다릅니다(다른 운영 키).")
        if prior.get("status") == "complete":
            raise Stop("preflight", f"이미 완료된 보강 기록이 있습니다: {self.out.name} — 다시 하려면 파일을 옮긴 뒤 실행하세요.")
        return prior

    def save(self) -> None:
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.out)

    # ── 점검 ──

    def _fees(self) -> dict:
        return self.chain._fee_fields()

    def _pick_merchants(self, prior: Optional[dict]) -> dict:
        v = self.voucher.functions
        # 정지된 가게: 기존 기록의 '가맹점 이용 정지' 영수증에서 읽는다
        suspended, suspended_tx = None, None
        if self.suspended_override:
            suspended = Web3.to_checksum_address(self.suspended_override)
        else:
            for h in self.suspended_txs:
                receipt = self.w3.eth.get_transaction_receipt(h)
                for ev in self.voucher.events.MerchantUpdated().process_receipt(receipt, errors=DISCARD):
                    if not ev.args.active:
                        suspended, suspended_tx = ev.args.merchant, h
        if suspended is None:
            raise Stop("preflight", "정지된 가게를 찾지 못했습니다(기존 기록에 '가맹점 이용 정지' 거래가 없음).")
        if v.merchants(suspended).call()[0]:
            raise Stop("preflight", f"정지됐던 가게 {suspended} 가 지금은 이용 가능 상태입니다 — 예상과 다른 상태라 멈춥니다.")

        shop_of = {MerchantDirectory.address(sid).lower(): sid for sid in self.dep.get("whitelist_shop_ids", [])}
        if prior and prior.get("merchants"):
            active = prior["merchants"]["active"]["address"]
        else:
            active = None
            for sid in self.dep.get("whitelist_shop_ids", [])[:MERCHANT_CANDIDATES]:
                addr = MerchantDirectory.address(sid)
                if addr.lower() == suspended.lower():
                    continue
                if v.merchants(addr).call()[0] and v.receivable(addr).call() == 0:
                    active = addr
                    break
            if active is None:
                raise Stop("preflight", f"화이트리스트 앞 {MERCHANT_CANDIDATES}곳 중 이용 가능하고 정산 대기액이 0인 가게가 없습니다.")
        if not v.merchants(active).call()[0]:
            raise Stop("preflight", f"정상 가게로 고른 {active} 가 이용 정지 상태입니다.")
        return {
            "active": {"address": Web3.to_checksum_address(active), "shop_id": shop_of.get(active.lower()),
                       "note": "화이트리스트에 있고 이용 가능, 정산 대기액 0원이던 가게"},
            "suspended": {"address": Web3.to_checksum_address(suspended), "shop_id": shop_of.get(suspended.lower()),
                          "suspended_by_tx": suspended_tx,
                          "note": "기존 시험망 기록에서 이용 정지된 가게" + ("" if shop_of.get(suspended.lower()) else
                                                                     " — 배포 화이트리스트(deployments) 밖, 시연 중 체인에 등록된 가게")},
        }

    def preflight(self, prior: Optional[dict]) -> dict:
        w3, r, v = self.w3, self.registry.functions, self.voucher.functions
        chain_id = int(w3.eth.chain_id)
        if self.dep.get("chain_id") is not None and chain_id != int(self.dep["chain_id"]):
            raise Stop("preflight", f"RPC 노드의 chain id({chain_id})가 배포 기록({self.dep['chain_id']})과 다릅니다.")
        for name, addr in (("CredentialRegistry", self.dep["CredentialRegistry"]), ("PurposeVoucher", self.dep["PurposeVoucher"])):
            if len(w3.eth.get_code(addr)) == 0:
                raise Stop("preflight", f"{name} 주소({addr})에 컨트랙트 코드가 없습니다.")
        op = self.operator.address
        if r.governor().call() != op:
            raise Stop("preflight", "운영 계정이 CredentialRegistry 의 governor 가 아닙니다 — 관리 계정을 바꿀 수 없습니다.")
        if v.operator().call() != op:
            raise Stop("preflight", "운영 계정이 PurposeVoucher 의 operator 가 아닙니다 — 지급·정산을 보낼 수 없습니다.")
        controller, thumb, active, _name = r.issuers(self.issuer_id).call()
        if int(controller, 16) == 0:
            raise Stop("preflight", f"발급기관 {self.dep.get('issuer_kid')} 이 신뢰 목록에 없습니다.")
        if controller not in (op, self.ctl.address):
            raise Stop("preflight", f"서구청 관리 계정이 운영 계정도, 유도한 관리 계정도 아닌 {controller} 입니다 — 예상과 다른 상태.")
        if not active:
            raise Stop("preflight", "발급기관이 정지 상태입니다.")
        if not r.isTrustedKey(self.issuer_id, thumb).call():
            raise Stop("preflight", "발급기관의 현재 서명키가 신뢰 목록에 없습니다.")
        latest = w3.eth.get_block("latest")
        valid_until = int(v.validUntil().call())
        if int(latest["timestamp"]) + 3600 > valid_until:
            raise Stop("preflight", "사업 기간이 끝났거나 1시간 안에 끝납니다 — 지급·결제가 거절됩니다.")
        max_pay = int(v.maxPerPayment().call())
        if PAY_AMOUNT > max_pay:
            raise Stop("preflight", f"결제액 {PAY_AMOUNT:,} 이 1회 한도 {max_pay:,} 를 넘습니다.")
        merchants = self._pick_merchants(prior)

        fees = self._fees()
        max_fee = int(fees.get("maxFeePerGas") or fees.get("gasPrice"))
        done = {s["key"] for s in (prior or {}).get("steps", []) if s.get("outcome") in ("as_expected", "already_done")}
        remaining = [k for k in STEP_ORDER if k not in done]
        planned_gas = sum(GAS_PLAN[k] for k in remaining)
        fund = wei(FUND_POL) if "fund_controller" in remaining else 0
        estimate = planned_gas * max_fee + fund
        balance = int(w3.eth.get_balance(op))
        report = {
            "at": utc_now(),
            "rpc": self.rpc_label or None,
            "chain_id": chain_id,
            "latest_block": int(latest["number"]),
            "base_fee_gwei": format(Decimal(int(latest.get("baseFeePerGas") or 0)) / Decimal(10**9), "f"),
            "max_fee_gwei": format(Decimal(max_fee) / Decimal(10**9), "f"),
            "issuer_controller_before": controller,
            "issuer_key_thumbprint": "0x" + bytes(thumb).hex(),
            "valid_until": valid_until,
            "max_per_payment": max_pay,
            "operator_balance_pol": pol(balance),
            "remaining_steps": remaining,
            "planned_gas_limit": planned_gas,
            "estimated_max_cost_pol": pol(estimate),
            "budget_pol": str(self.budget),
        }
        self.thumb = bytes(thumb)
        self.rec["merchants"] = merchants
        self.rec["preflight"] = report
        if Decimal(estimate) > Decimal(wei(self.budget)):
            raise Stop("preflight", f"예상 비용 {pol(estimate)} POL 이 예산 {self.budget} POL 을 넘습니다(최대 수수료 {report['max_fee_gwei']} gwei).")
        if balance < estimate:
            raise Stop("preflight", f"운영 계정 잔액 {pol(balance)} POL 이 예상 비용 {pol(estimate)} POL 보다 적습니다.")
        return report

    # ── 거래 ──

    def _decode_revert(self, exc: BaseException) -> dict:
        sel = _revert_selector(exc)
        name = self.chain._errors.get(sel or "")
        return {"selector": sel, "error": name, "message": ERROR_MESSAGES.get(name, None) if name else None}

    def _simulate(self, key: str, fn, sender: str, expect_error: Optional[str]) -> Optional[dict]:
        """보내기 전에 eth_call 로 돌려 본다. 결과가 예상(성공 또는 이 사유의 거절)과 다르면 멈춘다."""
        try:
            # gas 를 정해 둔다: 로컬 EVM 은 eth_call 에도 '기본 가스 × 가스값' 만큼 잔액을 요구한다(실제 노드는 묻지 않는다)
            fn.call({"from": sender, "gas": GAS_PLAN[key]})
        except Exception as exc:
            rev = self._decode_revert(exc)
            if expect_error and rev["error"] == expect_error:
                return rev
            what = rev["error"] or type(exc).__name__
            raise Stop(key, f"미리 돌려 본 결과가 예상과 다릅니다: {what} (예상: {expect_error or '성공'})") from exc
        if expect_error:
            raise Stop(key, f"미리 돌려 본 결과 거래가 통과합니다(예상: {expect_error} 로 거절) — 의도하지 않은 결제를 막으려 멈춥니다.")
        return None

    def _replay(self, tx: dict, block: int) -> Optional[dict]:
        """실패한 거래를 그 블록 상태에서 다시 돌려 거절 사유를 읽는다(영수증에는 사유가 없다)."""
        call = {k: tx[k] for k in ("from", "to", "data", "value", "gas") if k in tx}
        try:
            self.w3.eth.call(call, block_identifier=block)
        except Exception as exc:
            return {**self._decode_revert(exc), "how": f"eth_call 재실행(블록 {block})"}
        return {"selector": None, "error": None, "message": None, "how": f"eth_call 재실행(블록 {block}) — 재실행에서는 통과"}

    def _send(self, key: str, label: str, actor: str, sender: Account, *, fn=None, to: Optional[str] = None,
              value: int = 0, expect_error: Optional[str] = None, extra: Optional[dict] = None) -> dict:
        w3 = self.w3
        pre, est = None, None
        if fn is not None:
            pre = self._simulate(key, fn, sender.address, expect_error)
            if expect_error:
                gas = FAIL_GAS_LIMIT   # 거절될 거래는 eth_estimateGas 가 추정하지 않는다 — 한도를 직접 정한다
            else:
                try:
                    est = int(fn.estimate_gas({"from": sender.address}))
                except Exception as exc:
                    if _revert_selector(exc):
                        raise Stop(key, f"가스 추정이 거절됐습니다: {self._decode_revert(exc)['error']}") from exc
                    est = None   # 로컬 EVM 은 잔액이 적은 계정의 추정을 거부한다(블록 가스 한도 × 가스값) — 계획 한도를 쓴다
                if est is not None and est > GAS_PLAN[key]:
                    raise Stop(key, f"예상 가스 {est:,} 가 계획한 한도 {GAS_PLAN[key]:,} 를 넘습니다 — 예상과 다른 상태라 멈춥니다.")
                gas = GAS_PLAN[key] if est is None else min(int(est * 1.3) + 5_000, GAS_PLAN[key])
            params = {"from": sender.address, "gas": gas, "nonce": w3.eth.get_transaction_count(sender.address, "pending"),
                      "chainId": int(w3.eth.chain_id), **self._fees()}
            if value:
                params["value"] = value
            tx = fn.build_transaction(params)
        else:
            gas = 21_000
            tx = {"from": sender.address, "to": to, "value": value, "gas": gas,
                  "nonce": w3.eth.get_transaction_count(sender.address, "pending"), "chainId": int(w3.eth.chain_id), **self._fees()}
        signed = sender.sign_transaction(tx)
        h = w3.eth.send_raw_transaction(signed.raw_transaction)
        self.sent_this_run += 1
        h = "0x" + bytes(h).hex() if not isinstance(h, str) else h
        self.say(f"  보냄 {key}: {h}")
        try:
            receipt = w3.eth.wait_for_transaction_receipt(h, timeout=self.wait_timeout)
        except Exception as exc:
            row = {"key": key, "label": label, "hash": h, "outcome": "unconfirmed"}
            self.rec["steps"].append(row)
            raise Stop(key, f"거래 {h} 가 {self.wait_timeout}초 안에 블록에 담기지 않았습니다 ({type(exc).__name__}). "
                            "탐색기에서 확인한 뒤 다시 실행하세요.") from exc
        block = int(receipt["blockNumber"])
        status = int(receipt["status"])
        gas_used = int(receipt["gasUsed"])
        price = int(receipt.get("effectiveGasPrice") or tx.get("maxFeePerGas") or tx.get("gasPrice") or 0)
        events = self.chain._decode_events(receipt)
        row = {
            "key": key, "label": label, "actor": actor,
            "from": sender.address, "to": tx.get("to"),
            "hash": h, "block": block, "timestamp": int(w3.eth.get_block(block)["timestamp"]),
            "status": status, "expected": f"거절({expect_error})" if expect_error else "성공",
            "gas_estimate": est, "gas_limit": int(tx["gas"]), "gas_used": gas_used, "fee_pol": pol(gas_used * price),
            "events": events,
            "explorer": f"{self.explorer}/tx/{h}" if self.explorer else None,
        }
        if value:
            row["value_pol"] = pol(value)
        if extra:
            row.update(extra)
        if expect_error:
            row["simulated_before"] = pre
            row["revert"] = self._replay(tx, block) if status == 0 else None
        ok = (status == 0 and (row.get("revert") or {}).get("error") == expect_error) if expect_error else status == 1
        row["outcome"] = "as_expected" if ok else "unexpected"
        self.rec["steps"].append(row)
        self.save()
        mark = "거절" if status == 0 else "성공"
        reason = f" ({row['revert']['error']})" if status == 0 and row.get("revert") else ""
        self.say(f"  {mark}{reason} · 블록 {block} · 가스 {gas_used:,} · {row['explorer'] or h}")
        if not ok:
            raise Stop(key, f"블록 결과가 예상과 다릅니다: status={status}{reason} (예상: {row['expected']})")
        return row

    def _already(self, key: str, label: str, why: str) -> None:
        self.rec["steps"].append({"key": key, "label": label, "outcome": "already_done", "note": why, "hash": None})
        self.say(f"  건너뜀 {key}: {why}")
        self.save()

    def _payment(self, who: str, merchant: str, key: str):
        acct = self.acc[who]
        latest = int(self.w3.eth.get_block("latest")["timestamp"])
        deadline = max(latest, int(time.time())) + SIG_TTL
        ref = to_bytes32(f"daegu-reinforce-v1|receipt|{key}")
        typed = self.chain.payment_typed_data(acct.address, merchant, PAY_AMOUNT, deadline, ref)
        sv, sr, ss = sign_payment(acct.key, typed)
        fn = self.voucher.functions.payWithSig(acct.address, merchant, PAY_AMOUNT, deadline, ref, sv, sr, ss)
        return fn, {"payer": acct.address, "merchant": merchant, "amount": PAY_AMOUNT,
                    "nonce": int(typed["message"]["nonce"]), "receipt_ref": "0x" + ref.hex()}

    def _check_operator_cannot_revoke(self) -> None:
        fn = self.registry.functions.revoke(self.issuer_id, self.ids["B"]["status_index"])
        try:
            fn.call({"from": self.operator.address})
            result = {"error": None, "message": "통과 — 운영 계정이 아직 폐기할 수 있다"}
        except Exception as exc:
            result = self._decode_revert(exc)
        self.rec["checks"] = [c for c in self.rec["checks"] if c.get("key") != "operator_cannot_revoke"] + [{
            "key": "operator_cannot_revoke",
            "label": "관리 계정 교체 뒤 운영 계정(은행·대구시 겸)이 폐기를 시도하면",
            "how": "eth_call 시뮬레이션(거래 없음)", "at_block": int(self.w3.eth.block_number),
            "expected": "NotIssuerController", "result": result.get("error"), "message": result.get("message"),
            "as_expected": result.get("error") == "NotIssuerController",
        }]
        self.save()
        if result.get("error") != "NotIssuerController":
            raise Stop("operator_cannot_revoke", f"운영 계정의 폐기 시도가 예상과 다르게 끝났습니다: {result}")

    def steps(self, prior: Optional[dict]) -> None:
        r, v = self.registry.functions, self.voucher.functions
        carried = {s["key"]: s for s in (prior or {}).get("steps", []) if s.get("outcome") in ("as_expected", "already_done")}
        merchant_ok = self.rec["merchants"]["active"]["address"]
        suspended = self.rec["merchants"]["suspended"]["address"]
        op, ctl = self.operator, self.ctl
        ids = self.ids

        def carried_over(key: str) -> bool:
            if key in carried:
                self.rec["steps"].append(carried[key])
                self.say(f"  이전 실행에서 끝남 {key}: {carried[key].get('hash') or carried[key].get('note')}")
                return True
            return False

        # 1 가스비 송금
        if not carried_over("fund_controller"):
            bal = int(self.w3.eth.get_balance(ctl.address))
            if bal >= wei(FUND_POL) // 2:
                self._already("fund_controller", "서구청 관리 계정에 가스비 송금", f"관리 계정 잔액 {pol(bal)} POL — 이미 충분")
            else:
                self._send("fund_controller", "서구청 관리 계정에 가스비 송금", ROLE_OPERATOR, op, to=ctl.address, value=wei(FUND_POL))
        # 2 관리 계정 교체
        if not carried_over("set_controller"):
            if r.issuers(self.issuer_id).call()[0] == ctl.address:
                self._already("set_controller", "서구청 관리 계정 교체(대구시)", "이미 새 관리 계정")
            else:
                self._send("set_controller", "서구청 관리 계정 교체(대구시)", ROLE_GOVERNOR, op,
                           fn=r.setIssuerController(self.issuer_id, ctl.address),
                           extra={"old_controller": op.address, "new_controller": ctl.address})
        self._check_operator_cannot_revoke()
        # 3·4 지급
        for who, key in (("A", "grant_a"), ("B", "grant_b")):
            if carried_over(key):
                continue
            label = f"지원금 지급 — 합성 수급자 {who}"
            if v.nullifierOwner(ids[who]["nullifier"]).call() == self.acc[who].address:
                self._already(key, label, "같은 가명 번호로 이미 지급됨")
                continue
            self._send(key, label, ROLE_BANK, op,
                       fn=v.grant(self.acc[who].address, GRANT_AMOUNT, self.issuer_id, ids[who]["status_index"],
                                  ids[who]["nullifier"], self.thumb),
                       extra={"beneficiary": self.acc[who].address, "amount": GRANT_AMOUNT,
                              "status_index": ids[who]["status_index"]})
        # 5 폐기 — 새 관리 계정
        if not carried_over("revoke_a"):
            if r.isRevoked(self.issuer_id, ids["A"]["status_index"]).call():
                self._already("revoke_a", "증명 폐기 — 새 서구청 관리 계정", "A 의 증명이 이미 폐기됨")
            else:
                self._send("revoke_a", "증명 폐기 — 새 서구청 관리 계정", ROLE_CONTROLLER, ctl,
                           fn=r.revoke(self.issuer_id, ids["A"]["status_index"]),
                           extra={"status_index": ids["A"]["status_index"], "beneficiary": self.acc["A"].address})
        # 6 폐기된 증명으로 결제 → 거절
        if not carried_over("pay_revoked"):
            fn, info = self._payment("A", merchant_ok, "pay_revoked")
            self._send("pay_revoked", "폐기된 증명으로 결제 → 장부 거절", "제출: 운영 계정(가스 대납) · 서명: 합성 수급자 A", op,
                       fn=fn, expect_error=EXPECTED_REVERTS["pay_revoked"], extra={"payment": info})
        # 7 정지된 가게로 결제 → 거절
        if not carried_over("pay_suspended"):
            fn, info = self._payment("B", suspended, "pay_suspended")
            self._send("pay_suspended", "정지된 가게로 결제 → 장부 거절", "제출: 운영 계정(가스 대납) · 서명: 합성 수급자 B", op,
                       fn=fn, expect_error=EXPECTED_REVERTS["pay_suspended"], extra={"payment": info})
        # 8 같은 B 가 정상 가게에 결제 → 성공
        if not carried_over("pay_ok"):
            fn, info = self._payment("B", merchant_ok, "pay_ok")
            self._send("pay_ok", "같은 수급자 B 가 정상 가게에 결제", "제출: 운영 계정(가스 대납) · 서명: 합성 수급자 B", op,
                       fn=fn, extra={"payment": info})
        # 9 정산
        if not carried_over("settle"):
            pending = int(v.receivable(merchant_ok).call())
            if pending == 0:
                raise Stop("settle", "정상 가게의 정산 대기액이 0원입니다 — 결제 기록과 맞지 않아 멈춥니다.")
            self._send("settle", "가맹점 정산", ROLE_BANK, op, fn=v.settle(merchant_ok),
                       extra={"merchant": merchant_ok, "amount": pending})

    def final_state(self) -> dict:
        r, v = self.registry.functions, self.voucher.functions
        a, b = self.acc["A"].address, self.acc["B"].address
        m_ok = self.rec["merchants"]["active"]["address"]
        m_bad = self.rec["merchants"]["suspended"]["address"]
        return {
            "at_block": int(self.w3.eth.block_number),
            "issuer_controller": r.issuers(self.issuer_id).call()[0],
            "a_revoked": bool(r.isRevoked(self.issuer_id, self.ids["A"]["status_index"]).call()),
            "b_revoked": bool(r.isRevoked(self.issuer_id, self.ids["B"]["status_index"]).call()),
            "a_balance": int(v.balanceOf(a).call()), "a_nonce": int(v.nonces(a).call()),
            "b_balance": int(v.balanceOf(b).call()), "b_nonce": int(v.nonces(b).call()),
            "merchant_ok_receivable": int(v.receivable(m_ok).call()),
            "merchant_suspended_active": bool(v.merchants(m_bad).call()[0]),
            "controller_balance_pol": pol(self.w3.eth.get_balance(self.ctl.address)),
            "operator_balance_pol": pol(self.w3.eth.get_balance(self.operator.address)),
        }

    def totals(self) -> dict:
        rows = [s for s in self.rec["steps"] if s.get("hash") and s.get("block") is not None]
        return {
            "tx_count": len(rows),
            "succeeded": sum(1 for s in rows if s.get("status") == 1),
            "reverted": sum(1 for s in rows if s.get("status") == 0),
            "gas_used": sum(int(s.get("gas_used") or 0) for s in rows),
            "fee_pol": format(sum((Decimal(s.get("fee_pol") or "0") for s in rows), Decimal(0)), "f"),
            "first_block": min((s["block"] for s in rows), default=None),
            "last_block": max((s["block"] for s in rows), default=None),
            "first_timestamp": min((s["timestamp"] for s in rows), default=None),
            "last_timestamp": max((s["timestamp"] for s in rows), default=None),
        }

    def run(self, *, check_only: bool = False) -> dict:
        """점검 → 단계 실행. 멈추면 이유와 멈춘 단계를 기록한다(--check 는 기록 파일을 쓰지 않는다)."""
        self.rec = self._new_record()
        prior = None
        writable = not check_only
        current = "preflight"
        try:
            try:
                prior = self._load_prior()
            except Stop:
                writable = False   # 완료됐거나 다른 배포의 기록 — 덮어쓰지 않는다
                raise
            if prior:
                self.rec["started_at"] = prior.get("started_at") or self.rec["started_at"]
                self.rec["resumed_at"] = utc_now()
                done = ("as_expected", "already_done")
                earlier = [x for x in prior.get("steps", []) if x.get("outcome") not in done]
                self.rec["earlier_attempts"] = (prior.get("earlier_attempts") or []) + earlier
                self.rec["earlier_stops"] = (prior.get("earlier_stops") or []) + ([prior["stopped"]] if prior.get("stopped") else [])
                self.rec["steps"] = [x for x in prior.get("steps", []) if x.get("outcome") in done]   # 멈추면 그대로 남는다
            report = self.preflight(prior)
            self.say(f"점검 통과 · 잔액 {report['operator_balance_pol']} POL · 예상 최대 {report['estimated_max_cost_pol']} POL "
                     f"(예산 {report['budget_pol']}) · 남은 단계 {len(report['remaining_steps'])}")
            if check_only:
                self.rec["status"] = "checked"
                return self.rec
            self.save()
            current = "steps"
            self.rec["steps"] = []   # steps() 가 이전 실행의 완료 단계를 순서대로 다시 담는다
            self.steps(prior)
            self.rec["status"] = "complete"
        except Stop as stop:
            self.rec["stopped"] = {"step": stop.step, "reason": stop.reason, "at": utc_now()}
            self.rec["status"] = self._stopped_status()
            self.say(f"멈춤({stop.step}): {stop.reason}")
        except Exception as exc:   # RPC 실패 등 — 메시지에 RPC 주소·키가 섞여도 기록엔 호스트만 남긴다(자르기 전에 가린다)
            rpc = getattr(getattr(self.w3, "provider", None), "endpoint_uri", None)
            reason = f"{type(exc).__name__}: {_scrub(str(exc), rpc)[:300]}"
            last = self.rec["steps"][-1]["key"] if (current == "steps" and self.rec["steps"]) else current
            self.rec["stopped"] = {"step": last, "after_last_recorded": current == "steps", "reason": reason, "at": utc_now()}
            self.rec["status"] = self._stopped_status()
            self.say(f"멈춤: {reason}")
        finally:
            if writable:
                try:
                    self.rec["final_state"] = self.final_state() if self.rec.get("merchants") else None
                except Exception:   # 마지막 상태 읽기도 실패하면(RPC 장애) 비워 둔다
                    self.rec["final_state"] = None
                self.rec["totals"] = self.totals()
                self.rec["finished_at"] = utc_now()
                self.save()
        return self.rec

    def _stopped_status(self) -> str:
        has_tx = any(s.get("hash") for s in self.rec["steps"])
        return "partial" if has_tx or self.sent_this_run else "aborted"


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="점검만 한다(거래를 보내지 않고 파일도 쓰지 않는다)")
    ap.add_argument("--rpc", help="RPC URL (기본 .env 의 RPC_URL)")
    ap.add_argument("--out", default=str(OUT), help="기록 파일 (기본 docs/deck/testnet_reinforce.json)")
    ap.add_argument("--suspended", help="정지된 가게 주소를 직접 지정(기본: testnet_evidence.js 의 '가맹점 이용 정지' 거래에서 읽음)")
    a = ap.parse_args(argv)

    s = load_settings()
    profile = profile_for_settings(s)
    rpc = a.rpc or profile.get("rpc_url")
    if not rpc:
        sys.exit("RPC 주소가 없습니다. RPC_URL 을 설정하세요.")
    if not s.operator_private_key:
        sys.exit("OPERATOR_PRIVATE_KEY 가 없습니다(.env).")
    dep_file = s.deployment_file
    if not dep_file.exists():
        sys.exit(f"배포 기록이 없습니다: {dep_file} — 이 스크립트는 기존 배포에만 붙습니다(재배포하지 않음).")
    dep = json.loads(dep_file.read_text(encoding="utf-8"))
    w3 = http_web3(rpc)
    operator = Account.from_key(s.operator_private_key)
    print(f"{profile['name']} · RPC {redact_url(rpc)} · 운영 계정 {operator.address}")
    job = Reinforce(w3, operator, dep, out=Path(a.out), explorer=profile.get("explorer_url"), rpc_label=redact_url(rpc),
                    suspended_txs=suspended_txs_from_evidence(), suspended=a.suspended, base_evidence=base_evidence_summary())
    print(f"서구청 관리 계정(유도) {job.ctl.address} · 수급자 A {job.acc['A'].address} · B {job.acc['B'].address}")
    rec = job.run(check_only=a.check)
    t = rec.get("totals") or {}
    print(f"상태 {rec['status']}" + (f" · 거래 {t.get('tx_count')}건(성공 {t.get('succeeded')} · 거절 {t.get('reverted')}) · "
                                    f"가스 {t.get('gas_used', 0):,} · 수수료 {t.get('fee_pol')} POL" if t else ""))
    if not a.check:
        print(f"→ {a.out}")
        if rec["status"] == "complete":
            print("다음: .venv/bin/python scripts/testnet_evidence.py --reinforce-only   # 덱 기록에 보강 회차를 붙인다")
    return rec


if __name__ == "__main__":
    main()
