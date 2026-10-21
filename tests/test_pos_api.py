"""가맹점 단말 API(/api/pos)와 시민 결제(/api/citizen/pay) — 브라우저 서명, 서버 대납(설계 5.3 · 5.4 · 6.2 · 8.2).

단말에는 금액·승인번호·가맹점 쪽 사유만 보인다. 고객 쪽 실패는 결제 요청을 닫지 않는다.
"""
import dataclasses
import json
import time

import pytest
from fastapi.testclient import TestClient

import app.main as main
from _browser_role import BrowserWallet, Citizen, Pos, Staff, enroll, restaurants
from app.main import app
from app.services import clock

CUSTOMER_NOTE = "고객 쪽에서 결제가 되지 않았습니다 — 고객 화면을 확인해 주세요."


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fresh(client):
    assert client.post("/api/demo/reset").status_code == 200
    return client


def _w():
    return main.world


def _err(r) -> str:
    return r.json()["error"]["code"]


def _approve_raw(c: Citizen, code: str, typed: dict, signature: str):
    return c.http.post(f"/api/citizen/pay/{code}/approve",
                       json={"address": c.address, "nonce": typed["message"]["nonce"], "signature": signature})


def test_payment_request_lifecycle(fresh):
    a, _ = enroll(app, "R-101")
    shop = restaurants(_w(), 1)[0]
    pos = Pos(app, shop)
    pr = pos.new_code(8000)
    assert set(pr) == {"request_id", "code", "amount", "expires_at", "status"} and pr["status"] == "waiting"
    waiting = pos.status(pr["request_id"])
    assert waiting["status"] == "waiting" and waiting["last_attempt"] is None and waiting["code"] == pr["code"]

    look = a.lookup(pr["code"]).json()
    assert look["merchant"]["shop_id"] == shop and look["amount"] == 8000 and look["balance"] == 150000
    typed = look["typed_data"]
    assert list(typed["types"]) == ["Payment"] and typed["primaryType"] == "Payment"
    assert typed["message"]["beneficiary"] == a.address and typed["message"]["deadline"] == pr["expires_at"]
    assert look["chain_now"] < typed["message"]["deadline"] <= look["chain_now"] + 600   # 지갑의 기한 검사(6.2)

    paid = _approve_raw(a, pr["code"], typed, a.wallet.sign_payment(typed)).json()
    assert paid["ok"] is True and paid["amount"] == 8000 and paid["balance"] == 142000 and paid["merchant_name"]
    done = pos.status(pr["request_id"])
    assert set(done) == {"request_id", "status", "amount", "approval_no", "at"}   # 수급자 정보 없음
    assert done["status"] == "approved" and done["approval_no"] == paid["approval_no"]
    assert a.address not in json.dumps(done) and a.address.lower() not in json.dumps(done).lower()


def test_payment_request_expires(fresh, monkeypatch):
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(5000)
    typed = a.lookup(pr["code"]).json()["typed_data"]
    sig = a.wallet.sign_payment(typed)

    later = _w().now() + 181   # 체인 시계 +181초 — deadline(=만든 시각 + 180) 지남
    monkeypatch.setattr(_w(), "now", lambda: later)
    r = _approve_raw(a, pr["code"], typed, sig)
    assert r.status_code == 410 and _err(r) == "PAYMENT_EXPIRED"
    assert a.lookup(pr["code"]).status_code == 410
    st = pos.status(pr["request_id"])
    assert st["status"] == "expired" and st["reason"] == "시간이 지나 결제 요청을 닫았습니다."
    assert a.wallet_view()["balance"] == 150000


def test_payment_cannot_be_approved_twice(fresh):
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(5000)
    typed = a.lookup(pr["code"]).json()["typed_data"]
    sig = a.wallet.sign_payment(typed)
    assert _approve_raw(a, pr["code"], typed, sig).json()["ok"] is True
    again = _approve_raw(a, pr["code"], typed, sig)
    assert again.status_code == 409 and _err(again) == "PAYMENT_CLOSED"
    assert len(_w().index.payments()) == 1 and a.wallet_view()["balance"] == 145000


