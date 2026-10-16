"""시민 API(/api/citizen) — 브라우저가 키를 들고, 서버는 공개키와 서명만 받는다(설계 5.3 · 6장 · 8.2).

행위자(시민·서구청·iM뱅크·단말)는 TestClient 를 따로 연다(tests/_browser_role.py). 시나리오마다 /api/demo/reset 으로
처음 상태에서 시작한다(초기화는 새 앱의 세션·신청·기록도 지운다).
"""
import dataclasses
import json
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import app.main as main
import app.world as world_mod
from _browser_role import NEED, BrowserWallet, Citizen, Pos, Staff, address_message, b64u, enroll, restaurants
from app import sdjwt
from app.main import app
from app.services import clock, enrollment, issuance, residents

IDENTITY = {"identity_check": {"method": "전화", "detail": "등록 연락처로 통화(시연)"}}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fresh(client):
    r = client.post("/api/demo/reset")
    assert r.status_code == 200, r.text
    return client


def _w():
    return main.world


def _supply() -> int:
    return int(_w().chain.voucher.functions.totalSupply().call())


def _payload(sd_jwt: str) -> dict:
    return json.loads(sdjwt.b64u_decode(sd_jwt.split("~")[0].split(".")[1]))


def _err(r) -> str:
    return r.json()["error"]["code"]


def _settings(monkeypatch, **changes):
    """서버 설정을 시험 동안만 바꾼다(tests/test_render_deploy.py 와 같은 모양) — 공개 시연 모드 등."""
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, **changes))


def test_full_citizen_journey_over_http(fresh):
    issuer = Staff(app, "issuer")
    a = Citizen(app)

    # 모의 본인확인 — 구청 창구 세션
    login = a.login("R-101")
    assert login["demo_identity"] is True and login["resident"]["resident_id"] == "R-101"
    assert "실제 본인확인은 하지 않았습니다" in login["notice"]

    # ① 키 소유 증명을 붙인 신청 — 서버는 공개키만 받는다
    r = a.request_credential()
    assert r.status_code == 201, r.text
    req = r.json()["request"]
    assert req["status"] == "pending" and req["kind"] == "new" and req["holder_thumbprint"] == a.wallet.thumbprint()
    rid = req["request_id"]

    # 서구청 대기열 → 승인
    queue = issuer.get("/issuer/requests", status="pending").json()
    assert [i["request_id"] for i in queue["items"]] == [rid]
    item = queue["items"][0]
    assert item["resident"]["demo_identity"] is True and item["assessment"]["eligible"] is True
    ok = issuer.post(f"/issuer/requests/{rid}/approve")
    assert ok.status_code == 200 and ok.json()["status"] == "approved", ok.text
    assert a.me()["requests"][0]["credential_ready"] is True

    # 받기(키 증명) · 수령 확인(토큰) → 서버 사본 삭제
    cred = a.pickup_and_ack(rid)
    assert cred["issuer_kid"] == "daegu-seogu" and cred["expires_at"] > cred["issued_at"]
    assert rid not in _w().store.deliveries
    assert a.pickup(rid).status_code == 410   # ALREADY_PICKED_UP — 서버에는 더 없다

    # ③ 주소 포함 요청 번호 → 제시(KB-JWT) + 주소 주인 서명 → 지급
    ch = a.challenge().json()
    assert ch["nonce"].endswith("." + a.address) and ch["aud"] == "urn:daegu:program:daegu-child-meal"
    assert ch["address_message"] == address_message(a.address, ch["nonce"])   # 지갑이 스스로 만든 문장과 같다
    out = a.apply(ch=ch).json()
    assert out["ok"] is True and out["result"] == "granted" and out["amount"] == 150000 and out["balance"] == 150000
    assert [s["state"] for s in out["verification"]["steps"]] == ["ok"] * 6
    assert out["tx"]["hash"].startswith("0x")

    # 단말 결제 요청 → 시민 결제 승인
    shop = restaurants(_w(), 1)[0]
    pos = Pos(app, shop)
    pr = pos.new_code(8000)
    assert len(pr["code"]) == 6 and pr["status"] == "waiting"
    paid = a.pay(pr["code"]).json()
    assert paid["ok"] is True and paid["balance"] == 142000 and paid["approval_no"].startswith("A")
    assert pos.status(pr["request_id"])["status"] == "approved"

    # 이용 내역(체인 색인)에 지급·결제
    view = a.wallet_view()
    assert view["balance"] == 142000 and view["blocked_reason"] is None
    assert view["grant"] == {"issuer_kid": "daegu-seogu", "status_idx": cred["status_idx"]}
    assert [(h["kind"], h["amount"]) for h in view["history"]] == [("pay", -8000), ("grant", 150000)]
    assert view["history"][0]["approval_no"] == paid["approval_no"] and view["history"][0]["merchant_name"]


def test_three_children_household_gets_three_shares(fresh):
    _, out = enroll(app, "R-102")
    assert out["ok"] is True and out["children"] == 3 and out["amount"] == 150000 * 3 and out["balance"] == 450000


def test_ineligible_resident_cannot_be_issued(fresh):
    issuer = Staff(app, "issuer")
    for rid_ in ("R-103", "R-104"):
        c = Citizen(app)
        c.login(rid_)
        req = c.request_credential().json()["request"]["request_id"]
        r = issuer.post(f"/issuer/requests/{req}/approve")
        assert r.status_code == 409 and _err(r) == "NOT_ELIGIBLE"
        if rid_ == "R-104":
            rej = issuer.post(f"/issuer/requests/{req}/reject", {
                "public_reason": "서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요.", "internal_note": "주소지 수성구 확인(내부)"})
            assert rej.status_code == 200 and rej.json()["status"] == "rejected"
            me = c.me()
            assert me["requests"][0]["status"] == "rejected"
            assert me["requests"][0]["public_reason"] == "서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요."
            assert "주소지 수성구" not in json.dumps(me, ensure_ascii=False)   # 내부 메모는 시민에게 보이지 않는다
            st = c.http.get(f"/api/citizen/office/credential-requests/{req}").json()
            assert st["status"] == "rejected" and "internal_note" not in st


