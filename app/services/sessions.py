"""세션: 토큰 발급·조회·만료, 비밀번호·PIN 비교, 실패 잠금(APP_SPLIT 5.2).

| 대상 | 로그인 | 유효 시간 | 쿠키(Path) |
|---|---|---|---|
| 시민(구청 창구) | 모의 본인확인 — 데모 주민 번호 선택 | 60분 | dg_citizen (/api/citizen/office) |
| 관리자 | 역할 + 비밀번호(.env) + 담당자 이름 | 8시간 | dg_admin (/api/admin) |
| 가맹점 단말 | 가맹점 ID + 공용 PIN | 12시간 | dg_pos (/api/pos) |

토큰은 `secrets.token_urlsafe(32)` 이고 서버 메모리(`world.store`)에만 있다. `World.reset()` 이 저장소를 새로 만들면
모든 세션이 사라지고, 그 토큰으로 오면 401 SESSION_EXPIRED 다. 은행 창구·결제·지갑 조회에는 세션이 없다
(요청 번호 + 서명으로 증명 — 쿠키 경로가 구청 창구로 한정돼 있어 실리지도 않는다).
쿠키를 다는 일은 라우터(app/api)가 한다. 이 파일은 HTTP 를 모른다.
"""
from __future__ import annotations

import hmac
import secrets
import unicodedata
from typing import Optional

from . import clock, codes, ratelimit
from .common import directory, source_label
from ..config import ADMIN_ROLES, DEFAULT_ADMIN_PASSWORDS, DEFAULT_POS_PIN

CITIZEN_TTL = 60 * 60
CITIZEN_SESSION_LIMIT = 5000   # 창구 세션이 이보다 많으면 가장 오래된 것부터 지운다(모의 로그인은 누구나 할 수 있다)
ADMIN_TTL = 8 * 60 * 60
POS_TTL = 12 * 60 * 60

ROLE_LABELS = {
    "issuer": "대구광역시 서구청 · 발급 담당",
    "operator": "iM뱅크 · 지원금 집행 담당",
    "city": "대구광역시 · 사업 담당",
    "auditor": "감사 · 읽기 전용",
}
ROLE_SHORT = {"issuer": "서구청", "operator": "iM뱅크", "city": "대구시", "auditor": "감사"}   # FORBIDDEN_ROLE 문구용
MENUS = {
    "issuer": ["issuer.requests", "issuer.ledger", "issuer.keys"],
    "operator": ["operator.today", "operator.applications", "operator.grants", "operator.review",
                 "operator.merchants", "operator.settlement", "operator.program"],
    "city": ["city.today", "city.budget", "city.issuers"],
    "auditor": ["audit.exceptions", "audit.grants", "audit.actions", "audit.ledger"],
}

# 실패 잠금(4.5) — (한도, 창 초, 잠금 초)
ADMIN_LOCK = (5, 60, 60)
POS_SHOP_LOCK = (5, 60, 60)
POS_CLIENT_LOCK = (20, 600, 120)   # PIN 이 모든 가게 공용이라 가게를 바꿔 가며 시도하는 것까지 막는다(L14).
# 20회 실패 창 10분은 그대로(잠금이 창보다 짧아 풀린 뒤에도 창 안의 실패를 계속 센다 — ratelimit.note_failure), 잠금은 10분 → 2분(판단 기록): 회장 와이파이는 IP 하나라 심사위원·방문자의 PIN 오입력이
# 발표자 단말 로그인까지 막는다 — 2분이면 발표 흐름을 끊지 않는다. 무차별 대입은 전역 200/10분(ratelimit.check_pos_global)과
# 가게별 5회/60초 잠금이 계속 늦추고, 공개 시연 PIN 은 6자리 이상이다(__main__ 시작 검사).

KINDS = ("citizen", "admin", "pos")
DEMO_NOTICE = "시연 주민 {name}으로 진행합니다 — 실제 본인확인은 하지 않았습니다."


def _table(store, kind: str) -> dict:
    if kind not in KINDS:
        raise ValueError(kind)
    return getattr(store, f"{kind}_sessions")


def _new(store, kind: str, record: dict, ttl: int) -> tuple:
    now = clock.wall()
    token = secrets.token_urlsafe(32)
    _table(store, kind)[token] = {**record, "created_at": now, "expires_at": now + ttl}
    return token, now + ttl


def _same(given: str, expected: str) -> bool:
    return hmac.compare_digest(str(given).encode("utf-8"), str(expected).encode("utf-8"))


def _locked(code_key: tuple, store) -> None:
    left = ratelimit.locked_for(store, code_key)
    if left:
        exc = codes.error("LOGIN_LOCKED", f"여러 번 틀려 잠시 로그인할 수 없습니다. {left}초 뒤 다시 해 주세요.")
        exc.retry_after = left   # 오류 처리기가 Retry-After 헤더와 error.retry_after 로 내보낸다
        raise exc


# 조회 · 끝내기 ----------------------------------------------


def get(world, kind: str, token: Optional[str]) -> dict:
    """세션 기록(+ token)을 돌려준다. 쿠키가 없으면 AUTH_REQUIRED, 모르는 토큰·만료면 SESSION_EXPIRED(둘 다 401)."""
    if not token:
        raise codes.error("AUTH_REQUIRED")
    with world.lock:
        store = world.store
        table = _table(store, kind)
        sess = table.get(token)
        if sess is None:   # 만료돼 지워졌거나 World.reset() 으로 저장소가 새로 생겼다
            raise codes.error("SESSION_EXPIRED")
        if sess["expires_at"] <= clock.wall():
            table.pop(token, None)
            raise codes.error("SESSION_EXPIRED")
        return {**sess, "token": token}


