"""관리자 API(/api/admin) — 서구청 발급·폐기·서명키, iM뱅크 검토·정산·사업 종료, 대구시 신뢰 목록·예산(설계 5.5 · 8.2).

결과는 업무 결과와 근거(처리 기록)만, 불리한 결정에는 대상자에게 보일 사유와 내부 메모를 따로 받는다.
"""
import dataclasses
import json

import pytest
from fastapi.testclient import TestClient

import app.main as main
from _browser_role import Citizen, Pos, Staff, enroll, restaurants
from app.main import app
from app.world import MerchantDirectory

IDENTITY = {"identity_check": {"method": "전화", "detail": "시험"}}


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


def _active(shop_id: str) -> bool:
    return _w().chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0]


def _top_recommendation(op: Staff) -> dict:
    out = op.post("/operator/fraud/scan").json()
    assert "AI" not in out["method"] and out["evaluation_note"]
    return next(q for q in out["queue"] if q["level"] == "정지 권고")


def _suspend(op: Staff, shop_id: str, **extra):
    body = {"public_reason": "결제 기록 확인 중", "note": "한도 결제 몰림 확인, 소명 요청", "checked": ["payments", "limit_share"],
            "level_seen": "정지 권고", **extra}
    return op.post(f"/operator/merchants/{shop_id}/suspend", body)


def test_issuer_queue_approve_reject_and_ledger(fresh):
    issuer = Staff(app, "issuer")
    a, b = Citizen(app), Citizen(app)
    a.login("R-101")
    b.login("R-104")
    ra = a.request_credential().json()["request"]["request_id"]
    rb = b.request_credential().json()["request"]["request_id"]

    q = issuer.get("/issuer/requests", status="pending").json()
    assert q["counts"]["pending"] == 2 and {i["request_id"] for i in q["items"]} == {ra, rb}
    todo = {t["key"]: t["count"] for t in issuer.get("/me").json()["todo"]}
    assert todo == {"issuer.requests": 2, "issuer.lost": 0}

    ok = issuer.post(f"/issuer/requests/{ra}/approve").json()
    idx = ok["status_idx"]
    rej = issuer.post(f"/issuer/requests/{rb}/reject", {"public_reason": "서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요.",
                                                        "internal_note": "주소지 수성구"})
    assert rej.json() == {"request_id": rb, "status": "rejected"}
    assert issuer.post(f"/issuer/requests/{rb}/approve").status_code == 409   # REQUEST_CLOSED
    short = issuer.post(f"/issuer/requests/{ra}/reject", {"public_reason": "아님"})
    assert short.status_code == 422 and _err(short) == "NOTE_REQUIRED"
    detail = issuer.get(f"/issuer/requests/{rb}").json()["request"]
    assert detail["status"] == "rejected" and detail["internal_note"] == "주소지 수성구"   # 담당자 화면에만 내부 메모

    led = issuer.get("/issuer/ledger").json()
    row = next(x for x in led["items"] if x["status_idx"] == idx)
    assert row["status"] == "valid" and row["source"] == "app" and row["resident_id"] == "R-101" and row["name_masked"] == "박*연"
    assert row["period"].startswith("round:") and row["approved_by"] == "서구청 김담당"
    assert row["holder_thumbprint"] == a.wallet.thumbprint()
    assert issuer.get("/issuer/ledger", q="R-101").json()["items"][0]["status_idx"] == idx
    # 상태는 볼 때마다 체인에서 확인한다 — 체인에서 직접 폐기해도 대장이 따라온다
    _w().chain.transact("시험 — 체인에서 직접 폐기", _w().chain.registry.functions.revoke(_w().issuer.issuer_id, idx), "issuer")
    assert issuer.get("/issuer/ledger", status="revoked").json()["items"][0]["status_idx"] == idx