def _walk(obj, out: list, seen: set, depth: int = 0) -> None:
    """World·Store 를 끝까지 훑어 값을 모은다(체인 연결 객체 안쪽은 빼고 — 거기에는 시민 키가 갈 일이 없다)."""
    if id(obj) in seen or depth > 12:
        return
    seen.add(id(obj))
    if isinstance(obj, (str, int, float, bytes, bool)) or obj is None:
        out.append(repr(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _walk(k, out, seen, depth + 1)
            _walk(v, out, seen, depth + 1)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for v in obj:
            _walk(v, out, seen, depth + 1)
    elif dataclasses.is_dataclass(obj):
        for f in dataclasses.fields(obj):
            _walk(getattr(obj, f.name), out, seen, depth + 1)
    elif hasattr(obj, "__dict__") and type(obj).__module__.startswith("app."):
        for k, v in vars(obj).items():
            if k in ("chain", "world"):
                continue
            _walk(v, out, seen, depth + 1)
    else:
        out.append(repr(obj))


def test_server_never_holds_citizen_private_keys(fresh):
    a, out = enroll(app, "R-101")
    assert out["ok"]
    pos = Pos(app, restaurants(_w(), 1)[0])
    assert a.pay(pos.new_code(5000)["code"]).json()["ok"]

    # 공개키에 개인키(d)를 섞어 보내면 받지 않고 어디에도 남기지 않는다
    b = Citizen(app)
    b.login("R-102")
    d = b.wallet.holder.private_numbers().private_value
    leaked = dict(b.wallet.public_jwk(), d=b64u(d.to_bytes(32, "big")))
    r = b.request_credential(holder_jwk=leaked)
    assert r.status_code == 400 and _err(r) == "BAD_KEY"

    w = _w()
    values: list = []
    _walk(w, values, set())
    values.append(json.dumps(w.state(), ensure_ascii=False, default=str))
    values += [json.dumps(e, default=str) for e in w.chain.log]
    blob = "\n".join(values)
    for wallet in (a.wallet, b.wallet):
        for secret in wallet.secrets():
            assert secret not in blob
    assert a.wallet.public_jwk()["x"] in blob   # 공개키는 있다(발급대장·신청 기록) — 훑기가 제대로 됐다는 확인


def _variants(jwk: dict) -> dict:
    x = sdjwt.b64u_decode(jwk["x"])
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    last = jwk["x"][-1]
    same_bytes = jwk["x"][:-1] + alphabet[alphabet.index(last) ^ 1]   # 남는 하위 비트만 다른 표기 — 같은 32바이트로 디코드
    y = int.from_bytes(sdjwt.b64u_decode(jwk["y"]), "big")
    return {
        "padded": dict(jwk, x=jwk["x"] + "="),
        "leading_zero_33_bytes": dict(jwk, x=b64u(b"\x00" + x)),
        "last_char_bits": dict(jwk, x=same_bytes),
        "off_curve": dict(jwk, y=b64u((y ^ 1).to_bytes(32, "big"))),
        "missing_x": {k: v for k, v in jwk.items() if k != "x"},
        "extra_member": dict(jwk, kid="mine"),
        "wrong_curve": dict(jwk, crv="P-384"),
        "private_d": dict(jwk, d="AAAA"),
    }


def test_strict_jwk_rejects_noncanonical_and_invalid_keys(fresh):
    a = Citizen(app)
    a.login("R-101")
    jwk = a.wallet.public_jwk()
    assert sdjwt.b64u_decode(_variants(jwk)["last_char_bits"]["x"]) == sdjwt.b64u_decode(jwk["x"])
    for name, bad in _variants(jwk).items():
        r = a.request_credential(holder_jwk=bad, proof="x.y.z")
        assert r.status_code == 400 and _err(r) == "BAD_KEY", (name, r.status_code, r.text)
        with pytest.raises(Exception) as e:
            issuance.strict_public_jwk(bad)
        assert getattr(e.value, "code", None) == "BAD_KEY", name
    # 같은 키는 지문이 하나 — 정규형으로만 계산한다
    assert issuance.strict_public_jwk(dict(jwk)) == jwk
    r = a.request_credential()
    assert r.status_code == 201 and r.json()["request"]["holder_thumbprint"] == a.wallet.thumbprint()


def test_issuance_proof_must_match_holder_key(fresh, monkeypatch):
    a = Citizen(app)
    a.login("R-101")
    other = BrowserWallet()

    # 다른 키로 서명한 키 소유 증명(헤더의 jwk 도 다른 키) — 남의 공개키로 신청하는 것을 막는다
    ch = a.office_nonce()
    r = a.request_credential(proof=other.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"]))
    assert r.status_code == 400 and _err(r) == "BAD_PROOF"
    # 헤더는 내 공개키인데 서명은 다른 키 — 서명 확인에서 걸린다
    ch = a.office_nonce()
    r = a.request_credential(proof=other.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"], jwk=a.wallet.public_jwk()))
    assert r.status_code == 400 and _err(r) == "BAD_PROOF"
    # aud 가 다른 기관
    ch = a.office_nonce()
    r = a.request_credential(proof=a.wallet.proof_jwt("https://other.example/issuer", ch["nonce"], ch["server_time"]))
    assert r.status_code == 400 and _err(r) == "BAD_PROOF"

    # 남의 세션 번호
    b = Citizen(app)
    b.login("R-102")
    theirs = b.office_nonce()
    r = a.request_credential(proof=a.wallet.proof_jwt(theirs["aud"], theirs["nonce"], theirs["server_time"]))
    assert r.status_code == 400 and _err(r) == "CHALLENGE_UNKNOWN"

    # 만료된 번호(벽시계 +301초)
    ch = a.office_nonce()
    proof = a.wallet.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"])
    later = ch["expires_at"] + 1
    monkeypatch.setattr(clock, "wall", lambda: later)
    r = a.request_credential(proof=proof)
    assert r.status_code == 400 and _err(r) in ("CHALLENGE_EXPIRED", "CHALLENGE_UNKNOWN")
    monkeypatch.undo()

    # 번호는 한 번만 — 같은 증명으로 두 번 낼 수 없다
    ch = a.office_nonce()
    proof = a.wallet.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"])
    assert a.request_credential(proof=proof).status_code == 201


def test_credential_is_bound_to_submitted_key(fresh):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    cred = a.pickup_and_ack(rid)
    assert _payload(cred["sd_jwt"])["cnf"]["jwk"] == a.wallet.public_jwk()   # 신청한 공개키의 정규형 그대로

    # 같은 결제 키(주소)에 다른 보유자 키로 KB 서명 — 증명 주인이 아니다
    thief = BrowserWallet()
    thief.pay = a.wallet.pay
    t = Citizen(app, wallet=thief)
    r = t.apply(cred["sd_jwt"]).json()
    assert r["ok"] is False and r["result"] == "rejected" and r["error"]["code"] == "BAD_KB"
    assert [s["state"] for s in r["verification"]["steps"]][3] == "fail"   # 4단계(holder)
    assert a.apply().json()["result"] == "granted"


def test_pickup_requires_holder_key(fresh):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")

    # 같은 주민을 고른 다른 사람(다른 키)
    impostor = Citizen(app)
    impostor.login("R-101")
    r = impostor.pickup(rid)
    assert r.status_code == 403 and _err(r) == "NOT_REQUEST_HOLDER"
    for token in ("", "guess"):
        r = impostor.http.post(f"/api/citizen/office/credential-requests/{rid}/ack", json={"ack_token": token})
        assert r.status_code == 403 and _err(r) == "NOT_REQUEST_HOLDER"
    assert rid in _w().store.deliveries   # 서버 사본은 그대로 — 진짜 신청자를 막지 못했다

    # 진짜 신청자는 그 뒤에도 받고 수령 확인한다
    a.pickup_and_ack(rid)
    assert rid not in _w().store.deliveries


def test_intercepted_presentation_cannot_be_redirected(fresh):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)

    ch_a = a.challenge().json()
    stolen = a.wallet.present(a.sd_jwt, NEED, ch_a["aud"], ch_a["nonce"], ch_a["server_time"])
    a_sig = a.wallet.address_proof(ch_a["nonce"])
    e = Citizen(app)   # 공격자(주소 B)

    # 1) 가로챈 제시물을 공격자 주소로 — 번호 끝이 A 라 ADDRESS_MISMATCH, 번호는 소비되지 않는다
    r = e.http.post("/api/citizen/applications", json={"nonce": ch_a["nonce"], "wallet_address": e.address,
                                                       "address_signature": e.wallet.address_proof(ch_a["nonce"]),
                                                       "presentation": stolen})
    assert r.status_code == 400 and _err(r) == "ADDRESS_MISMATCH"
    # 2) 공격자가 자기 주소로 새 번호를 받아 그 번호로 — KB-JWT 안의 번호가 N_A 라 REPLAY
    ch_b = e.challenge().json()
    r = e.http.post("/api/citizen/applications", json={"nonce": ch_b["nonce"], "wallet_address": e.address,
                                                       "address_signature": e.wallet.address_proof(ch_b["nonce"]),
                                                       "presentation": stolen})
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["error"]["code"] == "REPLAY"
    # 3) 피해자 주소 A 로 먼저 내지만 A 의 주인 서명이 없다 — BAD_ADDRESS_PROOF, 번호는 소비되지 않는다
    r = e.http.post("/api/citizen/applications", json={"nonce": ch_a["nonce"], "wallet_address": a.address,
                                                       "address_signature": e.wallet.address_proof(ch_a["nonce"]),
                                                       "presentation": stolen})
    assert r.status_code == 400 and _err(r) == "BAD_ADDRESS_PROOF"
    assert _supply() == 0

    # 진짜 신청은 그대로 통과한다(가로챈 사람이 번호를 태우지 못했다)
    r = a.http.post("/api/citizen/applications", json={"nonce": ch_a["nonce"], "wallet_address": a.address,
                                                       "address_signature": a_sig, "presentation": stolen})
    assert r.status_code == 200 and r.json()["result"] == "granted"
    assert a.wallet_view()["balance"] == 150000 and e.wallet_view()["balance"] == 0


def test_application_nonce_must_be_address_bound(fresh):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)

    def submit(nonce, wallet_address=None):
        pres = a.wallet.present(a.sd_jwt, NEED, "urn:daegu:program:daegu-child-meal", nonce, int(time.time()), check_address=False)
        return a.http.post("/api/citizen/applications", json={"nonce": nonce, "wallet_address": wallet_address or a.address,
                                                              "address_signature": a.wallet.address_proof(nonce),
                                                              "presentation": pres})

    # 주소 없는 번호(직접 검증용) · 다른 용도(/demo) 번호
    for nonce in (_w().operator.new_nonce(), _w().operator.new_nonce(a.address, "demo")):
        r = submit(nonce)
        assert r.status_code == 400 and _err(r) == "ADDRESS_MISMATCH"
        assert nonce in _w().operator.nonces   # 소비하지 않는다
    # 번호 끝 주소 ≠ 본문 주소
    ch = a.challenge().json()
    other = BrowserWallet().address
    r = submit(ch["nonce"], wallet_address=other)
    assert r.status_code == 400 and _err(r) == "ADDRESS_MISMATCH"
    # 소문자 주소로 받은 번호도 EIP-55 로 정규화돼 있다
    low = a.challenge(a.address.lower()).json()
    assert low["nonce"].endswith("." + a.address)
    assert submit(low["nonce"]).json()["result"] == "granted"


def test_application_challenge_expires_and_is_single_use(fresh, monkeypatch):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)

    ch = a.challenge().json()
    real = int(time.time())
    monkeypatch.setattr(clock, "wall", lambda: real + 301)
    r = a.apply(ch=ch, iat=real)
    assert r.status_code == 400 and _err(r) == "CHALLENGE_EXPIRED"
    monkeypatch.undo()

    ch = a.challenge().json()
    pres = a.wallet.present(a.sd_jwt, NEED, ch["aud"], ch["nonce"], ch["server_time"])
    body = {"nonce": ch["nonce"], "wallet_address": a.address, "address_signature": a.wallet.address_proof(ch["nonce"]),
            "presentation": pres}
    assert a.http.post("/api/citizen/applications", json=body).json()["result"] == "granted"
    again = a.http.post("/api/citizen/applications", json=body)
    assert again.status_code == 400 and _err(again) == "CHALLENGE_UNKNOWN"


def test_challenge_limit_returns_429(fresh):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)

    first = a.challenge().json()
    op = _w().operator
    while sum(1 for x in op.nonces.values() if x["purpose"] == "application") < 1000:
        op.new_nonce(BrowserWallet().pay.address, "application")
    late = Citizen(app).challenge()
    assert late.status_code == 429 and _err(late) == "CHALLENGE_LIMIT"
    assert first["nonce"] in op.nonces   # 오래된 번호를 지우지 않는다 — 진행 중인 시민이 밀려나지 않는다
    assert a.apply(ch=first).json()["result"] == "granted"


