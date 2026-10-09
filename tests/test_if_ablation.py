"""scripts/eval_if_ablation.py — IF 조건을 뺀 판(규칙만)과 지금 판의 비교 (작은 시드 · 합성 데이터 기준)."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("sklearn")
pytest.importorskip("scipy")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_if_ablation", ROOT / "scripts" / "eval_if_ablation.py")
ab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ab)
fraud = ab.fraud
SAVED = ROOT / "docs" / "ai" / "ablation_if.json"


def _reason(feature: str, z: float) -> dict:
    return {"feature": feature, "z": z, "strong": feature in fraud.STRONG}


WEAK = _reason("off_meal_share", 9.0)            # 비율 특징 — z 가 커도 decisive 아님
STRONG_LOW = _reason("limit_split_events", 5.0)  # 건수 특징이지만 z < DECISIVE_Z
STRONG_HIGH = _reason("limit_split_events", fraud.DECISIVE_Z)


def test_level_functions_follow_the_two_rules():
    # 규칙만: 정지 권고 = evidence ≥ 2 ∨ decisive (outlier 무관), '참고'는 없다
    assert ab.rule_only_level([]) == "정상"
    assert ab.rule_only_level([WEAK]) == "확인 필요"
    assert ab.rule_only_level([STRONG_LOW]) == "확인 필요"
    assert ab.rule_only_level([STRONG_HIGH]) == "정지 권고"
    assert ab.rule_only_level([WEAK, STRONG_LOW]) == "정지 권고"
    # 지금 판: 같은 증거라도 outlier 가 아니면 확인 필요, 이유 없는 outlier 는 참고
    assert ab.current_level(True, []) == "참고" and ab.current_level(False, []) == "정상"
    assert ab.current_level(True, [STRONG_HIGH]) == "정지 권고" and ab.current_level(False, [STRONG_HIGH]) == "확인 필요"
    assert ab.current_level(True, [WEAK, STRONG_LOW]) == "정지 권고" and ab.current_level(False, [WEAK, STRONG_LOW]) == "확인 필요"
    assert ab.current_level(True, [WEAK]) == "확인 필요"


def test_reasons_do_not_depend_on_isolation_forest():
    # IF 난수 시드만 바꿔 같은 한 달을 두 번 돌린다 — 이유·규칙만 등급은 같고, IF 점수는 달라야 한다
    sim = fraud.simulate_month(seed=3, max_per_payment=9000, monthly_amount=150000, window_end=1790000000, camouflage=True, intensity=0.5)
    merchants = {m["shop_id"]: m for m in sim.merchants}
    a, b = (fraud.detect(sim.payments, merchants, max_per_payment=9000, window_end=1790000000, seed=s, children=sim.children) for s in (3, 99))
    ra, rb = {r["shop_id"]: r for r in a["rows"]}, {r["shop_id"]: r for r in b["rows"]}
    assert set(ra) == set(rb) and len(ra) >= 10
    for s in ra:
        assert [(x["feature"], x["z"]) for x in ra[s]["reasons"]] == [(x["feature"], x["z"]) for x in rb[s]["reasons"]], s
        assert ab.rule_only_level(ra[s]["reasons"]) == ab.rule_only_level(rb[s]["reasons"])
        assert ab.current_level(ra[s]["outlier"], ra[s]["reasons"]) == ra[s]["level"]  # detect 등급을 그대로 다시 씀
    assert any(ra[s]["anomaly"] != rb[s]["anomaly"] for s in ra)


def _rec(seed, shop, group, role, outlier, reasons, pct):
    lc, lr = ab.current_level(outlier, reasons), ab.rule_only_level(reasons)
    max_z = max((x["z"] for x in reasons), default=0.0)
    rule = len(reasons) + max_z / 20.0
    return {"seed": seed, "shop_id": shop, "role": role, "group": group, "y": int(group == "fraud"), "scored": True, "n_tx": 30,
            "fraud_share": 0.5 if group == "fraud" else None, "outlier": outlier, "evidence": len(reasons),
            "decisive": ab.is_decisive(reasons), "reasons": [x["feature"] for x in reasons], "level_cur": lc, "level_rule": lr,
            "level_detect": lc, "anomaly_pct": pct, "rule": rule, "s_cur": ab.LEVEL_RANK[lc] + 0.999 * pct,
            "s_rule": ab.LEVEL_RANK[lr] + rule / 100.0, "s_rule_if": ab.LEVEL_RANK[lr] + 0.999 * pct}


def test_condition_result_counts_what_the_if_condition_blocks():
    # 손으로 만든 두 달: IF 상위 10% 밖인데 규칙을 채운 부정 1곳·정상 1곳 → 규칙만 판에서 정지 권고가 1·1 늘어야 한다
    recs = []
    for seed in (1, 2):
        recs += [_rec(seed, "F1", "fraud", "card_cashing", True, [WEAK, STRONG_LOW], 1.0),
                 _rec(seed, "N0", "normal", None, False, [], 0.2), _rec(seed, "N1", "normal", None, True, [], 0.95),
                 _rec(seed, "E1", "benign_edge", "popular_lunch", False, [WEAK], 0.5)]
    recs += [_rec(1, "F2", "fraud", "split_payment", False, [STRONG_HIGH], 0.6),
             _rec(2, "N2", "normal", None, False, [WEAK, STRONG_LOW], 0.7)]
    out = ab.condition_result(recs, [1, 2], ["card_cashing", "split_payment"], n_boot=20)
    cur, rule = out["versions"]["current"], out["versions"]["rule_only"]
    assert cur["suspend"]["per_pattern"] == {"card_cashing": [2, 2], "split_payment": [0, 1]} and cur["suspend"]["fp"] == 0
    assert rule["suspend"]["per_pattern"] == {"card_cashing": [2, 2], "split_payment": [1, 1]} and rule["suspend"]["fp"] == 1
    assert rule["suspend"]["fp_by_group"] == {"normal": 1, "benign_edge": 0}
    d = out["delta_rule_only_minus_current"]
    assert d["suspend_tp"] == 1 and d["suspend_fp"] == 1 and d["suspend_fp_normal"] == 1
    eff = out["if_condition_effect"]
    assert eff["blocked_by_if"]["fraud_by_pattern"] == {"card_cashing": 0, "split_payment": 1} and eff["blocked_by_if"]["normal"] == 1
    assert eff["blocked_by_if"]["levels_in_current"] == {"확인 필요": 2} and eff["current_suspend_not_in_rule_only"] == 0
    assert eff["rule_eligible_outlier"] == [2, 4] and eff["note_level_becomes_normal"] == {"fraud": 0, "benign_edge": 0, "normal": 2}
    assert cur["review_queue"] == rule["review_queue"]  # 확인 필요 이상 = 이유 1개 이상 — IF 와 무관
    assert cur["levels"]["normal"]["참고"] == 2 and "참고" not in rule["levels"]["normal"]


@pytest.fixture(scope="module")
def small():
    return ab.run(seeds=2, n_boot=30, conditions=["camo_10"], redteam_conditions=["redteam_base"], verbose=False)


def test_small_run_structure(small):
    r = small
    assert "합성 데이터 기준" in r["note"] and r["detector_changed"] is False and r["seeds"] == 2
    assert [c["id"] for c in r["conditions"]] == ["camo_10", "redteam_base"]
    assert r["checks"]["current_level_equals_detect_rows"] is True
    assert {k: v["status"] for k, v in r["checks"]["reference"].items()} == {"synthetic": "skipped", "redteam": "skipped"}  # 시드 2 ≠ 30
    for c in r["conditions"]:
        cur, rule = c["versions"]["current"], c["versions"]["rule_only"]
        assert c["population"] == ("scored" if c["kind"] == "synthetic" else "all")
        assert c["n"] == (240 if c["kind"] == "redteam" else c["n"]) and c["pos"] == 8
        assert cur["review_queue"] == rule["review_queue"]
        assert rule["suspend"]["tp"] >= cur["suspend"]["tp"] and rule["suspend"]["fp"] >= cur["suspend"]["fp"]  # 규칙만 ⊇ 지금 판
        assert c["if_condition_effect"]["current_suspend_not_in_rule_only"] == 0
        for v in (cur, rule):
            s = v["suspend"]
            assert sum(h for h, _t in s["per_pattern"].values()) == s["tp"] and s["tp"] + s["fn"] == c["pos"]
            assert s["fp_by_group"]["normal"] + s["fp_by_group"]["benign_edge"] == s["fp"] and s["fp"] + s["tn"] == c["neg"]
            assert 0.0 <= v["auc"]["ap"] <= 1.0 and len(v["auc"]["ap_ci"]) == 2 and v["auc"]["ap_ci"][0] <= v["auc"]["ap_ci"][1]
        d = c["delta_rule_only_minus_current"]
        assert d["suspend_tp"] == rule["suspend"]["tp"] - cur["suspend"]["tp"]
        assert abs(d["ap"] - (rule["auc"]["ap"] - cur["auc"]["ap"])) < 2e-4
    cb = r["camo_10_suspend_breakdown"]
    assert cb["current_suspend_total"] == sum(h for h, _t in cb["current_suspend_by_pattern"].values()) == len(cb["current_suspend_cases"])
    assert set(cb["pattern_labels"].values()) == {"카드깡", "쪼개기", "월말 몰아 쓰기"}
    assert r["headline"]["reading"] and "합성 데이터 기준" in r["headline"]["reading_note"]
    json.dumps(r, ensure_ascii=False)


@pytest.mark.skipif(not SAVED.exists(), reason="docs/ai/ablation_if.json 없음")
def test_saved_result_is_current_and_consistent():
    r = json.loads(SAVED.read_text(encoding="utf-8"))
    assert "합성 데이터 기준" in r["note"] and r["detector_changed"] is False and r["seeds"] == 30
    # 이 결과를 만든 소스가 지금 파일과 같다 — 스크립트·탐지기를 고쳤으면 다시 돌려야 한다
    for rel, h in r["source"]["sha256"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == h, f"{rel} 가 바뀜 — .venv/bin/python scripts/eval_if_ablation.py --jobs 4 로 다시 만드세요"
    ids = [c["id"] for c in r["conditions"]]
    assert ids == list(ab.EM.CONDITIONS) + [c for c, _p in ab.ER.CONDITIONS]
    # 지금 판은 metrics.json · redteam.json 과 같아야 한다(같은 조건·같은 시드를 다시 돌렸다는 확인)
    assert {k: v["status"] for k, v in r["checks"]["reference"].items()} == {"synthetic": "ok", "redteam": "ok"}
    metrics = json.loads((ROOT / "docs" / "ai" / "metrics.json").read_text(encoding="utf-8"))
    m10 = next(c for c in metrics["conditions"] if c["id"] == "camo_10")["operating_points"]["suspend"]
    cb = r["camo_10_suspend_breakdown"]
    assert cb["current_suspend_by_pattern"] == m10["per_pattern_recall"] and cb["current_suspend_total"] == m10["tp"]
    assert len(cb["current_suspend_cases"]) == m10["tp"]
    for c in r["conditions"]:
        cur, rule = c["versions"]["current"], c["versions"]["rule_only"]
        assert cur["review_queue"] == rule["review_queue"], c["id"]
        assert rule["suspend"]["tp"] >= cur["suspend"]["tp"] and rule["suspend"]["fp"] >= cur["suspend"]["fp"], c["id"]
    for key in ("synthetic", "redteam_r1"):
        h = r["headline"][key]
        assert h["review_queue_identical"] is True
        assert h["suspend_tp"]["rule_only"] - h["suspend_tp"]["current"] + h["suspend_fp"]["rule_only"] - h["suspend_fp"]["current"] \
            == h["if_condition_changed_suspend"]