def test_revoke_requires_reason_and_stops_spending(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    idx = a.wallet_view()["grant"]["status_idx"]
    r = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "eligibility", "public_reason": ""})
    assert r.status_code == 422 and _err(r) == "NOTE_REQUIRED"
    r = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "eligibility", "public_reason": "가구 소득이 지원 기준을 넘었습니다.",
                                                     "internal_note": "10월 재조사"})
    assert r.status_code == 200 and r.json()["tx"]["hash"].startswith("0x")
    assert issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "technical", "public_reason": "두 번째 폐기 시도"}).json()["error"]["code"] == "AlreadyRevoked"
    pay = a.pay(Pos(app, restaurants(_w(), 1)[0]).new_code(1000)["code"]).json()
    assert pay["ok"] is False and pay["error"]["code"] == "CredentialRevoked"
    row = next(x for x in issuer.get("/issuer/ledger").json()["items"] if x["status_idx"] == idx)
    assert row["revoke_category"] == "eligibility" and row["public_reason"] == "가구 소득이 지원 기준을 넘었습니다."
    acts = Staff(app, "auditor").get("/audit/actions", role="issuer").json()["items"]
    rv = next(x for x in acts if x["action"] == "issuer.revoke")
    assert rv["staff"] == "서구청 김담당" and "자격 사유" in rv["note"] and rv["tx"] == r.json()["tx"]["hash"]
    assert "10월 재조사" not in json.dumps(acts, ensure_ascii=False)   # 내부 메모는 감사 화면의 사유 칸에 옮기지 않는다