def test_kb_iat_clock_skew(fresh, monkeypatch):
    a = Citizen(app)
    issuer = Staff(app, "issuer")
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)

    def code(skew):
        r = a.apply(iat=int(time.time()) + skew).json()
        return r["result"] if r["ok"] else r["error"]["code"]

    assert code(90) == "BAD_KB"      # 폰 시계가 90초 빠름 — 허용 폭(60초) 밖
    assert code(-301) == "STALE"
    assert code(30) == "granted"     # 30초 빠름은 받아 준다(kb_leeway)
    # 체인 시계가 116초 앞서도(로컬 EVM 에 거래가 몰린 경우) 결과는 같다 — KB 의 iat 는 벽시계로만 본다
    ahead = _w().now() + 116
    monkeypatch.setattr(_w(), "now", lambda: ahead)
    assert code(90) == "BAD_KB"
    assert code(-301) == "STALE"
    assert code(30) == "already_granted"


def test_office_cookie_is_not_sent_to_bank_window(fresh):
    import inspect

    a = Citizen(app)
    r = a.http.post("/api/citizen/office/session", json={"resident_id": "R-101"})
    cookie = r.headers["set-cookie"].lower()
    assert "dg_citizen=" in cookie and "path=/api/citizen/office" in cookie
    assert "httponly" in cookie and "samesite=strict" in cookie

    rid = a.request_credential().json()["request"]["request_id"]
    Staff(app, "issuer").post(f"/issuer/requests/{rid}/approve")
    a.pickup_and_ack(rid)
    ch = a.challenge()
    assert "dg_citizen" not in (ch.request.headers.get("cookie") or "")   # 은행 창구 요청에는 쿠키가 실리지 않는다
    out = a.apply(ch=ch.json())
    assert "dg_citizen" not in (out.request.headers.get("cookie") or "")
    assert out.json()["result"] == "granted"

    # 세션이 아예 없는 브라우저도 은행 창구를 쓴다 — 서명으로 증명한다
    fresh_browser = Citizen(app, wallet=a.wallet)
    assert fresh_browser.wallet_view()["balance"] == 150000
    # 서비스 함수 서명에 세션이 없다
    assert list(inspect.signature(enrollment.apply).parameters) == ["world", "body"]
    assert list(inspect.signature(enrollment.new_challenge).parameters) == ["world", "program_id", "address", "client"]


