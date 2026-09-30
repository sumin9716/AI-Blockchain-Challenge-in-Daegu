"""시연 세계: 발급기관(구청) · 시민 지갑 · 집행기관(검증·지급) · 가맹점을 한 프로세스에 띄운다.

주체들은 서로의 내부 상태를 읽지 않는다. 주고받는 것은 SD-JWT 제시물, 수급자가 서명한 결제 의사,
그리고 온체인 트랜잭션뿐이다. (데모라서 지갑 키를 서버 메모리에 두지만, 실서비스에서는 단말 보안영역에 둔다.)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

from eth_account import Account
from eth_utils import keccak

from . import fraud, sdjwt
from .chain import Chain, ChainError, merchant_address, sign_payment, to_bytes32
from .config import ROOT, Settings

VCT = "urn:daegu:credential:child-meal-eligibility:1"
PROGRAM_ID = "daegu-child-meal"
PROGRAM_AUD = f"urn:daegu:program:{PROGRAM_ID}"
DEMO_SUBJECT = "household-demo-0001"  # 구청 내부의 가구 식별자 (증명에는 들어가지 않는다)
ANY = object()  # 값은 상관없고 공개만 돼 있으면 되는 항목
REQUIRED = {"child_meal_eligible": True, "resident_of": "대구광역시", "program_pseudonym": ANY, "eligible_children": ANY}
MAX_CHILDREN_BUCKET = 3  # 4명 이상은 소수라 가구가 드러날 수 있어 "3명 이상"으로 묶는다

CLAIM_LABELS = {
    "guardian_name": "보호자 이름",
    "child_name": "아이 이름",
    "child_birth_year": "아이 출생연도",
    "district": "사는 구·군",
    "resident_of": "사는 시·도",
    "household_income_band": "가구 소득 구간",
    "single_parent_household": "한부모 가구",
    "child_meal_eligible": "아동급식 지원 대상",
    "program_pseudonym": "사업 전용 가명 번호",
    "eligible_children": "지원 대상 아동 수",
}

VERIFY_STEPS = [
    ("trust", "발급기관이 신뢰 목록에 있는가", "온체인"),
    ("signature", "발급기관 서명이 맞고 유효기간 안인가", "오프체인"),
    ("disclosures", "공개한 항목이 서명된 원본에 들어 있는가", "오프체인"),
    ("holder", "제시한 사람이 증명의 주인인가", "오프체인"),
    ("revocation", "발급기관이 폐기하지 않았는가", "온체인"),
    ("requirements", "지원 요건을 충족하는가", "오프체인"),
]
CODE_TO_STEP = {
    "UNTRUSTED_ISSUER": "trust", "BAD_KEY": "trust",
    "MALFORMED": "signature", "BAD_ISSUER_SIGNATURE": "signature", "EXPIRED": "signature",
    "DISCLOSURE_NOT_SIGNED": "disclosures", "BAD_DISCLOSURE": "disclosures",
    "KB_MISSING": "holder", "BAD_KB": "holder", "WRONG_AUDIENCE": "holder", "REPLAY": "holder",
    "STALE": "holder", "TAMPERED": "holder",
    "REVOKED": "revocation",
    "REQUIREMENTS_NOT_MET": "requirements",
}


class DemoError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> int:
    return int(time.time())


def current_period() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m")


# ── 발급기관 ────────────────────────────────────────────


@dataclass
class IssuerOffice:
    kid: str
    name: str
    gungu: str
    key: object = field(default_factory=sdjwt.generate_key)          # 지금 발급에 쓰는 서명키
    keys: dict = field(default_factory=dict)                          # 지문(hex) → 과거 포함 모든 서명키
    secret: bytes = field(default_factory=lambda: secrets.token_bytes(32))  # 가명 번호용, 구청 밖으로 나가지 않는다
    ledger: dict = field(default_factory=dict)  # 발급대장 (구청 내부 기록): status idx → 발급 정보
    active: dict = field(default_factory=dict)  # 가구 → 현재 유효한 증명의 status idx

    def __post_init__(self) -> None:
        self.keys.setdefault(self.thumbprint.hex(), self.key)

    @property
    def signing_kid(self) -> str:
        """증명 헤더의 kid: 발급기관 ID#키 지문 앞 16자리. 검증자가 어떤 키로 확인할지 고른다."""
        return f"{self.kid}#{self.thumbprint.hex()[:16]}"

    def public_key_for(self, kid: str) -> Optional[dict]:
        issuer, _, key_part = kid.partition("#")
        if issuer != self.kid:
            return None
        if not key_part:
            return self.jwk
        match = [k for t, k in self.keys.items() if t.startswith(key_part)]
        return sdjwt.public_jwk(match[0]) if len(match) == 1 else None

    def new_key(self) -> bytes:
        self.key = sdjwt.generate_key()
        self.keys[self.thumbprint.hex()] = self.key
        return self.thumbprint

    def pseudonym(self, subject: str, program: str, period: str) -> str:
        """같은 가구·사업·기간이면 재발급해도 같은 값, 사업이나 기간이 다르면 연결할 수 없는 값."""
        return "0x" + hmac.new(self.secret, f"{subject}|{program}|{period}".encode(), hashlib.sha256).hexdigest()

    @property
    def issuer_id(self) -> bytes:
        return to_bytes32(self.kid)

    @property
    def jwk(self) -> dict:
        return sdjwt.public_jwk(self.key)

    @property
    def thumbprint(self) -> bytes:
        return sdjwt.jwk_thumbprint(self.jwk)