def test_key_rotation_reports_affected_credentials(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    b, _ = enroll(app, "R-102", issuer)
    keys = issuer.get("/issuer/keys").json()
    assert keys["items"] == [{"thumbprint": keys["current"], "current": True, "trusted_onchain": True, "valid_credentials": 2}]

    routine = issuer.post("/issuer/keys/rotate", {"compromised": False, "note": "정기 교체"}).json()
    assert routine["affected_credentials"] == 0 and routine["old_retired"] is False
    assert a.pay(Pos(app, restaurants(_w(), 1)[0]).new_code(1000)["code"]).json()["ok"] is True   # 이전 키 증명 유지
    # 유출 확인 → 이전 키 폐기: 그 키로 발급한 유효 증명 2건과 그 지원금 사용이 멈춘다
    ret = issuer.post(f"/issuer/keys/{routine['old']}/retire", {"note": "유출 확인(시험)"}).json()
    assert ret["retired"] == routine["old"] and ret["affected_credentials"] == 2
    pay = b.pay(Pos(app, restaurants(_w(), 1)[0]).new_code(1000)["code"]).json()
    assert pay["ok"] is False and pay["error"]["code"] == "UntrustedIssuerKey"
    after = {k["thumbprint"]: k for k in issuer.get("/issuer/keys").json()["items"]}
    assert after[routine["old"]]["trusted_onchain"] is False and after[routine["new"]]["current"] is True
    bad = issuer.post(f"/issuer/keys/0x{'ab' * 32}/retire", {"note": "없는 키"})
    assert bad.status_code == 400 and _err(bad) == "NO_KEY"

    # 유출 대응 교체(compromised=True)는 지금 키로 발급한 유효 증명 수를 알린다
    hot = issuer.post("/issuer/keys/rotate", {"compromised": True, "note": "유출 대응(시험)"}).json()
    assert hot["old_retired"] is True and hot["affected_credentials"] == 0   # 새 키로 발급한 증명이 아직 없다


def test_suspend_requires_viewing_payments(fresh):
    op = Staff(app, "operator")
    target = _top_recommendation(op)
    sid = target["shop_id"]
    assert target["case"]["status"] == "open" and target["reasons"] and target["reasons"][0]["category_median"] is not None

    r = _suspend(op, sid)
    assert r.status_code == 409 and _err(r) == "REVIEW_RECORDS_FIRST"
    # 다른 담당자 로그인이 연 기록은 근거가 되지 않는다
    other = Staff(app, "operator", "iM뱅크 다른담당")
    assert other.get(f"/operator/merchants/{sid}/payments", days=30).status_code == 200
    assert _err(_suspend(op, sid)) == "REVIEW_RECORDS_FIRST"

    rec = op.get(f"/operator/merchants/{sid}/payments", days=30).json()
    assert rec["items"] and len(rec["summary"]["hours"]) == 24 and rec["summary"]["payers"] > 0
    assert set(rec["category_median"]) == {"limit_share", "repeat_gap_median_s", "payments_per_payer"}
    assert all(set(i) == {"at", "amount", "payer", "payer_children", "source"} for i in rec["items"][:5])
    r = _suspend(op, sid, checked=[])
    assert r.status_code == 422 and _err(r) == "CHECK_REQUIRED"
    r = _suspend(op, sid, note="짧음")
    assert r.status_code == 422 and _err(r) == "NOTE_REQUIRED"
    ok = _suspend(op, sid)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["suspended"] is True and body["case"]["status"] == "suspended_waiting" and body["case"]["case_no"].startswith("검토-")
    assert body["decision"]["action"] == "suspend" and body["decision"]["staff"] == "iM뱅크 이담당"
    assert _active(sid) is False
    assert _err(_suspend(op, sid)) == "ALREADY_SUSPENDED"
    # 내부 메모·담당자 이름은 인증 없는 /api/state 로 나가지 않는다(정지 기록은 그대로)
    rec = fresh.get("/api/state").json()["merchants"]["suspended"][sid]
    assert rec["tx"] and "note" not in rec and "staff" not in rec
    state = fresh.get("/api/state").text
    assert "iM뱅크 이담당" not in state and "한도 결제 몰림 확인" not in state

    # 열람 시각 기록은 두 담당자 로그인 몫이 남아 있고, 1시간이 지나면 sweep 이 지운다(근거 창 30분보다 넉넉히)
    store = _w().store
    assert {k[1] for k in store.payment_views} == {sid} and len(store.payment_views) == 2
    # 기록된 시각 기준으로 센다 — 벽시계(clock.wall) 기준이면 열람과 sweep 사이에 초 경계를 넘을 때 흔들린다
    lo, hi = min(store.payment_views.values()), max(store.payment_views.values())
    store.sweep(now=lo + 3599)                                                  # horizon = lo − 1 → 둘 다 남는다
    assert len(store.payment_views) == 2
    store.sweep(now=hi + 3600)                                                  # horizon = hi → 둘 다 지워진다
    assert store.payment_views == {}


def test_fraud_review_cases_and_appeals_are_recorded(fresh):
    op = Staff(app, "operator")
    sid = _top_recommendation(op)["shop_id"]
    op.get(f"/operator/merchants/{sid}/payments")
    case_no = _suspend(op, sid).json()["case"]["case_no"]
    pos = Pos(app, sid)
    assert pos.http.get("/api/pos/me").json()["suspension"]["case_no"] == case_no
    assert {t["key"]: t["count"] for t in op.get("/me").json()["todo"]}["operator.appeals"] == 1

    assert op.post(f"/operator/merchants/{sid}/dismiss", {"note": "정지 중에는 이상 없음 불가"}).status_code == 409
    ap = op.post(f"/operator/merchants/{sid}/appeal-received", {"note": "소명서 접수(시연)"}).json()
    assert ap["case"]["status"] == "appeal_received" and ap["case"]["appeal_at"]
    assert pos.http.get("/api/pos/me").json()["suspension"]["appeal_received_at"] == ap["case"]["appeal_at"]
    again = op.post(f"/operator/merchants/{sid}/appeal-received", {"note": "두 번째 소명 접수"})
    assert again.status_code == 409 and _err(again) == "APPEAL_NOT_EXPECTED"
    rs = op.post(f"/operator/merchants/{sid}/restore", {"note": "소명 자료 확인 — 정상 영업"}).json()
    assert rs["suspended"] is False and rs["case"]["status"] == "restored" and _active(sid) is True
    assert op.post(f"/operator/merchants/{sid}/uphold", {"note": "이미 해제된 가게"}).status_code == 409   # NOT_SUSPENDED

    decisions = [d for d in _w().store.decisions if d["shop_id"] == sid]
    assert [d["action"] for d in decisions] == ["suspend", "appeal_received", "restore"]
    assert decisions[0]["checked"] == ["payments", "limit_share"] and decisions[0]["reasons"]   # 해제해도 정지 근거가 남는다
    assert decisions[0]["viewed_payments_at"] and decisions[0]["public_reason"] == "결제 기록 확인 중"
    history = op.get(f"/operator/merchants/{sid}/decisions").json()   # 검토 상세의 "결정 이력" 탭
    assert history["case"] == {"case_no": case_no, "status": "restored"} and history["items"] == decisions
    assert op.get("/operator/merchants/없는-가게/decisions").json()["error"]["code"] == "NO_MERCHANT"
    merchants = op.get("/operator/merchants", q=sid).json()["items"]
    assert merchants[0]["case"] == {"case_no": case_no, "status": "restored"} and merchants[0]["source"] == "모의"


def test_real_merchant_protected_on_testnet(fresh, monkeypatch):
    op = Staff(app, "operator")
    shop = restaurants(_w(), 1)[0]   # 공공데이터 실존 가맹점
    op.get(f"/operator/merchants/{shop}/payments")
    monkeypatch.setattr(_w(), "settings", dataclasses.replace(_w().settings, chain_mode="rpc"))   # 체인은 그대로, 모드만 테스트넷처럼
    r = _suspend(op, shop)
    assert r.status_code == 409 and _err(r) == "REAL_MERCHANT_PROTECTED"
    assert _active(shop) is True


def test_restore_only_whitelisted_merchants(fresh):
    outside = next(r["shop_id"] for r in _w().merchants.records
                   if r["gungu"] != "서구" and r["business_state"] == "계속")   # 예: 달서구 가맹점
    assert _active(outside) is False
    legacy = fresh.post("/api/monitor/restore", json={"shop_id": outside})
    assert legacy.status_code == 400 and _err(legacy) == "NO_MERCHANT"
    op = Staff(app, "operator")
    new = op.post(f"/operator/merchants/{outside}/restore", {"note": "화이트리스트 밖 가게 해제 시도"})
    assert new.status_code == 400 and _err(new) == "NO_MERCHANT"
    assert _active(outside) is False


def test_settlement_batch(fresh):
    a, _ = enroll(app, "R-101")
    b, _ = enroll(app, "R-102")
    m1, m2, m3 = restaurants(_w(), 3)
    assert a.pay(Pos(app, m1).new_code(8000)["code"]).json()["ok"]
    assert b.pay(Pos(app, m2).new_code(9000)["code"]).json()["ok"]
    assert b.pay(Pos(app, m3).new_code(7000)["code"]).json()["ok"]

    op = Staff(app, "operator")
    view = op.get("/operator/settlements").json()
    assert {p["shop_id"]: p["receivable"] for p in view["pending"]} == {m1: 8000, m2: 9000, m3: 7000}
    assert all(p["payments"] == 1 and p["oldest_unsettled_at"] for p in view["pending"])
    op.get(f"/operator/merchants/{m3}/payments")
    assert _suspend(op, m3).status_code == 200
    assert next(p for p in op.get("/operator/settlements").json()["pending"] if p["shop_id"] == m3)["held"] is True
    assert a.pay(Pos(app, m1).new_code(1000)["code"]).json()["ok"]   # 화면을 본 뒤 m1 에 결제가 더 들어왔다

    out = op.post("/operator/settlements", {"items": [{"shop_id": m1, "expected_amount": 8000},
                                                      {"shop_id": m2, "expected_amount": 9000},
                                                      {"shop_id": m3, "expected_amount": 7000}]}).json()
    rows = {r["shop_id"]: r for r in out["results"]}
    assert rows[m1]["ok"] is False and rows[m1]["error"]["code"] == "AMOUNT_CHANGED"
    assert rows[m3]["ok"] is False and rows[m3]["error"]["code"] == "SETTLE_HELD"
    assert rows[m2]["ok"] is True and rows[m2]["amount"] == 9000 and rows[m2]["krw_ref"].startswith("모의이체-")
    assert out["totals"] == {"settled": 9000, "failed": 2} and out["batch_id"] == "BAT-0001"
    v = _w().chain.voucher.functions
    assert v.receivable(MerchantDirectory.address(m2)).call() == 0
    assert v.receivable(MerchantDirectory.address(m1)).call() == 9000
    settled = [e for e in _w().index.settlements() if e["shop_id"] == m2]
    assert len(settled) == 1 and settled[0]["amount"] == 9000
    hist = op.get("/operator/settlements").json()["history"]
    assert hist[0]["shop_id"] == m2 and hist[0]["staff"] == "iM뱅크 이담당" and hist[0]["batch_id"] == "BAT-0001"

    again = op.post("/operator/settlements", {"items": [{"shop_id": m2, "expected_amount": 9000}]}).json()
    assert again["results"][0]["error"]["code"] == "NothingToSettle" and again["batch_id"] == "BAT-0002"
    # 행이 모두 실패한 묶음도 번호를 쓴다 — 다음 묶음이 같은 번호를 다시 쓰지 않는다
    third = op.post("/operator/settlements", {"items": [{"shop_id": m1, "expected_amount": 9000}]}).json()
    assert third["batch_id"] == "BAT-0003" and third["results"][0]["ok"] is True
    assert op.post("/operator/settlements", {"items": []}).status_code == 422


def test_program_end_burns_every_beneficiary(fresh):
    a, _ = enroll(app, "R-101")
    b, _ = enroll(app, "R-102")
    assert fresh.post("/api/issuer/issue").status_code == 200   # /demo 내장 지갑도 수급 주소
    demo = fresh.post("/api/program/enroll", json={"disclose": ["child_meal_eligible", "resident_of", "program_pseudonym",
                                                                 "eligible_children"]}).json()
    assert demo["grant"]["amount"] == 150000
    assert a.pay(Pos(app, restaurants(_w(), 1)[0]).new_code(8000)["code"]).json()["ok"]

    op = Staff(app, "operator")
    prog = op.get("/operator/program").json()
    assert prog["ended"] is False and prog["beneficiaries"] == 3 and prog["outstanding"] == 742000 and prog["local"] is True
    early = op.post("/operator/program/burn")
    assert early.status_code == 400 and _err(early) == "ProgramNotEnded"
    adv = op.post("/operator/program/advance-to-end").json()
    assert adv["ended"] is True and adv["chain_now"] > prog["valid_until"]
    burn = op.post("/operator/program/burn").json()
    assert burn["addresses"] == 3 and burn["burned"] == 142000 + 450000 + 150000
    assert burn["expired_total"] == burn["burned"] == _w().chain.voucher.functions.expiredTotal().call()
    assert op.get("/operator/program").json()["outstanding"] == 0
    assert op.post("/operator/program/burn").json()["burned"] == 0   # 다시 눌러도 안전(멱등)
    assert a.wallet_view()["blocked_reason"] == "ProgramEnded"


def test_city_can_suspend_and_resume_issuer(fresh):
    issuer, city = Staff(app, "issuer"), Staff(app, "city")
    a, _ = enroll(app, "R-101", issuer)
    b = Citizen(app)
    b.login("R-102")
    rid = b.request_credential().json()["request"]["request_id"]
    issuer.post(f"/issuer/requests/{rid}/approve")
    b.pickup_and_ack(rid)
    shop = restaurants(_w(), 1)[0]

    items = city.get("/city/issuers").json()["items"]
    assert items[0]["kid"] == "daegu-seogu" and items[0]["active"] is True and items[0]["valid_credentials"] == 2
    assert city.post("/city/issuers/daegu-seogu/suspend", {"note": "짧"}).status_code == 422
    s = city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검"})
    assert s.status_code == 200 and s.json()["active"] is False
    assert _err(city.post("/city/issuers/daegu-seogu/suspend", {"note": "발급 절차 점검"})) == "ALREADY_SUSPENDED"
    assert {t["key"]: t["count"] for t in city.get("/me").json()["todo"]}["city.issuers"] == 1

    r = b.apply().json()
    assert r["ok"] is False and r["error"]["code"] == "ISSUER_INACTIVE"
    pay = a.pay(Pos(app, shop).new_code(1000)["code"]).json()
    assert pay["ok"] is False and pay["error"]["code"] == "UntrustedIssuerKey"
    idx = a.wallet_view()["grant"]["status_idx"]
    rv = issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "technical", "public_reason": "정지 중 폐기 시도"})
    assert rv.status_code == 400 and _err(rv) == "IssuerInactive"

    assert city.post("/city/issuers/daegu-seogu/resume", {"note": "점검 완료"}).json()["active"] is True
    assert _err(city.post("/city/issuers/daegu-seogu/resume", {"note": "점검 완료"})) == "ALREADY_ACTIVE"
    assert b.apply().json()["result"] == "granted"
    assert a.pay(Pos(app, shop).new_code(1000)["code"]).json()["ok"] is True
    assert city.post("/city/issuers/unknown-gu/suspend", {"note": "없는 기관"}).status_code == 404