def test_state_does_not_leak_citizen_app_values(fresh):
    before = fresh.get("/api/state").json()["operator"]["last_verification"]
    c, out = enroll(app, "R-102")
    assert out["result"] == "granted"
    pseudo = sdjwt.list_claims(c.sd_jwt)["program_pseudonym"]
    state = fresh.get("/api/state").json()
    text = json.dumps(state, ensure_ascii=False)
    assert pseudo not in text and pseudo[2:] not in text and f"{pseudo[:6]}…{pseudo[-4:]}" not in text
    assert state["operator"]["last_verification"] == before   # 시민 앱 신청은 /api/state 의 검증 결과를 바꾸지 않는다
    assert state["timeline"] == []                              # 새 흐름은 /demo 타임라인에 쓰지 않는다
    labels = " ".join(t["label"] for t in state["chain"]["log"])
    for secret in ("R-102", "이도윤", "아동 3명", "household-app"):
        assert secret not in text, secret
    for req in _w().store.requests:
        assert req not in labels


def test_one_address_cannot_hold_two_households(fresh):
    issuer = Staff(app, "issuer")
    a, out = enroll(app, "R-101", issuer)
    assert out["amount"] == 150000

    # 같은 지갑(같은 보유자 키)으로 다른 가구 신청 — 발급 승인이 막는다
    a.login("R-102")
    rid = a.request_credential().json()["request"]["request_id"]
    r = issuer.post(f"/issuer/requests/{rid}/approve")
    assert r.status_code == 409 and _err(r) == "HOLDER_KEY_IN_USE"

    # 서버 절차를 건너뛰고 직접 발급한 R-102 증명으로 같은 주소에 — 지원 신청 사전 검사가 막는다
    w = _w()
    cred = w.issue_credential(subject=residents.get("R-102")["subject"], claims=residents.claims("R-102"),
                              holder_jwk=a.wallet.public_jwk(), meta={"resident_id": "R-102", "source": "app"})["cred"]
    supply = _supply()
    r = a.apply(cred["sd_jwt"]).json()
    assert r["ok"] is False and r["result"] == "rejected" and r["error"]["code"] == "BeneficiaryInUse"
    assert _supply() == supply

    # R-101 증명을 폐기하면 A 의 R-101 몫도 결제되지 않는다(덮어쓰기로 폐기를 우회하지 못했다)
    idx = a.wallet_view()["grant"]["status_idx"]
    rv = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "technical", "public_reason": "시험 — 폐기 우회 확인"})
    assert rv.status_code == 200, rv.text
    pay = a.pay(Pos(app, restaurants(_w(), 1)[0]).new_code(1000)["code"]).json()
    assert pay["ok"] is False and pay["error"]["code"] == "CredentialRevoked"