def test_tampered_amount_fails_signature(fresh):
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(9000)
    typed = a.lookup(pr["code"]).json()["typed_data"]
    cheaper = json.loads(json.dumps(typed))
    cheaper["message"]["amount"] = 1000   # 시민이 금액을 바꿔 서명 — 서버는 저장해 둔 요청으로 데이터를 다시 만든다
    r = _approve_raw(a, pr["code"], typed, a.wallet.sign_payment(cheaper))
    assert r.status_code == 400 and _err(r) == "BAD_SIGNATURE"
    st = pos.status(pr["request_id"])
    assert st["status"] == "waiting" and st["last_attempt"]["reason"] == CUSTOMER_NOTE
    assert a.wallet_view()["balance"] == 150000 and _w().chain.log[-1]["label"] != "결제 1,000원(시민 앱)"


def test_stale_nonce_is_reported(fresh):
    a, _ = enroll(app, "R-101")
    m1, m2 = restaurants(_w(), 2)
    p1, p2 = Pos(app, m1).new_code(3000), Pos(app, m2).new_code(4000)
    t1 = a.lookup(p1["code"]).json()["typed_data"]
    t2 = a.lookup(p2["code"]).json()["typed_data"]
    assert t1["message"]["nonce"] == t2["message"]["nonce"] == 0
    s2 = a.wallet.sign_payment(t2)
    assert _approve_raw(a, p1["code"], t1, a.wallet.sign_payment(t1)).json()["ok"] is True   # 결제 nonce 0 → 1
    r = _approve_raw(a, p2["code"], t2, s2)
    assert r.status_code == 409 and _err(r) == "STALE_NONCE"
    # 다시 조회해 서명하면 된다(지갑이 같은 가게·금액인지 확인 후 한 번 자동 재서명)
    fresh_typed = a.lookup(p2["code"]).json()["typed_data"]
    assert fresh_typed["message"]["nonce"] == 1
    assert _approve_raw(a, p2["code"], fresh_typed, a.wallet.sign_payment(fresh_typed)).json()["ok"] is True


def test_customer_side_failure_keeps_request_open(fresh):
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(8000)

    # 잔액 0 인 주소가 남의 번호로 승인 — 고객 쪽 실패라 요청이 닫히지 않는다(방해가 통하지 않는다)
    e = Citizen(app)
    r = e.pay(pr["code"])
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["error"]["code"] == "InsufficientBalance" and body["request_open"] is True
    assert body["balance"] == 0
    st = pos.status(pr["request_id"])
    assert st["status"] == "waiting" and st["last_attempt"]["reason"] == "잔액 부족 — 고객 화면을 확인해 주세요."

    # 진짜 손님은 그대로 결제한다
    assert a.pay(pr["code"]).json()["ok"] is True
    assert pos.status(pr["request_id"])["status"] == "approved"


def test_pos_never_sees_beneficiary_reasons(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    idx = a.wallet_view()["grant"]["status_idx"]
    issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "eligibility", "public_reason": "가구 소득이 지원 기준을 넘었습니다."})
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(5000)
    r = a.pay(pr["code"]).json()
    assert r["ok"] is False and r["error"]["code"] == "CredentialRevoked" and r["request_open"] is True   # 시민에게는 사유
    st = pos.status(pr["request_id"])
    assert st["status"] == "waiting" and st["last_attempt"]["reason"] == CUSTOMER_NOTE
    text = json.dumps([st, pos.http.get("/api/pos/me").json(), pos.http.get("/api/pos/sales").json()], ensure_ascii=False)
    for word in ("폐기", "Revoked", "자격", "소득"):
        assert word not in text, word
    assert pos.http.post(f"/api/pos/payment-requests/{pr['request_id']}/cancel", json={}).json() == {"status": "cancelled"}


def test_decline_requires_beneficiary_signature(fresh):
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(5000)
    code, rid = pr["code"], pr["request_id"]

    def decline(address, signature):
        return a.http.post(f"/api/citizen/pay/{code}/decline", json={"address": address, "signature": signature})

    r = decline(a.address, "")
    assert r.status_code == 400 and _err(r) == "BAD_SIGNATURE"
    other = BrowserWallet()
    r = decline(a.address, other.decline_proof(code, rid))   # 다른 키의 서명을 A 주소로
    assert r.status_code == 400 and _err(r) == "BAD_SIGNATURE"
    r = decline(other.address, other.decline_proof(code, rid))   # 지원금 없는 새 키 — 아무나 남의 결제를 끝내지 못한다
    assert r.status_code == 403 and _err(r) == "NOT_BENEFICIARY"
    assert pos.status(rid)["status"] == "waiting"
    ok = decline(a.address, a.wallet.decline_proof(code, rid))
    assert ok.status_code == 200 and ok.json() == {"ok": True, "status": "declined"}
    st = pos.status(rid)
    assert st["status"] == "declined" and st["reason"] == "고객이 결제를 취소했습니다."
    assert decline(a.address, a.wallet.decline_proof(code, rid)).status_code == 409


