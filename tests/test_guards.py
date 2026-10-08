"""요청 출처 검사와 보안 헤더(APP_SPLIT 5.1 · 5.8 · 6.5), 시작 검사(4.6)."""
import dataclasses

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.api import demo, guards
from app.main import app

EVIL = "https://evil.example"
LOGIN = "/api/admin/session"
NOBODY = {"role": "nobody", "password": "x", "staff_name": "시험 담당"}   # 모르는 역할 — 401 이고 실패 기록도 남지 않는다
LEGACY = {
    ("GET", "/api/state"), ("POST", "/api/demo/reset"), ("POST", "/api/match"), ("POST", "/api/issuer/issue"),
    ("POST", "/api/program/enroll"), ("POST", "/api/program/reverify"), ("POST", "/api/wallet/pay"),
    ("POST", "/api/issuer/revoke"), ("POST", "/api/program/end"), ("POST", "/api/issuer/rotate-key"),
    ("POST", "/api/issuer/retire-key"), ("POST", "/api/monitor/simulate"), ("POST", "/api/monitor/scan"),
    ("POST", "/api/monitor/suspend"), ("POST", "/api/monitor/restore"), ("GET", "/api/merchants"), ("GET", "/api/adapters"),
}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _settings(monkeypatch, **changes):
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, **changes))


def _code(r) -> str:
    return r.json()["error"]["code"]


def test_legacy_paths_match_demo_router():
    routes = {(m, r.path) for r in demo.router.routes for m in r.methods}
    assert routes == LEGACY and {p for _, p in LEGACY} == guards.LEGACY_PATHS and len(LEGACY) == 17


def test_cross_origin_post_is_refused(client):
    assert client.post(LOGIN, json=NOBODY).status_code == 401                 # Origin·Sec-Fetch-Site 둘 다 없으면 받는다
    for headers in ({"Origin": EVIL}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:9999"},
                    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                    {"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site"}):
        r = client.post(LOGIN, json=NOBODY, headers=headers)
        assert r.status_code == 403 and _code(r) == "BAD_ORIGIN", headers
        assert client.delete(LOGIN, headers=headers).status_code == 403      # DELETE 도 같다
    for headers in ({"Origin": "http://testserver"}, {"Origin": "http://127.0.0.1:8700", "Sec-Fetch-Site": "same-origin"},
                    {"Origin": "http://localhost:8700/"}, {"Sec-Fetch-Site": "none"}):
        assert client.post(LOGIN, json=NOBODY, headers=headers).status_code == 401, headers

    # Host 허용 목록 — DNS rebinding 으로 evil.example 이 127.0.0.1 로 풀려도 Host 가 다르다
    r = client.post(LOGIN, json=NOBODY, headers={"Host": "evil.example", "Origin": "http://evil.example"})
    assert r.status_code == 400 and _code(r) == "BAD_HOST"
    for host in ("evil.example:8700", "[::1]:8700", "127.0.0.1:abc", ""):
        assert client.get("/api/citizen/residents", headers={"Host": host}).status_code == 400, host
    for host in ("127.0.0.1:8700", "LOCALHOST:8700", "localhost"):
        assert client.get("/api/citizen/residents", headers={"Host": host}).status_code == 200, host

    # 읽기와 다른 사이트에서 온 화면 이동(GET)은 막지 않는다 — 다른 출처의 스크립트는 응답을 읽지 못한다(CORS 없음)
    r = client.get("/app", headers={"Sec-Fetch-Site": "cross-site", "Origin": EVIL})
    assert r.status_code == 200 and "access-control-allow-origin" not in r.headers