def _reissue(issuer, resident, reason="phone_lost", report_lost=True, wallet=None):
    """새 폰(새 지갑)에서 재발급 신청. (새 시민, 신청 번호)."""
    c = Citizen(app, wallet=wallet)
    c.login(resident)
    r = c.request_credential(kind="reissue", reason=reason, report_lost=report_lost)
    assert r.status_code == 201, r.text
    return c, r.json()["request"]["request_id"]


def test_lost_phone_reissue_rebinds_without_new_money(fresh):
    issuer = Staff(app, "issuer")
    old, out = enroll(app, "R-102", issuer)
    m1, m2 = restaurants(_w(), 2)
    pos = Pos(app, m1)
    assert old.pay(pos.new_code(9000)["code"]).json()["balance"] == 441000
    supply = _supply()

    new, rid = _reissue(issuer, "R-102")
    # 신청 순간에는 아무것도 멈추지 않는다 — 예전 주소도 아직 쓸 수 있다(담당자 확인 전)
    assert old.pay(pos.new_code(1000)["code"]).json()["ok"] is True
    detail = issuer.get(f"/issuer/requests/{rid}").json()
    assert detail["reissue"]["has_previous"] is True
    assert detail["reissue"]["keys_differ"] is True and detail["reissue"]["move_amount"] == 440000
    assert detail["linked_previous"]["revoked"] is False and detail["linked_previous"]["source"] == "chain"
    assert "address" not in json.dumps(detail["linked_previous"])   # 서구청 화면에 수급자 주소를 내지 않는다

    # 서구청: 전화로 본인 확인 → 분실 신고 접수(예전 증명 바로 멈춤)
    stop = issuer.post(f"/issuer/requests/{rid}/stop-previous", {**IDENTITY, "public_reason": "분실 신고로 예전 폰의 증명을 멈췄습니다."})
    assert stop.status_code == 200 and stop.json()["status_idx"] == detail["linked_previous"]["status_idx"], stop.text
    bad = old.pay(pos.new_code(1000)["code"]).json()
    assert bad["ok"] is False and bad["error"]["code"] == "CredentialRevoked"

    # 재발급 승인 → 새 지갑 자동 저장 → 지원 신청 = 재연결(새 돈 없음)
    ap = issuer.post(f"/issuer/requests/{rid}/approve", IDENTITY).json()
    assert ap["revoked_previous"] == {"status_idx": stop.json()["status_idx"], "already_revoked": True}
    new.pickup_and_ack(rid)
    r = new.apply().json()
    assert r["ok"] is True and r["result"] == "rebound" and r["moved"] == 440000 and r["balance"] == 440000
    assert "새로 지급된 돈은 없습니다" in r["message"]
    assert _supply() == supply - 1000
    assert old.wallet_view()["balance"] == 0
    assert old.wallet_view()["blocked_reason"] == "MovedAway"
    assert new.wallet_view()["blocked_reason"] is None


def test_reissue_requires_identity_check(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    b, _ = enroll(app, "R-102", issuer)

    # 지갑 키가 바뀌는 재발급 승인 — 본인 확인 없이는 안 된다
    _, rid = _reissue(issuer, "R-101", reason="phone_changed", report_lost=False)
    r = issuer.post(f"/issuer/requests/{rid}/approve")
    assert r.status_code == 422 and _err(r) == "IDENTITY_CHECK_REQUIRED"
    # 분실 신고 접수도 마찬가지
    _, rid_b = _reissue(issuer, "R-102")
    r = issuer.post(f"/issuer/requests/{rid_b}/stop-previous", {})
    assert r.status_code == 422 and _err(r) == "IDENTITY_CHECK_REQUIRED"
    assert b.wallet_view()["blocked_reason"] is None   # 아무것도 멈추지 않았다

    # 서명키 교체로 같은 지갑 키로 다시 받기 — 본인 확인 없이 승인
    issuer.post(f"/issuer/requests/{rid}/reject", {"public_reason": "시험 — 앞 신청을 정리합니다."})
    a.login("R-101")
    r = a.request_credential(kind="reissue", reason="key_rotated")
    assert r.status_code == 201, r.text
    rid2 = r.json()["request"]["request_id"]
    ok = issuer.post(f"/issuer/requests/{rid2}/approve")
    assert ok.status_code == 200, ok.text
    a.pickup_and_ack(rid2)
    again = a.apply().json()
    assert again["result"] == "rebound" and again["moved"] == 0 and again["balance"] == 150000


def test_rejected_reissue_leaves_owner_revoked_and_notified(fresh):
    issuer = Staff(app, "issuer")
    owner, _ = enroll(app, "R-101", issuer)
    old_idx = owner.wallet_view()["grant"]["status_idx"]
    _, rid = _reissue(issuer, "R-101")
    reason = "분실 신고로 예전 폰의 증명을 멈췄습니다."
    memo = "새 폰 신고 — 통화 연결 뒤 끊김"
    assert issuer.post(f"/issuer/requests/{rid}/stop-previous",
                       {**IDENTITY, "public_reason": reason, "internal_note": memo}).status_code == 200
    assert _w().issuer.ledger[old_idx]["internal_note"] == memo          # 내부 메모는 대장에만(시민 응답에는 없다)
    rej = issuer.post(f"/issuer/requests/{rid}/reject", {"public_reason": "본인 확인이 되지 않았습니다 — 구청을 방문해 주세요."})
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"

    # 예전 증명은 폐기된 채로 남고, 원래 주인은 자기 화면에서 사유를 본다
    assert _w().chain.registry.functions.isRevoked(_w().issuer.issuer_id, old_idx).call() is True
    assert owner.wallet_view()["blocked_reason"] == "CredentialRevoked"
    me = owner.me()
    assert any(x["status_idx"] == old_idx and x["public_reason"] == reason and x["category"] == "technical"
               for x in me["revocations"])
    assert next(q for q in me["requests"] if q["request_id"] == rid)["status"] == "rejected"
    assert memo not in json.dumps(me, ensure_ascii=False)


def test_revoked_household_cannot_self_reissue(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    idx = a.wallet_view()["grant"]["status_idx"]
    rv = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "eligibility", "public_reason": "가구 소득이 지원 기준을 넘었습니다.",
                                                      "internal_note": "10월 소득 재조사"})
    assert rv.status_code == 200 and rv.json()["assessment_changed"] is True
    blocked = a.wallet_view()
    assert blocked["blocked_reason"] == "CredentialRevoked"

    # 같은 주민이 스스로 다시 신청해도 판정이 "대상 아님 — 폐기 사유" 라 승인되지 않는다
    a.login("R-101")
    rid = a.request_credential(kind="reissue", reason="key_rotated").json()["request"]["request_id"]
    item = issuer.get(f"/issuer/requests/{rid}").json()["request"]
    assert item["assessment"]["eligible"] is False and item["assessment"]["after_revoke"] is True
    r = issuer.post(f"/issuer/requests/{rid}/approve")
    assert r.status_code == 409 and _err(r) == "NOT_ELIGIBLE"
    short = issuer.post(f"/issuer/requests/{rid}/approve", {"override_note": "확인"})
    assert short.status_code == 409 and _err(short) == "NOT_ELIGIBLE"
    ok = issuer.post(f"/issuer/requests/{rid}/approve", {"override_note": "소명 자료(소득 증빙) 확인 — 기준 이내"})
    assert ok.status_code == 200, ok.text
    actions = Staff(app, "auditor").get("/audit/actions").json()["items"]
    assert any(x["action"] == "issuer.approve_after_revoke" and x["target"] == rid for x in actions)

    # 기술적 사유(분실 등) 폐기는 판정을 바꾸지 않아 재발급이 된다
    b, _ = enroll(app, "R-102", issuer)
    idx_b = b.wallet_view()["grant"]["status_idx"]
    assert issuer.post(f"/issuer/ledger/{idx_b}/revoke", {"category": "technical", "public_reason": "기기 변경 신고"}).json()["assessment_changed"] is False
    b.login("R-102")
    rid_b = b.request_credential(kind="reissue", reason="key_rotated").json()["request"]["request_id"]
    assert issuer.post(f"/issuer/requests/{rid_b}/approve").status_code == 200