def test_payment_lookup_is_rate_limited(fresh, monkeypatch):
    a, _ = enroll(app, "R-101")
    pr = Pos(app, restaurants(_w(), 1)[0]).new_code(5000)
    t = int(time.time()) // 60 * 60 + 5   # 고정 창 경계를 넘지 않게 벽시계를 한 자리에 둔다
    monkeypatch.setattr(clock, "wall", lambda: t)

    guesser = Citizen(app, client=("192.168.0.9", 50000))
    misses = [c for c in (f"{n:06d}" for n in range(100000, 100030)) if c != pr["code"]][:21]
    for i, c in enumerate(misses[:20]):
        r = guesser.lookup(c)
        assert r.status_code == 404 and _err(r) == "PAYMENT_CODE_UNKNOWN", i
    r = guesser.lookup(misses[20])
    assert r.status_code == 429 and _err(r) == "TOO_MANY_ATTEMPTS"
    assert guesser.lookup(pr["code"]).status_code == 429   # 맞는 번호도 잠시 막힌다

    honest = Citizen(app, wallet=a.wallet, client=("192.168.0.10", 50000))
    assert honest.lookup(pr["code"]).status_code == 200


def test_approve_and_decline_share_the_lookup_limit(fresh, monkeypatch):
    """승인·취소도 결제 번호를 푼다 — 조회 한도를 건너뛰어 번호를 맞혀 보는 길(404 와 400·409 가 갈림)이 되지 않게(4.5)."""
    a, _ = enroll(app, "R-101")
    pr = Pos(app, restaurants(_w(), 1)[0]).new_code(5000)
    t = int(time.time()) // 60 * 60 + 5
    monkeypatch.setattr(clock, "wall", lambda: t)
    misses = [c for c in (f"{n:06d}" for n in range(200000, 200040)) if c != pr["code"]]

    approver = Citizen(app, client=("192.168.0.21", 50000))
    body = {"address": approver.address, "nonce": 0, "signature": "0x" + "11" * 65}
    for i, c in enumerate(misses[:20]):
        r = approver.http.post(f"/api/citizen/pay/{c}/approve", json=body)
        assert r.status_code == 404 and _err(r) == "PAYMENT_CODE_UNKNOWN", i
    r = approver.http.post(f"/api/citizen/pay/{misses[20]}/approve", json=body)
    assert r.status_code == 429 and _err(r) == "TOO_MANY_ATTEMPTS"
    # 살아 있는 번호도 같은 클라이언트에는 잠시 막힌다 — 400(BAD_SIGNATURE)으로 "있는 번호"임을 알려 주지 않는다
    assert approver.http.post(f"/api/citizen/pay/{pr['code']}/approve", json=body).status_code == 429
    assert approver.lookup(pr["code"]).status_code == 429   # 조회와 같은 계수기

    decliner = Citizen(app, client=("192.168.0.22", 50000))
    dbody = {"address": decliner.address, "signature": "0x" + "22" * 65}
    for i, c in enumerate(misses[:20]):
        r = decliner.http.post(f"/api/citizen/pay/{c}/decline", json=dbody)
        assert r.status_code == 404 and _err(r) == "PAYMENT_CODE_UNKNOWN", i
    r = decliner.http.post(f"/api/citizen/pay/{pr['code']}/decline", json=dbody)
    assert r.status_code == 429 and _err(r) == "TOO_MANY_ATTEMPTS"

    honest = Citizen(app, wallet=a.wallet, client=("192.168.0.23", 50000))
    assert honest.pay(pr["code"]).json()["ok"] is True   # 다른 클라이언트의 정상 결제는 그대로


def test_signature_hex_forms_never_500(fresh):
    """서명 접두어가 대문자(0X)여도 받고, 16진이 아닌 서명은 BAD_SIGNATURE — 500 이 나지 않는다."""
    a, _ = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    pr = pos.new_code(4000)
    typed = a.lookup(pr["code"]).json()["typed_data"]
    sig = a.wallet.sign_payment(typed)
    for bad in ("0xzz" + sig[4:], "0x", "zz", "0X" + "zz" * 65):
        r = _approve_raw(a, pr["code"], typed, bad)
        assert r.status_code == 400 and _err(r) == "BAD_SIGNATURE", bad[:6]
    r = _approve_raw(a, pr["code"], typed, "0X" + sig[2:])
    assert r.status_code == 200 and r.json()["ok"] is True, r.text