# ── 시민 지갑 ───────────────────────────────────────────


@dataclass
class HolderWallet:
    holder_key: object = field(default_factory=sdjwt.generate_key)  # SD-JWT 보유자 키
    account: object = field(default_factory=Account.create)          # 결제 서명 키 (가스비 없음)
    credentials: list = field(default_factory=list)
    receipts: list = field(default_factory=list)

    @property
    def address(self) -> str:
        return self.account.address

    def current(self) -> dict:
        if not self.credentials:
            raise DemoError("NO_CREDENTIAL", "지갑에 증명이 없습니다. 먼저 구청에서 발급받아 주세요.")
        return self.credentials[-1]


# ── 집행기관 (검증 + 지급) ───────────────────────────────


@dataclass
class ProgramOperator:
    name: str = "iM뱅크 (대구시 지원금 집행)"
    nonces: set = field(default_factory=set)
    enrollments: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)  # 가명 주소 → 지원 대상 아동 수 (지급액 계산·부정사용 탐지에 쓴다)
    last_verification: Optional[dict] = None

    def new_nonce(self) -> str:
        n = secrets.token_urlsafe(12)
        self.nonces.add(n)
        return n

    def consume(self, nonce: str) -> None:
        if nonce not in self.nonces:
            raise sdjwt.VerificationError("REPLAY", "이미 사용됐거나 발급되지 않은 요청 번호입니다.")
        self.nonces.discard(nonce)


# ── 가맹점 ─────────────────────────────────────────────


OUTSIDE_MERCHANT = {
    "shop_id": "DEMO-OUTSIDE",
    "name": "[데모] 급식카드 미가맹 업소",
    "type": "기타",
    "gungu": "서구",
    "road_address": "시연용 가상 업소",
    "categories": [],
    "business_state": "계속",
    "demo": True,
}


@dataclass
class MerchantDirectory:
    records: list
    source: dict
    gungu: str
    whitelist: dict = field(default_factory=dict)  # shop_id → record
    extra: dict = field(default_factory=dict)      # 부정사용 탐지 시연용 모의 가맹점
    pos: dict = field(default_factory=dict)        # shop_id → 가맹점 단말에 뜬 기록
    suspended: dict = field(default_factory=dict)  # shop_id → 정지 기록 (온체인 반영됨)

    @classmethod
    def load(cls, gungu: str) -> "MerchantDirectory":
        snap = ROOT / "data" / "snapshots" / "daegu_mealcard_merchants.json"
        if not snap.exists():
            raise RuntimeError("가맹점 데이터가 없습니다. `python scripts/fetch_public_data.py mealcard-file` 을 먼저 실행하세요.")
        doc = json.loads(snap.read_text(encoding="utf-8"))
        return cls(records=doc["records"], source={**doc["source"], "fetched_at": doc.get("fetched_at"), "count": doc["count"]}, gungu=gungu)

    def eligible_for_whitelist(self) -> list:
        return [r for r in self.records if r["gungu"] == self.gungu and r["business_state"] == "계속"]

    def find(self, shop_id: str) -> dict:
        if shop_id == OUTSIDE_MERCHANT["shop_id"]:
            return OUTSIDE_MERCHANT
        if shop_id in self.extra:
            return self.extra[shop_id]
        for r in self.records:
            if r["shop_id"] == shop_id:
                return r
        raise DemoError("NO_MERCHANT", "가맹점을 찾을 수 없습니다.")

    @staticmethod
    def address(shop_id: str) -> str:
        return merchant_address(f"mealcard:{shop_id}")


# ── 세계 ───────────────────────────────────────────────


