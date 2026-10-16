"""권한 검사(APP_SPLIT 5.6)를 app.routes 와 HTTP 로 확인한다.

새 경로를 만들고 검사를 빠뜨리면 test_unauthenticated_routes_are_listed 가 깨진다 — 의도적으로 인증 없는 경로는
아래 UNAUTHENTICATED 목록과 정확히 같아야 한다.
"""
import dataclasses
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Mount

import app.services.clock as clock
from app.api import deps
from app.services import sessions
from app.config import ADMIN_ROLES, DEFAULT_ADMIN_PASSWORDS, DEFAULT_POS_PIN
from app.main import app

LEGACY = {
    ("GET", "/api/state"), ("POST", "/api/demo/reset"), ("POST", "/api/match"), ("POST", "/api/issuer/issue"),
    ("POST", "/api/program/enroll"), ("POST", "/api/program/reverify"), ("POST", "/api/wallet/pay"),
    ("POST", "/api/issuer/revoke"), ("POST", "/api/program/end"), ("POST", "/api/issuer/rotate-key"),
    ("POST", "/api/issuer/retire-key"), ("POST", "/api/monitor/simulate"), ("POST", "/api/monitor/scan"),
    ("POST", "/api/monitor/suspend"), ("POST", "/api/monitor/restore"), ("GET", "/api/merchants"), ("GET", "/api/adapters"),
}
UNAUTHENTICATED = LEGACY | {
    # 정적 화면
    ("GET", "/"), ("GET", "/app"), ("GET", "/admin"), ("GET", "/pos"), ("GET", "/demo"),
    # 공개 정보
    ("GET", "/api/citizen/program"), ("GET", "/api/citizen/residents"), ("GET", "/api/citizen/merchants"),
    ("GET", "/api/citizen/credential-status"), ("GET", "/api/citizen/wallet/{address}"), ("POST", "/api/citizen/match"),
    # 모의 본인확인
    ("POST", "/api/citizen/office/session"),
    # 주소 포함 요청 번호 + 보유자 서명 + 주소 서명
    ("POST", "/api/citizen/applications/challenge"), ("POST", "/api/citizen/applications"),
    # 결제 키 서명
    ("GET", "/api/citizen/pay/{code}"), ("POST", "/api/citizen/pay/{code}/approve"), ("POST", "/api/citizen/pay/{code}/decline"),
    # 로그인 자체(실패 잠금)
    ("GET", "/api/pos/shops"), ("POST", "/api/pos/session"), ("POST", "/api/admin/session"),
}
SAMPLE = {"request_id": "REQ-000000", "idx": "1", "thumbprint": "0x" + "ab" * 32, "shop_id": "22102178",
          "kid": "daegu-seogu", "tx": "0x" + "cd" * 32, "address": "0x" + "11" * 20, "code": "123456"}
STAFF = {"issuer": "서구청 김담당", "operator": "iM뱅크 이담당", "city": "대구시 박담당", "auditor": "감사 최담당"}


def _routes():
    return [r for r in app.routes if isinstance(r, APIRoute)]


def _decorator_deps(route) -> list:
    return [d.dependency for d in route.dependencies]


def _role_deps(route) -> list:
    return [d for d in _decorator_deps(route) if hasattr(d, "roles")]


def _has_session(route) -> bool:
    return bool(_role_deps(route)) or any(d in (deps.citizen_session, deps.pos_session) for d in _decorator_deps(route))


def _expected_roles(method: str, path: str) -> set:
    if path == "/api/admin/me" or (method, path) == ("DELETE", "/api/admin/session"):
        return set(ADMIN_ROLES)
    if path == "/api/admin/budget":
        return {"operator", "city", "auditor"}
    for prefix, roles in (("/api/admin/issuer/", {"issuer"}), ("/api/admin/operator/", {"operator"}),
                          ("/api/admin/city/", {"city"}), ("/api/admin/audit/", {"auditor"})):
        if path.startswith(prefix):
            return roles
    raise AssertionError(f"권한 표(5.6)에 없는 관리자 경로: {method} {path}")


def _admin_rows() -> list:
    return sorted((m, r.path) for r in _routes() if r.path.startswith("/api/admin/") for m in r.methods
                  if (m, r.path) != ("POST", "/api/admin/session"))


def _url(path: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: SAMPLE[m.group(1)], path)


def _send(client, method: str, path: str):
    return client.request(method, _url(path), json={} if method != "GET" else None)