def test_limit_reason_follows_setting(fresh, monkeypatch):
    """단말의 1회 한도 사유는 설정값(PROGRAM_MAX_PER_PAYMENT)으로 만든다."""
    from app.services import payments

    monkeypatch.setattr(_w(), "settings", _w().settings.__class__(**{**_w().settings.__dict__, "max_per_payment": 7000}))
    assert payments._pos_reason(_w(), "ExceedsPerPaymentLimit") == ("1회 한도 7,000원을 넘었습니다.", "failed")
    assert payments._pos_reason(_w(), "InsufficientBalance")[1] == "waiting"
    assert payments._pos_reason(_w(), "누구도모르는코드") == (CUSTOMER_NOTE, "waiting")


def test_suspended_shop_cannot_request_and_inflight_request_fails(fresh):
    a, _ = enroll(app, "R-101")
    shop = restaurants(_w(), 1)[0]
    pos = Pos(app, shop)
    inflight = pos.new_code(6000)

    op = Staff(app, "operator")
    assert op.get(f"/operator/merchants/{shop}/payments", days=30).status_code == 200
    s = op.post(f"/operator/merchants/{shop}/suspend", {"public_reason": "결제 기록 확인 중", "note": "시험 — 단말 정지 확인",
                                                        "checked": ["payments"]})
    assert s.status_code == 200, s.text
    case_no = s.json()["case"]["case_no"]

    r = pos.request(5000)
    assert r.status_code == 409 and _err(r) == "SHOP_SUSPENDED"
    me = pos.http.get("/api/pos/me").json()
    assert me["suspension"]["case_no"] == case_no and me["suspension"]["public_reason"] == "결제 기록 확인 중"
    assert me["suspension"]["contact"] and me["suspension"]["since"]

    paid = a.pay(inflight["code"]).json()
    assert paid["ok"] is False and paid["error"]["code"] == "MerchantNotAllowed" and paid["request_open"] is False
    st = pos.status(inflight["request_id"])
    assert st["status"] == "failed" and st["reason"] == "이 단말은 지금 결제를 받을 수 없습니다. iM뱅크에 문의해 주세요."


def test_amount_limits(fresh):
    pos = Pos(app, restaurants(_w(), 1)[0])
    for amount in (0, -5, 9001, 20000):
        r = pos.request(amount)
        assert r.status_code == 400 and _err(r) == "AMOUNT_OVER_LIMIT", amount
    assert pos.request(9000).status_code == 201


def test_pos_today_and_receivable_follow_chain(fresh):
    a, _ = enroll(app, "R-101")
    b, _ = enroll(app, "R-102")
    m1, m2 = restaurants(_w(), 2)
    pos = Pos(app, m1)
    assert a.pay(pos.new_code(8000)["code"]).json()["ok"]
    assert b.pay(pos.new_code(9000)["code"]).json()["ok"]
    assert b.pay(Pos(app, m2).new_code(4000)["code"]).json()["ok"]   # 다른 가게 매출은 섞이지 않는다

    me = pos.http.get("/api/pos/me").json()
    chain_receivable = _w().chain.voucher.functions.receivable(_w().merchants.address(m1)).call()
    assert me["today"]["count"] == 2 and me["today"]["total"] == 17000
    assert me["receivable"] == chain_receivable == 17000 and me["settled_total"] == 0 and me["suspension"] is None
    sales = pos.http.get("/api/pos/sales").json()
    assert sales["total"] == 17000 and sorted(i["amount"] for i in sales["items"]) == [8000, 9000]
    assert all(set(i) == {"approval_no", "amount", "at"} for i in sales["items"])
    assert pos.http.get("/api/pos/sales", params={"date": "2000-01-01"}).json()["items"] == []


