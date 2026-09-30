"""AI 부정사용 탐지: 특징 계산, 오탐 방지, 권고→사람 확인→온체인 정지 흐름."""
import dataclasses

import pytest

pytest.importorskip("sklearn")
from fastapi.testclient import TestClient  # noqa: E402

from app import fraud  # noqa: E402
from app.fraud import Payment  # noqa: E402

END = 1790000000
LIMIT = 9000
NEED = ["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]
LUNCH = 1789966800  # 2026-09-22 12:00 KST 근처 기준 시각 (END 전 하루 안)


def P(b, shop, amount, ts, tx=None):
    return Payment(tx or f"t{ts}{b}{amount}", b, shop, amount, ts, "simulated")


def test_detector_inputs_hold_no_personal_data():
    # 탐지는 집행기관이 원래 보는 가명 주소·가맹점·금액·시각만 쓴다
    assert {f.name for f in dataclasses.fields(Payment)} == {"tx", "beneficiary", "shop_id", "amount", "ts", "source"}


def test_features_count_the_patterns():
    base = END - 10 * 86400
    pays = [
        # 한도 쪼개기: 9,000원 직후 5분 뒤 재결제
        P("a", "S", LIMIT, base + 12 * 3600), P("a", "S", 5000, base + 12 * 3600 + 300),
        # 식사 시간 아닌 15시에 세 수급자가 3분 사이 한도 결제
        P("b", "S", LIMIT, base + 15 * 3600), P("c", "S", LIMIT, base + 15 * 3600 + 60), P("d", "S", LIMIT, base + 15 * 3600 + 180),
        # 월말: 같은 수급자가 한도 금액 두 번
        P("e", "S", LIMIT, END - 3600 * 5), P("e", "S", LIMIT, END - 3600 * 2),
        # 정상 점심 결제는 쪼개기가 아니다 (7,000원 뒤 재결제)
        P("f", "S", 7000, base + 12 * 3600), P("f", "S", 3000, base + 12 * 3600 + 200),
    ]
    f = fraud.merchant_features(pays, LIMIT, END)["S"]
    assert f["limit_split_events"] == 1
    assert f["offmeal_limit_bursts"] == 3
    assert f["month_end_limit_repeats"] == 2
    assert f["n_tx"] == 9 and f["n_beneficiaries"] == 6


def test_busy_merchant_is_judged_by_rate_not_raw_count():
    # 손님이 10배 많아 정상 사건이 10배 쌓인 곳은 초과가 아니고, 규모는 작은데 사건이 몰린 곳은 초과다
    counts = [1, 1, 0, 2, 1, 10, 1, 8]
    volumes = [50, 60, 40, 70, 50, 500, 45, 40]
    z, rate, phi = fraud._excess_z(counts, volumes)
    assert z[5] < 2          # 바쁜 가게: 기대 수준
    assert z[7] > 4          # 작은 가게에 몰림: 초과
    assert phi >= 1.0


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_injected_fraud_recommended_and_normal_merchants_never_suspended(seed):
    pays, truth, merchants, children, _ = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=150000, window_end=END)
    rep = fraud.detect(pays, {m["shop_id"]: m for m in merchants}, max_per_payment=LIMIT, window_end=END, seed=seed, children=children)
    ev = fraud.evaluate(rep, truth)
    assert ev["fraud_recommended"] == ev["fraud_total"] == 4
    assert ev["false_recommendations"] == []
    assert ev["benign_edge_levels"]["popular_lunch"] != "정지 권고"      # 다자녀 가구가 몰리는 인기 분식집
    assert ev["benign_edge_levels"]["night_convenience"] != "정지 권고"  # 24시 편의점
    for r in rep["rows"]:
        if r["level"] == "정지 권고":
            assert len(r["reasons"]) >= 2 or any(x["strong"] and x["z"] >= fraud.DECISIVE_Z for x in r["reasons"])
        if r["level"] == "확인 필요":
            assert r["reasons"], "사람이 읽을 이유 없이 검토 대기열에 올리지 않는다"


@pytest.mark.parametrize("seed", [1, 2])
def test_camouflaged_fraud_still_reaches_a_human(seed):
    pays, truth, merchants, *_ = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=150000, window_end=END,
                                                  camouflage=True)
    rep = fraud.detect(pays, {m["shop_id"]: m for m in merchants}, max_per_payment=LIMIT, window_end=END, seed=seed)
    ev = fraud.evaluate(rep, truth)
    assert all(info["level"] in ("정지 권고", "확인 필요") for info in ev["fraud_ranks"].values())
    assert ev["false_recommendations"] == []


def test_simulation_uses_only_fictional_merchants():
    _, truth, merchants, *_ = fraud.simulate_month(seed=9, max_per_payment=LIMIT, monthly_amount=150000, window_end=END)
    assert all(m["simulated"] and m["name"].startswith("[모의]") and m["shop_id"].startswith("SIM-") for m in merchants)
    assert all(s.startswith("SIM-") for s in truth)


