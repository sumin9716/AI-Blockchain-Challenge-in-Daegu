"""scripts/eval_metrics.py — 표준 지표(혼동행렬·ROC AUC·PR AUC·CI)의 구조와 값 범위 (시드 2개, 합성 데이터)."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("scipy")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_metrics", ROOT / "scripts" / "eval_metrics.py")
em = importlib.util.module_from_spec(spec)
spec.loader.exec_module(em)


@pytest.fixture(scope="module")
def small():
    return em.run(seeds=2, conditions=["base", "camo_50"], bootstrap=50, verbose=False)


def test_metrics_structure_and_ranges(small):
    m = small.metrics
    assert "합성 데이터" in m["note"]
    assert m["args"]["population"] == "scored" and m["seeds"] == 2
    assert set(m["scores"]) == set(em.SCORES) and set(m["operating_points"]) == {"suspend", "review", "note", "if_only"}
    assert m["ci"]["bootstrap"]["n"] == 50 and m["ci"]["bootstrap"]["unit"].startswith("seed-month")
    assert [c["id"] for c in m["conditions"]] == ["base", "camo_50"]
    for c in m["conditions"]:
        sc = c["scored"]
        assert sc["n"] == sc["pos"] + sc["neg"] and sc["pos"] == 8  # 한 달 양성 4곳 × 시드 2
        assert c["unscored"] == {"n": 0, "pos": 0, "neg": 0}  # 모집단 scored 에는 보류 행이 없다
        assert c["n_unscored_total"]["pos"] == 0 and c["n_unscored_total"]["n"] > 0
        assert 0 < c["prevalence"] < 0.1
        for name in em.SCORES:
            a = c["auc"][name]
            assert 0.0 <= a["roc"] <= 1.0 and 0.0 <= a["ap"] <= 1.0
            assert a["roc_ci"][0] <= a["roc"] <= a["roc_ci"][1] + 1e-9
            assert a["ap_ci"][0] <= a["ap"] <= a["ap_ci"][1] + 1e-9
            assert a["per_month"]["n_months_evaluable"] == 2
            assert a["per_month"]["roc_min"] <= a["per_month"]["roc_median"] <= a["per_month"]["roc_max"]
        for op, e in c["operating_points"].items():
            assert e["tp"] + e["fn"] == sc["pos"], op
            assert e["fp"] + e["tn"] == sc["neg"], op
            assert 0.0 <= e["recall"] <= 1.0 and 0.0 <= e["fpr"] <= 1.0
            assert e["recall_ci_exact"][0] <= e["recall"] <= e["recall_ci_exact"][1]
            assert e["fpr_ci_exact"][0] <= e["fpr"] <= e["fpr_ci_exact"][1]
            hits = sum(h for h, _t in e["per_pattern_recall"].values())
            tots = sum(t for _h, t in e["per_pattern_recall"].values())
            assert hits == e["tp"] and tots == sc["pos"]
            q = e["queue_per_month"]
            assert abs(q["fraud"] - e["tp"] / 2) < 1e-6  # 월평균 = 합산 / 시드 수
        lv = c["levels_per_month"]
        assert set(lv) == set(em.LEVELS)
        assert abs(sum(v for g in lv.values() for v in g.values()) * 2 - sc["n"]) < 1e-6
        assert set(c["benign_edge_levels"]) == {"popular_lunch", "night_convenience"}
        assert len(c["per_month"]) == 2 and all(r["pos"] == 4 for r in c["per_month"])
        alt = c["alt_population"]
        assert alt["population"] == "all" and alt["scored"]["n"] + alt["unscored"]["n"] == 240
        assert alt["operating_points"]["suspend"]["tn"] >= c["operating_points"]["suspend"]["tn"]
    json.dumps(m, ensure_ascii=False)  # 직렬화 가능


def test_operating_points_match_scores_row_by_row(small):
    # OP1 정지 권고 ⇔ 운영 점수 (c) ≥ 3, OP2 확인 필요 이상 ⇔ 규칙 점수 (b) ≥ 1, OP3 참고 이상 ⇔ (c) ≥ 1 — 행 단위로 일치
    for cond, rows in small.rows.items():
        scored = [r for r in rows if r["scored"]]
        assert scored, cond
        for r in scored:
            assert (r["level_name"] == "정지 권고") == (r["level"] >= 3)
            assert (r["evidence"] >= 1) == (r["rule"] >= 1)
            assert (r["level_name"] in ("정지 권고", "확인 필요", "참고")) == (r["level"] >= 1)
            assert 0 < r["anomaly_pct"] <= 1
            if r["level_name"] == "정지 권고":
                assert r["outlier"] and (r["evidence"] >= 2 or r["decisive"])
        # 백분위는 한 달 안에서 1/n 간격으로 유일하다
        for seed in {r["seed"] for r in scored}:
            pcts = sorted(r["anomaly_pct"] for r in scored if r["seed"] == seed)
            assert len(set(pcts)) == len(pcts) and abs(pcts[-1] - 1.0) < 1e-9
    base = next(c for c in small.metrics["conditions"] if c["id"] == "base")
    assert base["operating_points"]["suspend"]["fp"] == 0  # 기존 테스트와 같은 성질: 기본 조건 오권고 0


def test_weighted_auc_ap_match_sklearn():
    from sklearn.metrics import average_precision_score, roc_auc_score

    rng = np.random.default_rng(3)
    for _ in range(5):
        n = 300
        y = (rng.random(n) < 0.06).astype(int)
        s = np.round(rng.random(n) * (0.5 + 0.6 * y), 1)  # 동률이 많은 점수
        month = rng.integers(0, 8, n)
        rs = em.RankedScore(s, y, month)
        roc, ap = rs.auc_ap(np.ones(8))
        assert abs(roc - roc_auc_score(y, s)) < 1e-9 and abs(ap - average_precision_score(y, s)) < 1e-9
        w = rng.integers(0, 3, 8).astype(float)
        wr = w[month]
        if (wr * y).sum() > 0 and (wr * (1 - y)).sum() > 0:
            roc, ap = rs.auc_ap(w)
            assert abs(roc - roc_auc_score(y, s, sample_weight=wr)) < 1e-9
            assert abs(ap - average_precision_score(y, s, sample_weight=wr)) < 1e-9


def test_ci_helpers():
    lo, hi = em.clopper_pearson(0, 100)
    assert lo == 0.0 and abs(hi - 0.0362) < 0.001
    lo, hi = em.clopper_pearson(100, 100)
    assert abs(lo - 0.9638) < 0.001 and hi == 1.0
    lo, hi = em.clopper_pearson(3, 10)
    assert 0.06 < lo < 0.07 and 0.65 < hi < 0.66
    assert em.clopper_pearson(0, 0) == [None, None]
    # 상위 k 동률은 비례 배분: 점수 1 인 세 곳(양성 2) 중 두 자리 → 4/3
    assert abs(em._topk_hits(np.array([1.0, 1.0, 1.0, 0.5]), np.array([1, 0, 1, 0]), 2) - 4 / 3) < 1e-9
    ci = em._percentile_ci(np.array([0.2, 0.4, 0.6, 0.8, float("nan")]))
    assert 0.2 <= ci[0] < ci[1] <= 0.8


def test_population_all_marks_unscored_as_negative_predictions():
    res = em.run(seeds=2, conditions=["base"], bootstrap=0, population="all", verbose=False)
    c = res.metrics["conditions"][0]
    assert c["scored"]["n"] + c["unscored"]["n"] == 240 and c["unscored"]["n"] > 0
    assert c["unscored"]["pos"] == 0  # 기본 조건의 보류는 정상 가맹점에서만 생긴다 (설계 1.3)
    op = c["operating_points"]["suspend"]
    assert op["fp"] + op["tn"] == c["scored"]["neg"] + c["unscored"]["neg"]
    assert "데이터 부족" in c["levels_per_month"]
    ca = res.arrays["base"]
    assert (ca.scores["level"][~ca.scored] < ca.scores["level"][ca.scored].min()).all()


def test_figures_render(small, tmp_path):
    made = em.make_figures(small, tmp_path)
    assert {"roc_pr_base.png", "roc_pr_conditions.png", "confusion_suspend.png", "pattern_recall.png", "auc_by_condition.png"} <= set(made)
    for name in made:
        assert (tmp_path / name).stat().st_size > 10_000


def test_cli_small(tmp_path):
    out = tmp_path / "m.json"
    em.main(["--seeds", "2", "--conditions", "base", "--bootstrap", "10", "--out", str(out), "--fig", "none"])
    m = json.loads(out.read_text(encoding="utf-8"))
    assert m["conditions"][0]["id"] == "base" and "figures" not in m


def test_two_metric_implementations_agree():
    """eval_metrics.py 와 ai_metrics_common.py(보정·레드팀이 씀)는 같은 입력에서 같은 AUC·운영점을 내야 한다 — 판정 보류 점수 규칙 포함."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import ai_metrics_common as C
    from app import fraud

    seeds = [1, 2]
    res = em.run(seeds=2, conditions=["camo_50"], bootstrap=0, verbose=False)
    params = em.CONDITIONS["camo_50"]

    def sim_fn(seed):
        return fraud.simulate_month(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END,
                                    camouflage=params["camouflage"], intensity=params["intensity"])
    for pop in ("scored", "all"):
        mine = em.condition_metrics(em.CondArrays(res.rows["camo_50"], pop, seeds), 0, 0, list(fraud.FRAUD_PATTERNS), full=False)
        other, _ = C.evaluate_condition(sim_fn, seeds, set(fraud.FRAUD_PATTERNS), pop, 0, 0, list(fraud.FRAUD_PATTERNS))
        for k in ("anomaly_pct", "anomaly_raw", "rule", "level"):
            assert mine["auc"][k]["roc"] == pytest.approx(other["auc"][k]["roc"], abs=1e-4), (pop, k)
            assert mine["auc"][k]["ap"] == pytest.approx(other["auc"][k]["ap"], abs=1e-4), (pop, k)
        for op in ("suspend", "review", "note", "if_only"):
            assert [mine["operating_points"][op][x] for x in ("tp", "fp", "fn", "tn")] == [other["operating_points"][op][x] for x in ("tp", "fp", "fn", "tn")], (pop, op)


def test_diagnostic_score_prevalence_sensitivity_and_scale(small):
    c = next(x for x in small.metrics["conditions"] if x["id"] == "camo_50")
    d = c["diagnostic_auc"]["suspend_then_ai"]
    assert 0 <= d["roc"] <= 1 and 0 <= d["ap"] <= 1
    ps = c["prevalence_sensitivity"]
    assert ps["subsample"]["k1"]["prevalence"] < ps["base_prevalence"]
    an = ps["analytic"]["review"]
    pts = [an[k]["point"] for k in an if k.startswith("precision_at_")]
    assert pts == sorted(pts, reverse=True)  # 유병률이 낮을수록 정밀도가 떨어진다
    ds = small.metrics["daegu_scale"]
    assert ds["merchants"] > 0 and "base" in ds["conditions"]
    src = small.metrics["source"]
    assert set(src["sha256"]) == {"app/fraud.py", "scripts/eval_metrics.py"} and "git_dirty" in small.metrics


def test_redteam_sim_requires_explicit_out():
    with pytest.raises(SystemExit):
        em.main(["--sim", "redteam", "--seeds", "1", "--fig", "none"])