def test_pos_settlement_history(fresh):
    from app.services.chain_index import ChainIndex
    from app.services.store import Store

    a, _ = enroll(app, "R-101")
    shop = restaurants(_w(), 1)[0]
    pos = Pos(app, shop)
    assert a.pay(pos.new_code(8000)["code"]).json()["ok"]
    op = Staff(app, "operator")
    out = op.post("/operator/settlements", {"items": [{"shop_id": shop, "expected_amount": 8000}]}).json()
    assert out["results"][0]["ok"] is True

    st = pos.http.get("/api/pos/settlements").json()
    assert st["settled_total"] == 8000 and st["receivable"] == 0
    assert st["items"][0]["amount"] == 8000 and st["items"][0]["krw_ref"].startswith("모의이체-")
    assert pos.http.get("/api/pos/me").json()["last_settlement"]["krw_ref"] == st["items"][0]["krw_ref"]

    # 재시작 흉내 — 정산 기록은 체인에서 다시 나오지만 원화 모의 이체 번호는 메모리라 없다
    w = _w()
    w.store = Store(started_block=int(w.chain.w3.eth.block_number))
    w.index = ChainIndex(w)
    again = Pos(app, shop).http.get("/api/pos/settlements").json()
    assert again["settled_total"] == 8000 and again["items"][0]["amount"] == 8000 and again["items"][0]["krw_ref"] is None


def test_pos_me_carries_terminal_settings(fresh, monkeypatch):
    """단말은 시민 API 없이 GET /api/pos/me 로 1회 한도·사업 종료·체인 시각·개발용 PIN 을, 대기 응답으로 체인 시각을 안다(5.4)."""
    w = _w()
    pos = Pos(app, restaurants(w, 1)[0])
    me = pos.http.get("/api/pos/me").json()
    assert me["max_per_payment"] == w.settings.max_per_payment == 9000
    assert me["program_ended"] is False and me["dev_pin"] is (w.settings.pos_pin == "0000") and me["explorer"] is None
    assert abs(me["chain_now"] - w.now()) <= 5
    pr = pos.new_code(5000)
    waiting = pos.status(pr["request_id"])
    assert waiting["status"] == "waiting" and waiting["chain_now"] < waiting["expires_at"] <= waiting["chain_now"] + 180
    monkeypatch.setattr(w, "now", lambda: w.valid_until + 1)
    assert pos.http.get("/api/pos/me").json()["program_ended"] is True


def test_pos_shops_tell_whether_default_pin_is_in_use(fresh, monkeypatch):
    """로그인 전 가게 목록(GET /api/pos/shops)은 기본 PIN(0000) 사용 여부만 알린다 — 단말 화면이 '0000' 힌트를 보일지 정한다.
    PIN 값 자체는 내지 않는다. 공개 시연 서버는 PIN 이 6자리 이상이라 False → '발표자에게 받으세요'."""
    w = _w()
    r = fresh.get("/api/pos/shops", params={"limit": 1})
    assert r.status_code == 200 and r.json()["dev_pin"] is (w.settings.pos_pin == "0000") and r.json()["items"]
    assert w.settings.pos_pin not in json.dumps(r.json())
    monkeypatch.setattr(w, "settings", dataclasses.replace(w.settings, pos_pin="482913"))
    out = fresh.get("/api/pos/shops", params={"limit": 1}).json()
    assert out["dev_pin"] is False and "482913" not in json.dumps(out)


def test_local_chain_blocks_follow_the_wall_clock(fresh, monkeypatch):
    """로컬 EVM: 쉬다 보낸 거래가 몇 분 전 시각으로 찍히지 않는다 — 보내기 전에 다음 블록 시각을 벽시계로 당긴다.

    벽시계를 앞으로 돌린 것처럼 해(쉰 시간 120초), 그 뒤의 지급 블록 시각이 벽시계를 따르는지 본다. 거꾸로는 옮기지 않는다.
    """
    import types

    import app.chain as chain_mod

    tester = _w().chain.w3.provider.ethereum_tester
    pending = int(tester.get_block_by_number("pending")["timestamp"])
    monkeypatch.setattr(chain_mod, "time", types.SimpleNamespace(time=lambda: pending - 100))
    _w().chain._sync_local_clock()   # 체인이 앞서 있으면(사업 종료 시연 등) 그대로 둔다
    assert int(tester.get_block_by_number("pending")["timestamp"]) == pending
    monkeypatch.setattr(chain_mod, "time", types.SimpleNamespace(time=lambda: pending + 120))
    a, out = enroll(app, "R-101")
    assert out["result"] == "granted"
    assert _w().chain.w3.eth.get_block(out["tx"]["block"]).timestamp >= pending + 120