def test_budget_figures_and_integrity(fresh, monkeypatch):
    a, _ = enroll(app, "R-101")
    b, _ = enroll(app, "R-102")
    restaurant = restaurants(_w(), 1)[0]
    store = next(m["shop_id"] for m in _w().merchants.whitelist.values() if m["type"] == "편의점")
    assert a.pay(Pos(app, restaurant).new_code(8000)["code"]).json()["ok"]
    assert b.pay(Pos(app, store).new_code(9000)["code"]).json()["ok"]

    city = Staff(app, "city")
    out = city.get("/budget").json()
    figs = {f["id"]: f for f in out["figures"]}
    assert figs["budget_use"]["granted"] == 600000 and figs["budget_use"]["budget"] == 30_000_000
    assert figs["budget_use"]["ratio"] == 0.02 and figs["budget_use"]["remaining"] == 29_400_000
    assert "시연 기본값" in figs["budget_use"]["note"]
    shares = {i["type"]: i for i in figs["by_type"]["items"]}
    assert shares["일반음식점"]["amount"] == 8000 and shares["편의점"]["amount"] == 9000
    assert abs(shares["편의점"]["share"] - 9000 / 17000) < 1e-3
    assert figs["aged_receivable"] == {"id": "aged_receivable", "label": "30일 넘게 정산되지 않은 대기액", "amount": 0, "merchants": 0}
    assert out["integrity"]["ok"] is True and all(c["ok"] for c in out["integrity"]["checks"])
    assert out["totals"] == {"granted": 600000, "paid": 17000, "settled": 0, "expired": 0, "outstanding": 583000, "receivable": 17000}

    # 정지 가맹점의 대기액은 보류액으로
    op = Staff(app, "operator")
    op.get(f"/operator/merchants/{store}/payments")
    assert _suspend(op, store).status_code == 200
    assert {f["id"]: f for f in city.get("/budget").json()["figures"]}["held_receivable"]["amount"] == 9000

    # 체인 시계 +31일 → 30일 넘은 정산 대기
    later = _w().now() + 31 * 86400
    monkeypatch.setattr(_w(), "now", lambda: later)
    figs = {f["id"]: f for f in city.get("/budget").json()["figures"]}
    assert figs["aged_receivable"]["amount"] == 17000 and figs["aged_receivable"]["merchants"] == 2
    assert {t["key"]: t["count"] for t in city.get("/me").json()["todo"]}["city.aged"] == 2
    assert Staff(app, "auditor").get("/budget").status_code == 200 and Staff(app, "issuer").get("/budget").status_code == 403


