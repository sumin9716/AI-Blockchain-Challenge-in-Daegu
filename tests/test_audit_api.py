"""감사 API(/api/admin/audit) — 체인의 지급·재연결을 발급대장·지원 신청 기록과 대조해 서버 절차 밖의 것을 찾는다(설계 2.5 · 5.5).

컨트랙트는 은행 계정 혼자 grant·rebind 를 할 수 있다(B1). 여기서는 그 계정으로 체인에 직접 보내 예외가 잡히는지 본다.
"""
import secrets

import pytest
from fastapi.testclient import TestClient

import app.main as main
from _browser_role import BrowserWallet, Citizen, Pos, Staff, enroll, restaurants
from app.main import app
from app.services.oversight import UNRECORDED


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


def _kinds(ex: dict, tx: str) -> set:
    return {i["kind"] for i in ex["items"] if i["tx"] == tx}


def test_audit_flags_grant_without_ledger_entry(fresh):
    a, _ = enroll(app, "R-101")   # 정상 지급 하나 — 예외가 아니다
    w = _w()
    rogue = BrowserWallet().address
    # 집행기관 계정으로 서버 절차(검증·지원 신청 기록) 없이 grant 를 직접 보낸다
    res = w.chain.transact("시험 — 서버 밖 지급", w.chain.voucher.functions.grant(
        rogue, 150000, w.issuer.issuer_id, 99, secrets.token_bytes(32), w.issuer.thumbprint), "operator")

    auditor = Staff(app, "auditor")
    ex = auditor.get("/audit/exceptions").json()
    assert _kinds(ex, res.hash) == {"X1", "X2"} and ex["counts"]["X1"] == 1 and ex["counts"]["X2"] == 1
    row = next(i for i in ex["items"] if i["tx"] == res.hash)
    assert row["address"] == rogue and row["amount"] == 150000 and row["status_idx"] == 99 and row["event"] == "Granted"
    assert {t["key"]: t["count"] for t in auditor.get("/me").json()["todo"]}["audit.exceptions"] == 2

    grants = {g["tx"]: g for g in auditor.get("/audit/grants").json()["items"]}
    assert grants[res.hash]["exceptions"] == ["X1", "X2"] and grants[res.hash]["source"] == "unrecorded"
    assert all(g["privacy_check"] for g in grants.values())   # 공개 기록 인자는 주소·bytes·정수뿐
    normal = next(g for g in grants.values() if g["address"] == a.address)
    assert normal["exceptions"] == [] and normal["source"] == "app"
    detail = auditor.get(f"/audit/grants/{res.hash}").json()
    assert detail["ledger"] is None and detail["application"] is None
    assert auditor.get("/audit/grants", kind="Granted", address=rogue).json()["items"][0]["tx"] == res.hash


def test_audit_flags_rebind_before_revocation(fresh):
    issuer = Staff(app, "issuer")
    auditor = Staff(app, "auditor")
    a, _ = enroll(app, "R-101", issuer)

    # 정상 절차의 재연결(서구청이 승인 때 이전 증명을 먼저 폐기) — 예외가 아니다
    a2 = Citizen(app)
    a2.login("R-101")
    rid = a2.request_credential(kind="reissue", reason="phone_changed").json()["request"]["request_id"]
    assert issuer.post(f"/issuer/requests/{rid}/approve", {"identity_check": {"method": "방문", "detail": "시험"}}).status_code == 200
    a2.pickup_and_ack(rid)
    assert a2.apply().json()["result"] == "rebound"
    assert sum(auditor.get("/audit/exceptions").json()["counts"].values()) == 0

    # 이전 근거 증명(a2 의 증명)을 폐기하지 않은 채 은행 계정이 직접 rebind — 지원금을 다른 주소로 옮긴다(B1·B4)
    w = _w()
    nullifier = w.index.grant_events()[0]["call"]["nullifier"]
    attacker = BrowserWallet().address
    res = w.chain.transact("시험 — 폐기 전 재연결", w.chain.voucher.functions.rebind(
        bytes.fromhex(nullifier[2:]), attacker, 4242, w.issuer.thumbprint), "operator")

    ex = auditor.get("/audit/exceptions").json()
    assert "X3" in _kinds(ex, res.hash) and ex["counts"]["X3"] == 1
    detail = auditor.get(f"/audit/grants/{res.hash}").json()
    assert detail["event"] == "Rebound" and "X3" in detail["exceptions"]
    assert [(m["from"], m["to"]) for m in detail["moves"]] == [(a.address, a2.address), (a2.address, attacker)]
    assert a2.wallet_view()["blocked_reason"] == "MovedAway"   # 정상 수급자의 지원금이 옮겨졌다


