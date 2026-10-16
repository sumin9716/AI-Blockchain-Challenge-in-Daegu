"""시연 세계: 발급기관(구청) · 시민 지갑 · 집행기관(검증·지급) · 가맹점을 한 프로세스에 띄운다.

주체들은 서로의 내부 상태를 읽지 않는다. 주고받는 것은 SD-JWT 제시물, 수급자가 서명한 결제 의사,
그리고 온체인 트랜잭션뿐이다.

지갑과 무관한 핵심 동작(issue_credential · grant_for · submit_payment · revoke_index …)은 주소·공개키·서명을 인자로 받는다.
시민 앱(app/services)은 이것만 부르고, 시민 개인키는 받지도 저장하지도 않는다(키는 시민 브라우저에 있다).
/demo 의 내장 지갑(HolderWallet)만 시연을 위해 서버 메모리에 키를 두며, issue()·enroll()·pay() 는 그 지갑을 쓰는 얇은 포장이다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Optional

from eth_account import Account
from eth_utils import keccak
from eth_utils.abi import event_abi_to_log_topic
from web3 import Web3

from . import fraud, realdata, sdjwt
from .adapters import describe_adapters
from .chain import Chain, ChainError, merchant_address, profile_for_settings, sign_payment, to_bytes32
from .config import ROOT, Settings

log = logging.getLogger("daegu-wallet.world")
LOG_BATCH = 2000   # 공개 RPC(Amoy)는 넓은 블록 범위의 get_logs 를 거부한다 — 이 크기로 나눠 읽는다
SIM_REGISTER_CHUNK = 10   # 결제 분석(monitor_prepare)이 모의 가맹점을 체인에 올릴 때 한 번에 잠금을 잡는 곳 수
SCAN_STALE_MESSAGE = "분석하는 동안 시연 세계가 초기화됐습니다. [결제 분석]을 다시 눌러 주세요."
_RANGE_ERROR_HINTS = ("range", "limit", "exceed", "too many", "too large", "response size", "10000", "-32005")
_NOT_RANGE_HINTS = ("rate limit", "rate-limit", "ratelimit", "429", "compute unit", "quota")   # 속도 제한 — 범위 문제가 아니다

VCT = "urn:daegu:credential:child-meal-eligibility:1"
PROGRAM_ID = "daegu-child-meal"
PROGRAM_AUD = f"urn:daegu:program:{PROGRAM_ID}"
DEMO_SUBJECT = "household-demo-0001"  # 구청 내부의 가구 식별자 (증명에는 들어가지 않는다)
DEMO_CLAIMS = {   # /demo 내장 지갑 가구의 증명 항목 — 화면에 보이는 순서 그대로
    "guardian_name": "김보호 (데모)",
    "child_name": "김하늘 (데모)",
    "child_birth_year": 2016,
    "district": "서구",
    "resident_of": "대구광역시",
    "household_income_band": "소득 하위 구간 (데모 값)",
    "single_parent_household": True,
    "child_meal_eligible": True,
    "program_pseudonym": None,   # 발급 때 사업 회차로 채운다(issue_credential)
    "eligible_children": 1,
}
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
    "UNTRUSTED_ISSUER": "trust", "BAD_KEY": "trust", "ISSUER_INACTIVE": "trust",
    "MALFORMED": "signature", "BAD_ISSUER_SIGNATURE": "signature", "EXPIRED": "signature",
    "DISCLOSURE_NOT_SIGNED": "disclosures", "BAD_DISCLOSURE": "disclosures",
    "KB_MISSING": "holder", "BAD_KB": "holder", "WRONG_AUDIENCE": "holder", "REPLAY": "holder",
    "STALE": "holder", "TAMPERED": "holder",
    "REVOKED": "revocation",
    "REQUIREMENTS_NOT_MET": "requirements",
}


NONCE_TTL = 300      # 요청 번호 유효시간(초, 벽시계)
NONCE_LIMIT = 1000   # 용도별 대기 중 요청 번호 상한 — 넘으면 오래된 것을 지우지 않고 429(진행 중인 시민의 번호가 밀려나지 않게)

# 체인 기록 라벨. 새 흐름(app)의 라벨에는 주민 번호·이름·신청 번호·아동 수를 넣지 않는다 — chain.log 가 /api/state 로 나간다.
GRANT_LABELS = {
    "demo": {"grant": "집행기관이 목적성 지원금 지급", "rebind": "재발급된 증명에 기존 지원금 연결 (추가 지급 없음)",
             "revoke_previous": "재발급 — 서구청이 이전 증명을 자동 폐기"},
    "app": {"grant": "지원금 지급(시민 앱)", "rebind": "지원금 재연결(시민 앱)",
            "revoke_previous": "증명 폐기(서구청 · 재발급)"},
}


class DemoError(Exception):
    """업무 오류. status 는 새 API 의 HTTP 상태(401·403·404·409·410·422·429). 기존 호출은 그대로 400."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now() -> int:
    return int(time.time())


def _wall() -> int:
    """벽시계(app.services.clock.wall) — 시험이 바꿔 끼운 값이 보이도록 부를 때마다 모듈 속성으로 읽는다."""
    from .services import clock

    return clock.wall()


def write_private(path, text: str) -> None:
    """비밀 파일(서명키)을 소유자만 읽을 수 있게(0600) 쓴다. 윈도우는 모드를 무시하지만 해가 없다."""
    import os

    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def current_period() -> str:
    """달력 월(YYYY-MM). 가명 번호의 기간으로는 더 쓰지 않는다 — World.program_round(사업 회차)를 쓴다(결정 기록 D4)."""
    return datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m")


