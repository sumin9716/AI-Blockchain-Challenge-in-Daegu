"""Render 배포(render.yaml)와 공개 시연 보호 장치(app/services/public_demo.py).

- 설정: RENDER_EXTERNAL_URL 이 공개 주소가 되고, Render(RENDER 환경 변수)에서는 공개 시연이 기본으로 켜진다.
  TRUSTED_PROXY=render 는 Render 내부망 + Cloudflare 대역이다.
- 프록시: Render 앞단이 붙이는 X-Forwarded-For(실측 모양 "손님이 지어 보낸 값, 손님, Cloudflare, 10.x")에서 손님 주소를
  고르고, X-Forwarded-Proto=https 로 세션 쿠키에 Secure 가 붙는다. 앞쪽을 지어 보내도 로그인 잠금을 피하지 못한다.
- 시작 검사: 공개 시연이면 관리자 비밀번호 12자 이상·서로 다름, PIN 6자리 이상.
- 공개 시연: 방문자마다 같은 데모 주민의 다른 가구(다 차면 409 POOL_EXHAUSTED) · 오래된 대기 신청 자동 반려 ·
  모두에게 영향을 주는 조치(사업 종료·유출 대응 키 교체·과거 키 폐기·발급기관 정지·가맹점 정지)의 확인과 자동 복구 ·
  자동/수동 초기화 · 창구 로그인 속도 제한.
- 잠금: 결제 분석의 계산과 초기화의 새 체인 배포는 world.lock 밖에서 — 다른 방문자를 세우지 않는다.
- 클라이언트 키: IPv6 는 /64 로 묶고, 단말 PIN 실패에는 전체 한도가 있다.
- 배포 파일: render.yaml 의 값(자동 배포 끔), requirements-deploy.txt 가 requirements.txt 범위 안의 시험한 판인지.
네트워크 없이 돈다.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main
from _browser_role import Citizen, Pos, Staff, enroll, restaurants
from app.api import guards
from app.config import RENDER_PROXIES, expand_trusted_proxy, load_settings
from app.main import app
from app.services import clock, public_demo, ratelimit, residents, sessions
from app.world import MerchantDirectory

REPO = Path(__file__).resolve().parents[1]
SITE = "daegu-wallet.onrender.com"
ORIGIN = f"https://{SITE}"
STRONG = {"ADMIN_PASSWORD_ISSUER": "seogu-Strong-0001", "ADMIN_PASSWORD_OPERATOR": "imbank-Strong-0002",
          "ADMIN_PASSWORD_CITY": "daegu-Strong-0003", "ADMIN_PASSWORD_AUDITOR": "audit-Strong-0004", "POS_PIN": "482913"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fresh(client):
    r = client.post("/api/demo/reset")
    assert r.status_code == 200, r.text
    return client


def _settings(monkeypatch, **changes):
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, **changes))


def _err(r) -> str:
    return r.json()["error"]["code"]


# ── 설정 ─────────────────────────────────────────────────────────


def test_render_environment_sets_public_origin_and_public_demo(monkeypatch):
    for k in ("PUBLIC_ORIGIN", "PUBLIC_DEMO", "RENDER", "RENDER_EXTERNAL_URL", "TRUSTED_PROXY"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings()
    assert s.public_origin == "" and s.public_demo is False and s.trusted_proxy == ""

    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", ORIGIN + "/")
    monkeypatch.setenv("TRUSTED_PROXY", " render , 192.0.2.1 ")
    s = load_settings()
    assert s.public_origin == ORIGIN and s.public_demo is True
    assert s.trusted_proxy.split(",") == list(RENDER_PROXIES) + ["192.0.2.1"]
    assert {"10.0.0.0/8", "172.16.0.0/12", "100.64.0.0/10", "172.64.0.0/13", "104.16.0.0/13", "2606:4700::/32"} <= set(
        s.trusted_proxy.split(","))

    monkeypatch.setenv("PUBLIC_ORIGIN", "https://wallet.example")   # 직접 적은 값이 먼저
    monkeypatch.setenv("PUBLIC_DEMO", "0")                          # Render 에서도 끌 수 있다
    s = load_settings()
    assert s.public_origin == "https://wallet.example" and s.public_demo is False
    assert expand_trusted_proxy("") == "" and expand_trusted_proxy("127.0.0.1") == "127.0.0.1"


# ── 시작 검사 ──────────────────────────────────────────────────────


def _start(monkeypatch, capsys, **env):
    import app.__main__ as entry

    base = {"HOST": "0.0.0.0", "PORT": "10000", "RENDER": "true", "RENDER_EXTERNAL_URL": ORIGIN, "PUBLIC_HOST": "",
            "PUBLIC_ORIGIN": "", "PUBLIC_DEMO": "", "TRUSTED_PROXY": "render", "DEMO_API_ENABLED": "0", "SSL_CERTFILE": "",
            "SSL_KEYFILE": "", **STRONG}
    for k, v in {**base, **env}.items():
        monkeypatch.setenv(k, v)
    calls = []
    monkeypatch.setattr(entry.uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(entry, "_port_free", lambda host, port: True)
    code = entry.main()
    return code, capsys.readouterr().out, calls


def test_render_startup_runs_with_strong_secrets(monkeypatch, capsys):
    code, out, calls = _start(monkeypatch, capsys)
    assert code == 0 and len(calls) == 1, out
    kw = calls[0][1]
    assert kw["host"] == "0.0.0.0" and kw["port"] == 10000 and kw["proxy_headers"] is True
    assert kw["forwarded_allow_ips"].split(",")[0] == "10.0.0.0/8" and "172.64.0.0/13" in kw["forwarded_allow_ips"]
    assert ORIGIN in out and "공개 시연 모드" in out and "TRUSTED_PROXY" not in out
    for secret in STRONG.values():
        assert secret not in out


@pytest.mark.parametrize("env, needle", [
    ({"ADMIN_PASSWORD_CITY": "short-pass"}, "ADMIN_PASSWORD_CITY"),                      # 12자 미만
    ({"ADMIN_PASSWORD_AUDITOR": STRONG["ADMIN_PASSWORD_ISSUER"]}, "서로 달라야"),         # 같은 비밀번호
    ({"POS_PIN": "4821"}, "POS_PIN"),                                                   # 6자리 미만
    ({"ADMIN_PASSWORD_ISSUER": ""}, "ADMIN_PASSWORD_*"),                                # 기본값
    ({"RENDER_EXTERNAL_URL": ""}, "PUBLIC_HOST"),                                        # 공개 주소 없음
    ({"PUBLIC_ORIGIN": "daegu-wallet.onrender.com"}, "PUBLIC_ORIGIN"),                   # 모양이 틀림
])
def test_public_demo_refuses_weak_settings(monkeypatch, capsys, env, needle):
    code, out, calls = _start(monkeypatch, capsys, **env)
    assert code == 1 and not calls and needle in out, out
    for secret in STRONG.values():
        assert secret not in out


def test_same_wifi_demo_keeps_old_rules(monkeypatch, capsys):
    """공개 시연이 아니면(같은 와이파이 폰 시연) 예전 기준 그대로 — 짧은 비밀번호·4자리 PIN 도 켜진다."""
    code, out, calls = _start(monkeypatch, capsys, RENDER="", RENDER_EXTERNAL_URL="", PUBLIC_HOST="192.168.0.5",
                              TRUSTED_PROXY="", ADMIN_PASSWORD_CITY="s3-secret", POS_PIN="4821")
    assert code == 0 and len(calls) == 1 and calls[0][1]["proxy_headers"] is False and "공개 시연 모드" not in out


# ── 프록시 · 쿠키 · 상태 확인 · 입구 ───────────────────────────────────


def _render_proxy(peer: str = "10.27.7.29"):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    return TestClient(ProxyHeadersMiddleware(app, trusted_hosts=expand_trusted_proxy("render")), client=(peer, 4000),
                      base_url=f"http://{SITE}")


def test_render_forwarded_headers_pick_the_real_visitor(client, monkeypatch, caplog):
    """Render 실측 모양: X-Forwarded-For = 지어 보낸 값, 손님, Cloudflare, Render 내부. 손님 키는 손님 주소다."""
    _settings(monkeypatch, public_origin=ORIGIN, trusted_proxy=expand_trusted_proxy("render"))
    monkeypatch.setattr(guards, "_proxy_noted", False)
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    proxied = _render_proxy()

    def login(visitor: str, password: str, spoof: str = "203.0.113.9"):
        xff = f"{spoof},{visitor}, 172.68.245.44, 10.25.18.179"
        return proxied.post("/api/admin/session", headers={"X-Forwarded-For": xff, "X-Forwarded-Proto": "https"},
                            json={"role": "city", "password": password, "staff_name": "대구시 시험담당"})

    good = main.world.settings.admin_password("city")
    with caplog.at_level("WARNING", logger="daegu-wallet"):
        r = login("160.79.106.135", good)
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
    diag = [x.getMessage() for x in caplog.records if "프록시 진단" in x.getMessage()]
    assert len(diag) == 1 and "4단계" in diag[0] and "공인 주소" in diag[0] and "scheme=https" in diag[0]
    assert "160.79" not in diag[0]   # 주소 값은 로그에 남기지 않는다
    for spoof in ("1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"):
        assert _err(login("160.79.106.135", "틀린 비밀번호", spoof)) == "BAD_LOGIN"
    r = login("160.79.106.135", good, "9.9.9.9")                 # 앞쪽을 또 바꿔도 같은 손님
    assert r.status_code == 429 and _err(r) == "LOGIN_LOCKED"
    assert login("198.51.100.7", good).status_code == 200      # 다른 손님은 잠기지 않는다
    r = proxied.get("/api/state", headers={"X-Forwarded-For": "127.0.0.1"})   # 기존 /api/* 는 프록시 너머에서 막힌다
    assert r.status_code == 403 and _err(r) == "DEMO_LOCAL_ONLY"


def test_proxy_outside_trusted_range_is_reported(client, monkeypatch, caplog):
    """프록시 주소를 믿지 않으면 손님 자리에 사설 주소가 남는다 — 진단 줄이 그렇다고 알린다. Secure 는 공개 주소로 정한다."""
    _settings(monkeypatch, public_origin=ORIGIN, trusted_proxy="192.0.2.1")
    monkeypatch.setattr(guards, "_proxy_noted", False)
    c = TestClient(app, client=("10.9.0.1", 1), base_url=f"http://{SITE}")
    with caplog.at_level("WARNING", logger="daegu-wallet"):
        r = c.post("/api/admin/session", headers={"X-Forwarded-For": "160.79.106.135, 10.25.18.179"},
                   json={"role": "auditor", "password": main.world.settings.admin_password("auditor"), "staff_name": "감사 시험담당"})
        c.get("/healthz", headers={"X-Forwarded-For": "160.79.106.135"})
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
    diag = [x.getMessage() for x in caplog.records if "프록시 진단" in x.getMessage()]
    assert len(diag) == 1 and "사설 주소" in diag[0] and "TRUSTED_PROXY 밖" in diag[0]


def test_cookie_secure_follows_public_origin(client, monkeypatch):
    c = TestClient(app, client=("10.9.0.1", 1))

    def cookie(host: str) -> str:
        r = c.post("/api/admin/session", headers={"Host": host},
                   json={"role": "auditor", "password": main.world.settings.admin_password("auditor"), "staff_name": "감사 시험담당"})
        assert r.status_code == 200, r.text
        return r.headers["set-cookie"].lower()

    assert "secure" not in cookie("testserver")
    _settings(monkeypatch, public_origin=ORIGIN)
    assert "secure" in cookie(SITE) and "samesite=strict" in cookie(SITE) and "httponly" in cookie(SITE)
    assert "secure" not in cookie("127.0.0.1:10000")      # 컨테이너 안에서 http 로 연 경우
    _settings(monkeypatch, public_origin=f"http://{SITE}")
    assert "secure" not in cookie(SITE)


def test_rejected_host_is_logged_once(client, monkeypatch, caplog):
    monkeypatch.setattr(guards, "_bad_hosts_logged", set())
    with caplog.at_level("WARNING", logger="daegu-wallet"):
        for host in ("10.1.2.3:10000", "10.1.2.3:10000", "a.example", "b.example", "c.example", "d.example", "e.example"):
            assert client.get("/app", headers={"Host": host}).status_code == 400
    lines = [r.getMessage() for r in caplog.records if "허용하지 않는 Host" in r.getMessage()]
    assert len(lines) == guards.BAD_HOST_LOG_LIMIT == 5
    assert "'10.1.2.3:10000'" in lines[0] and "PUBLIC_ORIGIN" in lines[0] and not any("e.example" in x for x in lines)


def test_healthz_is_light_and_ignores_host(client, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("상태 확인이 세계를 건드렸다")

    monkeypatch.setattr(main.world, "now", boom)
    for host in ("testserver", SITE, "10.25.18.179:10000", "evil.example"):
        r = client.get("/healthz", headers={"Host": host})
        assert r.status_code == 200 and r.json() == {"ok": True}, host
        assert r.headers["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert client.head("/healthz").status_code == 200
    assert client.post("/healthz").status_code == 405
    assert client.get("/healthz/x", headers={"Host": "evil.example"}).status_code == 400   # 다른 경로는 그대로 Host 검사


def test_entrance_hides_closed_demo_link_and_explains_public_demo(client, monkeypatch):
    r = client.get("/")
    assert r.status_code == 200 and 'href="/demo"' in r.text and "public-demo-note" not in r.text
    _settings(monkeypatch, demo_api_enabled=False)
    r = client.get("/")
    assert r.status_code == 200 and 'href="/demo"' not in r.text and "entry-demo" not in r.text
    assert 'href="/app"' in r.text and "</main>" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"] and r.headers["content-type"].startswith("text/html")
    _settings(monkeypatch, public_demo=True)
    r = client.get("/")
    assert 'href="/demo"' not in r.text and 'data-testid="public-demo-note"' in r.text and "함께 씁니다" in r.text
    assert "<script" not in r.text and "style=" not in r.text   # CSP(script-src·style-src 'self')를 지킨다


# ── 공개 시연: 데모 주민 가구 배정 ───────────────────────────────────


def test_two_visitors_choosing_the_same_resident_do_not_block_each_other(fresh, monkeypatch):
    _settings(monkeypatch, public_demo=True)
    assert fresh.get("/api/citizen/residents").json()["pool"] is True
    issuer = Staff(app, "issuer")
    a, b = Citizen(app, client=("203.0.113.1", 1)), Citizen(app, client=("203.0.113.2", 1))
    la, lb = a.login("R-101"), b.login("R-101")
    ra, rb = la["resident"]["resident_id"], lb["resident"]["resident_id"]
    assert (ra, rb) == ("R-101-001", "R-101-002")
    assert la["resident"]["persona"] == "R-101" and la["resident"]["display_name"] == "박서연 (데모 001)"
    assert a.me()["resident"] == {"resident_id": ra, "display_name": "박서연 (데모 001)", "district": "서구", "persona": "R-101"}

    # 둘 다 신청을 걸어 둘 수 있다 — 한 사람의 대기 신청이 다른 사람을 막지 않는다(REQUEST_PENDING 없음)
    qa, qb = a.request_credential(), b.request_credential()
    assert qa.status_code == 201 and qb.status_code == 201, (qa.text, qb.text)
    assert a.login("R-101")["resident"]["resident_id"] == ra            # 같은 카드를 다시 누르면 하던 가구를 잇는다
    third = Citizen(app, client=("203.0.113.3", 1))
    assert third.login("R-101")["resident"]["resident_id"] == "R-101-003"   # 신청이 걸린 가구는 새 방문자에게 주지 않는다

    # 둘 다 끝까지 — 서로 다른 가구라 둘 다 지급을 받는다
    for c, q in ((a, qa), (b, qb)):
        rid = q.json()["request"]["request_id"]
        assert issuer.post(f"/issuer/requests/{rid}/approve").status_code == 200
        c.pickup_and_ack(rid)
        out = c.apply()
        assert out.status_code == 200 and out.json()["result"] == "granted", out.text
    items = issuer.get("/issuer/ledger").json()["items"]
    assert sorted(i["resident_id"] for i in items) == [ra, rb]
    assert all(i["name_masked"] == "박*연" for i in items)                   # 대장은 가린 이름 그대로(번호 꼬리 없이)

    # 다른 폰에서 번호로 이어 하기(분실·기기 변경 재발급 시연)
    other_phone = Citizen(app, client=("203.0.113.4", 1))
    assert other_phone.login(ra)["resident"]["resident_id"] == ra
    assert other_phone.me()["active_credential"] is not None


def test_pool_is_off_outside_public_demo(fresh):
    r = fresh.get("/api/citizen/residents").json()
    assert r["pool"] is False and [i["resident_id"] for i in r["items"]] == ["R-101", "R-102", "R-103", "R-104"]
    c = Citizen(app)
    assert c.login("R-101")["resident"] == {"resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구",
                                            "persona": "R-101"}


def test_pool_ids_and_assignment_rules(fresh, monkeypatch):
    _settings(monkeypatch, public_demo=True)
    assert residents.POOL_SIZE == 500
    r = residents.get("R-104-500")
    assert r["subject"] == "household-app-0104-500" and r["eligible"] is False and r["claims"] == residents.RESIDENTS["R-104"]["claims"]
    for bad in ("R-101-000", "R-101-501", "R-105-001", "R-101-01", "R-101-1", "r-101-001", "R-101-0001"):
        with pytest.raises(Exception) as e:
            residents.get(bad)
        assert getattr(e.value, "code", None) == "UNKNOWN_RESIDENT", bad
    with pytest.raises(Exception) as e:
        residents.assign(main.world, "R-999")
    assert e.value.code == "UNKNOWN_RESIDENT"


def test_full_pool_never_hands_out_a_used_household(fresh, monkeypatch):
    """반증된 주장(30가구 뒤 겹침)의 회귀 시험: 다 차면 오래 쉬던 세션의 가구만 다시 쓰고, 그것도 없으면 409 POOL_EXHAUSTED."""
    _settings(monkeypatch, public_demo=True)
    monkeypatch.setattr(residents, "POOL_SIZE", 3)
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0)
    issuer = Staff(app, "issuer")
    visitors = [Citizen(app, client=(f"203.0.113.{60 + i}", 1)) for i in range(5)]
    got = [v.login("R-101")["resident"]["resident_id"] for v in visitors[:3]]
    assert got == ["R-101-001", "R-101-002", "R-101-003"]
    q = visitors[0].request_credential()                                     # 001 은 신청까지 — 다시 주지 않는다
    assert q.status_code == 201
    assert issuer.post(f"/issuer/requests/{q.json()['request']['request_id']}/approve").status_code == 200
    r = visitors[3].http.post("/api/citizen/office/session", json={"resident_id": "R-101"})
    assert r.status_code == 409 and _err(r) == "POOL_EXHAUSTED" and "초기화" in r.json()["error"]["message"]

    # 10분 넘게 신청 없이 세션만 잡힌 가구(002·003)는 다시 쓴다 — 예전 세션은 끊긴다(주인은 다시 확인하면 새 가구)
    monkeypatch.setattr(clock, "wall", lambda: t0 + residents.POOL_IDLE_SECONDS)
    assert visitors[3].login("R-101")["resident"]["resident_id"] == "R-101-002"
    assert visitors[1].http.get("/api/citizen/office/me").status_code == 401
    assert visitors[4].login("R-101")["resident"]["resident_id"] == "R-101-003"
    r = Citizen(app, client=("203.0.113.70", 1)).http.post("/api/citizen/office/session", json={"resident_id": "R-101"})
    assert _err(r) == "POOL_EXHAUSTED"                                       # 신청·발급한 001 은 끝까지 겹쳐 주지 않는다
    assert Citizen(app, client=("203.0.113.71", 1)).login("R-102")["resident"]["resident_id"] == "R-102-001"   # 다른 주민은 따로


def test_office_login_is_rate_limited_on_public_demo(fresh, monkeypatch):
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0 - t0 % 60 + 1)
    c = TestClient(app, client=("203.0.113.50", 1))
    for _ in range(40):   # 공개 시연이 아니면 제한 없음(같은 와이파이 시연·시험)
        assert c.post("/api/citizen/office/session", json={"resident_id": "R-102"}).status_code == 200
    _settings(monkeypatch, public_demo=True)
    fresh.post("/api/demo/reset")
    limit = ratelimit.OFFICE_SESSION_PER_CLIENT
    assert limit * residents.POOL_IDLE_SECONDS // 60 < residents.POOL_SIZE   # 한 클라이언트가 10분에 한 주민의 가구를 다 잡지 못한다
    codes = [c.post("/api/citizen/office/session", json={"resident_id": "R-102"}).status_code for _ in range(limit + 1)]
    assert codes[:limit] == [200] * limit and codes[limit] == 429
    assert len(main.world.store.citizen_sessions) == 1                      # 같은 쿠키라 예전 세션은 끝낸다
    assert TestClient(app, client=("203.0.113.51", 1)).post("/api/citizen/office/session",
                                                            json={"resident_id": "R-102"}).status_code == 200


def test_eligibility_revoke_flips_only_the_pooled_household(fresh, monkeypatch):
    """공개 시연의 폐기 → 재신청 → '판정과 다르게 승인' 이야기: 자격 사유 폐기는 번호 붙은 가구(R-101-001)의 모의 판정을
    '대상 아님 — 폐기 사유'로 바꾼다 — 그 가구만. (회귀: 예전엔 데모 주민 번호 R-101 만 키로 받아 풀 가구의 폐기가 판정을
    바꾸지 못했는데 API 는 assessment_changed=True 라고 답했다.)"""
    _settings(monkeypatch, public_demo=True)
    issuer = Staff(app, "issuer")
    a = Citizen(app, client=("203.0.113.90", 1))
    assert a.login("R-101")["resident"]["resident_id"] == "R-101-001"
    a, _ = enroll(app, "R-101", issuer, a)                                   # 같은 카드를 다시 눌러도 001 을 잇는다
    idx = a.wallet_view()["grant"]["status_idx"]
    assert issuer.get("/issuer/ledger").json()["items"][0]["resident_id"] == "R-101-001"

    rv = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "eligibility", "public_reason": "가구 소득이 지원 기준을 넘었습니다.",
                                                      "internal_note": "10월 소득 재조사"})
    assert rv.status_code == 200 and rv.json()["assessment_changed"] is True, rv.text
    hit = residents.assessment("R-101-001")
    assert hit["eligible"] is False and hit["after_revoke"] is True and hit["reasons"] == ["폐기 사유: 가구 소득이 지원 기준을 넘었습니다."]
    for untouched in ("R-101-002", "R-101"):                                # 다른 가구·카드 자체는 그대로
        assert residents.assessment(untouched) == {"eligible": True, "children": 1, "reasons": [], "source": residents.SOURCE,
                                                   "after_revoke": False}
    assert a.wallet_view()["blocked_reason"] == "CredentialRevoked"

    # 같은 가구가 스스로 다시 신청하면 판정이 '대상 아님 — 폐기 사유' — 승인은 409, 소명 메모가 있어야 판정과 다르게 승인
    a.login("R-101")
    rid = a.request_credential(kind="reissue", reason="key_rotated").json()["request"]["request_id"]
    item = issuer.get(f"/issuer/requests/{rid}").json()["request"]
    assert item["resident"]["resident_id"] == "R-101-001"
    assert item["assessment"]["eligible"] is False and item["assessment"]["after_revoke"] is True
    r = issuer.post(f"/issuer/requests/{rid}/approve")
    assert r.status_code == 409 and _err(r) == "NOT_ELIGIBLE"
    ok = issuer.post(f"/issuer/requests/{rid}/approve", {"override_note": "소명 자료(소득 증빙) 확인 — 기준 이내"})
    assert ok.status_code == 200, ok.text
    actions = Staff(app, "auditor").get("/audit/actions").json()["items"]
    assert any(x["action"] == "issuer.approve_after_revoke" and x["target"] == rid for x in actions)

    # 새 방문자는 폐기 판정이 남은 001 을 받지 않고, 002 의 판정은 멀쩡해 바로 승인된다
    b = Citizen(app, client=("203.0.113.91", 1))
    assert b.login("R-101")["resident"]["resident_id"] == "R-101-002"
    rid_b = b.request_credential().json()["request"]["request_id"]
    assert issuer.get(f"/issuer/requests/{rid_b}").json()["request"]["assessment"]["after_revoke"] is False
    assert issuer.post(f"/issuer/requests/{rid_b}/approve").status_code == 200
    # 대장 밖 번호는 조용히 False — 알 수 없는 주민의 판정을 만들지 않는다
    assert residents.mark_ineligible("R-999-001", "x") is False and residents.mark_ineligible("", "x") is False


def test_citizen_sessions_are_capped(fresh, monkeypatch):
    monkeypatch.setattr(sessions, "CITIZEN_SESSION_LIMIT", 3)
    w = main.world
    tokens = []
    for i in range(5):
        monkeypatch.setattr(clock, "wall", lambda i=i: 2_000_000_000 + i)
        tokens.append(sessions.create_citizen(w, "R-101")["token"])
    assert len(w.store.citizen_sessions) == 3 and set(w.store.citizen_sessions) == set(tokens[2:])


# ── 공개 시연: 대기 신청 자동 반려 ───────────────────────────────────


def test_stale_pending_requests_are_closed_on_public_demo(fresh, monkeypatch):
    a = Citizen(app)
    a.login("R-101")
    q = a.request_credential()
    assert q.status_code == 201
    rid = q.json()["request"]["request_id"]
    real_wall = clock.wall
    t0 = real_wall()
    monkeypatch.setattr(clock, "wall", lambda: t0 + public_demo.PENDING_TTL + 5)
    issuer = Staff(app, "issuer")
    a.login("R-101")                                                          # 창구 세션(60분)도 지났다 — 다시 확인
    assert a.me()["requests"][0]["status"] == "pending"                      # 공개 시연이 아니면 그대로 둔다
    _settings(monkeypatch, public_demo=True)
    me = issuer.get("/me").json()
    assert {t["key"]: t["count"] for t in me["todo"]}["issuer.requests"] == 0
    got = a.me()["requests"][0]
    assert got["request_id"] == rid and got["status"] == "rejected" and got["public_reason"] == public_demo.EXPIRED_REASON
    actions = main.world.store.actions
    assert any(x["action"] == "issuer.auto_close" and x["target"] == rid and x["staff"] == "자동 정리" for x in actions)
    monkeypatch.setattr(clock, "wall", real_wall)                            # 키 소유 증명의 iat 는 실제 시계로 검사된다
    assert a.request_credential().status_code == 201                          # 다시 신청할 수 있다


# ── 공개 시연: 사업 종료 · 초기화 ─────────────────────────────────────


def test_program_end_needs_public_confirmation_and_resets_later(fresh, monkeypatch):
    _settings(monkeypatch, public_demo=True, public_demo_end_reset_minutes=20)
    op = Staff(app, "operator")
    info = op.get("/operator/program").json()["public_demo"]
    assert info["enabled"] is True and info["end_reset_minutes"] == 20 and info["end_reset_at"] is None
    r = op.post("/operator/program/advance-to-end")
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    assert op.get("/operator/program").json()["ended"] is False
    r = op.post("/operator/program/advance-to-end", {"confirm_public": True})
    assert r.status_code == 200 and r.json()["ended"] is True, r.text
    ended_at = main.world.store.demo_disrupted_at
    assert r.json()["public_demo"]["end_reset_at"] == ended_at + 20 * 60 and r.json()["public_demo"]["disrupted"] == "사업 종료"
    assert public_demo.due(main.world, ended_at + 20 * 60 - 1) is None
    assert public_demo.due(main.world, ended_at + 20 * 60) == "사업 종료 시연 뒤 자동 초기화"
    old = main.world.store.world_id
    out = public_demo.reset(main.world, public_demo.due(main.world, ended_at + 20 * 60))
    assert out["reset"] is True and out["world_id"] != old and main.world.store.demo_disrupted_at is None
    assert main.world.now() <= main.world.valid_until                         # 다시 사업 기간 안
    assert op.get("/me").status_code == 401                                   # 초기화는 모든 로그인을 끊는다
    assert main.world.store.actions[-1]["action"] == "demo.reset" and main.world.store.actions[-1]["role"] == "demo"


def test_program_end_without_public_demo_is_unchanged(fresh):
    op = Staff(app, "operator")
    assert op.get("/operator/program").json()["public_demo"]["enabled"] is False
    r = op.post("/operator/program/advance-to-end")
    assert r.status_code == 200 and r.json()["ended"] is True
    assert public_demo.due(main.world, clock.wall() + 10 ** 7) is None


def test_daily_reset_schedule():
    kst = public_demo.KST
    from datetime import datetime

    def ts(*a):
        return int(datetime(*a, tzinfo=kst).timestamp())

    assert public_demo.next_daily_reset(ts(2026, 10, 8, 3, 59), 4) == ts(2026, 10, 8, 4, 0)
    assert public_demo.next_daily_reset(ts(2026, 10, 8, 4, 0), 4) == ts(2026, 10, 9, 4, 0)
    assert public_demo.next_daily_reset(ts(2026, 10, 8, 20, 0), 4) == ts(2026, 10, 9, 4, 0)
    assert public_demo.next_daily_reset(ts(2026, 10, 8, 20, 0), -1) is None


def test_daily_reset_is_due_after_the_hour(fresh, monkeypatch):
    _settings(monkeypatch, public_demo=True, public_demo_reset_hour=4)
    nxt = public_demo.status(main.world)["next_reset_at"]
    assert nxt > main.world.store.started_at
    assert public_demo.due(main.world, nxt - 1) is None and public_demo.due(main.world, nxt) == "매일 자동 초기화"
    _settings(monkeypatch, public_demo=True, public_demo_reset_hour=-1)
    assert public_demo.due(main.world, nxt + 10 ** 6) is None


def test_watcher_resets_when_due(fresh, monkeypatch):
    import asyncio
    import threading

    _settings(monkeypatch, public_demo=True)
    old = main.world.store.world_id
    monkeypatch.setattr(public_demo, "due", lambda world, now=None: "시험 초기화" if world.store.world_id == old else None)

    async def go():
        task = asyncio.create_task(public_demo.run(lambda: main.world, every=0.01))
        for _ in range(500):
            await asyncio.sleep(0.01)
            if main.world.store.world_id != old:
                break
        task.cancel()

    # 따로 스레드에서 돌린다 — 같은 pytest 실행의 e2e(Playwright 동기 API)가 메인 스레드에 이벤트 루프를 남겨 둘 수 있다
    t = threading.Thread(target=lambda: asyncio.run(go()))
    t.start()
    t.join(30)
    assert not t.is_alive(), "감시 루프가 30초 안에 끝나지 않았다"
    assert main.world.store.world_id != old and main.world.store.actions[-1]["note"] == "시험 초기화"


def test_city_can_reset_public_demo_and_stays_signed_in(fresh, monkeypatch):
    city, op = Staff(app, "city"), Staff(app, "operator")
    r = city.post("/city/demo-reset", {"confirm": True})
    assert r.status_code == 404 and _err(r) == "NOT_PUBLIC_DEMO"            # 공개 시연이 아니면 /demo 의 처음부터 다시를 쓴다
    _settings(monkeypatch, public_demo=True)
    assert city.get("/me").json()["public_demo"] is True
    assert op.post("/city/demo-reset", {"confirm": True}).status_code == 403  # 대구시 역할만
    r = city.post("/city/demo-reset", {})
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    old = main.world.store.world_id
    r = city.post("/city/demo-reset", {"confirm": True})
    assert r.status_code == 200 and r.json()["world_id"] != old, r.text
    assert city.get("/me").status_code == 200                                # 누른 사람의 로그인은 잇는다
    assert op.get("/me").status_code == 401                                  # 다른 사람은 다시 로그인
    last = main.world.store.actions[-1]
    assert (last["role"], last["staff"], last["action"]) == ("city", city.name, "demo.reset")


# ── 공개 시연: 모두에게 영향을 주는 조치 ─────────────────────────────────


def test_key_actions_need_public_confirmation_and_reset_later(fresh, monkeypatch):
    """유출 대응 키 교체·과거 키 폐기는 모든 방문자의 증명을 멈춘다 — 확인이 있어야 하고, 정해 둔 시간 뒤 처음 상태로."""
    _settings(monkeypatch, public_demo=True, public_demo_end_reset_minutes=20)
    issuer = Staff(app, "issuer")
    b, _ = enroll(app, "R-101", issuer, Citizen(app, client=("203.0.113.80", 1)))   # 다른 방문자 B 가 지급까지 받았다
    st = issuer.get("/me").json()["public_demo_status"]
    assert st["enabled"] is True and st["restore_minutes"] == 15 and st["end_reset_minutes"] == 20
    r = issuer.post("/issuer/keys/rotate", {"compromised": True, "note": "유출 대응(시험)"})
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    pay = b.pay(Pos(app, restaurants(main.world, 1)[0]).new_code(1000)["code"]).json()
    assert pay["ok"] is True                                                 # 확인 없이 누른 교체는 아무것도 바꾸지 않았다
    routine = issuer.post("/issuer/keys/rotate", {"compromised": False, "note": "정기 교체"})   # 정기 교체는 확인 없이
    assert routine.status_code == 200 and main.world.store.demo_disrupted_at is None
    old = routine.json()["old"]
    r = issuer.post(f"/issuer/keys/{old}/retire", {"note": "유출 확인(시험)"})
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    r = issuer.post(f"/issuer/keys/{old}/retire", {"note": "유출 확인(시험)", "confirm_public": True})
    assert r.status_code == 200 and r.json()["affected_credentials"] == 1
    at = main.world.store.demo_disrupted_at
    assert at is not None and public_demo.due(main.world, at + 20 * 60) == "과거 키 폐기 시연 뒤 자동 초기화"
    r = issuer.post("/issuer/keys/rotate", {"compromised": True, "note": "유출 대응(시험)", "confirm_public": True})
    assert r.status_code == 200 and main.world.store.demo_disrupted_at == at   # 기준은 처음 조치 하나


def test_without_public_demo_key_actions_need_no_confirmation(fresh):
    issuer = Staff(app, "issuer")
    r = issuer.post("/issuer/keys/rotate", {"compromised": True, "note": "유출 대응(시험)"})
    assert r.status_code == 200 and main.world.store.demo_disrupted_at is None
    assert "public_demo_status" not in issuer.get("/me").json()


def test_issuer_suspend_needs_confirmation_and_resumes_by_itself(fresh, monkeypatch):
    _settings(monkeypatch, public_demo=True, public_demo_restore_minutes=15)
    city = Staff(app, "city")
    r = city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검"})
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    assert city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검", "confirm_public": True}).status_code == 200
    t0 = clock.wall()
    assert public_demo.restore_due(main.world, t0 + 15 * 60 - 2) == 0
    assert public_demo.restore_due(main.world, t0 + 15 * 60 + 2) == 1
    assert city.get("/city/issuers").json()["items"][0]["active"] is True
    last = main.world.store.actions[-1]
    assert (last["action"], last["staff"]) == ("city.issuer_resume", "자동 복구") and not main.world.store.demo_restores
    # 담당자가 먼저 재개하면 자동 재개 예약은 지운다(재개는 확인 없이)
    assert city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검", "confirm_public": True}).status_code == 200
    assert city.post("/city/issuers/daegu-seogu/resume", {"note": "점검 완료"}).status_code == 200
    assert not main.world.store.demo_restores and public_demo.restore_due(main.world, t0 + 10 ** 6) == 0


def test_merchant_suspend_on_public_demo(fresh, monkeypatch):
    """방문자가 결제하는 가게는 확인이 있어야 하고, 모의 가맹점은 확인 없이 — 둘 다 정해 둔 시간 뒤 자동 해제."""
    _settings(monkeypatch, public_demo=True, public_demo_restore_minutes=15)
    op = Staff(app, "operator")
    body = {"public_reason": "결제 기록 확인 중", "note": "한도 결제 몰림 확인, 소명 요청", "checked": ["payments"]}
    real = restaurants(main.world, 1)[0]
    assert op.get(f"/operator/merchants/{real}/payments", days=30).status_code == 200
    r = op.post(f"/operator/merchants/{real}/suspend", body)
    assert r.status_code == 422 and _err(r) == "PUBLIC_CONFIRM_REQUIRED"
    assert op.post(f"/operator/merchants/{real}/suspend", {**body, "confirm_public": True}).status_code == 200
    sim = next(q["shop_id"] for q in op.post("/operator/fraud/scan").json()["queue"])
    assert op.get(f"/operator/merchants/{sim}/payments", days=30).status_code == 200
    assert op.post(f"/operator/merchants/{sim}/suspend", body).status_code == 200      # 모의 가맹점은 확인 없이
    assert set(main.world.store.demo_restores) == {("merchant", real), ("merchant", sim)}
    assert op.post(f"/operator/merchants/{sim}/restore", {"note": "소명 확인 — 해제"}).status_code == 200
    assert set(main.world.store.demo_restores) == {("merchant", real)}
    assert public_demo.restore_due(main.world, clock.wall() + 15 * 60 + 2) == 1

    def active(sid):
        return main.world.chain.voucher.functions.merchants(MerchantDirectory.address(sid)).call()[0]

    assert active(real) is True and active(sim) is True
    assert main.world.store.cases[real]["status"] == "restored"


def test_watcher_runs_due_restores(fresh, monkeypatch):
    import asyncio
    import threading

    _settings(monkeypatch, public_demo=True)
    calls = []
    monkeypatch.setattr(public_demo, "restore_due", lambda world, now=None: calls.append(world.store.world_id) or 0)
    main.world.store.demo_restores[("issuer", "daegu-seogu")] = 0

    async def go():
        task = asyncio.create_task(public_demo.run(lambda: main.world, every=0.01))
        for _ in range(300):
            await asyncio.sleep(0.01)
            if calls:
                break
        task.cancel()

    t = threading.Thread(target=lambda: asyncio.run(go()))
    t.start()
    t.join(30)
    assert not t.is_alive(), "감시 루프가 30초 안에 끝나지 않았다"
    assert calls and calls[0] == main.world.store.world_id


# ── 잠금: 무거운 일은 world.lock 밖에서 ─────────────────────────────────


def _lock_free_elsewhere(world) -> bool:
    """다른 스레드가 지금 world.lock 을 바로 얻을 수 있는가."""
    import threading

    got = []

    def probe():
        ok = world.lock.acquire(timeout=2)
        got.append(ok)
        if ok:
            world.lock.release()

    t = threading.Thread(target=probe)
    t.start()
    t.join(5)
    return got == [True]


def test_fraud_scan_computes_outside_the_world_lock(fresh, monkeypatch):
    """0.1 CPU 에서 첫 결제 분석이 잠금을 수십 초 잡아 모든 방문자가 멈추던 문제: 탐지 계산 중에도 잠금은 비어 있고,
    모의 가맹점 등록은 10곳씩 나눠 한다."""
    from app import fraud
    from app.world import SIM_REGISTER_CHUNK

    seen = []
    real_detect = fraud.detect

    def watched(*a, **kw):
        seen.append(_lock_free_elsewhere(main.world))
        return real_detect(*a, **kw)

    monkeypatch.setattr(fraud, "detect", watched)
    op = Staff(app, "operator")
    out = op.post("/operator/fraud/scan")
    assert out.status_code == 200 and seen == [True], out.text
    assert out.json()["registered"] == 120 and out.json()["counts"]["정지 권고"] > 0
    labels = [x["label"] for x in main.world.chain.log if x["label"].startswith("모의 가맹점 화이트리스트 등록")]
    assert len(labels) == 120 // SIM_REGISTER_CHUNK and labels[0].startswith("모의 가맹점 화이트리스트 등록 (1–10")
    again = op.post("/operator/fraud/scan").json()                           # 두 번째는 등록 없이 같은 결과
    assert again["registered"] == 0 and again["counts"] == out.json()["counts"]


def test_fraud_scan_reports_a_reset_in_between(fresh, monkeypatch):
    from app import fraud

    real_detect = fraud.detect

    def reset_meanwhile(*a, **kw):
        main.world.reset()
        return real_detect(*a, **kw)

    monkeypatch.setattr(fraud, "detect", reset_meanwhile)
    r = Staff(app, "operator").post("/operator/fraud/scan")
    assert r.status_code in (401, 409)                                       # 초기화가 로그인도 지웠을 수 있다
    if r.status_code == 409:
        assert _err(r) == "SCAN_STALE"
    assert main.world.monitor_report is None


def test_reset_deploys_the_new_chain_outside_the_world_lock(fresh, monkeypatch):
    from app.world import Chain

    seen = []
    real_connect = Chain.connect.__func__

    def watched(cls, settings, **kw):
        seen.append(_lock_free_elsewhere(main.world))
        return real_connect(cls, settings, **kw)

    monkeypatch.setattr(Chain, "connect", classmethod(watched))
    old = main.world.store.world_id
    public_demo.reset(main.world, "시험 초기화")
    assert seen == [True] and main.world.store.world_id != old
    assert len(main.world.merchants.whitelist) > 0 and main.world.issuer.kid == "daegu-seogu"


# ── 클라이언트 키 · 단말 PIN 전체 한도 ─────────────────────────────────


def test_client_key_groups_ipv6_by_64():
    from types import SimpleNamespace

    from app.api.deps import client_key

    def key(host):
        return client_key(SimpleNamespace(client=SimpleNamespace(host=host)))

    assert key("2001:db8:1:2:aaaa::1") == key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert key("2001:db8:1:3::1") != key("2001:db8:1:2::1")
    assert key("203.0.113.5") == "203.0.113.5" and key("::ffff:203.0.113.5") == "203.0.113.5"
    assert key("::1") == "::1" and key("testclient") == "testclient"
    assert client_key(SimpleNamespace(client=None)) == "unknown"


def test_pos_pin_failures_have_a_global_cap(fresh, monkeypatch):
    monkeypatch.setattr(ratelimit, "POS_FAIL_GLOBAL", 6)
    t0 = clock.wall()
    monkeypatch.setattr(clock, "wall", lambda: t0 - t0 % ratelimit.POS_FAIL_WINDOW + 1)
    shop = restaurants(main.world, 1)[0]

    def login(i, pin):
        c = TestClient(app, client=(f"198.51.100.{i}", 1))
        return c.post("/api/pos/session", json={"shop_id": shop, "pin": pin})

    for i in range(6):                                                      # 주소를 바꿔 가며 틀린다
        assert _err(login(i, "000000")) == "BAD_PIN"
    r = login(0, "000000")
    assert r.status_code == 429 and _err(r) == "TOO_MANY_ATTEMPTS"           # 실패한 적 있는 주소는 막는다
    assert login(0, main.world.settings.pos_pin).status_code == 429          # 맞는 PIN 이어도
    assert login(50, main.world.settings.pos_pin).status_code == 200        # 실패한 적 없는 가게는 그대로 들어간다


# ── 배포 파일 ──────────────────────────────────────────────────────


def _reqs(name: str) -> list:
    from packaging.requirements import Requirement

    out = []
    for line in (REPO / name).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-r"):
            out.append(Requirement(line))
    return out


def _canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


INDIRECT_PINS = {"scipy"}   # scikit-learn 이 끌어오는 간접 의존 — 결과에 영향을 주므로 배포 파일만 고정한다


@pytest.mark.parametrize("py", ["3.9", "3.10", "3.11", "3.12"])
def test_deploy_requirements_match_requirements_txt(py):
    """같은 패키지이고, 배포 판은 requirements.txt 와 같거나(고정) 그 범위 안의 시험한 판이다 — 파이썬 판마다."""
    env = {"python_version": py, "python_full_version": py + ".0"}

    def on(reqs):
        return [r for r in reqs if r.marker is None or r.marker.evaluate(env)]

    deploy, full = on(_reqs("requirements-deploy.txt")), on(_reqs("requirements.txt"))
    by_name = {_canon(r.name): r for r in full}
    names = set()
    for r in deploy:
        n = _canon(r.name)
        names.add(n)
        if n in INDIRECT_PINS:
            assert py not in ("3.9", "3.10") and str(r.specifier).startswith("=="), r
            continue
        assert n in by_name, f"requirements.txt 에 없는 패키지: {r}"
        f = by_name[n]
        assert r.extras == f.extras, r
        pins = [x.version for x in r.specifier if x.operator == "=="]
        if pins:
            assert f.specifier.contains(pins[0], prereleases=True), f"{r} 이 requirements.txt 범위({f}) 밖"
        else:
            assert r.specifier == f.specifier, r
    assert {_canon(r.name) for r in full} - names == {"pytest", "anthropic"}
    assert {"fastapi", "uvicorn", "web3", "eth-tester", "py-evm", "pyjwt", "cryptography", "scikit-learn", "numpy"} <= names
    if py not in ("3.9", "3.10"):   # Render(PYTHON_VERSION 3.11.x)는 결제 분석 라이브러리를 시험한 판 그대로 받는다
        ml = {_canon(r.name): str(r.specifier) for r in deploy if _canon(r.name) in {"numpy", "scikit-learn", "scipy"}}
        assert len(ml) == 3 and all(v.startswith("==") for v in ml.values()), ml


def test_app_does_not_import_anthropic_at_module_level():
    # 빼낸 anthropic 은 앱이 모듈을 읽을 때 가져오지 않는다(키가 있을 때만 함수 안에서)
    for py in (REPO / "app").rglob("*.py"):
        for line in py.read_text(encoding="utf-8").splitlines():
            assert not re.match(r"^(import anthropic|from anthropic)", line), py


def _render_service() -> dict:
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((REPO / "render.yaml").read_text(encoding="utf-8"))
    assert list(doc) == ["services"] and len(doc["services"]) == 1
    return doc["services"][0]


def test_render_yaml_follows_blueprint_spec():
    svc = _render_service()
    assert {k: svc[k] for k in ("type", "name", "runtime", "plan", "region", "branch")} == {
        "type": "web", "name": "daegu-wallet", "runtime": "python", "plan": "free", "region": "singapore",
        "branch": "main"}  # 합본 PR #8 병합 뒤 main 기준
    assert svc["buildCommand"] == "pip install -r requirements-deploy.txt" and svc["startCommand"] == "python -m app"
    # 자동 배포는 끈다 — 이 브랜치에 올라오는 작업 중 커밋이 공개 서버를 다시 배포해 시연 세계를 지우지 않게(수동 배포만)
    assert svc["healthCheckPath"] == guards.HEALTH_PATH and svc["autoDeployTrigger"] == "off" and "buildFilter" not in svc
    env = {e["key"]: e for e in svc["envVars"]}
    values = {k: e.get("value") for k, e in env.items() if "value" in e}
    assert re.fullmatch(r"3\.\d+\.\d+", values.pop("PYTHON_VERSION"))      # Render 는 x.y.z 를 요구한다
    assert values == {"HOST": "0.0.0.0", "CHAIN_MODE": "local", "MATCHING_ENGINE": "rule", "PUBLIC_DEMO": "1",
                      "DEMO_API_ENABLED": "0", "SERVE_SELFTEST": "0", "TRUSTED_PROXY": "render"}
    secrets_ = [k for k, e in env.items() if "value" not in e]
    assert sorted(secrets_) == sorted(["ADMIN_PASSWORD_ISSUER", "ADMIN_PASSWORD_OPERATOR", "ADMIN_PASSWORD_CITY",
                                       "ADMIN_PASSWORD_AUDITOR", "POS_PIN"])
    for k in secrets_:   # 팀장이 대시보드에서 직접 넣는다 — 생성값(generateValue)이면 아무도 값을 모른다
        assert env[k] == {"key": k, "sync": False}
    assert "PORT" not in env and not any(k.startswith(("ANTHROPIC", "DAEGU_ANTHROPIC")) for k in env)


def test_render_yaml_values_pass_the_startup_check(monkeypatch, capsys):
    svc = _render_service()
    env = {e["key"]: str(e["value"]) for e in svc["envVars"] if "value" in e}
    env.pop("PYTHON_VERSION")
    code, out, calls = _start(monkeypatch, capsys, **env)
    assert code == 0 and calls and calls[0][1]["port"] == 10000, out