def test_audit_reverifies_application_signatures(fresh):
    a, out = enroll(app, "R-101")
    pos = Pos(app, restaurants(_w(), 1)[0])
    assert a.pay(pos.new_code(8000)["code"]).json()["ok"]
    auditor = Staff(app, "auditor")
    ex = auditor.get("/audit/exceptions").json()
    assert sum(ex["counts"].values()) == 0 and ex["before_restart"] == 0

    tx = out["tx"]["hash"]
    detail = auditor.get(f"/audit/grants/{tx}").json()
    assert detail["application"]["address_signature_ok"] is True and detail["application"]["kb_signature_ok"] is True
    assert detail["application"]["nonce_address_ok"] is True and detail["application"]["holder_key_matches_ledger"] is True
    assert detail["ledger"]["approved_by"] == "서구청 김담당" and detail["ledger"]["period"].startswith("round:")
    assert detail["credential_now"] == {"revoked": False, "key_trusted": True} and detail["exceptions"] == []

    # 이벤트 목록(장부 대조에서 내려가기) — 인자까지 본다
    ev = auditor.get("/audit/events", event="Paid").json()
    assert len(ev["items"]) == 1 and ev["items"][0]["args"]["amount"] == 8000 and ev["items"][0]["privacy_check"] is True
    assert ev["summary"]["tx_count"] >= 2 and ev["summary"]["privacy_passed"] == ev["summary"]["tx_count"]

    # 저장된 주소 서명을 다른 서명으로 바꿔 끼우면 재검증이 실패한다(X4)
    app_rec = next(x for x in _w().store.applications if x["tx"] == tx)
    good = app_rec["address_signature"]
    app_rec["address_signature"] = BrowserWallet().address_proof(app_rec["nonce"])
    assert _kinds(auditor.get("/audit/exceptions").json(), tx) == {"X4"}
    app_rec["address_signature"] = good
    # 발급대장의 지갑 키와 신청 서명 키가 다르면 X5
    entry = _w().issuer.ledger[detail["status_idx"]]
    entry["holder_thumbprint"] = BrowserWallet().thumbprint()
    assert _kinds(auditor.get("/audit/exceptions").json(), tx) == {"X5"}


def test_audit_actions_mark_unrecorded_chain_actions(fresh):
    issuer = Staff(app, "issuer")
    a, _ = enroll(app, "R-101", issuer)
    idx = a.wallet_view()["grant"]["status_idx"]
    assert issuer.post(f"/issuer/ledger/{idx}/revoke", {"category": "technical", "public_reason": "시험 — 조치 기록"}).status_code == 200
    op = Staff(app, "operator")
    shop = restaurants(_w(), 1)[0]
    op.get(f"/operator/merchants/{shop}/payments")
    s = op.post(f"/operator/merchants/{shop}/suspend", {"public_reason": "결제 기록 확인 중", "note": "시험 — 조치 기록",
                                                        "checked": ["payments"]})
    assert s.status_code == 200

    auditor = Staff(app, "auditor")
    acts = auditor.get("/audit/actions").json()
    names = [x["action"] for x in acts["items"]]
    assert "issuer.revoke" in names and "operator.suspend" in names and "issuer.approve" in names
    assert acts["unrecorded"] == []
    assert [x["action"] for x in auditor.get("/audit/actions", role="operator").json()["items"]] == ["operator.suspend"]

    # 조치 기록이 사라진 뒤(재시작 전 또는 서버 밖 조치) — 체인의 정지·폐기가 "담당자 기록 없음" 행으로 보인다
    w = _w()
    w.store.actions.clear()
    w.store.started_block = int(w.chain.w3.eth.block_number) + 1
    after = auditor.get("/audit/actions").json()
    assert after["items"] == []
    kinds = {(u["event"], u["action"]) for u in after["unrecorded"]}
    assert ("CredentialRevoked", "증명 폐기") in kinds and ("MerchantUpdated", "가맹점 이용 정지") in kinds
    assert all(u["label"] == UNRECORDED for u in after["unrecorded"])
    assert auditor.get("/audit/exceptions").json()["before_restart"] == 1