def test_public_host_and_origin_settings(client, monkeypatch):
    phone = {"Host": "192.168.0.5:8700", "Origin": "http://192.168.0.5:8700"}
    assert client.post(LOGIN, json=NOBODY, headers=phone).status_code == 400   # 설정 전에는 모르는 Host
    _settings(monkeypatch, public_host="192.168.0.5")
    assert client.post(LOGIN, json=NOBODY, headers=phone).status_code == 401
    _settings(monkeypatch, public_host="192.168.0.5", ssl_certfile="cert.pem", ssl_keyfile="key.pem")
    assert client.post(LOGIN, json=NOBODY, headers=phone).status_code == 403      # https 로 켰으면 http Origin 은 아니다
    assert client.post(LOGIN, json=NOBODY, headers={**phone, "Origin": "https://192.168.0.5:8700"}).status_code == 401
    _settings(monkeypatch, public_host="", ssl_certfile="", ssl_keyfile="", public_origin="https://wallet.example")   # TLS 는 프록시가
    proxied = {"Host": "wallet.example", "Origin": "https://wallet.example"}
    assert client.post(LOGIN, json=NOBODY, headers=proxied).status_code == 401
    assert client.post(LOGIN, json=NOBODY, headers={"Origin": "http://127.0.0.1:8700"}).status_code == 401   # 노트북의 /demo 는 그대로
    assert client.post(LOGIN, json=NOBODY, headers={**proxied, "Origin": "https://wallet.example.evil"}).status_code == 403


def test_legacy_routes_are_loopback_only(client):
    remote = TestClient(app, client=("192.168.0.9", 50000))
    for method, path in sorted(LEGACY):
        r = remote.request(method, path, json={})
        assert r.status_code == 403 and _code(r) == "DEMO_LOCAL_ONLY", (method, path, r.text)
    # 새 시민 API 와 로그인은 같은 와이파이의 폰에서도 된다
    assert remote.get("/api/citizen/residents").status_code == 200
    assert remote.post(LOGIN, json=NOBODY).status_code == 401
    assert remote.get("/demo").status_code == 200        # 화면 파일은 나가지만 그 화면의 API 는 위처럼 막힌다
    for local in (("127.0.0.1", 1), ("127.0.0.2", 1), ("::1", 1), ("::ffff:127.0.0.1", 1)):
        assert TestClient(app, client=local).get("/api/state").status_code == 200, local
    for host in ("10.0.0.1", "::ffff:192.168.0.9", "fe80::1", "unknown", ""):
        assert not guards.is_local_client(host)