def delete(world, kind: str, token: Optional[str]) -> dict:
    with world.lock:
        if token:
            _table(world.store, kind).pop(token, None)
    return {"ok": True}


# 시민 — 모의 본인확인 ----------------------------------------


def create_citizen(world, resident_id: str, resident: Optional[dict] = None) -> dict:
    """모의 본인확인. 응답 본문 + 라우터가 쿠키에 넣을 "token" 을 돌려준다.

    `resident` 는 라우터가 이미 찾은 주민 기록(residents.get 의 결과)이다. 없으면 여기서 찾는다.
    세션은 CITIZEN_SESSION_LIMIT 개까지 둔다. 공개 시연의 속도 제한(ratelimit.check_office_session)은 라우터가 먼저 센다.
    """
    if resident is None:
        from . import residents   # WP1b — 데모 주민 4명
        resident = residents.get(resident_id)
    if not resident:
        raise codes.error("UNKNOWN_RESIDENT", "데모 주민 번호를 찾을 수 없습니다.")
    view = {"resident_id": resident.get("resident_id", resident_id),
            "display_name": resident.get("display_name") or resident.get("name"),
            "district": resident.get("district")}
    with world.lock:
        store = world.store
        store.sweep()
        table = store.citizen_sessions
        if len(table) >= CITIZEN_SESSION_LIMIT:
            for old in sorted(table, key=lambda t: table[t]["created_at"])[:len(table) - CITIZEN_SESSION_LIMIT + 1]:
                del table[old]
        token, expires_at = _new(store, "citizen", {"resident_id": view["resident_id"]}, CITIZEN_TTL)
    view["persona"] = resident.get("persona", view["resident_id"])
    return {"resident": view, "expires_at": expires_at, "demo_identity": True,
            "notice": DEMO_NOTICE.format(name=view["display_name"]), "token": token}


# 관리자 ------------------------------------------------------


def admin_view(world, sess: dict) -> dict:
    role = sess["role"]
    return {"role": role, "role_label": ROLE_LABELS[role], "staff_name": sess["staff_name"], "menus": list(MENUS[role]),
            "dev_password": world.settings.admin_password(role) == DEFAULT_ADMIN_PASSWORDS[role],
            "expires_at": sess["expires_at"]}


def clean_staff_name(text: str) -> str:
    """담당자 이름 2–20자. 제어 문자는 받지 않는다(감사 기록에 그대로 남는 값이다)."""
    name = " ".join(str(text or "").split())
    if not 2 <= len(name) <= 20 or any(unicodedata.category(ch).startswith("C") for ch in name):
        raise codes.error("BAD_REQUEST", "입력값이 올바르지 않습니다: 담당자 이름은 2–20자로 적어 주세요.", 422)
    return name


def create_admin(world, role: str, password: str, staff_name: str, client: str) -> dict:
    """역할 로그인. (클라이언트, 역할)별 60초에 5번 틀리면 60초 잠금. 응답 본문 + "token"."""
    name = clean_staff_name(staff_name)
    with world.lock:
        store = world.store
        store.sweep()
        if role not in ADMIN_ROLES:
            raise codes.error("BAD_LOGIN")   # 모르는 역할은 실패 기록을 남기지 않는다(아무 문자열로 기록을 불리지 못하게)
        key = ("admin", client, role)
        _locked(key, store)
        if not _same(password, world.settings.admin_password(role)):
            limit, window, lock = ADMIN_LOCK
            ratelimit.note_failure(store, key, limit=limit, window=window, lock=lock)
            raise codes.error("BAD_LOGIN")
        ratelimit.clear_failures(store, key)
        token, _ = _new(store, "admin", {"role": role, "staff_name": name}, ADMIN_TTL)
        body = admin_view(world, store.admin_sessions[token])
    return {**body, "token": token}


# 가맹점 단말 ---------------------------------------------------


def shop_view(m: dict) -> dict:
    return {"shop_id": m["shop_id"], "name": m["name"], "type": m.get("type"), "road_address": m.get("road_address", ""),
            "source": source_label(m)}


def allowed_shops(world) -> dict:
    """단말을 열 수 있는 가게: 공공데이터 화이트리스트 + 시연 중 등록된 모의·실데이터 가맹점."""
    return directory(world)


def create_pos(world, shop_id: str, pin: str, client: str) -> dict:
    """단말 로그인. (클라이언트, 가게) 60초 5회 → 60초, (클라이언트) 10분 20회 → 2분 잠금, 전체 10분 200회 실패
    (ratelimit.check_pos_global). 응답 본문 + "token"."""
    from ..world import MerchantDirectory

    with world.lock:
        store = world.store
        store.sweep()
        any_key, shop_key = ("pos-any", client), ("pos", client, str(shop_id))
        _locked(any_key, store)
        _locked(shop_key, store)
        ratelimit.check_pos_global(store, client)
        shop = allowed_shops(world).get(shop_id)
        if shop is None:
            raise codes.error("UNKNOWN_SHOP", "허용 목록에 없는 가게입니다.")
        if not _same(pin, world.settings.pos_pin):
            for key, (limit, window, lock) in ((shop_key, POS_SHOP_LOCK), (any_key, POS_CLIENT_LOCK)):
                ratelimit.note_failure(store, key, limit=limit, window=window, lock=lock)
            ratelimit.note_pos_failure(store, client)
            raise codes.error("BAD_PIN")
        ratelimit.clear_failures(store, shop_key)
        ratelimit.clear_failures(store, any_key)
        active = world.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0]
        token, expires_at = _new(store, "pos", {"shop_id": shop_id}, POS_TTL)
    return {"shop": shop_view(shop), "suspended": not active, "dev_pin": world.settings.pos_pin == DEFAULT_POS_PIN,
            "expires_at": expires_at, "token": token}