@pytest.fixture(scope="module")
def world_client():
    with TestClient(app) as c:   # 서버 시작 절차(새 World) 한 번 — 아래 클라이언트들은 같은 World 를 쓴다
        # 개발자의 .env·환경변수(ADMIN_PASSWORD_* · POS_PIN)와 관계없이 개발용 기본값으로 시험한다 — 아래 시험이
        # 기본 비밀번호·PIN 과 dev_password · dev_pin 표시를 가정한다
        w = app.state.world
        saved = w.settings
        w.settings = dataclasses.replace(saved, pos_pin=DEFAULT_POS_PIN,
                                         **{f"admin_password_{r}": DEFAULT_ADMIN_PASSWORDS[r] for r in ADMIN_ROLES})
        yield c
        w.settings = saved


@pytest.fixture(scope="module")
def role_clients(world_client):
    out = {}
    for role in ADMIN_ROLES:
        c = TestClient(app, client=(f"10.1.0.{len(out) + 1}", 50000))
        r = c.post("/api/admin/session", json={"role": role, "password": DEFAULT_ADMIN_PASSWORDS[role], "staff_name": STAFF[role]})
        assert r.status_code == 200, r.text
        out[role] = c
    return out


# 1–4. app.routes 를 훑는다 ----------------------------------------------


def test_every_admin_route_checks_role():
    rows = _admin_rows()
    assert len(rows) >= 35
    for method, path in rows:
        route = next(r for r in _routes() if r.path == path and method in r.methods)
        found = _role_deps(route)
        assert len(found) == 1, f"{method} {path} 에 역할 검사가 경로 데코레이터로 달려 있지 않다"
        assert set(found[0].roles) == _expected_roles(method, path), f"{method} {path}"
        if path.startswith("/api/admin/audit/"):
            assert method == "GET", f"감사 경로는 읽기 전용이어야 한다: {method} {path}"


def test_pos_routes_require_pos_session():
    rows = [(m, r) for r in _routes() if r.path.startswith("/api/pos/") for m in r.methods]
    assert len(rows) >= 9
    for method, route in rows:
        if (method, route.path) in {("GET", "/api/pos/shops"), ("POST", "/api/pos/session")}:
            assert not _has_session(route)
            continue
        assert deps.pos_session in _decorator_deps(route), f"{method} {route.path}"


def test_office_routes_require_citizen_session():
    rows = [(m, r) for r in _routes() if r.path.startswith("/api/citizen/office/") for m in r.methods]
    assert len(rows) >= 8
    for method, route in rows:
        if (method, route.path) == ("POST", "/api/citizen/office/session"):
            assert not _has_session(route)
            continue
        assert deps.citizen_session in _decorator_deps(route), f"{method} {route.path}"
    # 은행 창구·결제·지갑 조회는 구청 창구 세션을 받지 않는다(쿠키 경로도 다르다)
    for r in _routes():
        if r.path.startswith("/api/citizen/") and not r.path.startswith("/api/citizen/office/"):
            assert deps.citizen_session not in _decorator_deps(r), r.path


def test_unauthenticated_routes_are_listed():
    open_routes = {(m, r.path) for r in _routes() if not _has_session(r) for m in r.methods}
    assert open_routes == UNAUTHENTICATED, {"새로 열린 경로": open_routes - UNAUTHENTICATED, "빠진 경로": UNAUTHENTICATED - open_routes}
    assert [r.path for r in app.routes if isinstance(r, Mount)] == ["/static"]
    assert not any(r.path in ("/docs", "/redoc", "/openapi.json") for r in app.routes)


def test_route_parameters_keep_their_names():
    """경로·쿼리 칸이 자기 이름으로 읽힌다 — 검사 규칙 객체를 칸끼리 나눠 쓰면 FastAPI 가 첫 칸의 이름을 적어 둔다."""
    for r in _routes():
        for p in r.dependant.path_params + r.dependant.query_params:
            assert p.alias == p.name, (r.path, p.name, p.alias)


# 5–6. HTTP 로 확인한다 ------------------------------------------------