def _pseudonym_key(text: str) -> Optional[bytes]:
    """REAL_PSEUDONYM_KEY 해석 — realdata.key_from_env 와 같은 규칙(32자리 이상 hex 면 바이트, 아니면 문자열). 비면 None."""
    raw = (text or "").strip()
    if not raw:
        return None
    h = raw.removeprefix("0x")
    if len(h) >= 32 and len(h) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in h):
        return bytes.fromhex(h)
    return raw.encode("utf-8")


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
    nonces: dict = field(default_factory=dict)    # 요청 번호 → {address, purpose, expires_at(벽시계)} — 1회용
    enrollments: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)  # 가명 주소 → 지원 대상 아동 수 (지급액 계산·부정사용 탐지에 쓴다)
    last_verification: Optional[dict] = None

    def new_nonce(self, address: Optional[str] = None, purpose: str = "direct", ttl: int = NONCE_TTL) -> str:
        """요청 번호를 주소·용도·만료와 함께 저장한다.

        purpose="application"(시민 앱 지원 신청)이면 번호가 `<무작위>.<EIP-55 주소>` 모양이다 — 보유자 키의 KB-JWT 가
        이 번호에 서명하므로 증명 주인이 지급 주소에 직접 서명한 셈이 된다(설계 6.3). 인자 없는 호출은 예전처럼 주소 없는 번호.
        """
        now = _wall()
        for key in [k for k, r in self.nonces.items() if r["expires_at"] + 3600 < now]:
            del self.nonces[key]   # 만료 뒤 한 시간이 지난 번호만 치운다(그 전에는 "시간이 지났습니다"로 알려 준다)
        pending = sum(1 for r in self.nonces.values() if r["purpose"] == purpose and r["expires_at"] >= now)
        if pending >= NONCE_LIMIT:
            raise DemoError("CHALLENGE_LIMIT", "지금 받을 수 있는 요청 번호가 가득 찼습니다. 잠시 뒤 다시 해 주세요.", 429)
        if purpose == "application":
            if not address:
                raise ValueError("지원 신청 요청 번호에는 지갑 주소가 있어야 합니다.")
            address = Web3.to_checksum_address(address)
            n = f"{secrets.token_urlsafe(24)}.{address}"   # token_urlsafe 에는 "." 이 없어 마지막 "." 으로 나눈다
        else:
            n = secrets.token_urlsafe(12)
        self.nonces[n] = {"address": address, "purpose": purpose, "expires_at": now + int(ttl)}
        return n

    def peek(self, nonce: str) -> Optional[dict]:
        """소비하지 않고 들여다본다(없으면 None). 만료 판단은 부르는 쪽이 한다."""
        rec = self.nonces.get(nonce)
        return dict(rec) if rec else None

    def consume(self, nonce: str) -> dict:
        rec = self.nonces.pop(nonce, None)
        if rec is None:
            raise sdjwt.VerificationError("REPLAY", "이미 사용됐거나 발급되지 않은 요청 번호입니다.")
        if _wall() > rec["expires_at"]:
            raise sdjwt.VerificationError("STALE", "요청 번호의 유효시간이 지났습니다. 다시 신청해 주세요.")
        return rec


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
        """처음 상태로. /api/demo/reset 도 이것을 부르므로 새 앱의 세션·신청·기록(store)도 함께 지워진다(설계 L8).

        로컬 체인은 새 EVM 배포·화이트리스트 등록(가장 무거운 부분)을 잠금 밖에서 끝낸 뒤 잠금 안에서 한 번에 바꿔 끼운다 —
        공개 시연 서버(0.1 CPU)에서 초기화가 수십 초 걸려도 그동안 다른 방문자의 요청이 멈추지 않게(초기화 전 세계로 답한다).
        """
        s = self.settings
        fresh = self._fresh_local_chain() if s.chain_mode == "local" else None
        with self.lock:
            from .services import residents

            self.wallet = HolderWallet()
            self.operator = ProgramOperator()
            self.timeline: list = []
            self.last_disclose: list = []
            self.monitor_report: Optional[dict] = None
            self.sim: Optional[dict] = None
            self.sim_registered = 0   # 마지막 monitor_simulate 가 체인에 새로 등록한 모의 가맹점 수
            residents.reset()         # 모의 판정의 자격 상실 표시도 메모리다(설계 L18)

            if fresh is None:
                self.merchants = MerchantDirectory.load(s.whitelist_gungu)
                self._attach_testnet()
            else:
                self.chain, self.issuer, self.merchants = fresh   # local: 프로세스 안 EVM 에 매번 새로 배포
                self.valid_until = int(self.chain.valid_until)
                self.deploy_block = 0
            self._new_store()

    def _fresh_local_chain(self) -> tuple:
        """새 로컬 EVM 배포 + 서구청 등록 + 공공데이터 가맹점 화이트리스트 → (chain, issuer, merchants). 세계를 건드리지 않는다."""
        s = self.settings
        merchants = MerchantDirectory.load(s.whitelist_gungu)
        chain = Chain.connect(s)
        issuer = IssuerOffice(kid="daegu-seogu", name="대구광역시 서구청", gungu="서구")
        r = chain.registry.functions
        chain.transact("서구청을 발급기관 신뢰 목록에 등록",
                       r.registerIssuer(issuer.issuer_id, chain.roles["issuer"], issuer.thumbprint, issuer.name), "governor")
        self._register_whitelist(chain, merchants)
        return chain, issuer, merchants

    def _new_store(self) -> None:
        """새 앱의 메모리 상태(Store)와 체인 색인(ChainIndex). 색인은 처음 부를 때 배포 블록부터 읽는다."""
        from .services.chain_index import ChainIndex
        from .services.store import Store

        self.store = Store(started_block=int(self.chain.w3.eth.block_number))
        self.index = ChainIndex(self)

    def _attach_testnet(self) -> None:
        """배포는 scripts/deploy_amoy.py 가 한 번만 한다. 여기서는 기존 배포(amoy · daeguchain)에 붙기만 한다."""
        s = self.settings
        self.chain = Chain.connect(s)   # 프로필·키·배포 파일·chain id 를 여기서 확인한다
        dep = json.loads(s.deployment_file.read_text(encoding="utf-8"))
        self.valid_until = int(dep["valid_until"])
        self.deploy_block = int(self.chain.deploy_block)
        self.issuer = self._load_issuer(s.issuer_file, dep["issuer_kid"])
        missing = []
        for shop_id in dep["whitelist_shop_ids"]:
            try:
                self.merchants.whitelist[shop_id] = self.merchants.find(shop_id)
            except DemoError:
                missing.append(shop_id)   # 스냅샷을 다시 받아 빠진 가맹점 — 온체인에는 남아 있지만 화면 목록에서만 뺀다
        if missing:
            log.warning("배포 기록의 가맹점 %d곳이 현재 스냅샷에 없어 화면 목록에서 뺐습니다: %s", len(missing), missing[:5])
        for t in dep.get("transactions", []):
            self.chain.log.append({"label": t["label"], "hash": t["hash"], "block": int(t.get("block") or 0),
                                   "gas_used": int(t.get("gas_used") or 0), "events": [], "at": int(t.get("at") or 0),
                                   "explorer": t.get("explorer")})

    @staticmethod
    def _load_issuer(issuer_file, kid: str) -> "IssuerOffice":
        """서명키 파일. 옛 형식 {kid, private_jwk} 와 새 형식 {kid, private_jwk, keys:[...], pseudonym_secret} 둘 다 읽는다.

        keys 에는 교체 전 키까지 전부 들어 있어, 서버를 다시 켜도 이전 키로 서명한 증명이 검증된다.
        """
        if not issuer_file.exists():
            raise ChainError("NO_ISSUER_KEY", f"서구청 서명키 파일이 없습니다: {issuer_file.name} — 배포 스크립트가 만든 파일을 "
                                              "같은 폴더에 두세요(비밀 파일, 저장소에 올리지 않습니다).")
        doc = json.loads(issuer_file.read_text(encoding="utf-8"))
        current = sdjwt.key_from_private_jwk(doc["private_jwk"])
        office = IssuerOffice(kid=doc.get("kid") or kid, name="대구광역시 서구청", gungu="서구", key=current)
        for jwk in doc.get("keys") or []:
            k = sdjwt.key_from_private_jwk(jwk)
            office.keys.setdefault(sdjwt.jwk_thumbprint(sdjwt.public_jwk(k)).hex(), k)
        if doc.get("pseudonym_secret"):
            office.secret = bytes.fromhex(doc["pseudonym_secret"])   # 재시작 뒤에도 같은 가구는 같은 가명 번호
        return office

    def _persist_issuer(self) -> None:
        """rpc 모드에서 키 교체·폐기 뒤 서명키 파일을 현재 키 + 모든 키로 다시 쓴다(로컬은 매번 새로 만들어 저장하지 않는다)."""
        if self.settings.chain_mode == "local":
            return
        path = self.settings.issuer_file
        doc = {"kid": self.issuer.kid, "private_jwk": sdjwt.private_jwk(self.issuer.key),
               "keys": [sdjwt.private_jwk(k) for k in self.issuer.keys.values()],
               "pseudonym_secret": self.issuer.secret.hex()}
        tmp = path.with_suffix(".json.tmp")
        write_private(tmp, json.dumps(doc, indent=1))
        tmp.replace(path)

    @staticmethod
    def _register_whitelist(chain: Chain, merchants: "MerchantDirectory") -> None:
        v = chain.voucher.functions
        rows = merchants.eligible_for_whitelist()
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            chain.transact(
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
                merchants.whitelist[m["shop_id"]] = m

    def _event(self, step: str, title: str, detail: str = "", tx: Optional[dict] = None) -> None:
        """/demo 시연 타임라인. 새 흐름(시민 앱·관리자 콘솔)은 여기에 쓰지 않는다 — /api/state 로 나가기 때문이다."""
        self.timeline.append({"step": step, "title": title, "detail": detail, "tx": tx, "at": _now()})

    @property
    def program_round(self) -> str:
        """사업 회차 — 가명 번호의 기간 자리. 지급은 회차에 한 번이라, 달을 넘긴 재발급도 같은 가명 번호가 되어 재연결된다."""
        return f"round:{self.valid_until}"

    # 1. 발급 ----------------------------------------------

    def issue(self) -> dict:
        """/demo: 내장 지갑 보유자 키로 데모 가구(김보호)의 증명을 발급한다."""
        with self.lock:
            out = self.issue_credential(subject=DEMO_SUBJECT, claims=dict(DEMO_CLAIMS),
                                        holder_jwk=sdjwt.public_jwk(self.wallet.holder_key), meta={"source": "demo"})
            cred = out["cred"]
            self.wallet.credentials.append(cred)
            self._event("issue", "서구청이 아동급식 지원 자격 증명을 발급",
                        "발급은 체인에 아무것도 기록하지 않습니다. 증명 원본은 시민 지갑에만 있습니다. 이름이나 개인정보는 기록되지 않습니다.")
            return {"credential": self._credential_view(cred), "onchain_writes": 1 if out["revoked_previous"] else 0,
                    "revoked_previous": out["revoked_previous"]}

    def issue_credential(self, *, subject: str, claims: dict, holder_jwk: dict, meta: Optional[dict] = None) -> dict:
        """가구(subject)의 증명을 holder_jwk 에 묶어 발급하고 발급대장에 적는다. `{cred, revoked_previous, revoked_all}`.

        1) 같은 가구의 유효 증명은 먼저 폐기한다 — 메모리 대장(issuer.active)과 체인(linked_previous) 둘 다 본다.
           서버를 다시 켜 메모리가 비어도 지원금에 연결된 이전 증명을 체인에서 찾아 멈춘다(설계 6.4, B4).
        2) 상태 인덱스는 대장·체인 폐기 비트와 겹치지 않게 뽑는다 — 두 가구가 같은 번호를 쓰면 한 번의 폐기가 둘을 멈춘다(T4).
        3) cnf.jwk 에는 정규형 공개키만 넣는다. 가명 번호는 이 함수가 사업 회차로 계산한다(claims 의 값은 덮어쓴다).
        meta: resident_id · request_id · approved_by · source(app | demo).
        """
        with self.lock:
            meta = dict(meta or {})
            source = meta.get("source") or "app"
            labels = GRANT_LABELS["demo" if source == "demo" else "app"]
            try:
                holder = sdjwt.public_jwk(sdjwt.jwk_to_public_key(holder_jwk))
            except (sdjwt.VerificationError, ValueError, KeyError, TypeError, AttributeError) as exc:
                raise DemoError("BAD_KEY", "P-256 공개키 형식이 아닙니다.") from exc
            reg = self.chain.registry.functions
            iid = self.issuer.issuer_id

            revoked_previous = None
            revoked_all = []   # 이번에 멈춘 이전 증명 전부(대장의 유효 증명과 체인에 연결된 증명이 다를 수 있다)
            stale = []
            if self.issuer.active.get(subject) is not None:
                stale.append(int(self.issuer.active[subject]))
            linked = self.linked_previous(subject)
            if linked and linked["status_idx"] not in stale:
                stale.append(linked["status_idx"])
            for prev in stale:
                if reg.isRevoked(iid, prev).call():
                    continue
                # 한 가구에 유효한 증명은 하나만: 재발급하면 이전 증명을 먼저 폐기한다
                done = self.revoke_index(prev, category="technical", public_reason="재발급으로 예전 증명을 멈췄습니다.",
                                         staff=meta.get("approved_by"), label=labels["revoke_previous"])
                revoked_all.append({"status_idx": prev, "tx": done["tx"]})
                revoked_previous = revoked_previous or revoked_all[-1]

            idx = secrets.randbelow(2**32)
            while idx in self.issuer.ledger or reg.isRevoked(iid, idx).call():
                idx = secrets.randbelow(2**32)   # 같은 번호를 두 가구가 쓰면 한 번의 폐기가 두 가구를 멈춘다(ch5 T4)
            chain_id = self.chain.w3.eth.chain_id
            selective = dict(claims)
            selective["program_pseudonym"] = self.issuer.pseudonym(subject, PROGRAM_ID, self.program_round)
            issued_at = _now()   # 발급자 JWT 의 iat — PyJWT 가 실제 시계로 미래 검사를 하므로 바꿔 끼운 벽시계를 쓰지 않는다
            lifetime = self.settings.program_days * 86400
            token = sdjwt.issue(
                issuer_key=self.issuer.key,
                issuer_kid=self.issuer.signing_kid,
                iss=self.issuer_iss,
                vct=VCT,
                selective_claims=selective,
                fixed_claims={"status": {"status_list": {"idx": idx, "uri": f"evm:{chain_id}:{self.chain.registry.address}#{self.issuer.kid}"}}},
                holder_jwk=holder,
                lifetime_seconds=lifetime,
                now=issued_at,
            )
            cred = {
                "id": f"cred-{idx:08x}",
                "sd_jwt": token,
                "status_idx": idx,
                "issuer_kid": self.issuer.kid,
                "issuer_name": self.issuer.name,
                "vct": VCT,
                "issued_at": issued_at,
                "expires_at": issued_at + lifetime,
            }
            self.issuer.ledger[idx] = {
                "issued_at": issued_at, "subject": subject, "period": self.program_round,
                "resident_id": meta.get("resident_id"), "request_id": meta.get("request_id"),
                "holder_thumbprint": sdjwt.jwk_thumbprint(holder).hex(),
                "key_thumbprint": "0x" + self.issuer.thumbprint.hex(),
                "approved_by": meta.get("approved_by"), "source": source,
                "revoked_at": None, "revoke_category": None, "public_reason": None, "internal_note": None,
                "revoked_by": None, "revoke_tx": None,
            }
            self.issuer.active[subject] = idx
            return {"cred": cred, "revoked_previous": revoked_previous, "revoked_all": revoked_all}

    @property
    def issuer_iss(self) -> str:
        """발급자 식별자(iss) — 증명의 iss 이자 키 소유 증명(openid4vci-proof+jwt)의 aud."""
        return f"https://{self.issuer.kid}.daegu.example/issuer"

    def pseudonym_of(self, subject: str) -> bytes:
        """이 가구의 이번 사업 회차 가명 번호(32바이트). 구청 비밀키로만 만들 수 있다."""
        return bytes.fromhex(self.issuer.pseudonym(subject, PROGRAM_ID, self.program_round)[2:])

    def linked_previous(self, subject: str) -> Optional[dict]:
        """이 가구의 지원금에 체인에서 연결된 증명: 가명 번호 → nullifierOwner → grantRef(owner).statusIndex → isRevoked.

        `{status_idx, revoked, balance}` — 주소는 돌려주지 않는다(서구청 화면에 수급자 주소를 내지 않는다, L4).
        """
        with self.lock:
            v = self.chain.voucher.functions
            owner = v.nullifierOwner(self.pseudonym_of(subject)).call()
            if int(owner, 16) == 0:
                return None
            ref = v.grantRef(owner).call()   # (issuerId, statusIndex, keyThumbprint, exists)
            if not ref[3]:
                return None
            idx = int(ref[1])
            return {"status_idx": idx, "revoked": bool(self.chain.registry.functions.isRevoked(ref[0], idx).call()),
                    "balance": int(v.balanceOf(owner).call())}

    def revoke_index(self, idx: int, *, category: str, public_reason: str, note: Optional[str] = None,
                     staff: Optional[str] = None, label: str = "증명 폐기(서구청)") -> dict:
        """체인 폐기 + 대장 표시(분류·대상자 사유·내부 메모·담당자). 분류가 eligibility 면 그 주민의 모의 판정을 '대상 아님'으로.

        대장에 없는 번호(서버 재시작 뒤)도 체인에서는 폐기한다. `{status_idx, tx, assessment_changed}`.
        """
        with self.lock:
            from .services import residents

            idx = int(idx)
            tx = self._tx(label, self.chain.registry.functions.revoke(self.issuer.issuer_id, idx), "issuer")
            entry = self.issuer.ledger.get(idx)
            changed = False
            if entry is not None:
                entry.update(revoked_at=_wall(), revoke_category=category, public_reason=public_reason,
                             internal_note=note, revoked_by=staff, revoke_tx=tx["hash"])
                if category == "eligibility" and entry.get("resident_id"):
                    # 실제로 판정이 바뀌었을 때만 True — API 가 "바뀌었다"고 답하고 판정은 그대로인 일이 없게(공개 시연 가구 포함)
                    changed = residents.mark_ineligible(entry["resident_id"], public_reason)
            return {"status_idx": idx, "tx": tx, "assessment_changed": changed}

    # 2. 제시 · 검증 · 지급 ----------------------------------

    def enroll(self, disclose: list) -> dict:
        """/demo: 내장 지갑이 고른 항목을 제시하고, 통과하면 내장 지갑 주소로 지급(또는 재연결)한다."""
        with self.lock:
            cred = self.wallet.current()
            self.last_disclose = list(disclose)
            nonce = self.operator.new_nonce(self.wallet.address, "demo")
            presentation = sdjwt.present(cred["sd_jwt"], disclose=set(disclose), holder_key=self.wallet.holder_key,
                                         aud=PROGRAM_AUD, nonce=nonce)
            result = self._verify(presentation, nonce)
            out = {"verification": result, "presentation_bytes": len(presentation)}
            if not result["ok"]:
                self._event("enroll", "집행기관이 신청을 거절", result["error"]["message"])
                return out

            g = self.grant_for(self.wallet.address, result, source="demo")
            if g["result"] == "granted":
                amount, kids, tx = g["amount"], g["children"], g["tx"]
                self.operator.enrollments[g["nullifier"][2:]] = {"beneficiary": self.wallet.address, "amount": amount, "at": _now()}
                out["grant"] = {"amount": amount, "children": kids, "tx": tx}
                self._event("grant", f"지원금 {amount:,}원(아동 {kids}명)이 목적성 토큰으로 지갑에 들어옴",
                            "집행기관은 이름도 소득도 모른 채, 증명이 유효하다는 사실만 확인했습니다. 체인에는 가명 주소와 금액만 남고, 이름이나 개인정보는 기록되지 않습니다.", tx)
            elif g["result"] == "already_granted":
                out["grant"] = {"skipped": True, "message": "이 가구는 이번 기간 지원금을 이미 받았습니다."}
            elif g["result"] == "rebound":
                out["grant"] = {"rebound": True, "tx": g["tx"],
                                "message": "같은 가구의 재발급 증명입니다. 추가 지급 없이 남은 지원금을 새 증명에 연결했습니다."}
                self._event("rebind", "재발급된 증명에 기존 지원금을 연결", "가명 번호가 같아 새 돈은 발행되지 않았습니다.", g["tx"])
            else:   # 보류·주소 사용 중 — 내장 지갑은 재발급 때 이전 증명을 먼저 폐기하므로 보통 생기지 않는다
                raise DemoError(g["error"]["code"], g["error"]["message"])
            out["balance"] = self.balance()
            return out

    def reverify(self) -> dict:
        with self.lock:
            cred = self.wallet.current()
            disclose = self.last_disclose or list(REQUIRED)
            nonce = self.operator.new_nonce(self.wallet.address, "demo")
            presentation = sdjwt.present(cred["sd_jwt"], disclose=set(disclose), holder_key=self.wallet.holder_key,
                                         aud=PROGRAM_AUD, nonce=nonce)
            result = self._verify(presentation, nonce)
            self._event("reverify", "같은 증명으로 다시 검증", "통과" if result["ok"] else result["error"]["message"])
            return {"verification": result}

    def _verify(self, presentation: str, nonce: str, *, record_last: bool = True) -> dict:
        """6단계 검증. record_last=False(시민 앱)면 결과를 operator.last_verification 에 남기지 않는다 —
        그 값은 인증 없는 /api/state 로 나가고, 가명 번호 전체·아동 수가 들어 있다(결정 기록 D9)."""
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
                reg = self.chain.registry.functions
                # 발급기관 정지와 키 폐기를 나눠 알린다 — isTrustedKey 는 active 를 함께 보므로 정지면 늘 false 다
                if not reg.isActiveIssuer(issuer_id).call():
                    raise sdjwt.VerificationError("ISSUER_INACTIVE", "대구시가 이 발급기관을 신뢰 목록에서 정지했습니다.")
                thumb = sdjwt.jwk_thumbprint(jwk)
                if not reg.isTrustedKey(issuer_id, thumb).call():
                    raise sdjwt.VerificationError("UNTRUSTED_ISSUER", "이 증명에 서명한 키는 온체인 신뢰 목록에서 폐기됐습니다.")
                used_key["thumbprint"] = thumb
                return jwk

            vp = sdjwt.verify(presentation, resolve_issuer_jwk=resolve, aud=PROGRAM_AUD, nonce=nonce,
                              kb_leeway=int(self.settings.kb_leeway_seconds))
            for k in ("trust", "signature", "disclosures", "holder"):
                steps[k]["state"] = "ok"
            disclosed = vp.disclosed

            try:
                idx = int(vp.status["status_list"]["idx"])
            except (TypeError, KeyError, ValueError) as exc:
                raise sdjwt.VerificationError("MALFORMED", "증명에 상태 번호가 없습니다.") from exc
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
                "status_idx": idx,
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
        if record_last:
            self.operator.last_verification = result
        return result

    def grant_for(self, address: str, verified: dict, *, source: str = "app") -> dict:
        """검증을 통과한 제시(_verify 의 ok 결과)로 address 에 지급하거나 남은 지원금을 다시 연결한다.

        - 가명 번호 주인이 없을 때만 grant. 그런데 이 주소가 이미 다른 가구의 지급에 연결돼 있으면 거절한다 —
          grant 가 grantRef 를 덮어쓰면 그 가구의 폐기가 우회된다(주소 하나에 가구 하나, 결정 기록 D6).
        - 주인이 이 주소이고 같은 증명이면 이미 받음.
        - 그 밖에는 체인에 남은 이전 근거 증명이 폐기됐을 때만 rebind 한다(아니면 보류 — B4 의 앱 계층 대응, 6.4).
        체인 거절(ProgramEnded 등)은 DemoError 로 올린다. 결과는 `{ok, result, …}` 이고 timeline 에는 쓰지 않는다.
        """
        with self.lock:
            labels = GRANT_LABELS["demo" if source == "demo" else "app"]
            v = self.chain.voucher.functions
            reg = self.chain.registry.functions
            address = Web3.to_checksum_address(address)
            idx = int(verified["status_idx"])
            pseudo = verified["disclosed"]["program_pseudonym"]
            nullifier = bytes.fromhex(pseudo[2:])
            kids = int(verified["disclosed"]["eligible_children"])
            key_thumb = bytes.fromhex(verified["issuer_key_thumbprint"][2:])
            amount = self.settings.monthly_amount * kids  # 급식 지원은 아동 1인 기준
            owner = v.nullifierOwner(nullifier).call()
            base = {"children": kids, "nullifier": pseudo, "status_idx": idx}
            if int(owner, 16) == 0:
                if v.grantRef(address).call()[3]:
                    return {**base, "ok": False, "result": "rejected",
                            "error": {"code": "BeneficiaryInUse", "message": "이 지갑 주소는 이미 다른 지원금에 연결돼 있습니다."}}
                tx = self._tx(labels["grant"], v.grant(address, amount, self.issuer.issuer_id, idx, nullifier, key_thumb), "operator")
                self.operator.children[address] = kids
                return {**base, "ok": True, "result": "granted", "amount": amount, "tx": tx}
            ref = v.grantRef(owner).call()
            if owner == address and int(ref[1]) == idx:
                return {**base, "ok": True, "result": "already_granted", "amount": 0}
            prev = int(ref[1])
            if not reg.isRevoked(ref[0], prev).call():
                return {**base, "ok": False, "result": "held", "previous_status_idx": prev,
                        "error": {"code": "PREVIOUS_NOT_REVOKED",
                                  "message": f"이전 증명 #{prev} 이 아직 폐기되지 않아 지원금을 옮길 수 없습니다. "
                                             f"서구청 창구에 예전 증명 #{prev} 폐기를 요청해 주세요."}}
            moved = int(v.balanceOf(owner).call()) if owner != address else 0
            tx = self._tx(labels["rebind"], v.rebind(nullifier, address, idx, key_thumb), "operator")
            self.operator.children[address] = kids
            return {**base, "ok": True, "result": "rebound", "amount": 0, "moved": moved, "tx": tx}

    @staticmethod
    def _verifier_view(disclosed: dict, hidden: Optional[int], extra: list) -> dict:
        return {
            "received": [{"claim": k, "label": CLAIM_LABELS.get(k, k), "value": v} for k, v in disclosed.items()],
            "hidden_count": hidden,
            "over_disclosed": [CLAIM_LABELS.get(k, k) for k in extra],
        }

    # 3. 결제 ----------------------------------------------

    def pay(self, shop_id: str, amount: int) -> dict:
        """/demo: 서버가 내장 지갑 결제 키로 서명하고 submit_payment 로 대납 제출한다."""
        with self.lock:
            merchant = self.merchants.find(shop_id)
            addr = MerchantDirectory.address(shop_id)
            deadline = self.now() + 600  # 로컬 EVM 시각을 옮긴 뒤에도 유효시간이 아니라 사업 종료가 사유로 뜨게
            receipt_ref = keccak(text=f"{shop_id}:{secrets.token_hex(8)}")
            typed = self.chain.payment_typed_data(self.wallet.address, addr, amount, deadline, receipt_ref)
            v, r, s = sign_payment(self.wallet.account.key, typed)
            pos_log = self.merchants.pos.setdefault(shop_id, [])
            try:
                tx = self.submit_payment(beneficiary=self.wallet.address, shop_id=shop_id, amount=amount, deadline=deadline,
                                         receipt_ref=receipt_ref, v=v, r=r, s=s, label=f"결제 {amount:,}원 — {merchant['name']}")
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

    def submit_payment(self, *, beneficiary: str, shop_id: str, amount: int, deadline: int, receipt_ref: bytes,
                       v: int, r: bytes, s: bytes, label: Optional[str] = None) -> dict:
        """수급자가 서명한 결제 의사를 집행기관 계정으로 대납 제출한다(payWithSig). 거절은 DemoError(체인 코드).

        서명은 받기만 한다 — 시민 앱의 결제 키는 브라우저에 있다. 라벨에 수급자 정보를 넣지 않는다.
        """
        with self.lock:
            fn = self.chain.voucher.functions.payWithSig(
                Web3.to_checksum_address(beneficiary), MerchantDirectory.address(shop_id), int(amount), int(deadline),
                receipt_ref, int(v), r, s)
            return self._tx(label or f"결제 {int(amount):,}원(시민 앱)", fn, "operator")

    # 서명키 관리 ----------------------------------------------

    def rotate_issuer_key(self, compromised: bool, *, timeline: bool = True) -> dict:
        """정기 교체(compromised=False)는 이전 키로 발급한 증명을 유지하고, 유출 대응(True)은 무효로 만든다.

        timeline=False: 관리자 콘솔에서 부를 때 — 새 흐름은 /demo 타임라인에 쓰지 않는다.
        """
        with self.lock:
            old = self.issuer.thumbprint
            candidate = sdjwt.generate_key()
            new = sdjwt.jwk_thumbprint(sdjwt.public_jwk(candidate))
            label = "서구청 서명키 유출 대응 교체 (이전 키 폐기)" if compromised else "서구청 서명키 정기 교체"
            tx = self._tx(label, self.chain.registry.functions.rotateKey(self.issuer.issuer_id, new, compromised), "issuer")
            self.issuer.key = candidate            # 온체인 교체가 성공한 뒤에만 발급 키를 바꾼다
            self.issuer.keys[new.hex()] = candidate
            self._persist_issuer()
            if timeline:
                self._event("rotate", label)
            return {"old": "0x" + old.hex(), "new": "0x" + new.hex(), "old_retired": compromised, "tx": tx}

    def retire_issuer_key(self, thumbprint_hex: str) -> dict:
        with self.lock:
            thumb = bytes.fromhex(thumbprint_hex.removeprefix("0x"))
            if thumb.hex() not in self.issuer.keys:
                raise DemoError("NO_KEY", "서구청이 쓴 적 없는 키입니다.")
            tx = self._tx("서구청 과거 서명키 폐기", self.chain.registry.functions.retireKey(self.issuer.issuer_id, thumb), "issuer")
            self._persist_issuer()
            return {"retired": "0x" + thumb.hex(), "tx": tx}

    # 7. AI 부정사용 탐지 --------------------------------------

    def monitor_simulate(self, seed: int = 7, *, timeline: bool = True) -> dict:
        """가상의 모의 가맹점 120곳과 한 달치 모의 거래를 만든다. 실존 가맹점에는 의심 딱지를 붙이지 않는다.

        REAL_PAYMENTS_CSV 가 설정돼 있으면 모의 거래 대신 실제 결제 파일(app/realdata.py)을 한 번 적재한다.
        """
        with self.lock:
            if self._real_configured():
                return self._load_real_payments(timeline=timeline)
            self.sim_registered = 0
            if self.sim and self.sim["seed"] == seed:
                return self._sim_summary()
            end = _now()
            payments, truth, merchants, children, _labels = fraud.simulate_month(
                seed=seed, max_per_payment=self.settings.max_per_payment,
                monthly_amount=self.settings.monthly_amount, window_end=end)
            new = self._unregistered_sim(merchants)
            self.sim_registered = len(new)
            for i in range(0, len(new), 100):
                self._register_sim(new[i:i + 100], i)
            for m in merchants:
                self.merchants.extra[m["shop_id"]] = m
            self.sim = {"seed": seed, "window_end": end, "payments": payments, "truth": truth, "children": children, "real": None}
            self.monitor_report = None
            if timeline:
                self._event("simulate", f"모의 거래 {len(payments):,}건 생성 (가맹점 {len(merchants)}곳, 30일)")
            return self._sim_summary()

    def _unregistered_sim(self, merchants: list) -> list:
        """아직 체인에 올리지 않은 모의 가맹점(잠금 안에서 부른다). 체인에 이미 활성인 곳은 건너뛴다 — rpc 모드에서 서버를
        켤 때마다 120곳(약 0.23 POL)을 다시 등록하던 문제."""
        v = self.chain.voucher.functions
        return [m for m in merchants if m["shop_id"] not in self.merchants.extra
                and not v.merchants(MerchantDirectory.address(m["shop_id"])).call()[0]]

    def _register_sim(self, chunk: list, start: int) -> None:
        v = self.chain.voucher.functions
        self._tx(f"모의 가맹점 화이트리스트 등록 ({start + 1}–{start + len(chunk)}, 부정사용 탐지 시연용)", v.setMerchants(
            [MerchantDirectory.address(m["shop_id"]) for m in chunk],
            [to_bytes32(f"sim:{m['shop_id']}") for m in chunk],
            [to_bytes32(m["type"]) for m in chunk], True), "operator")

    def monitor_prepare(self, seed: int = 7, chunk: int = SIM_REGISTER_CHUNK) -> int:
        """monitor_simulate 와 같은 결과를 잠금을 짧게 여러 번 잡아 만든다(관리자 콘솔의 결제 분석 — services/oversight.scan).

        공개 시연 서버(0.1 CPU)에서 모의 가맹점 120곳 등록을 한 트랜잭션으로 하면 잠금을 수십 초 잡아 모든 방문자가 멈춘다.
        모의 거래 생성은 잠금 밖에서, 체인 등록은 chunk 곳씩 나눠 그사이 다른 요청이 잠금을 얻게 한다. 체인에 새로 등록한 수.
        그사이 세계가 초기화되면 409 SCAN_STALE(다시 누르면 된다).
        """
        with self.lock:
            if self._real_configured() or (self.sim and self.sim["seed"] == seed):
                self.monitor_simulate(seed, timeline=False)   # 실데이터 적재(한 번) 또는 이미 만든 모의 거래
                return int(self.sim_registered)
            chain = self.chain
        end = _now()
        payments, truth, merchants, children, _labels = fraud.simulate_month(
            seed=seed, max_per_payment=self.settings.max_per_payment, monthly_amount=self.settings.monthly_amount, window_end=end)
        registered = 0
        for i in range(0, len(merchants), chunk):
            with self.lock:
                if self.chain is not chain:
                    raise DemoError("SCAN_STALE", SCAN_STALE_MESSAGE, 409)
                new = self._unregistered_sim(merchants[i:i + chunk])
                if new:
                    self._register_sim(new, i)
                    registered += len(new)
                for m in merchants[i:i + chunk]:
                    self.merchants.extra[m["shop_id"]] = m
            time.sleep(0.001)   # 기다리던 요청이 잠금을 얻을 틈
        with self.lock:
            if self.chain is not chain:
                raise DemoError("SCAN_STALE", SCAN_STALE_MESSAGE, 409)
            if not (self.sim and self.sim["seed"] == seed):   # 동시에 누른 다른 분석이 먼저 만들었으면 그것을 쓴다
                self.sim = {"seed": seed, "window_end": end, "payments": payments, "truth": truth, "children": children,
                            "real": None}
                self.monitor_report = None
            self.sim_registered = registered
            return registered

    # 실데이터 ------------------------------------------------

    def _real_configured(self) -> bool:
        return bool((self.settings.real_payments_csv or "").strip())

    def _load_real_payments(self, *, timeline: bool = True) -> dict:
        """실제 결제 파일을 한 번만 적재하고, 그 가맹점을 실데이터 표시와 함께 화이트리스트에 올린다. 정답지는 없다."""
        if self.sim and self.sim.get("real"):
            return self._sim_summary()
        s = self.settings
        csv_path = Path(s.real_payments_csv.strip())
        if not csv_path.is_absolute():
            csv_path = ROOT / csv_path
        map_path = (s.real_payments_map or "").strip() or None
        if map_path and not Path(map_path).is_absolute():
            map_path = str(ROOT / map_path)
        try:
            ds = realdata.load_payments(csv_path, map_path, pseudonym_key=_pseudonym_key(s.real_pseudonym_key))
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise DemoError("REAL_DATA", f"실데이터를 읽지 못했습니다 ({csv_path.name}): {exc} — "
                                         "REAL_PAYMENTS_CSV · REAL_PAYMENTS_MAP 경로와 매핑(docs/REALDATA.md)을 확인해 주세요.") from exc
        if not ds.payments:
            raise DemoError("REAL_DATA", f"실데이터에 쓸 수 있는 결제가 없습니다 ({csv_path.name}). 버린 행: {ds.report['dropped']}")
        new = [m for sid, m in ds.merchants.items() if sid not in self.merchants.extra]
        v = self.chain.voucher.functions
        for i in range(0, len(new), 100):
            chunk = new[i:i + 100]
            self._tx(f"실데이터 가맹점 화이트리스트 등록 ({i + 1}–{i + len(chunk)}, 부정사용 탐지용)", v.setMerchants(
                [MerchantDirectory.address(m["shop_id"]) for m in chunk],
                [to_bytes32(m["shop_id"]) for m in chunk],          # shop_id 에 이미 "real:" 접두어가 붙어 있다
                [to_bytes32(m["type"]) for m in chunk], True), "operator")
        for sid, m in ds.merchants.items():   # 화면이 공공데이터 가맹점과 같은 키를 기대한다
            self.merchants.extra[sid] = {**m, "road_address": m.get("road_address") or "", "categories": [], "business_state": "계속"}
        self.sim = {"seed": 0, "window_end": realdata.window_end(ds), "payments": ds.payments, "truth": {},
                    "children": ds.children, "real": ds.report}
        self.monitor_report = None
        rng = ds.report["date_range"]
        self.sim_registered = len(new)
        if timeline:
            self._event("simulate", f"실데이터 결제 {len(ds.payments):,}건 적재 (가맹점 {len(ds.merchants)}곳, {rng[0][:10]} ~ {rng[1][:10]})",
                        "합성 거래가 아닌 실제 결제 파일입니다. 심어 둔 정답지는 없습니다.")
        return self._sim_summary()

    def _sim_summary(self) -> dict:
        real = self.sim.get("real")
        out = {"seed": self.sim["seed"], "payments": len(self.sim["payments"]), "real": bool(real),
               "merchants": sum(1 for m in self.merchants.extra.values() if m.get("real" if real else "simulated"))}
        if real:
            out.update({k: real.get(k) for k in ("source_file", "rows_in", "rows_out", "date_range", "dropped",
                                                  "children_known", "pseudonym_key_source", "pseudonym_note", "guess")})
        return out

    def _onchain_payments(self) -> list:
        """체인의 Paid 이벤트를 읽어 탐지 입력으로 바꾼다. 수급자는 같은 트랜잭션의 소각 Transfer에서 가명 주소만 얻는다.

        배포 블록부터 LOG_BATCH 블록씩 나눠 읽는다(공개 RPC 의 범위 제한).
        """
        v = self.chain.voucher
        shop_by_addr = {MerchantDirectory.address(sid): sid
                        for sid in [*self.merchants.whitelist, *self.merchants.extra, OUTSIDE_MERCHANT["shop_id"]]}
        transfers = self._get_logs_batched(v, "Transfer")
        benef = {t["transactionHash"]: t["args"]["from"] for t in transfers if int(t["args"]["to"], 16) == 0}
        ts_cache: dict = {}
        out = []
        for ev in self._get_logs_batched(v, "Paid"):
            bn = ev["blockNumber"]
            if bn not in ts_cache:
                ts_cache[bn] = self.chain.w3.eth.get_block(bn).timestamp
            out.append(fraud.Payment(tx="0x" + bytes(ev["transactionHash"]).hex(), beneficiary=benef.get(ev["transactionHash"], "?"),
                                     shop_id=shop_by_addr.get(ev["args"]["merchant"], ev["args"]["merchant"]),
                                     amount=int(ev["args"]["amount"]), ts=int(ts_cache[bn]), source="onchain"))
        return out

    def _get_logs_batched(self, contract, event_name: str, batch: int = LOG_BATCH, from_block: Optional[int] = None) -> list:
        """from_block(기본 deploy_block)부터 최신 블록까지 batch 크기로 나눠 이벤트를 읽는다. 노드가 범위 제한으로 거부하면 절반씩 줄인다."""
        w3 = self.chain.w3
        abi = next(i for i in contract.abi if i.get("type") == "event" and i["name"] == event_name)
        topic = "0x" + event_abi_to_log_topic(abi).hex()
        event = contract.events[event_name]()
        latest = int(w3.eth.block_number)
        out = []
        start = int(self.deploy_block if from_block is None else from_block)
        while start <= latest:
            end = min(start + batch - 1, latest)
            out += self._get_logs_range(w3, contract.address, topic, start, end)
            start = end + 1
        return [event.process_log(raw) for raw in out]

    def _get_logs_range(self, w3, address: str, topic: str, start: int, end: int) -> list:
        params = {"address": address, "topics": [topic], "fromBlock": start, "toBlock": end}
        try:
            return list(w3.eth.get_logs(params))
        except Exception as exc:
            text = str(exc).lower()
            if end <= start or not any(h in text for h in _RANGE_ERROR_HINTS) or any(h in text for h in _NOT_RANGE_HINTS):
                raise
            mid = (start + end) // 2
            log.info("get_logs 범위 %d–%d 거부 → 절반으로 나눠 다시 읽음", start, end)
            return self._get_logs_range(w3, address, topic, start, mid) + self._get_logs_range(w3, address, topic, mid + 1, end)

    def monitor_scan(self, *, timeline: bool = True) -> dict:
        with self.lock:
            if not self.sim:
                self.monitor_simulate(timeline=timeline)
            job = self.monitor_job()
            return self.monitor_finish(job, self.monitor_run(job), timeline=timeline)

    def monitor_job(self) -> dict:
        """탐지 입력의 사본(잠금 안에서 부른다, 모의 거래가 있어야 한다). 무거운 계산(monitor_run)은 잠금 밖에서 할 수 있다."""
        sim = self.sim
        return {"sim": sim, "payments": list(sim["payments"]) + self._onchain_payments(),
                "directory": {**self.merchants.whitelist, **self.merchants.extra, OUTSIDE_MERCHANT["shop_id"]: OUTSIDE_MERCHANT},
                "children": {**sim["children"], **self.operator.children},
                "window_end": sim["window_end"] if sim.get("real") else max(sim["window_end"], _now()),
                "max_per_payment": self.settings.max_per_payment}

    @staticmethod
    def monitor_run(job: dict) -> dict:
        """Isolation Forest 탐지와 정답지 대조. 세계를 건드리지 않으므로 잠금 없이 돈다(공개 시연에서 다른 방문자를 세우지 않게)."""
        sim, directory = job["sim"], job["directory"]
        report = fraud.detect(job["payments"], directory, max_per_payment=job["max_per_payment"],
                              window_end=job["window_end"], seed=sim["seed"], children=job["children"] or None)
        for r in report["rows"]:
            r["real"] = bool(directory.get(r["shop_id"], {}).get("real"))
        if sim["truth"]:   # 합성 거래에만 정답지가 있다. 실데이터에는 심어 둔 패턴이 없으므로 평가하지 않는다
            ev = fraud.evaluate(report, sim["truth"])
            patterns = {**fraud.FRAUD_PATTERNS, **fraud.BENIGN_EDGE}
            rows = {r["shop_id"]: r for r in report["rows"]}
            report["answer_key"] = [
                {"shop_id": sid, "name": directory[sid]["name"], "pattern": role, "description": patterns[role],
                 "fraud": role in fraud.FRAUD_PATTERNS, "detected_level": rows[sid]["level"] if sid in rows else "데이터 부족"}
                for sid, role in sim["truth"].items()
            ]
            report["evaluation"] = ev
            report["source"] = "simulated"
        else:
            report["source"] = "real"
            report["real"] = {k: sim["real"].get(k) for k in ("source_file", "rows_in", "rows_out", "date_range", "dropped")}
        report["scanned_at"] = _now()
        return report

    def monitor_finish(self, job: dict, report: dict, *, timeline: bool = True) -> dict:
        """계산한 결과를 싣는다(잠금 안). 계산하는 사이 세계가 초기화됐거나 모의 거래가 바뀌었으면 409 SCAN_STALE."""
        if self.sim is not job["sim"]:
            raise DemoError("SCAN_STALE", SCAN_STALE_MESSAGE, 409)
        self.monitor_report = report
        n = report["counts"]
        if timeline:
            self._event("scan", "AI가 30일 결제 패턴을 분석",
                        f"정지 권고 {n.get('정지 권고', 0)} · 확인 필요 {n.get('확인 필요', 0)} — 온체인 조치는 담당자가 결정합니다.")
        return report

    def set_merchant_suspended(self, shop_id: str, suspended: bool, note: str = "", staff: Optional[str] = None,
                               *, timeline: bool = True) -> dict:
        """담당자가 AI 권고를 확인한 뒤 누른다. AI가 스스로 호출하지 않는다.

        해제는 서구 화이트리스트와 시연 중 등록한 모의·실데이터 가맹점만 받는다 — 시 전체 목록에서 찾으면
        달서구 가맹점을 "해제"해 화이트리스트 밖 가게가 체인에서 결제 가능해진다(설계 4.1).
        """
        with self.lock:
            m = self.merchants.find(shop_id)
            if m.get("demo"):
                raise DemoError("NO_MERCHANT", "화이트리스트 밖 업소는 정지할 대상이 아닙니다.")
            if not suspended and shop_id not in self.merchants.whitelist and shop_id not in self.merchants.extra:
                raise DemoError("NO_MERCHANT", "서구 화이트리스트에 없는 가맹점은 정지를 풀 수 없습니다.")
            if m.get("real"):
                ref = shop_id                                   # 실데이터 shop_id 는 "real:" 접두어를 이미 갖는다
            else:
                ref = f"{'sim' if m.get('simulated') else 'mealcard'}:{shop_id}"
            label = f"{'가맹점 이용 정지' if suspended else '가맹점 정지 해제'} — {m['name']}"
            tx = self._tx(label, self.chain.voucher.functions.setMerchant(
                MerchantDirectory.address(shop_id), to_bytes32(ref), to_bytes32(m["type"]), not suspended), "operator")
            if suspended:
                row = next((r for r in (self.monitor_report or {}).get("rows", []) if r["shop_id"] == shop_id), None)
                self.merchants.suspended[shop_id] = {"at": _now(), "tx": tx["hash"], "level": row["level"] if row else None,
                                                     "reasons": [r["label"] for r in row["reasons"]] if row else [], "note": note,
                                                     "staff": staff}
            else:
                self.merchants.suspended.pop(shop_id, None)
            if timeline:
                self._event("suspend" if suspended else "restore", label, "담당자 확인 후 온체인에 반영했습니다.", tx)
            return {"shop_id": shop_id, "suspended": suspended, "tx": tx,
                    "active_onchain": self.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0]}

    # 4. 폐기 ----------------------------------------------

    def revoke(self) -> dict:
        """/demo: 내장 지갑의 현재 증명을 자격 사유로 폐기한다."""
        with self.lock:
            cred = self.wallet.current()
            done = self.revoke_index(cred["status_idx"], category="eligibility", public_reason="가구 상황 변경(시연)",
                                     label="서구청이 자격 증명을 폐기")
            self._event("revoke", "가구 상황이 바뀌어 서구청이 증명을 폐기",
                        "체인에는 폐기 비트 하나만 켜집니다. 이름이나 개인정보는 기록되지 않습니다.", done["tx"])
            return {"tx": done["tx"]}

    def set_issuer_active(self, kid: str, active: bool) -> dict:
        """대구시(governor)가 발급기관을 신뢰 목록에서 정지하거나 재개한다(setIssuerActive).

        정지하면 isTrustedKey 가 false 가 되어 그 기관 증명으로 하는 지원 신청·결제가 모두 멈추고, 그 기관의 폐기도 막힌다.
        """
        with self.lock:
            label = "발급기관 정지 해제(대구시)" if active else "발급기관 정지(대구시)"
            tx = self._tx(label, self.chain.registry.functions.setIssuerActive(to_bytes32(kid), bool(active)), "governor")
            return {"kid": kid, "active": bool(active), "tx": tx}

    # 5. 사업 종료 · 잔액 소각 ------------------------------------

    def end_program(self) -> dict:
        """사업 기간 종료 시연. 로컬 EVM의 시각을 종료일 뒤로 옮긴 뒤 burnExpired 로 미사용 잔액을 소각(반납)한다.

        burnExpired 는 권한 검사가 없어 누구나(keeper) 호출할 수 있다 — 그래서 "자동" 소각이다.
        테스트넷에서는 시각을 옮길 수 없으므로 종료일이 실제로 지난 뒤 같은 함수를 호출하면 된다.
        """
        with self.lock:
            self.advance_to_end()
            out = self.burn_expired()
            self._event("end", f"사업 기간 종료 — 미사용 잔액 {out['burned']:,}원 자동 소각(반납)",
                        "종료일이 지나면 결제가 막히고, 남은 잔액은 누구나 소각을 실행할 수 있습니다. 가맹점 정산 대기액은 그대로 남습니다.", out["tx"])
            return {"burned": out["burned"], "balance": self.balance(), "tx": out["tx"], "ended": True,
                    "expired_total": out["expired_total"]}

    def advance_to_end(self) -> dict:
        """로컬 EVM 의 시각을 사업 종료일 뒤로 옮긴다(되돌릴 수 없다 — 이 서버의 모든 화면이 종료 상태가 된다)."""
        with self.lock:
            if self.settings.chain_mode != "local":
                raise DemoError("NOT_LOCAL", "테스트넷에서는 체인 시각을 옮길 수 없습니다. 사업 종료일 이후 burnExpired 를 호출하면 같은 동작을 합니다.")
            tester = self.chain.w3.provider.ethereum_tester
            target = max(self.valid_until + 1, self.now() + 1)
            tester.time_travel(target)
            tester.mine_blocks(1)
            if getattr(self, "index", None) is not None:
                self.index.invalidate()
            now = self.now()
            return {"chain_now": now, "ended": now > self.valid_until}

    def beneficiaries(self) -> list:
        """체인의 Granted·Rebound 로 모은 수급 주소(한 번이라도 지원금을 받은 주소). 소각 대상의 근거."""
        return self.index.beneficiaries()

    def burn_expired(self) -> dict:
        """burnExpired(모든 수급 주소). 소각액은 그 트랜잭션의 Expired 합이다(잔액 0 인 주소는 컨트랙트가 건너뛴다)."""
        with self.lock:
            tx = self._tx("사업 기간 종료 — 미사용 잔액 자동 소각 (반납)",
                          self.chain.voucher.functions.burnExpired(self.beneficiaries()), "operator")
            burned = [e for e in tx["events"] if e["event"] == "Expired"]
            return {"burned": sum(int(e["args"]["amount"]) for e in burned), "addresses": len(burned),
                    "expired_total": int(self.chain.voucher.functions.expiredTotal().call()), "tx": tx}

    def settle(self, shop_id: str) -> dict:
        """가맹점 정산 대기액을 정산 처리(settle) — 원화 이체는 모의다(비목표 N7). `{shop_id, amount, tx}`."""
        with self.lock:
            addr = MerchantDirectory.address(shop_id)
            tx = self._tx("가맹점 정산(iM뱅크)", self.chain.voucher.functions.settle(addr), "operator")
            amount = sum(int(e["args"]["amount"]) for e in tx["events"] if e["event"] == "Settled")
            return {"shop_id": shop_id, "amount": amount, "tx": tx}

    # 조회 ---------------------------------------------------

    def now(self) -> int:
        """컨트랙트가 보는 시각(체인 시계). 로컬 EVM은 시연을 위해 시각을 옮길 수 있어 최신 블록 시각을 따른다.

        결제 deadline·결제 요청 만료·사업 종료 판단처럼 체인과 비교하는 일에만 쓴다. KB-JWT·요청 번호의 시각은 벽시계다(4.5).
        """
        if self.settings.chain_mode != "local":
            return _now()
        return max(_now(), int(self.chain.w3.eth.get_block("latest").timestamp))

    def _chain_now(self) -> int:
        return self.now()

    def balance_of(self, address: str) -> int:
        """쓸 수 있는 잔액(spendableBalanceOf) — 사업 종료 뒤에는 소각 전이라도 0."""
        return int(self.chain.voucher.functions.spendableBalanceOf(Web3.to_checksum_address(address)).call())

    def ledger_balance_of(self, address: str) -> int:
        """장부 잔액(balanceOf) — 종료 뒤 소각되기 전까지 남아 있는 금액."""
        return int(self.chain.voucher.functions.balanceOf(Web3.to_checksum_address(address)).call())

    def spend_block(self, address: str) -> Optional[str]:
        """이 주소의 지원금이 지금 결제되지 않는 이유(체인 기준). 없으면 None.

        ProgramEnded · MovedAway(이 주소에서 나간 Rebound 가 있고 지금 연결이 없음) · IssuerInactive · CredentialRevoked ·
        UntrustedIssuerKey. 결제 거절 순서와 같게 사업 종료를 먼저 본다.
        """
        with self.lock:
            address = Web3.to_checksum_address(address)
            if self.now() > self.valid_until:
                return "ProgramEnded"
            ref = self.chain.voucher.functions.grantRef(address).call()
            if not ref[3]:
                return "MovedAway" if self.index.moved_away(address) else None
            reg = self.chain.registry.functions
            if not reg.isActiveIssuer(ref[0]).call():
                return "IssuerInactive"
            if reg.isRevoked(ref[0], ref[1]).call():
                return "CredentialRevoked"
            if not reg.isTrustedKey(ref[0], ref[2]).call():
                return "UntrustedIssuerKey"
            return None

    def balance(self) -> int:
        """/demo 내장 지갑의 쓸 수 있는 잔액 — 사업 종료 뒤에는 소각 전이라도 0."""
        return self.balance_of(self.wallet.address)

    def ledger_balance(self) -> int:
        """/demo 내장 지갑의 장부 잔액(balanceOf)."""
        return self.ledger_balance_of(self.wallet.address)

    def _network_name(self) -> str:
        if self.settings.chain_mode == "local":
            return "로컬 EVM"
        return profile_for_settings(self.settings)["name"]

    def _tx(self, label: str, fn, role: str) -> dict:
        try:
            res = self.chain.transact(label, fn, role)
        except ChainError as exc:
            raise DemoError(exc.code, exc.message) from exc
        finally:
            if getattr(self, "index", None) is not None:
                self.index.invalidate()   # 우리가 쓴 기록은 rpc 의 5초 간격을 기다리지 않고 다음 조회에 보이게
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
        view = {"simulation": self._sim_summary(), "report": None, "real": bool(self.sim.get("real"))}
        if r:
            flagged = [x for x in r["rows"] if x["level"] != "정상"]
            view["report"] = {k: r[k] for k in ("model", "inputs", "payments", "payments_by_source", "merchants_scored",
                                                 "merchants_insufficient", "counts", "scanned_at", "source") if k in r}
            if "answer_key" in r:
                view["report"]["answer_key"] = r["answer_key"]
            if "real" in r:
                view["report"]["real"] = r["real"]
            view["report"]["flagged"] = flagged[:12]
        return view

    def state(self) -> dict:
        with self.lock:
            c = self.chain
            shown = [m for m in self.merchants.whitelist.values() if m["type"] == "일반음식점"][:8]
            shown += [m for m in self.merchants.whitelist.values() if m["type"] == "편의점"][:3]
            if self.monitor_report:  # 탐지 결과가 있으면 결제 시연을 위해 걸린 모의 가맹점도 목록에 넣는다
                flagged = [r["shop_id"] for r in self.monitor_report["rows"] if r["level"] != "정상" and (r.get("simulated") or r.get("real"))]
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
                    "network": c.network, "network_name": self._network_name(), "mode": self.settings.chain_mode,
                    "chain_id": c.w3.eth.chain_id, "block": c.w3.eth.block_number, "deploy_block": self.deploy_block,
                    "registry": c.registry.address, "voucher": c.voucher.address, "explorer": c.explorer,
                    "log": c.log[-40:][::-1], "tx_count": len(c.log),
                },
                "adapters": describe_adapters(self.settings),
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
                    "ledger_balance": self.ledger_balance(),
                    "receipts": self.wallet.receipts[::-1],
                },
                "operator": {"enrollments": len(self.operator.enrollments), "last_verification": self.operator.last_verification},
                "merchants": {
                    "source": self.merchants.source, "gungu": self.merchants.gungu,
                    "whitelist_count": len(self.merchants.whitelist),
                    "citywide_count": len(self.merchants.records),
                    "featured": shown + [OUTSIDE_MERCHANT],
                    "pos": self.merchants.pos,
                    # 내부 메모·담당자 이름은 빼고 낸다 — 인증 없는 경로이고, 내부 메모는 iM뱅크 콘솔에서만 본다
                    "suspended": {sid: {k: v for k, v in rec.items() if k not in ("note", "staff")}
                                  for sid, rec in self.merchants.suspended.items()},
                },
                "timeline": self.timeline,
                "monitor": self._monitor_view(),
            }