def test_admin_views_tolerate_demo_records(fresh):
    assert fresh.post("/api/issuer/issue").status_code == 200
    assert fresh.post("/api/program/enroll", json={"disclose": ["child_meal_eligible", "resident_of", "program_pseudonym",
                                                                 "eligible_children"]}).status_code == 200
    issuer, op = Staff(app, "issuer"), Staff(app, "operator")
    led = issuer.get("/issuer/ledger")
    assert led.status_code == 200
    row = led.json()["items"][0]
    assert row["source"] == "demo" and row["resident_id"] is None and row["status"] == "valid"
    grants = op.get("/operator/grants")
    assert grants.status_code == 200 and grants.json()["items"][0]["source"] == "demo"
    apps = op.get("/operator/applications")
    assert apps.status_code == 200 and apps.json()["items"] == [] and "통합 시연 화면" in apps.json()["note"]
    ex = Staff(app, "auditor").get("/audit/exceptions").json()
    assert sum(ex["counts"].values()) == 0   # /demo 지급은 신청 기록 없음(X2)으로 세지 않는다


def test_monitor_simulate_skips_registered_merchants(fresh):
    op = Staff(app, "operator")
    first = op.post("/operator/fraud/scan").json()
    assert first["registered"] == 120
    assert op.get("/operator/fraud/queue").json()["scanned_at"] == first["scanned_at"]   # 다시 분석하지 않는다
    # 재시작 흉내 — 메모리의 모의 가맹점 목록이 비어도 체인에 이미 활성인 가게는 다시 등록하지 않는다
    tx_before = len(_w().chain.log)
    _w().merchants.extra.clear()
    _w().sim = None
    second = op.post("/operator/fraud/scan").json()
    assert second["registered"] == 0 and len(_w().chain.log) == tx_before