@pytest.mark.parametrize("method,path", _admin_rows())
def test_wrong_role_gets_403_and_no_session_gets_401(method, path, world_client, role_clients):
    anon = TestClient(app)
    r = _send(anon, method, path)
    assert r.status_code == 401 and r.json()["error"]["code"] == "AUTH_REQUIRED", r.text
    stale = TestClient(app, cookies={"dg_admin": "gone-token-from-before-reset"})
    r = _send(stale, method, path)
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED", r.text
    allowed = _expected_roles(method, path)
    for role in ADMIN_ROLES:
        if role in allowed:
            continue
        r = _send(role_clients[role], method, path)
        assert r.status_code == 403, (role, r.text)
        err = r.json()["error"]
        assert err["code"] == "FORBIDDEN_ROLE" and "권한이 필요합니다" in err["message"]


def test_auditor_cannot_change_anything(world_client, role_clients):
    auditor = role_clients["auditor"]
    posts = [(m, p) for m, p in _admin_rows() if m == "POST"]
    assert len(posts) >= 15
    for method, path in posts:
        r = _send(auditor, method, path)
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_ROLE", (path, r.text)
    # 로그아웃은 할 수 있다(따로 로그인한 세션으로)
    other = TestClient(app, client=("10.1.9.9", 50000))
    assert other.post("/api/admin/session", json={"role": "auditor", "password": "dev-audit", "staff_name": "감사 두번째"}).status_code == 200
    assert other.get("/api/admin/me").status_code == 200
    assert other.delete("/api/admin/session").json() == {"ok": True}
    assert other.get("/api/admin/me").json()["error"]["code"] in ("AUTH_REQUIRED", "SESSION_EXPIRED")


def test_login_lockout_is_per_client(world_client, monkeypatch):
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    a = TestClient(app, client=("10.2.0.1", 50000))
    b = TestClient(app, client=("10.2.0.2", 50000))
    good = {"role": "operator", "password": "dev-imbank", "staff_name": "iM뱅크 이담당"}
    bad = {**good, "password": "틀린 비밀번호"}
    for _ in range(5):
        r = a.post("/api/admin/session", json=bad)
        assert r.status_code == 401 and r.json()["error"]["code"] == "BAD_LOGIN"
    locked = a.post("/api/admin/session", json=good)          # 맞는 비밀번호도 잠긴 동안은 안 된다
    assert locked.status_code == 429 and locked.json()["error"]["code"] == "LOGIN_LOCKED"
    assert locked.headers["retry-after"] == "60" and locked.json()["error"]["retry_after"] == 60
    assert b.post("/api/admin/session", json=good).status_code == 200      # 남이 틀려도 내 로그인은 잠기지 않는다
    assert a.post("/api/admin/session", json={**good, "role": "issuer", "password": "dev-seogu"}).status_code == 200  # 다른 역할은 따로 센다

    monkeypatch.setattr(clock, "wall", lambda: t0 + 59)
    assert a.post("/api/admin/session", json=good).status_code == 429
    monkeypatch.setattr(clock, "wall", lambda: t0 + 61)
    assert a.post("/api/admin/session", json=good).status_code == 200