class World:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.reset()

    # 초기화 ------------------------------------------------

    def reset(self) -> None:
        with self.lock:
            s = self.settings
            self.wallet = HolderWallet()
            self.operator = ProgramOperator()
            self.merchants = MerchantDirectory.load(s.whitelist_gungu)
            self.timeline: list = []
            self.last_disclose: list = []
            self.monitor_report: Optional[dict] = None
            self.sim: Optional[dict] = None

            if s.chain_mode == "rpc":
                self._attach_testnet()
                return

            self.valid_until = _now() + s.program_days * 86400
            self.chain = Chain.local(program_name=s.program_name, max_per_payment=s.max_per_payment, valid_until=self.valid_until)
            self.issuer = IssuerOffice(kid="daegu-seogu", name="대구광역시 서구청", gungu="서구")
            r = self.chain.registry.functions
            self.chain.transact(
                "서구청을 발급기관 신뢰 목록에 등록",
                r.registerIssuer(self.issuer.issuer_id, self.chain.roles["issuer"], self.issuer.thumbprint, self.issuer.name),
                "governor",
            )
            self._register_whitelist()

    def _attach_testnet(self) -> None:
        """배포는 scripts/deploy_amoy.py 가 한 번만 한다. 여기서는 기존 배포에 붙기만 한다."""
        s = self.settings
        dep_file = s.deployment_file
        issuer_file = dep_file.with_name(f"{s.network}.issuer.json")
        if not dep_file.exists() or not issuer_file.exists() or not s.operator_private_key:
            raise RuntimeError("CHAIN_MODE=rpc 는 scripts/deploy_amoy.py 로 배포하고 OPERATOR_PRIVATE_KEY 를 설정한 뒤 사용합니다.")
        dep = json.loads(dep_file.read_text(encoding="utf-8"))
        self.chain = Chain.rpc(rpc_url=s.rpc_url, private_key=s.operator_private_key, deployment_file=dep_file, explorer=s.explorer_url)
        self.valid_until = int(dep["valid_until"])
        key = sdjwt.key_from_private_jwk(json.loads(issuer_file.read_text(encoding="utf-8"))["private_jwk"])
        self.issuer = IssuerOffice(kid=dep["issuer_kid"], name="대구광역시 서구청", gungu="서구", key=key)
        for shop_id in dep["whitelist_shop_ids"]:
            self.merchants.whitelist[shop_id] = self.merchants.find(shop_id)
        for t in dep.get("transactions", []):
            self.chain.log.append({"label": t["label"], "hash": t["hash"], "block": 0, "gas_used": 0, "events": [],
                                   "at": 0, "explorer": t.get("explorer")})

    def _register_whitelist(self) -> None:
        v = self.chain.voucher.functions
        rows = self.merchants.eligible_for_whitelist()
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            self.chain.transact(
                f"공공데이터 가맹점 화이트리스트 반영 ({i + 1}–{i + len(chunk)})",
                v.setMerchants(
                    [MerchantDirectory.address(m["shop_id"]) for m in chunk],
                    [to_bytes32(f"mealcard:{m['shop_id']}") for m in chunk],
                    [to_bytes32(m["type"]) for m in chunk],
                    True,
                ),
                "operator",
            )
            for m in chunk:
                self.merchants.whitelist[m["shop_id"]] = m

    def _event(self, step: str, title: str, detail: str = "", tx: Optional[dict] = None) -> None:
        self.timeline.append({"step": step, "title": title, "detail": detail, "tx": tx, "at": _now()})

    # 1. 발급 ----------------------------------------------

    def issue(self) -> dict:
        with self.lock:
            revoked_previous = None
            prev = self.issuer.active.get(DEMO_SUBJECT)
            if prev is not None and not self.chain.registry.functions.isRevoked(self.issuer.issuer_id, prev).call():
                # 한 가구에 유효한 증명은 하나만: 재발급하면 이전 증명을 먼저 폐기한다
                tx = self._tx("재발급 — 서구청이 이전 증명을 자동 폐기",
                              self.chain.registry.functions.revoke(self.issuer.issuer_id, prev), "issuer")
                revoked_previous = {"status_idx": prev, "tx": tx}
            idx = secrets.randbelow(2**32)
            chain_id = self.chain.w3.eth.chain_id
            period = current_period()
            token = sdjwt.issue(
                issuer_key=self.issuer.key,
                issuer_kid=self.issuer.signing_kid,
                iss=f"https://{self.issuer.kid}.daegu.example/issuer",
                vct=VCT,
                selective_claims={
                    "guardian_name": "김보호 (데모)",
                    "child_name": "김하늘 (데모)",
                    "child_birth_year": 2016,
                    "district": self.issuer.gungu,
                    "resident_of": "대구광역시",
                    "household_income_band": "소득 하위 구간 (데모 값)",
                    "single_parent_household": True,
                    "child_meal_eligible": True,
                    "program_pseudonym": self.issuer.pseudonym(DEMO_SUBJECT, PROGRAM_ID, period),
                    "eligible_children": 1,
                },
                fixed_claims={"status": {"status_list": {"idx": idx, "uri": f"evm:{chain_id}:{self.chain.registry.address}#{self.issuer.kid}"}}},
                holder_jwk=sdjwt.public_jwk(self.wallet.holder_key),
                lifetime_seconds=self.settings.program_days * 86400,
            )
            cred = {
                "id": f"cred-{idx:08x}",
                "sd_jwt": token,
                "status_idx": idx,
                "issuer_kid": self.issuer.kid,
                "issuer_name": self.issuer.name,
                "vct": VCT,
                "issued_at": _now(),
            }
            self.wallet.credentials.append(cred)
            self.issuer.ledger[idx] = {"issued_at": cred["issued_at"], "subject": DEMO_SUBJECT, "period": period}
            self.issuer.active[DEMO_SUBJECT] = idx
            self._event("issue", "서구청이 아동급식 지원 자격 증명을 발급",
                        "발급은 체인에 아무것도 기록하지 않습니다. 증명 원본은 시민 지갑에만 있습니다.")
            return {"credential": self._credential_view(cred), "onchain_writes": 1 if revoked_previous else 0,
                    "revoked_previous": revoked_previous}

    # 2. 제시 · 검증 · 지급 ----------------------------------

    def enroll(self, disclose: list) -> dict:
        with self.lock:
            cred = self.wallet.current()
            self.last_disclose = list(disclose)
            nonce = self.operator.new_nonce()
            presentation = sdjwt.present(cred["sd_jwt"], disclose=set(disclose), holder_key=self.wallet.holder_key,
                                         aud=PROGRAM_AUD, nonce=nonce)
            result = self._verify(presentation, nonce)
            out = {"verification": result, "presentation_bytes": len(presentation)}
            if not result["ok"]:
                self._event("enroll", "집행기관이 신청을 거절", result["error"]["message"])
                return out

            v = self.chain.voucher.functions
            idx = cred["status_idx"]
            nullifier = bytes.fromhex(result["disclosed"]["program_pseudonym"][2:])
            kids = int(result["disclosed"]["eligible_children"])
            key_thumb = bytes.fromhex(result["issuer_key_thumbprint"][2:])
            amount = self.settings.monthly_amount * kids  # 급식 지원은 아동 1인 기준
            owner = v.nullifierOwner(nullifier).call()
            self.operator.children[self.wallet.address] = kids
            if int(owner, 16) == 0:
                tx = self._tx("집행기관이 목적성 지원금 지급", v.grant(
                    self.wallet.address, amount, self.issuer.issuer_id, idx, nullifier, key_thumb), "operator")
                self.operator.enrollments[nullifier.hex()] = {"beneficiary": self.wallet.address, "amount": amount, "at": _now()}
                out["grant"] = {"amount": amount, "children": kids, "tx": tx}
                self._event("grant", f"지원금 {amount:,}원(아동 {kids}명)이 목적성 토큰으로 지갑에 들어옴",
                            "집행기관은 이름도 소득도 모른 채, 증명이 유효하다는 사실만 확인했습니다.", tx)
            elif owner == self.wallet.address and v.grantRef(owner).call()[1] == idx:
                out["grant"] = {"skipped": True, "message": "이 가구는 이번 기간 지원금을 이미 받았습니다."}
            else:
                tx = self._tx("재발급된 증명에 기존 지원금 연결 (추가 지급 없음)", v.rebind(nullifier, self.wallet.address, idx, key_thumb), "operator")
                out["grant"] = {"rebound": True, "tx": tx,
                                "message": "같은 가구의 재발급 증명입니다. 추가 지급 없이 남은 지원금을 새 증명에 연결했습니다."}
                self._event("rebind", "재발급된 증명에 기존 지원금을 연결", "가명 번호가 같아 새 돈은 발행되지 않았습니다.", tx)
            out["balance"] = self.balance()
            return out

    def reverify(self) -> dict:
        with self.lock:
            cred = self.wallet.current()
            disclose = self.last_disclose or list(REQUIRED)
            nonce = self.operator.new_nonce()
            presentation = sdjwt.present(cred["sd_jwt"], disclose=set(disclose), holder_key=self.wallet.holder_key,
                                         aud=PROGRAM_AUD, nonce=nonce)
            result = self._verify(presentation, nonce)
            self._event("reverify", "같은 증명으로 다시 검증", "통과" if result["ok"] else result["error"]["message"])
            return {"verification": result}

    def _verify(self, presentation: str, nonce: str) -> dict:
        steps = {key: {"key": key, "label": label, "where": where, "state": "pending"} for key, label, where in VERIFY_STEPS}
        disclosed: dict = {}
        used_key: dict = {}  # 검증에 실제로 쓴 발급기관 키 지문 — 지급 기록에 남긴다
        try:
            self.operator.consume(nonce)

            def resolve(kid: str) -> dict:
                # 발급기관이 공개한 키 목록에서 고른다 (실서비스: 발급기관 메타데이터 URL의 JWKS)
                jwk = self.issuer.public_key_for(kid)
                if jwk is None:
                    raise sdjwt.VerificationError("UNTRUSTED_ISSUER", "신뢰 목록에 없는 발급기관이거나 알 수 없는 키입니다.")
                issuer_id = to_bytes32(kid.partition("#")[0])
                thumb = sdjwt.jwk_thumbprint(jwk)
                if not self.chain.registry.functions.isTrustedKey(issuer_id, thumb).call():
                    raise sdjwt.VerificationError("UNTRUSTED_ISSUER", "이 증명에 서명한 키는 온체인 신뢰 목록에서 폐기됐습니다.")
                used_key["thumbprint"] = thumb
                return jwk

            vp = sdjwt.verify(presentation, resolve_issuer_jwk=resolve, aud=PROGRAM_AUD, nonce=nonce)
            for k in ("trust", "signature", "disclosures", "holder"):
                steps[k]["state"] = "ok"
            disclosed = vp.disclosed

            idx = int(vp.status["status_list"]["idx"])
            if self.chain.registry.functions.isRevoked(to_bytes32(vp.issuer_kid.partition("#")[0]), idx).call():
                raise sdjwt.VerificationError("REVOKED", "발급기관이 폐기한 증명입니다.")
            steps["revocation"]["state"] = "ok"

            missing = [CLAIM_LABELS[k] for k, v in REQUIRED.items()
                       if k not in disclosed or (v is not ANY and disclosed[k] != v)]
            pseudo = str(disclosed.get("program_pseudonym", ""))
            if "program_pseudonym" in disclosed and not (pseudo.startswith("0x") and len(pseudo) == 66):
                raise sdjwt.VerificationError("REQUIREMENTS_NOT_MET", "사업 전용 가명 번호 형식이 잘못됐습니다.")
            kids = disclosed.get("eligible_children")
            if "eligible_children" in disclosed and not (isinstance(kids, int) and not isinstance(kids, bool)
                                                         and 1 <= kids <= MAX_CHILDREN_BUCKET):
                raise sdjwt.VerificationError("REQUIREMENTS_NOT_MET", "지원 대상 아동 수 형식이 잘못됐습니다.")
            if missing:
                raise sdjwt.VerificationError("REQUIREMENTS_NOT_MET", f"필요한 항목이 공개되지 않았습니다: {', '.join(missing)}")
            steps["requirements"]["state"] = "ok"

            extra = [k for k in disclosed if k not in REQUIRED]
            result = {
                "ok": True,
                "steps": list(steps.values()),
                "disclosed": disclosed,
                "issuer_key_thumbprint": "0x" + used_key["thumbprint"].hex(),
                "verifier_view": self._verifier_view(disclosed, vp.undisclosed_count, extra),
            }
        except sdjwt.VerificationError as exc:
            failed = CODE_TO_STEP.get(exc.code, "signature")
            order = [k for k, _, _ in VERIFY_STEPS]
            for k in order[: order.index(failed)]:
                steps[k]["state"] = "ok"
            steps[failed]["state"] = "fail"
            result = {
                "ok": False,
                "steps": list(steps.values()),
                "error": {"code": exc.code, "message": exc.message},
                "verifier_view": self._verifier_view(disclosed, None, []),
            }
        self.operator.last_verification = result
        return result

    @staticmethod
    def _verifier_view(disclosed: dict, hidden: Optional[int], extra: list) -> dict:
        return {
            "received": [{"claim": k, "label": CLAIM_LABELS.get(k, k), "value": v} for k, v in disclosed.items()],
            "hidden_count": hidden,
            "over_disclosed": [CLAIM_LABELS.get(k, k) for k in extra],
        }

    # 3. 결제 ----------------------------------------------

    def pay(self, shop_id: str, amount: int) -> dict:
        with self.lock:
            merchant = self.merchants.find(shop_id)
            addr = MerchantDirectory.address(shop_id)
            deadline = self._chain_now() + 600  # 로컬 EVM 시각을 옮긴 뒤에도 유효시간이 아니라 사업 종료가 사유로 뜨게
            receipt_ref = keccak(text=f"{shop_id}:{secrets.token_hex(8)}")
            typed = self.chain.payment_typed_data(self.wallet.address, addr, amount, deadline, receipt_ref)
            v, r, s = sign_payment(self.wallet.account.key, typed)
            fn = self.chain.voucher.functions.payWithSig(self.wallet.address, addr, amount, deadline, receipt_ref, v, r, s)
            pos_log = self.merchants.pos.setdefault(shop_id, [])
            try:
                tx = self._tx(f"결제 {amount:,}원 — {merchant['name']}", fn, "operator")
            except DemoError as exc:
                pos_log.append({"ok": False, "amount": amount, "reason": exc.message, "at": _now()})
                self._event("pay", f"{merchant['name']}에서 결제 거절", exc.message)
                return {"ok": False, "error": {"code": exc.code, "message": exc.message},
                        "pos": pos_log[-1], "merchant": merchant, "balance": self.balance()}

            approval = "A" + receipt_ref.hex()[:8].upper()
            pos_log.append({"ok": True, "amount": amount, "approval_no": approval, "at": _now()})
            self.wallet.receipts.append({"merchant": merchant["name"], "amount": amount, "approval_no": approval, "at": _now(), "tx": tx["hash"]})
            self._event("pay", f"{merchant['name']}에서 {amount:,}원 결제",
                        "가맹점 단말에는 금액과 승인번호만 뜹니다. 지원 대상이라는 사실은 넘어가지 않습니다.", tx)
            return {"ok": True, "pos": pos_log[-1], "merchant": merchant, "tx": tx, "balance": self.balance()}

    # 서명키 관리 ----------------------------------------------

    def rotate_issuer_key(self, compromised: bool) -> dict:
        """정기 교체(compromised=False)는 이전 키로 발급한 증명을 유지하고, 유출 대응(True)은 무효로 만든다."""
        with self.lock:
            old = self.issuer.thumbprint
            new = self.issuer.new_key()
            label = "서구청 서명키 유출 대응 교체 (이전 키 폐기)" if compromised else "서구청 서명키 정기 교체"
            tx = self._tx(label, self.chain.registry.functions.rotateKey(self.issuer.issuer_id, new, compromised), "issuer")
            self._event("rotate", label)
            return {"old": "0x" + old.hex(), "new": "0x" + new.hex(), "old_retired": compromised, "tx": tx}

    def retire_issuer_key(self, thumbprint_hex: str) -> dict:
        with self.lock:
            thumb = bytes.fromhex(thumbprint_hex.removeprefix("0x"))
            if thumb.hex() not in self.issuer.keys:
                raise DemoError("NO_KEY", "서구청이 쓴 적 없는 키입니다.")
            tx = self._tx("서구청 과거 서명키 폐기", self.chain.registry.functions.retireKey(self.issuer.issuer_id, thumb), "issuer")
            return {"retired": "0x" + thumb.hex(), "tx": tx}

    # 7. AI 부정사용 탐지 --------------------------------------

    def monitor_simulate(self, seed: int = 7) -> dict:
        """가상의 모의 가맹점 120곳과 한 달치 모의 거래를 만든다. 실존 가맹점에는 의심 딱지를 붙이지 않는다."""
        with self.lock:
            if self.sim and self.sim["seed"] == seed:
                return self._sim_summary()
            end = _now()
            payments, truth, merchants, children, _labels = fraud.simulate_month(
                seed=seed, max_per_payment=self.settings.max_per_payment,
                monthly_amount=self.settings.monthly_amount, window_end=end)
            new = [m for m in merchants if m["shop_id"] not in self.merchants.extra]
            v = self.chain.voucher.functions
            for i in range(0, len(new), 100):
                chunk = new[i:i + 100]
                self._tx(f"모의 가맹점 화이트리스트 등록 ({i + 1}–{i + len(chunk)}, 부정사용 탐지 시연용)", v.setMerchants(
                    [MerchantDirectory.address(m["shop_id"]) for m in chunk],
                    [to_bytes32(f"sim:{m['shop_id']}") for m in chunk],
                    [to_bytes32(m["type"]) for m in chunk], True), "operator")
            for m in merchants:
                self.merchants.extra[m["shop_id"]] = m
            self.sim = {"seed": seed, "window_end": end, "payments": payments, "truth": truth, "children": children}
            self.monitor_report = None
            self._event("simulate", f"모의 거래 {len(payments):,}건 생성 (가맹점 {len(merchants)}곳, 30일)")
            return self._sim_summary()

    def _sim_summary(self) -> dict:
        return {"seed": self.sim["seed"], "payments": len(self.sim["payments"]),
                "merchants": sum(1 for m in self.merchants.extra.values() if m.get("simulated"))}

    def _onchain_payments(self) -> list:
        """체인의 Paid 이벤트를 읽어 탐지 입력으로 바꾼다. 수급자는 같은 트랜잭션의 소각 Transfer에서 가명 주소만 얻는다."""
        v = self.chain.voucher
        shop_by_addr = {MerchantDirectory.address(sid): sid
                        for sid in [*self.merchants.whitelist, *self.merchants.extra, OUTSIDE_MERCHANT["shop_id"]]}
        benef = {t.transactionHash: t.args["from"] for t in v.events.Transfer().get_logs(from_block=0)
                 if int(t.args["to"], 16) == 0}
        ts_cache: dict = {}
        out = []
        for log in v.events.Paid().get_logs(from_block=0):
            if log.blockNumber not in ts_cache:
                ts_cache[log.blockNumber] = self.chain.w3.eth.get_block(log.blockNumber).timestamp
            out.append(fraud.Payment(tx="0x" + log.transactionHash.hex().removeprefix("0x"), beneficiary=benef.get(log.transactionHash, "?"),
                                     shop_id=shop_by_addr.get(log.args["merchant"], log.args["merchant"]),
                                     amount=int(log.args["amount"]), ts=int(ts_cache[log.blockNumber]), source="onchain"))
        return out

    def monitor_scan(self) -> dict:
        with self.lock:
            if not self.sim:
                self.monitor_simulate()
            payments = self.sim["payments"] + self._onchain_payments()
            directory = {**self.merchants.whitelist, **self.merchants.extra, OUTSIDE_MERCHANT["shop_id"]: OUTSIDE_MERCHANT}
            report = fraud.detect(payments, directory, max_per_payment=self.settings.max_per_payment,
                                  window_end=max(self.sim["window_end"], _now()), seed=self.sim["seed"],
                                  children={**self.sim["children"], **self.operator.children})
            ev = fraud.evaluate(report, self.sim["truth"])
            patterns = {**fraud.FRAUD_PATTERNS, **fraud.BENIGN_EDGE}
            rows = {r["shop_id"]: r for r in report["rows"]}
            report["answer_key"] = [
                {"shop_id": sid, "name": self.merchants.extra[sid]["name"], "pattern": role, "description": patterns[role],
                 "fraud": role in fraud.FRAUD_PATTERNS, "detected_level": rows[sid]["level"] if sid in rows else "데이터 부족"}
                for sid, role in self.sim["truth"].items()
            ]
            report["evaluation"] = ev
            report["scanned_at"] = _now()
            self.monitor_report = report
            n = report["counts"]
            self._event("scan", "AI가 30일 결제 패턴을 분석",
                        f"정지 권고 {n.get('정지 권고', 0)} · 확인 필요 {n.get('확인 필요', 0)} — 온체인 조치는 담당자가 결정합니다.")
            return report

    def set_merchant_suspended(self, shop_id: str, suspended: bool, note: str = "") -> dict:
        """담당자가 AI 권고를 확인한 뒤 누른다. AI가 스스로 호출하지 않는다."""
        with self.lock:
            m = self.merchants.find(shop_id)
            if m.get("demo"):
                raise DemoError("NO_MERCHANT", "화이트리스트 밖 업소는 정지할 대상이 아닙니다.")
            ref_prefix = "sim" if m.get("simulated") else "mealcard"
            label = f"{'가맹점 이용 정지' if suspended else '가맹점 정지 해제'} — {m['name']}"
            tx = self._tx(label, self.chain.voucher.functions.setMerchant(
                MerchantDirectory.address(shop_id), to_bytes32(f"{ref_prefix}:{shop_id}"), to_bytes32(m["type"]), not suspended), "operator")
            if suspended:
                row = next((r for r in (self.monitor_report or {}).get("rows", []) if r["shop_id"] == shop_id), None)
                self.merchants.suspended[shop_id] = {"at": _now(), "tx": tx["hash"], "level": row["level"] if row else None,
                                                     "reasons": [r["label"] for r in row["reasons"]] if row else [], "note": note}
            else:
                self.merchants.suspended.pop(shop_id, None)
            self._event("suspend" if suspended else "restore", label, "담당자 확인 후 온체인에 반영했습니다.", tx)
            return {"shop_id": shop_id, "suspended": suspended, "tx": tx,
                    "active_onchain": self.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0]}

    # 4. 폐기 ----------------------------------------------

    def revoke(self) -> dict:
        with self.lock:
            cred = self.wallet.current()
            tx = self._tx("서구청이 자격 증명을 폐기", self.chain.registry.functions.revoke(self.issuer.issuer_id, cred["status_idx"]), "issuer")
            self._event("revoke", "가구 상황이 바뀌어 서구청이 증명을 폐기",
                        "체인에는 폐기 비트 하나만 켜집니다. 누구의 증명인지는 기록되지 않습니다.", tx)
            return {"tx": tx}

    # 5. 사업 종료 · 잔액 소각 ------------------------------------

    def end_program(self) -> dict:
        """사업 기간 종료 시연. 로컬 EVM의 시각을 종료일 뒤로 옮긴 뒤 burnExpired 로 미사용 잔액을 소각(반납)한다.

        burnExpired 는 권한 검사가 없어 누구나(keeper) 호출할 수 있다 — 그래서 "자동" 소각이다.
        테스트넷에서는 시각을 옮길 수 없으므로 종료일이 실제로 지난 뒤 같은 함수를 호출하면 된다.
        """
        with self.lock:
            if self.settings.chain_mode == "rpc":
                raise DemoError("NOT_LOCAL", "테스트넷에서는 체인 시각을 옮길 수 없습니다. 사업 종료일 이후 burnExpired 를 호출하면 같은 동작을 합니다.")
            tester = self.chain.w3.provider.ethereum_tester
            target = max(self.valid_until + 1, self._chain_now() + 1)
            tester.time_travel(target)
            tester.mine_blocks(1)
            before = self.balance()
            tx = self._tx("사업 기간 종료 — 미사용 잔액 자동 소각 (반납)",
                          self.chain.voucher.functions.burnExpired([self.wallet.address]), "operator")
            self._event("end", f"사업 기간 종료 — 미사용 잔액 {before:,}원 자동 소각(반납)",
                        "종료일이 지나면 결제가 막히고, 남은 잔액은 누구나 소각을 실행할 수 있습니다. 가맹점 정산 대기액은 그대로 남습니다.", tx)
            return {"burned": before, "balance": self.balance(), "tx": tx, "ended": True,
                    "expired_total": self.chain.voucher.functions.expiredTotal().call()}

    # 조회 ---------------------------------------------------

    def _chain_now(self) -> int:
        """컨트랙트가 보는 시각. 로컬 EVM은 시연을 위해 시각을 옮길 수 있어 최신 블록 시각을 따른다."""
        if self.settings.chain_mode == "rpc":
            return _now()
        return max(_now(), int(self.chain.w3.eth.get_block("latest").timestamp))

    def balance(self) -> int:
        return self.chain.voucher.functions.balanceOf(self.wallet.address).call()

    def _tx(self, label: str, fn, role: str) -> dict:
        try:
            res = self.chain.transact(label, fn, role)
        except ChainError as exc:
            raise DemoError(exc.code, exc.message) from exc
        return {"hash": res.hash, "block": res.block, "gas_used": res.gas_used, "events": res.events,
                "explorer": self.chain.log[-1]["explorer"]}

    def _credential_view(self, cred: dict) -> dict:
        revoked = self.chain.registry.functions.isRevoked(to_bytes32(cred["issuer_kid"]), cred["status_idx"]).call()
        parts = cred["sd_jwt"].split("~")
        return {
            "id": cred["id"],
            "issuer_name": cred["issuer_name"],
            "vct": cred["vct"],
            "issued_at": cred["issued_at"],
            "status_idx": cred["status_idx"],
            "revoked": revoked,
            "claims": [{"claim": k, "label": CLAIM_LABELS.get(k, k), "value": v} for k, v in sdjwt.list_claims(cred["sd_jwt"]).items()],
            "size": {"issuer_jwt": len(parts[0]), "disclosures": len([p for p in parts[1:] if p])},
        }

    def _monitor_view(self) -> Optional[dict]:
        if not self.sim:
            return None
        r = self.monitor_report
        view = {"simulation": self._sim_summary(), "report": None}
        if r:
            flagged = [x for x in r["rows"] if x["level"] != "정상"]
            view["report"] = {k: r[k] for k in ("model", "inputs", "payments", "payments_by_source", "merchants_scored",
                                                 "merchants_insufficient", "counts", "answer_key", "scanned_at")}
            view["report"]["flagged"] = flagged[:12]
        return view

    def state(self) -> dict:
        with self.lock:
            c = self.chain
            shown = [m for m in self.merchants.whitelist.values() if m["type"] == "일반음식점"][:8]
            shown += [m for m in self.merchants.whitelist.values() if m["type"] == "편의점"][:3]
            if self.monitor_report:  # 탐지 결과가 있으면 결제 시연을 위해 걸린 모의 가맹점도 목록에 넣는다
                flagged = [r["shop_id"] for r in self.monitor_report["rows"] if r["level"] != "정상" and r.get("simulated")]
                shown += [self.merchants.extra[sid] for sid in dict.fromkeys([*self.merchants.suspended, *flagged]) if sid in self.merchants.extra][:6]
            return {
                "program": {
                    "name": self.settings.program_name, "monthly_amount": self.settings.monthly_amount,
                    "max_per_payment": self.settings.max_per_payment, "valid_until": self.valid_until,
                    "operator": self.operator.name, "required": [CLAIM_LABELS[k] for k in REQUIRED],
                    "ended": self._chain_now() > self.valid_until,
                    "expired_total": c.voucher.functions.expiredTotal().call(),
                },
                "chain": {
                    "network": c.network, "chain_id": c.w3.eth.chain_id, "block": c.w3.eth.block_number,
                    "registry": c.registry.address, "voucher": c.voucher.address,
                    "log": c.log[-40:][::-1], "tx_count": len(c.log),
                },
                "issuer": {
                    "name": self.issuer.name, "kid": self.issuer.kid,
                    "thumbprint": "0x" + self.issuer.thumbprint.hex(),
                    "trusted": c.registry.functions.isTrustedKey(self.issuer.issuer_id, self.issuer.thumbprint).call(),
                    "issued_count": len(self.issuer.ledger),
                },
                "wallet": {
                    "address": self.wallet.address,
                    "credentials": [self._credential_view(x) for x in self.wallet.credentials],
                    "balance": self.balance(),
                    "receipts": self.wallet.receipts[::-1],
                },
                "operator": {"enrollments": len(self.operator.enrollments), "last_verification": self.operator.last_verification},
                "merchants": {
                    "source": self.merchants.source, "gungu": self.merchants.gungu,
                    "whitelist_count": len(self.merchants.whitelist),
                    "citywide_count": len(self.merchants.records),
                    "featured": shown + [OUTSIDE_MERCHANT],
                    "pos": self.merchants.pos,
                    "suspended": self.merchants.suspended,
                },
                "timeline": self.timeline,
                "monitor": self._monitor_view(),
            }