def test_legacy_mutations_refuse_cross_origin(client):
    before = client.get("/api/state").json()
    raw = b'{"compromised": true}'                        # Content-Type 없는 본문 — 프리플라이트 없이 보낼 수 있는 모양
    for headers in ({"Origin": EVIL}, {"Sec-Fetch-Site": "cross-site"}):
        r = client.post("/api/issuer/rotate-key", content=raw, headers=headers)
        assert r.status_code == 403 and _code(r) == "BAD_ORIGIN"
        r = client.post("/api/demo/reset", content=b"{}", headers=headers)
        assert r.status_code == 403 and _code(r) == "BAD_ORIGIN"
    r = client.post("/api/issuer/rotate-key", content=raw, headers={"Host": "evil.example:8700", "Origin": "http://evil.example:8700"})
    assert r.status_code == 400 and _code(r) == "BAD_HOST"
    after = client.get("/api/state").json()
    assert after["issuer"]["thumbprint"] == before["issuer"]["thumbprint"] and after["issuer"]["trusted"] is True
    assert after["chain"]["tx_count"] == before["chain"]["tx_count"]
    # 같은 출처의 /demo 화면이 보내는 요청은 통과한다
    ok = client.post("/api/match", json={"gungu": "서구", "child_ages": [9], "tags": [], "story": ""},
                     headers={"Origin": "http://127.0.0.1:8700", "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 200


def test_legacy_mutations_are_audited(client):
    auditor = TestClient(app, client=("10.6.0.1", 50000))
    login = {"role": "auditor", "password": "dev-audit", "staff_name": "감사 최담당"}
    assert auditor.post(LOGIN, json=login).status_code == 200
    rotated = client.post("/api/issuer/rotate-key", json={"compromised": False}).json()
    shop = next(iter(main.world.merchants.whitelist))
    suspended = client.post("/api/monitor/suspend", json={"shop_id": shop, "note": "시험 정지"}).json()
    assert suspended["active_onchain"] is False
    assert client.post("/api/monitor/restore", json={"shop_id": shop}).json()["active_onchain"] is True
    client.get("/api/state")                                     # 읽기는 기록하지 않는다

    items = auditor.get("/api/admin/audit/actions", params={"role": "demo"}).json()["items"]
    by_action = {i["action"]: i for i in items}
    assert {"demo.rotate_key", "demo.suspend", "demo.restore"} <= set(by_action)
    assert all(i["role"] == "demo" and i["staff"] == "통합 시연 화면 · 인증 없음" for i in items)
    assert by_action["demo.rotate_key"]["tx"] == rotated["tx"]["hash"] and by_action["demo.rotate_key"]["note"] == "정기 교체"
    assert by_action["demo.suspend"]["target"] == shop and by_action["demo.suspend"]["tx"] == suspended["tx"]["hash"]

    # 처음부터 다시: 기록과 세션이 함께 지워지고, 초기화 자체가 새 저장소의 첫 기록이 된다
    world_id = main.world.store.world_id
    assert client.post("/api/demo/reset").json() == {"ok": True}
    assert main.world.store.world_id != world_id
    assert auditor.get("/api/admin/audit/actions").json()["error"]["code"] == "SESSION_EXPIRED"
    assert auditor.post(LOGIN, json=login).status_code == 200
    items = auditor.get("/api/admin/audit/actions", params={"role": "demo"}).json()["items"]
    assert [i["action"] for i in items] == ["demo.reset"]


def test_docs_are_disabled_and_nosniff_everywhere(client, monkeypatch):
    for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        assert client.get(path).status_code == 404, path
    responses = [
        client.get("/api/citizen/residents"), client.get("/api/state"), client.get("/static/demo/style.css"),
        client.get("/demo"), client.get("/app"), client.get("/nope"), client.get("/static/nope.js"),
        client.post(LOGIN, json={}), client.get("/api/admin/me"), client.post(LOGIN, json=NOBODY, headers={"Origin": EVIL}),
        client.get("/app", headers={"Host": "evil.example"}), client.put("/api/state"),
    ]
    assert [r.status_code for r in responses] == [200, 200, 200, 200, 200, 404, 404, 422, 401, 403, 400, 405]
    for r in responses:
        assert r.headers.get("x-content-type-options") == "nosniff", r.url
    assert responses[5].json()["error"]["code"] == "NOT_FOUND" and responses[11].json()["error"]["code"] == "METHOD_NOT_ALLOWED"

    def boom():
        raise RuntimeError("시연 중 사고")

    monkeypatch.setattr(main.world, "state", boom)
    r = TestClient(app, raise_server_exceptions=False).get("/api/state")
    assert r.status_code == 500 and _code(r) == "INTERNAL" and r.headers.get("x-content-type-options") == "nosniff"


def test_security_headers_by_path(client):
    for path in ("/app", "/admin", "/pos", "/api/citizen/residents", "/api/admin/me"):
        h = client.get(path).headers
        assert h["content-security-policy"] == guards.CSP_APP, path
        assert h["referrer-policy"] == "no-referrer" and h["cross-origin-opener-policy"] == "same-origin", path
        assert h["permissions-policy"] == "camera=(), microphone=(), geolocation=()", path
    for path in ("/demo", "/static/demo/app.js"):
        h = client.get(path).headers
        assert h["content-security-policy"] == "frame-ancestors 'none'" and h["x-frame-options"] == "DENY", path
        assert "referrer-policy" not in h, path
    assert "content-security-policy" not in client.get("/api/state").headers
    for path in ("/api/admin/me", "/api/pos/shops", "/api/pos/me", "/api/citizen/office/me"):
        assert client.get(path).headers["cache-control"] == "no-store", path
    assert "cache-control" not in client.get("/api/citizen/residents").headers
    assert "access-control-allow-origin" not in client.get("/api/citizen/residents", headers={"Origin": EVIL}).headers


def test_demo_can_be_closed_and_selftest_is_hidden(client, monkeypatch):
    assert client.get(guards.SELFTEST_PATH).status_code == 404
    scope = {"type": "http", "path": guards.SELFTEST_PATH, "method": "GET", "headers": [(b"host", b"127.0.0.1:8700")],
             "client": ("127.0.0.1", 1)}
    assert guards.problem(scope, main.world.settings)[1] == "NOT_FOUND"
    assert guards.problem(scope, dataclasses.replace(main.world.settings, serve_selftest=True)) is None

    _settings(monkeypatch, demo_api_enabled=False)
    for path in ("/demo", "/static/demo/app.js", "/api/state", "/api/adapters"):
        r = client.get(path)
        assert r.status_code == 404 and _code(r) == "NOT_FOUND", path
    assert client.post("/api/demo/reset").status_code == 404
    assert client.get("/", params={"present": "1"}).status_code == 404     # 옛 녹화 주소는 /demo 로 이동했다가 닫힌다
    assert client.get("/app").status_code == 200 and client.get("/api/citizen/residents").status_code == 200


def test_legacy_routes_refuse_proxied_requests(client, monkeypatch):
    """같은 컴퓨터의 리버스 프록시가 넘긴 요청은 상대가 127.0.0.1 이어도 루프백이 아니다(전달 헤더 · PUBLIC_ORIGIN 의 Host)."""
    local = TestClient(app, client=("127.0.0.1", 1))
    for headers in ({"X-Forwarded-For": "127.0.0.1"}, {"X-Forwarded-For": "8.8.8.8"}, {"Forwarded": "for=127.0.0.1"},
                    {"X-Real-IP": "127.0.0.1"}, {"X-Forwarded-Host": "127.0.0.1"}):
        r = local.get("/api/state", headers=headers)
        assert r.status_code == 403 and _code(r) == "DEMO_LOCAL_ONLY", headers
        r = local.post("/api/issuer/rotate-key", json={"compromised": True}, headers=headers)
        assert r.status_code == 403 and _code(r) == "DEMO_LOCAL_ONLY", headers
    assert local.get("/api/state").status_code == 200

    _settings(monkeypatch, public_origin="https://wallet.example")
    r = local.post("/api/issuer/rotate-key", json={"compromised": True}, headers={"Host": "wallet.example"})
    assert r.status_code == 403 and _code(r) == "DEMO_LOCAL_ONLY"
    assert local.get("/api/state", headers={"Host": "127.0.0.1:8700"}).status_code == 200   # 노트북에서 직접 연 /demo 는 그대로
    assert local.get("/api/citizen/residents", headers={"Host": "wallet.example"}).status_code == 200


def test_paths_are_normalized_before_policy(client, monkeypatch):
    """겹친 빗금 · 점 경로 · 대소문자로 닫아 둔 화면을 열지 못한다(정적 파일은 같은 파일로 내준다)."""
    variants = ("/static//shared/selftest.html", "/static/shared//selftest.html", "//static/shared/selftest.html",
                "/static/shared/./selftest.html", "/static/demo/../shared/selftest.html", "/static/shared/SELFTEST.html")
    for path in variants:
        assert guards.canonical(path) == guards.SELFTEST_PATH, path
        scope = {"type": "http", "path": path, "method": "GET", "headers": [(b"host", b"127.0.0.1:8700")], "client": ("127.0.0.1", 1)}
        assert guards.problem(scope, main.world.settings)[1] == "NOT_FOUND", path
    r = client.get("/static//shared/selftest.html")
    assert r.status_code == 404 and _code(r) == "NOT_FOUND"
    assert guards.headers_for("/static//demo/app.js") == guards.headers_for("/static/demo/app.js")
    assert guards.canonical("/") == "/" and guards.canonical("") == "/"

    _settings(monkeypatch, demo_api_enabled=False)
    for path in ("/static//demo/app.js", "/static/demo//app.js", "/static/./demo/app.js"):
        scope = {"type": "http", "path": path, "method": "GET", "headers": [(b"host", b"127.0.0.1:8700")], "client": ("127.0.0.1", 1)}
        assert guards.problem(scope, main.world.settings)[1] == "NOT_FOUND", path
    assert client.get("/static//demo/app.js").status_code == 404


def test_internal_error_hides_kind_outside_local(client, monkeypatch):
    """이 컴퓨터에서만 연 시연은 오류 종류를 보이고, 폰·외부에 연 서버는 숨긴다(로그에만)."""
    def boom():
        raise RuntimeError("시연 중 사고")

    monkeypatch.setattr(main.world, "state", boom)
    quiet = TestClient(app, raise_server_exceptions=False)
    assert "RuntimeError" in quiet.get("/api/state").json()["error"]["message"]
    _settings(monkeypatch, host="0.0.0.0", public_host="192.168.0.5")
    r = quiet.get("/api/state")
    assert r.status_code == 500 and _code(r) == "INTERNAL" and "RuntimeError" not in r.json()["error"]["message"]
    _settings(monkeypatch, host="127.0.0.1", public_host="", public_origin="https://wallet.example")   # 리버스 프록시 뒤
    assert "RuntimeError" not in quiet.get("/api/state").json()["error"]["message"]


# 시작 검사 --------------------------------------------------------------


def _start(monkeypatch, capsys, **env):
    import app.__main__ as entry

    base = {"HOST": "0.0.0.0", "PORT": "8799", "ADMIN_PASSWORD_ISSUER": "s1-secret", "ADMIN_PASSWORD_OPERATOR": "s2-secret",
            "ADMIN_PASSWORD_CITY": "s3-secret", "ADMIN_PASSWORD_AUDITOR": "s4-secret", "POS_PIN": "4821",
            "PUBLIC_HOST": "192.168.0.5", "PUBLIC_ORIGIN": "", "SSL_CERTFILE": "", "SSL_KEYFILE": "", "DEMO_API_ENABLED": "1",
            "TRUSTED_PROXY": ""}
    for k, v in {**base, **env}.items():
        monkeypatch.setenv(k, v)
    calls = []
    monkeypatch.setattr(entry.uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(entry, "_port_free", lambda host, port: True)
    code = entry.main()
    return code, capsys.readouterr().out, calls


def test_public_host_startup_checks(monkeypatch, capsys, tmp_path):
    code, out, calls = _start(monkeypatch, capsys, ADMIN_PASSWORD_CITY="")              # 기본 비밀번호(dev-daegu)
    assert code == 1 and "ADMIN_PASSWORD_*" in out and not calls
    code, out, calls = _start(monkeypatch, capsys, POS_PIN="0000")
    assert code == 1 and "POS_PIN" in out and not calls
    code, out, calls = _start(monkeypatch, capsys, PUBLIC_HOST="")
    assert code == 1 and "PUBLIC_HOST" in out and not calls
    code, out, calls = _start(monkeypatch, capsys, SSL_CERTFILE=str(tmp_path / "없는.pem"), SSL_KEYFILE=str(tmp_path / "없는.key"))
    assert code == 1 and "인증서" in out and not calls

    code, out, calls = _start(monkeypatch, capsys)
    assert code == 0 and len(calls) == 1 and calls[0][1]["host"] == "0.0.0.0" and calls[0][1]["port"] == 8799
    assert calls[0][1]["proxy_headers"] is False   # 전달 헤더로 클라이언트 주소(루프백 판정 · 속도 제한 키)를 바꿀 수 없다
    assert "/demo" in out and "이 컴퓨터에서만" in out and "ssl_certfile" not in calls[0][1]

    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("-", encoding="utf-8")
    key.write_text("-", encoding="utf-8")
    code, out, calls = _start(monkeypatch, capsys, PUBLIC_HOST="", PUBLIC_ORIGIN="https://wallet.example",
                              SSL_CERTFILE=str(cert), SSL_KEYFILE=str(key))
    assert code == 0 and calls[0][1]["ssl_certfile"] == str(cert) and calls[0][1]["ssl_keyfile"] == str(key)
    assert "TRUSTED_PROXY" in out and "리버스 프록시를 거친 요청" in out
    code, out, calls = _start(monkeypatch, capsys, PUBLIC_ORIGIN="https://wallet.example", TRUSTED_PROXY="127.0.0.1")
    assert code == 0 and calls[0][1]["proxy_headers"] is True and calls[0][1]["forwarded_allow_ips"] == "127.0.0.1"

    # 이 컴퓨터에서만 열면 기본값으로도 켜진다(로컬 시연)
    code, out, calls = _start(monkeypatch, capsys, HOST="127.0.0.1", ADMIN_PASSWORD_ISSUER="", POS_PIN="", PUBLIC_HOST="")
    assert code == 0 and len(calls) == 1 and "/demo" not in out