def test_pos_pin_lockout_across_shops(world_client, monkeypatch):
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    guesser = TestClient(app, client=("10.3.0.1", 50000))
    shops = [s["shop_id"] for s in guesser.get("/api/pos/shops", params={"limit": 40}).json()["items"]]
    assert len(shops) >= 22
    for sid in shops[:20]:                                     # 가게마다 한 번씩 — 가게별 잠금(5회)에는 걸리지 않는다
        r = guesser.post("/api/pos/session", json={"shop_id": sid, "pin": "9999"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "BAD_PIN", r.text
    r = guesser.post("/api/pos/session", json={"shop_id": shops[21], "pin": DEFAULT_POS_PIN})
    assert r.status_code == 429 and r.json()["error"]["code"] == "LOGIN_LOCKED"
    other = TestClient(app, client=("10.3.0.2", 50000))
    assert other.post("/api/pos/session", json={"shop_id": shops[21], "pin": DEFAULT_POS_PIN}).status_code == 200

    # 가게별 잠금: 한 가게에 5번 틀리면 그 가게만 잠긴다
    for _ in range(5):
        assert other.post("/api/pos/session", json={"shop_id": shops[0], "pin": "1234"}).status_code == 401
    assert other.post("/api/pos/session", json={"shop_id": shops[0], "pin": DEFAULT_POS_PIN}).status_code == 429
    assert other.post("/api/pos/session", json={"shop_id": shops[1], "pin": DEFAULT_POS_PIN}).status_code == 200

    # 클라이언트 전체 잠금은 2분(sessions.POS_CLIENT_LOCK) — 회장 NAT 로 남의 오입력이 발표자 단말을 오래 막지 않게
    _, _, client_lock = sessions.POS_CLIENT_LOCK
    assert client_lock == 120
    monkeypatch.setattr(clock, "wall", lambda: t0 + client_lock - 1)   # 아직 잠겨 있다
    assert guesser.post("/api/pos/session", json={"shop_id": shops[21], "pin": DEFAULT_POS_PIN}).status_code == 429
    monkeypatch.setattr(clock, "wall", lambda: t0 + client_lock + 1)   # 2분 뒤 풀린다
    assert guesser.post("/api/pos/session", json={"shop_id": shops[21], "pin": DEFAULT_POS_PIN}).status_code == 200


def test_pos_client_window_still_binds_after_short_lock(world_client, monkeypatch):
    """잠금(2분)이 창(10분)보다 짧아도 창 한도는 그대로 — 풀린 뒤 창 안에서 한 번 더 틀리면 바로 다시 잠긴다.

    회귀: 예전엔 잠글 때 실패 기록을 지워 2분마다 20회씩 새로 세었다(10분에 100회 — 주석·표의 '10분 20회'와 다름).
    맞는 PIN 은 기록을 지우므로 발표자는 잠금이 풀린 뒤 바로 들어간다."""
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    limit, window, lock = sessions.POS_CLIENT_LOCK
    assert lock < window
    guesser = TestClient(app, client=("10.3.1.1", 50000))
    shops = [s["shop_id"] for s in guesser.get("/api/pos/shops", params={"limit": 40}).json()["items"]]
    for sid in shops[:limit]:                                   # 가게마다 한 번씩 — 가게별 잠금에는 걸리지 않는다
        assert guesser.post("/api/pos/session", json={"shop_id": sid, "pin": "9999"}).status_code == 401
    assert guesser.post("/api/pos/session", json={"shop_id": shops[limit], "pin": "9999"}).status_code == 429
    monkeypatch.setattr(clock, "wall", lambda: t0 + lock + 1)   # 풀렸다 — 아직 10분 창 안
    r = guesser.post("/api/pos/session", json={"shop_id": shops[limit], "pin": "9999"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "BAD_PIN", r.text
    r = guesser.post("/api/pos/session", json={"shop_id": shops[limit + 1], "pin": DEFAULT_POS_PIN})
    assert r.status_code == 429 and r.json()["error"]["code"] == "LOGIN_LOCKED", r.text   # 21번째 실패로 바로 다시 잠김
    monkeypatch.setattr(clock, "wall", lambda: t0 + 2 * lock + 2)   # 다시 풀리면 맞는 PIN 은 들어가고 기록을 지운다
    assert guesser.post("/api/pos/session", json={"shop_id": shops[limit + 1], "pin": DEFAULT_POS_PIN}).status_code == 200
    r = guesser.post("/api/pos/session", json={"shop_id": shops[limit + 1], "pin": "9999"})
    assert r.status_code == 401, r.text                         # 지운 뒤라 한 번 틀려도 잠기지 않는다
    assert guesser.post("/api/pos/session", json={"shop_id": shops[limit + 1], "pin": DEFAULT_POS_PIN}).status_code == 200


def test_sessions_cookies_and_shapes(world_client):
    """쿠키는 HttpOnly · SameSite=Strict · 경로 한정, http 에서는 Secure 없음. 응답 모양은 5.2–5.5 와 같다."""
    c = TestClient(app, client=("10.4.0.1", 50000))
    r = c.post("/api/admin/session", json={"role": "issuer", "password": "dev-seogu", "staff_name": "  서구청   김담당 "})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"role", "role_label", "staff_name", "menus", "dev_password", "expires_at"}
    assert body["staff_name"] == "서구청 김담당" and body["dev_password"] is True
    assert body["menus"] == ["issuer.requests", "issuer.ledger", "issuer.keys"] and "token" not in body
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("dg_admin=") and "path=/api/admin" in cookie and "httponly" in cookie
    assert "samesite=strict" in cookie and "secure" not in cookie and "max-age=28800" in cookie
    me = c.get("/api/admin/me").json()
    assert {"program", "world_id", "todo"} <= set(me) and me["role"] == "issuer"
    assert me["world_id"] == app.state.world.store.world_id and isinstance(me["todo"], list)
    assert c.get("/api/admin/me").headers["cache-control"] == "no-store"

    # 다시 로그인하면 이 브라우저의 예전 관리자 세션은 지워진다(한 브라우저에 관리자 세션 하나)
    old = c.cookies.get("dg_admin")
    assert c.post("/api/admin/session", json={"role": "city", "password": "dev-daegu", "staff_name": "대구시 박담당"}).status_code == 200
    assert old not in app.state.world.store.admin_sessions
    assert c.get("/api/admin/me").json()["role"] == "city"

    for name in ("가", "  가 ", "가" * 21, "이름\u202e되돌림", "널\x00문자"):   # 너무 짧음 · 너무 김 · 제어 문자
        bad = c.post("/api/admin/session", json={"role": "issuer", "password": "dev-seogu", "staff_name": name})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "BAD_REQUEST"
    assert c.post("/api/admin/session", json={"role": "root", "password": "x", "staff_name": "누군가"}).json()["error"]["code"] == "BAD_LOGIN"

    pos = TestClient(app, client=("10.4.0.2", 50000))
    shop = pos.get("/api/pos/shops", params={"limit": 1}).json()["items"][0]
    assert {"shop_id", "name", "type", "road_address", "source"} <= set(shop) and shop["source"] == "공공데이터"
    assert pos.post("/api/pos/session", json={"shop_id": "없는-가게", "pin": "0000"}).json()["error"]["code"] == "UNKNOWN_SHOP"
    r = pos.post("/api/pos/session", json={"shop_id": shop["shop_id"], "pin": DEFAULT_POS_PIN})
    assert r.status_code == 200
    assert set(r.json()) == {"shop", "suspended", "dev_pin", "expires_at"} and r.json()["suspended"] is False and r.json()["dev_pin"] is True
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("dg_pos=") and "path=/api/pos" in cookie and "httponly" in cookie and "samesite=strict" in cookie

    citizen = TestClient(app, client=("10.4.0.3", 50000))
    assert citizen.post("/api/citizen/office/session", json={"resident_id": "R-999"}).json()["error"]["code"] == "UNKNOWN_RESIDENT"
    r = citizen.post("/api/citizen/office/session", json={"resident_id": "R-101"})
    assert r.status_code == 200
    out = r.json()
    assert out["demo_identity"] is True and out["resident"]["resident_id"] == "R-101" and "실제 본인확인은 하지 않았습니다" in out["notice"]
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("dg_citizen=") and "path=/api/citizen/office" in cookie and "max-age=3600" in cookie
    assert "samesite=strict" in cookie and "httponly" in cookie
    assert citizen.delete("/api/citizen/office/session").json() == {"ok": True}
    assert citizen.get("/api/citizen/office/me").status_code == 401


def test_sessions_expire_on_the_wall_clock(world_client, monkeypatch):
    c = TestClient(app, client=("10.5.0.1", 50000))
    assert c.post("/api/admin/session", json={"role": "auditor", "password": "dev-audit", "staff_name": "감사 최담당"}).status_code == 200
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0 + 8 * 3600 + 1)
    r = c.get("/api/admin/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED"


def test_office_challenge_limit_is_per_session(world_client, monkeypatch):
    """구청 창구 번호의 대기 5개 한도는 창구 세션마다 센다 — 같은 데모 주민을 고른 남이 한도를 채워도 내 번호는 나온다(4.5)."""
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    other = TestClient(app, client=("10.6.0.1", 50000))
    me = TestClient(app, client=("10.6.0.2", 50000))
    for c in (other, me):
        assert c.post("/api/citizen/office/session", json={"resident_id": "R-103"}).status_code == 200
    for _ in range(5):
        assert other.post("/api/citizen/office/challenge", json={"purpose": "request"}).status_code == 200
    full = other.post("/api/citizen/office/challenge", json={"purpose": "request"})
    assert full.status_code == 429 and full.json()["error"]["code"] == "CHALLENGE_LIMIT"
    r = me.post("/api/citizen/office/challenge", json={"purpose": "request"})
    assert r.status_code == 200 and set(r.json()) == {"nonce", "aud", "server_time", "expires_at"}
    assert r.json()["expires_at"] == t0 + 300
    monkeypatch.setattr(clock, "wall", lambda: t0 + 301)          # 300초 뒤 대기 번호가 정리되면 다시 받는다
    assert other.post("/api/citizen/office/challenge", json={"purpose": "request"}).status_code == 200