def test_ai_recommends_human_suspends_chain_enforces(monkeypatch):
    monkeypatch.setenv("MATCHING_ENGINE", "rule")  # 이 테스트 안에서만 — 다른 테스트로 새지 않게
    from app.main import app

    with TestClient(app) as c:
        c.post("/api/demo/reset")
        c.post("/api/issuer/issue")
        c.post("/api/program/enroll", json={"disclose": NEED})
        real = next(m for m in c.get("/api/state").json()["merchants"]["featured"] if not m.get("demo"))
        assert c.post("/api/wallet/pay", json={"shop_id": real["shop_id"], "amount": 8000}).json()["ok"]

        rep = c.post("/api/monitor/scan").json()
        assert rep["payments_by_source"]["onchain"] == 1                     # 실제 체인 결제도 분석에 들어간다
        assert all(r["simulated"] for r in rep["flagged"])                   # 실존 가맹점에는 딱지가 붙지 않는다
        assert {a["detected_level"] for a in rep["answer_key"] if a["fraud"]} == {"정지 권고"}
        target = next(r for r in rep["flagged"] if r["level"] == "정지 권고")

        st = c.get("/api/state").json()
        assert st["merchants"]["suspended"] == {}                            # AI는 스스로 정지하지 않는다
        assert c.post("/api/wallet/pay", json={"shop_id": target["shop_id"], "amount": 3000}).json()["ok"]

        s = c.post("/api/monitor/suspend", json={"shop_id": target["shop_id"], "note": "담당자 현장 확인"}).json()
        assert s["active_onchain"] is False
        blocked = c.post("/api/wallet/pay", json={"shop_id": target["shop_id"], "amount": 3000}).json()
        assert blocked["ok"] is False and blocked["error"]["code"] == "MerchantNotAllowed"

        assert c.post("/api/monitor/restore", json={"shop_id": target["shop_id"]}).json()["active_onchain"] is True
        assert c.post("/api/wallet/pay", json={"shop_id": target["shop_id"], "amount": 3000}).json()["ok"]

        bad = c.post("/api/monitor/suspend", json={"shop_id": "DEMO-OUTSIDE"})
        assert bad.status_code == 400


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_child_count_exposes_evasive_splitting(seed):
    # 한도 탐지를 피해 8,000~8,900원으로 쪼개면 아동 수를 모르는 탐지기는 못 본다
    sim = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=150000, window_end=END, split_style="evasive")
    merchants = {m["shop_id"]: m for m in sim.merchants}
    split = next(s for s, r in sim.truth.items() if r == "split_payment")
    blind = fraud.detect(sim.payments, merchants, max_per_payment=LIMIT, window_end=END, seed=seed)
    aware = fraud.detect(sim.payments, merchants, max_per_payment=LIMIT, window_end=END, seed=seed, children=sim.children)
    level = lambda rep: next(r["level"] for r in rep["rows"] if r["shop_id"] == split)  # noqa: E731
    assert level(blind) in ("정상", "참고")
    assert level(aware) in ("정지 권고", "확인 필요")
    assert fraud.evaluate(aware, sim.truth)["false_recommendations"] == []


def test_siblings_paying_separately_are_not_excess():
    base = END - 5 * 86400 + 12 * 3600
    pays = [P("fam3", "S", LIMIT, base + i * 60) for i in range(3)] + [P("solo", "S", LIMIT, base + 600 + i * 60) for i in range(2)]
    f = fraud.merchant_features(pays, LIMIT, END, children={"fam3": 3, "solo": 1})["S"]
    assert f["excess_limit_meals"] == 1       # 아이 셋의 세 끼는 정상, 아이 하나의 두 번째 한도 결제만 초과
    assert f["over_budget_sittings"] == 1     # 18,000 > 1 × 9,000 × 1.2


def test_simulation_hours_do_not_depend_on_run_time():
    from datetime import datetime

    midnight = int(datetime(2026, 9, 17, tzinfo=fraud.KST).timestamp())
    runs = []
    for run_at in (midnight + 2 * 3600, midnight + 15 * 3600):  # 새벽 2시 실행 / 오후 3시 실행
        sim = fraud.simulate_month(seed=7, max_per_payment=LIMIT, monthly_amount=150000, window_end=run_at)
        hours = [fraud._hour(p.ts) for p in sim.payments]
        meal = sum(1 for h in hours if any(a <= h < b for a, b in fraud.MEAL_WINDOWS)) / len(hours)
        rep = fraud.detect(sim.payments, {m["shop_id"]: m for m in sim.merchants}, max_per_payment=LIMIT,
                           window_end=run_at, seed=7, children=sim.children)
        runs.append((round(meal, 4), {r["shop_id"]: r["level"] for r in rep["rows"]}))
        assert all(p.ts < run_at for p in sim.payments)  # 미래 시각 결제가 없다
    assert runs[0] == runs[1]
    assert runs[0][0] > 0.6  # 정상 결제 대부분은 식사 시간대