def test_reissue_across_month_boundary_does_not_mint(fresh, monkeypatch):
    issuer = Staff(app, "issuer")
    old, out = enroll(app, "R-101", issuer)
    supply = _supply()

    class NextMonth(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=40)

    monkeypatch.setattr(world_mod, "datetime", NextMonth)
    monkeypatch.setattr(world_mod, "current_period", lambda: "2099-12")
    new, rid = _reissue(issuer, "R-101", reason="phone_changed", report_lost=False)
    assert issuer.post(f"/issuer/requests/{rid}/approve", IDENTITY).status_code == 200
    new.pickup_and_ack(rid)
    r = new.apply().json()
    assert r["result"] == "rebound" and r["moved"] == 150000   # 같은 사업 회차 → 같은 가명 번호 → 새 grant 가 아니다
    assert _supply() == supply


def test_reissue_after_restart_finds_previous_on_chain(fresh):
    issuer = Staff(app, "issuer")
    old, _ = enroll(app, "R-101", issuer)
    old_idx = old.wallet_view()["grant"]["status_idx"]
    _w().issuer.active.clear()   # 서버를 다시 켠 것처럼 메모리 대장을 비운다(B4 — Amoy 15번 사례)
    _w().issuer.ledger.clear()

    new, rid = _reissue(issuer, "R-101")
    detail = issuer.get(f"/issuer/requests/{rid}").json()
    assert detail["linked_previous"] == {"status_idx": old_idx, "revoked": False, "balance": 150000, "source": "chain"}
    assert detail["reissue"]["keys_differ"] is True   # 이전 키를 모르면 다르다고 본다 — 본인 확인 없이 옮기지 않게
    assert issuer.post(f"/issuer/requests/{rid}/approve").status_code == 422
    ap = issuer.post(f"/issuer/requests/{rid}/approve", IDENTITY).json()
    assert ap["revoked_previous"]["status_idx"] == old_idx and ap["revoked_previous"]["tx"]["hash"].startswith("0x")
    new.pickup_and_ack(rid)
    r = new.apply().json()
    assert r["result"] == "rebound" and r["moved"] == 150000


def test_rebind_is_held_when_previous_not_revoked(fresh, monkeypatch):
    issuer = Staff(app, "issuer")
    old, _ = enroll(app, "R-101", issuer)
    old_idx = old.wallet_view()["grant"]["status_idx"]

    # 서버 절차를 건너뛴 발급: 대장(메모리)이 비었고 체인 조회도 하지 않은 채 issue_credential 을 직접 부른다
    w = _w()
    w.issuer.active.clear()
    w.issuer.ledger.clear()
    monkeypatch.setattr(w, "linked_previous", lambda subject: None)
    new = Citizen(app)
    cred = w.issue_credential(subject=residents.get("R-101")["subject"], claims=residents.claims("R-101"),
                              holder_jwk=new.wallet.public_jwk(), meta={"resident_id": "R-101", "source": "app"})["cred"]
    monkeypatch.undo()
    r = new.apply(cred["sd_jwt"]).json()
    assert r["ok"] is False and r["result"] == "held" and r["error"]["code"] == "PREVIOUS_NOT_REVOKED"
    assert r["previous_status_idx"] == old_idx and f"#{old_idx}" in r["error"]["message"]
    assert old.wallet_view()["balance"] == 150000   # 옮기지 않았다

    # 서구청 [번호로 폐기](대장에 없는 번호) → 다시 신청하면 재연결
    no = issuer.post(f"/issuer/ledger/{old_idx}/revoke", {"category": "technical", "public_reason": "예전 증명 정리 요청"})
    assert no.status_code == 404 and _err(no) == "NO_LEDGER_ENTRY"
    ok = issuer.post(f"/issuer/ledger/{old_idx}/revoke", {"category": "eligibility", "public_reason": "예전 증명 정리 요청",
                                                          "unlisted": True})
    assert ok.status_code == 200, ok.text
    again = new.apply(cred["sd_jwt"]).json()
    assert again["result"] == "rebound" and again["moved"] == 150000


