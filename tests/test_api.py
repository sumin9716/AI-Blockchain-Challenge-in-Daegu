"""시연 시나리오 6단계를 HTTP API로 끝까지 돌린다."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app

NEED = ["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]


@pytest.fixture(scope="module")
def client(monkeypatch_module):
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    mp.setenv("MATCHING_ENGINE", "rule")
    yield mp
    mp.undo()


def test_full_scenario_over_http(client):
    st = client.get("/api/state").json()
    assert st["issuer"]["trusted"] is True
    assert st["merchants"]["whitelist_count"] > 0
    tx_before = st["chain"]["tx_count"]

    # 1. AI 매칭
    m = client.post("/api/match", json={"gungu": "서구", "child_ages": [9], "tags": ["저소득"], "story": "아이가 점심을 거릅니다"}).json()
    meal = next(x for x in m["matches"] if "급식" in x["service"]["servNm"])
    assert set(meal["required_disclosures"]) >= {"child_meal_eligible", "resident_of"}

    # 2. 발급 — 체인 기록 없음
    issued = client.post("/api/issuer/issue").json()
    assert issued["onchain_writes"] == 0
    assert client.get("/api/state").json()["chain"]["tx_count"] == tx_before

    # 3. 두 항목만 공개하고 지급
    r = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    assert r["verification"]["ok"] is True
    assert all(s["state"] == "ok" for s in r["verification"]["steps"])
    seen = {x["claim"] for x in r["verification"]["verifier_view"]["received"]}
    assert seen == set(NEED)
    assert r["balance"] == r["grant"]["amount"]

    # 같은 증명으로 두 번 받을 수 없다
    again = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    assert again["grant"]["skipped"] is True
    assert again["balance"] == r["grant"]["amount"]

    # 4. 결제 — 가맹점 단말에는 금액·승인번호만
    shop = next(x for x in st["merchants"]["featured"] if not x.get("demo"))
    p = client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 8000}).json()
    assert p["ok"] is True
    assert set(p["pos"]) == {"ok", "amount", "approval_no", "at"}
    out = client.post("/api/wallet/pay", json={"shop_id": "DEMO-OUTSIDE", "amount": 1000}).json()
    assert out["ok"] is False and out["error"]["code"] == "MerchantNotAllowed"
    over = client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 20000}).json()
    assert over["error"]["code"] == "ExceedsPerPaymentLimit"

    # 체인 로그 어디에도 증명 속 개인정보가 없다
    log = json.dumps(client.get("/api/state").json()["chain"]["log"], ensure_ascii=False)
    values = re.sub(r"0x[0-9a-fA-F]+", "", log)  # 해시·주소는 16진수라 우연히 숫자열이 겹칠 수 있어 뺀다
    for secret in ("김보호", "김하늘", "소득 하위"):
        assert secret not in values
    assert not re.search(r"(?<!\d)2016(?!\d)", values)  # 출생연도가 값으로 기록됐는지 (시각·가스 수치의 일부는 제외)

    # 5. 폐기 → 6. 재검증 실패, 결제도 거절
    client.post("/api/issuer/revoke")
    rv = client.post("/api/program/reverify").json()["verification"]
    assert rv["ok"] is False and rv["error"]["code"] == "REVOKED"
    assert [s["state"] for s in rv["steps"]][4] == "fail"
    blocked = client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 1000}).json()
    assert blocked["error"]["code"] == "CredentialRevoked"

    # 8. 사업 종료 → 남은 잔액은 자동 소각(반납), 이후 결제는 사업 종료가 사유
    before = client.get("/api/state").json()
    assert before["program"]["ended"] is False and before["program"]["expired_total"] == 0
    remaining = before["wallet"]["balance"]
    assert remaining == r["grant"]["amount"] - 8000
    ended = client.post("/api/program/end").json()
    assert ended["ended"] is True and ended["burned"] == remaining and ended["balance"] == 0
    assert any(e["event"] == "Expired" and e["args"]["amount"] == remaining for e in ended["tx"]["events"])
    st = client.get("/api/state").json()
    assert st["program"]["ended"] is True and st["program"]["expired_total"] == remaining
    assert st["wallet"]["balance"] == 0
    assert st["timeline"][-1]["step"] == "end" and st["chain"]["log"][0]["label"].startswith("사업 기간 종료")
    late = client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 1000}).json()
    assert late["ok"] is False and late["error"]["code"] == "ProgramEnded"
    assert late["pos"]["ok"] is False and "기간이 끝났" in late["pos"]["reason"]  # 단말에도 사유가 남는다
    assert client.post("/api/program/end").json()["burned"] == 0  # 다시 눌러도 안전(멱등)


def test_over_and_under_disclosure(client):
    client.post("/api/demo/reset")
    client.post("/api/issuer/issue")
    under = client.post("/api/program/enroll", json={"disclose": ["resident_of"]}).json()["verification"]
    assert under["ok"] is False and under["error"]["code"] == "REQUIREMENTS_NOT_MET"
    no_pseudo = client.post("/api/program/enroll", json={"disclose": ["child_meal_eligible", "resident_of", "eligible_children"]}).json()["verification"]
    assert no_pseudo["ok"] is False and "가명 번호" in no_pseudo["error"]["message"]
    no_kids = client.post("/api/program/enroll", json={"disclose": ["child_meal_eligible", "resident_of", "program_pseudonym"]}).json()["verification"]
    assert no_kids["ok"] is False and "아동 수" in no_kids["error"]["message"]

    over = client.post("/api/program/enroll", json={"disclose": NEED + ["guardian_name"]}).json()
    assert over["verification"]["ok"] is True
    assert over["verification"]["verifier_view"]["over_disclosed"] == ["보호자 이름"]


def test_errors_are_explained(client):
    client.post("/api/demo/reset")
    r = client.post("/api/program/enroll", json={"disclose": ["resident_of"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "NO_CREDENTIAL"
    r = client.post("/api/program/enroll", json={"disclose": ["password"]})
    assert r.status_code == 400 and "알 수 없는 항목" in r.json()["error"]["message"]


def test_reissue_does_not_pay_twice(client):
    client.post("/api/demo/reset")
    client.post("/api/issuer/issue")
    first = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    amount = first["grant"]["amount"]
    shop = next(x for x in client.get("/api/state").json()["merchants"]["featured"] if not x.get("demo"))
    assert client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 5000}).json()["ok"]

    # 구청이 재발급하면 이전 증명은 자동 폐기된다
    re = client.post("/api/issuer/issue").json()
    assert re["revoked_previous"] and re["onchain_writes"] == 1
    creds = client.get("/api/state").json()["wallet"]["credentials"]
    assert [c["revoked"] for c in creds] == [True, False]
    p1 = creds[0]["claims"]; p2 = creds[1]["claims"]
    pseudo = lambda cl: next(x["value"] for x in cl if x["claim"] == "program_pseudonym")
    assert pseudo(p1) == pseudo(p2)  # 같은 가구·사업·기간 → 같은 가명 번호

    second = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    assert second["verification"]["ok"] is True
    assert second["grant"]["rebound"] is True and "추가 지급 없이" in second["grant"]["message"]
    assert second["balance"] == amount - 5000  # 새 돈은 발행되지 않았다
    assert client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 5000}).json()["ok"]

    third = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    assert third["grant"]["skipped"] is True


def test_pseudonym_is_required_and_scoped():
    from app.world import IssuerOffice

    office = IssuerOffice(kid="k", name="n", gungu="서구")
    a = office.pseudonym("가구1", "daegu-child-meal", "2026-09")
    assert a == office.pseudonym("가구1", "daegu-child-meal", "2026-09")
    assert a != office.pseudonym("가구1", "daegu-child-meal", "2026-10")   # 다음 달엔 새로 받을 수 있다
    assert a != office.pseudonym("가구1", "other-program", "2026-09")      # 다른 사업과 연결되지 않는다
    assert a != IssuerOffice(kid="k", name="n", gungu="서구").pseudonym("가구1", "daegu-child-meal", "2026-09")  # 구청 비밀키 없이는 못 만든다


def test_issuer_key_rotation_and_leak_response(client):
    client.post("/api/demo/reset")
    client.post("/api/issuer/issue")                       # 키1로 서명
    assert client.post("/api/program/enroll", json={"disclose": NEED}).json()["verification"]["ok"]
    key1 = client.get("/api/state").json()["issuer"]["thumbprint"]

    routine = client.post("/api/issuer/rotate-key", json={"compromised": False}).json()
    assert routine["old"] == key1 and not routine["old_retired"]
    assert client.post("/api/program/reverify").json()["verification"]["ok"]  # 키1 증명은 여전히 유효

    shop = next(x for x in client.get("/api/state").json()["merchants"]["featured"] if not x.get("demo"))
    assert client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 5000}).json()["ok"]
    balance = client.get("/api/state").json()["wallet"]["balance"]

    client.post("/api/issuer/retire-key", json={"thumbprint": key1})          # 키1 유출 확인 → 폐기
    v = client.post("/api/program/reverify").json()["verification"]
    assert v["ok"] is False and v["error"]["code"] == "UNTRUSTED_ISSUER"
    assert [s["state"] for s in v["steps"]][0] == "fail"                         # 1단계(온체인 신뢰 목록)에서 멈춘다
    frozen = client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 1000}).json()
    assert frozen["ok"] is False and frozen["error"]["code"] == "UntrustedIssuerKey"  # 이미 받은 잔액도 멈춘다

    client.post("/api/issuer/issue")                       # 새 키로 재발급 → 다시 통과, 추가 지급은 없음
    again = client.post("/api/program/enroll", json={"disclose": NEED}).json()
    assert again["verification"]["ok"] and again["grant"].get("rebound")
    assert again["balance"] == balance
    assert client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 1000}).json()["ok"]

    bad = client.post("/api/issuer/retire-key", json={"thumbprint": "0x" + "ab" * 32})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "NO_KEY"


def test_unexpected_errors_reach_the_screen_as_readable_messages(client, monkeypatch):
    import app.main as main

    def boom():
        raise RuntimeError("시연 중 사고")

    monkeypatch.setattr(main.world, "issue", boom)
    quiet = TestClient(app, raise_server_exceptions=False)  # with 없이 열어 서버 시작 절차(새 World 생성)를 다시 돌리지 않는다
    r = quiet.post("/api/issuer/issue")
    assert r.status_code == 500
    err = r.json()["error"]
    assert err["code"] == "INTERNAL" and "RuntimeError" in err["message"] and "처음부터 다시" in err["message"]

    bad = client.post("/api/wallet/pay", json={"shop_id": "x", "amount": -5})
    assert bad.status_code == 422 and "amount" in bad.json()["error"]["message"]


def test_program_end_is_local_only(client, monkeypatch):
    import dataclasses

    import app.main as main

    client.post("/api/demo/reset")
    monkeypatch.setattr(main.world, "settings", dataclasses.replace(main.world.settings, chain_mode="rpc"))  # 체인은 그대로, 모드만 테스트넷처럼
    r = client.post("/api/program/end")
    assert r.status_code == 400 and r.json()["error"]["code"] == "NOT_LOCAL"
    assert "burnExpired" in r.json()["error"]["message"]


def test_concurrent_requests_are_serialized(client):
    """상태 조회·결제·재검증이 동시에 들어와도 World 의 잠금이 한 번에 하나씩 처리한다 — 결제 nonce 가 꼬이거나 잔액이 어긋나지 않는다."""
    from concurrent.futures import ThreadPoolExecutor

    client.post("/api/demo/reset")
    client.post("/api/issuer/issue")
    grant = client.post("/api/program/enroll", json={"disclose": NEED}).json()["grant"]["amount"]
    before = client.get("/api/state").json()
    shop = next(x for x in before["merchants"]["featured"] if not x.get("demo"))

    def call(i):
        kind = ("state", "pay", "reverify")[i % 3]
        if kind == "state":
            return kind, client.get("/api/state")
        if kind == "pay":
            return kind, client.post("/api/wallet/pay", json={"shop_id": shop["shop_id"], "amount": 1000})
        return kind, client.post("/api/program/reverify")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(call, range(24)))

    assert all(r.status_code == 200 for _, r in results), [(k, r.status_code) for k, r in results if r.status_code != 200]
    pays = [r.json() for k, r in results if k == "pay"]
    assert len(pays) == 8
    for p in pays:
        assert p["ok"] is True or p["error"]["code"] in ("InsufficientBalance", "ExceedsPerPaymentLimit"), p
    ok_pays = sum(1 for p in pays if p["ok"])
    assert ok_pays == min(8, grant // 1000)  # 잔액이 닿는 한 전부 통과해야 한다(nonce 가 꼬여 BadSignature 가 나면 실패)
    assert all(r.json()["verification"]["ok"] for k, r in results if k == "reverify")

    st = client.get("/api/state").json()
    assert st["wallet"]["balance"] == grant - ok_pays * 1000
    assert len(st["wallet"]["receipts"]) == ok_pays
    assert len({x["approval_no"] for x in st["wallet"]["receipts"]}) == ok_pays  # 승인번호도 겹치지 않는다
    assert st["chain"]["tx_count"] == before["chain"]["tx_count"] + ok_pays  # 조회·재검증은 체인에 쓰지 않는다