def test_status_index_never_collides(fresh, monkeypatch):
    w = _w()
    holder = BrowserWallet().public_jwk()
    first = w.issue_credential(subject="household-test-1", claims=residents.claims("R-101"), holder_jwk=holder)["cred"]
    taken = first["status_idx"]
    burned = (taken + 7) % 2**32
    w.revoke_index(burned, category="technical", public_reason="시험 — 대장에 없는 폐기 번호")   # 체인에는 켜져 있다
    seq = iter([taken, burned, 424242])
    monkeypatch.setattr(world_mod.secrets, "randbelow", lambda n: next(seq))
    second = w.issue_credential(subject="household-test-2", claims=residents.claims("R-102"), holder_jwk=BrowserWallet().public_jwk())["cred"]
    assert second["status_idx"] == 424242


def test_wallet_view_reports_blocked_reason(fresh):
    issuer = Staff(app, "issuer")
    city = Staff(app, "city")
    operator = Staff(app, "operator")
    a, _ = enroll(app, "R-101", issuer)
    b, _ = enroll(app, "R-102", issuer)

    idx = a.wallet_view()["grant"]["status_idx"]
    issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "technical", "public_reason": "시험 — 폐기 상태 띠"})
    assert a.wallet_view()["blocked_reason"] == "CredentialRevoked"

    # 재연결 뒤 예전 주소는 MovedAway
    b2, rid = _reissue(issuer, "R-102", reason="phone_changed", report_lost=False)
    issuer.post(f"/issuer/requests/{rid}/approve", IDENTITY)
    b2.pickup_and_ack(rid)
    assert b2.apply().json()["result"] == "rebound"
    assert b.wallet_view()["blocked_reason"] == "MovedAway" and b2.wallet_view()["blocked_reason"] is None

    # 발급기관 정지 → IssuerInactive, 지원 신청은 1단계에서 ISSUER_INACTIVE
    assert city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검(시험)"}).status_code == 200
    assert b2.wallet_view()["blocked_reason"] == "IssuerInactive"
    r = b2.apply().json()
    assert r["ok"] is False and r["error"]["code"] == "ISSUER_INACTIVE"
    assert [s["state"] for s in r["verification"]["steps"]][0] == "fail"
    assert city.post("/city/issuers/daegu-seogu/resume", {"note": "점검 완료(시험)"}).status_code == 200
    assert b2.wallet_view()["blocked_reason"] is None

    # 서명키 유출 대응 교체 → UntrustedIssuerKey (폐기된 A 는 그대로 CredentialRevoked)
    assert issuer.post("/issuer/keys/rotate", {"compromised": True, "note": "유출 대응(시험)"}).status_code == 200
    assert b2.wallet_view()["blocked_reason"] == "UntrustedIssuerKey"
    assert a.wallet_view()["blocked_reason"] == "CredentialRevoked"

    # 사업 종료 → ProgramEnded
    assert operator.post("/operator/program/advance-to-end").status_code == 200
    assert b2.wallet_view()["blocked_reason"] == "ProgramEnded" and b2.wallet_view()["balance"] == 0


def test_world_reset_invalidates_sessions(fresh):
    a = Citizen(app)
    a.login("R-101")
    staff = Staff(app, "issuer")
    pos = Pos(app, restaurants(_w(), 1)[0])
    before = a.http.get("/api/citizen/program").json()["world_id"]
    assert a.http.get("/api/citizen/office/me").status_code == 200

    assert fresh.post("/api/demo/reset").status_code == 200
    for r in (a.http.get("/api/citizen/office/me"), staff.get("/me"), pos.http.get("/api/pos/me")):
        assert r.status_code == 401 and _err(r) == "SESSION_EXPIRED", r.text
    assert a.http.get("/api/citizen/program").json()["world_id"] != before


def test_restart_rebuilds_views_from_chain(fresh):
    from app.services.chain_index import ChainIndex
    from app.services.store import Store

    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    b, _ = enroll(app, "R-102", issuer)
    shop = restaurants(_w(), 1)[0]
    pos = Pos(app, shop)
    assert a.pay(pos.new_code(8000)["code"]).json()["ok"]
    assert b.pay(pos.new_code(9000)["code"]).json()["ok"]

    def views():
        op, city = Staff(app, "operator"), Staff(app, "city")
        grants = [{k: g[k] for k in ("address", "granted", "balance", "status_idx", "credential")}
                  for g in op.get("/operator/grants").json()["items"]]
        settle = [{k: p[k] for k in ("shop_id", "receivable", "payments")} for p in op.get("/operator/settlements").json()["pending"]]
        budget = city.get("/budget").json()
        return {"grants": grants, "history": a.wallet_view()["history"], "settle": settle,
                "beneficiaries": _w().beneficiaries(), "totals": budget["totals"], "integrity": budget["integrity"]}

    before = views()
    assert Staff(app, "auditor").get("/audit/actions").json()["items"]

    # 서버를 다시 켠 것처럼 메모리 상태와 색인을 새로 — 체인은 그대로
    w = _w()
    w.store = Store(started_block=int(w.chain.w3.eth.block_number))
    w.index = ChainIndex(w)
    after = views()
    assert after == before
    audit = Staff(app, "auditor")
    assert audit.get("/audit/actions").json()["items"] == []
    ex = audit.get("/audit/exceptions").json()
    assert ex["before_restart"] == 2 and sum(ex["counts"].values()) == 0


def test_non_ascii_presentation_is_rejected_not_500(fresh):
    """제시물에 ASCII 밖 글자가 섞이면 500 이 아니라 MALFORMED 거절이다(해시 단계의 인코딩 오류)."""
    issuer = Staff(app, "issuer")
    a = Citizen(app)
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    assert issuer.post(f"/issuer/requests/{rid}/approve").status_code == 200
    a.pickup_and_ack(rid)
    ch = a.challenge().json()
    pres = a.wallet.present(a.sd_jwt, NEED, ch["aud"], ch["nonce"], ch["server_time"])
    head, *rest = pres.split("~")
    bad = "~".join([head, "é", *rest])
    r = a.http.post("/api/citizen/applications", json={
        "nonce": ch["nonce"], "wallet_address": a.address, "address_signature": a.wallet.address_proof(ch["nonce"]),
        "presentation": bad})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is False and r.json()["error"]["code"] == "MALFORMED"


def test_approve_reports_and_records_every_revoked_credential(fresh):
    """지급 증명 A → 같은 키로 다시 받은 B(신청 안 함) → 새 키로 재발급: A 는 이미 폐기, B 도 함께 폐기 — 둘 다 알리고 기록한다."""
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    idx_a = a.wallet_view()["grant"]["status_idx"]
    a.login("R-101")
    rid1 = a.request_credential(kind="reissue", reason="key_rotated").json()["request"]["request_id"]
    first = issuer.post(f"/issuer/requests/{rid1}/approve").json()
    assert first["revoked_previous"]["status_idx"] == idx_a and "revoked_also" not in first
    idx_b = a.pickup_and_ack(rid1)["status_idx"]

    _, rid2 = _reissue(issuer, "R-101", reason="phone_changed", report_lost=False)
    out = issuer.post(f"/issuer/requests/{rid2}/approve", IDENTITY).json()
    assert out["revoked_previous"] == {"status_idx": idx_a, "already_revoked": True}
    assert [x["status_idx"] for x in out["revoked_also"]] == [idx_b] and out["revoked_also"][0]["tx"]["hash"]
    assert _w().chain.registry.functions.isRevoked(_w().issuer.issuer_id, idx_b).call() is True

    audit = Staff(app, "auditor").get("/audit/actions").json()
    assert any(x["action"] == "issuer.revoke" and x["tx"] == out["revoked_also"][0]["tx"]["hash"] for x in audit["items"])
    assert not any(u["event"] == "CredentialRevoked" for u in audit["unrecorded"])   # 담당자 기록 없음에 잘못 뜨지 않는다


def test_public_demo_reissue_on_new_household_reports_no_previous(fresh, monkeypatch):
    """공개 시연 서버의 분실 재발급 함정: 새 폰에서 데모 주민 카드를 다시 고르면 빈 가구(새 번호)가 배정돼 옮길 지원금이 없다.
    서구청 상세는 reissue.has_previous=False 로 알리고(콘솔이 안내 띠를 띄우고 분실 신고 접수를 끈다), 접수 호출은 NO_PREVIOUS."""
    _settings(monkeypatch, public_demo=True)
    issuer = Staff(app, "issuer")
    newcomer = Citizen(app)
    assigned = newcomer.login("R-102")["resident"]["resident_id"]
    assert assigned.startswith("R-102-") and assigned != "R-102"            # 카드 R-102 를 골랐지만 빈 가구 번호를 받았다
    r = newcomer.request_credential(kind="reissue", reason="phone_lost", report_lost=True)
    assert r.status_code == 201, r.text
    rid = r.json()["request"]["request_id"]

    d = issuer.get(f"/issuer/requests/{rid}")
    assert d.status_code == 200, d.text
    detail = d.json()
    assert detail["request"]["kind"] == "reissue" and detail["request"]["status"] == "pending"
    assert detail["reissue"]["has_previous"] is False and detail["reissue"]["keys_differ"] is False
    assert detail["reissue"]["move_amount"] == 0 and detail["linked_previous"] is None and detail["history"] == []
    stop = issuer.post(f"/issuer/requests/{rid}/stop-previous", {**IDENTITY, "public_reason": "분실 신고로 예전 폰의 증명을 멈췄습니다."})
    assert stop.status_code == 409 and _err(stop) == "NO_PREVIOUS", stop.text

    # 처음 폰의 번호로 이어 하면(같은 가구) 이전 증명이 잡힌다 — 안내가 가리키는 올바른 길
    issuer.post(f"/issuer/requests/{rid}/reject", {"public_reason": "시험 — 새 가구 신청을 정리합니다."})
    first, _ = enroll(app, "R-101", issuer)
    household = first.me()["resident"]["resident_id"]
    assert household.startswith("R-101-")
    other, rid2 = _reissue(issuer, household)
    detail2 = issuer.get(f"/issuer/requests/{rid2}").json()
    assert detail2["reissue"]["has_previous"] is True and detail2["reissue"]["keys_differ"] is True
    assert detail2["reissue"]["move_amount"] == 150000 and detail2["linked_previous"]["source"] == "chain"


def test_program_view_mirrors_public_demo_setting(fresh, monkeypatch):
    """시민 앱 대기 화면의 '발표자가 승인 · N분 뒤 자동 종료' 안내는 /api/citizen/program 의 public_demo · pending_ttl_minutes 를 읽는다."""
    from app.services import public_demo

    p = fresh.get("/api/citizen/program").json()
    assert p["public_demo"] is False
    assert p["pending_ttl_minutes"] == public_demo.PENDING_TTL // 60 and p["pending_ttl_minutes"] > 0
    _settings(monkeypatch, public_demo=True)
    q = fresh.get("/api/citizen/program").json()
    assert q["public_demo"] is True and q["pending_ttl_minutes"] == p["pending_ttl_minutes"]


def test_processed_new_request_has_no_reissue_box(fresh):
    """처리된 신규 신청 상세에는 재발급 칸이 없다 — 방금 이 신청으로 발급한 증명을 "이전 증명"으로 보지 않는다."""
    issuer = Staff(app, "issuer")
    a = Citizen(app)
    a.login("R-101")
    rid = a.request_credential().json()["request"]["request_id"]
    pending = issuer.get(f"/issuer/requests/{rid}").json()
    assert pending["reissue"] is None
    assert issuer.post(f"/issuer/requests/{rid}/approve").status_code == 200
    done = issuer.get(f"/issuer/requests/{rid}").json()
    assert done["request"]["status"] == "approved" and done["reissue"] is None and done["linked_previous"] is None
