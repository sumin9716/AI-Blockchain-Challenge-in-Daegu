"""scripts/train_supervised.py — 작은 설정(생성기 3개 · 시드 2개 · 평가 시드 2개)으로 구조만 검사한다. API 호출 없음.

수치(성능)는 보지 않는다 — 전체 결과는 docs/ai/llm/train_eval.json(스크립트로 재현).
"""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("train_supervised", ROOT / "scripts" / "train_supervised.py")
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)
import ai_metrics_common as C  # noqa: E402

from app import fraud  # noqa: E402

# 앞의 둘은 레드팀 R1 수법(카드 맡기기·대여)을 가장 가깝다고 적은 생성기, 셋째는 아님(결합 누수 점검이 남길 생성기)
GENS = ["fixed_schedule_drain__twice_daily_fixed", "off_location_use__single_distant_shop_loyalty", "amount_structuring__balance_tail_rounding"]


@pytest.fixture(scope="module")
def run_result(tmp_path_factory):
    d = tmp_path_factory.mktemp("train_supervised")
    r = T.run(n_seeds=2, n_calib=1, eval_seeds=2, n_boot=20, jobs=1, out=d / "train_eval.json", fig_dir=d / "fig",
              generators=GENS, perm_repeats=2, verbose=False, n_random=2)
    return r, d


def test_no_api_calls_in_script():
    src = (ROOT / "scripts" / "train_supervised.py").read_text(encoding="utf-8")
    for bad in ("llm_client", "import anthropic", "from anthropic", "messages.create", "API_KEY"):
        assert bad not in src


def test_features_have_no_label_derived_columns():
    forbidden = {"y", "role", "group", "family", "scenario", "generator", "closest_holdout", "fraud_amount_share", "seed",
                 "month_id", "shop_id", "camouflage", "intensity", "split", "level", "level_score", "rule", "L", "rank", "condition"}
    assert not forbidden & set(T.FEATURE_COLS)
    assert len(T.FEATURE_COLS) == len(set(T.FEATURE_COLS))
    for k in fraud.FEATURES:  # 탐지기 특징의 원값과 z 가 모두 들어간다
        assert k in T.FEATURE_COLS and "z_" + k in T.FEATURE_COLS


def test_pick_threshold_bounds_false_positives():
    neg = np.array([0.1, 0.2, 0.2, 0.3, 0.9])
    assert T.pick_threshold(neg, 0.0) == 0.9  # p > 0.9 → 음성 0건
    tau = T.pick_threshold(neg, 0.4)  # 최대 2건
    assert int(np.sum(neg > tau)) <= 2
    tau = T.pick_threshold(np.array([0.5, 0.5, 0.5]), 0.34)  # 동률은 표시하지 않는 쪽
    assert int(np.sum(np.array([0.5, 0.5, 0.5]) > tau)) == 0


def test_detector_z_matches_detect():
    sim = fraud.simulate_month(seed=3, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, camouflage=True, intensity=0.5)
    merchants = {m["shop_id"]: m for m in sim.merchants}
    rep = fraud.detect(sim.payments, merchants, max_per_payment=C.LIMIT, window_end=C.END, seed=3, children=sim.children)
    feats = fraud.merchant_features(sim.payments, C.LIMIT, C.END, sim.children)
    z = T.detector_z(feats, merchants)
    n = 0
    for r in rep["rows"]:
        assert set(z[r["shop_id"]]) == set(fraud.FEATURES)
        for x in r["reasons"]:
            assert round(z[r["shop_id"]][x["feature"]], 1) == x["z"]
            n += 1
    assert n > 0 and set(z) == {r["shop_id"] for r in rep["rows"]}


def test_evaluate_reproduces_shared_metrics():
    """기존 운영 점수의 AUC·CI 가 ai_metrics_common(docs/ai/redteam.json 을 만든 코드)과 같다."""
    rt = T._module("redteam", str(T.REDTEAM_SIM))
    positives = set(rt.REDTEAM_PATTERNS)

    def sim_fn(seed):
        return rt.simulate_month_redteam(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END)

    ref, months = C.evaluate_condition(sim_fn, [1, 2], positives, "all", 30, 0, list(rt.REDTEAM_PATTERNS))
    rows = []
    for seed, sim, _rep in months:
        rs, _c, mm = T.month_rows(sim, seed, {"month_id": f"m{seed}", "condition": "x"})
        assert mm == 0
        rows += rs
    import pandas as pd

    df = pd.DataFrame(rows)
    ops = ["op_existing_suspend", "op_existing_review"]
    mine = T.evaluate(df, population="all", n_boot=30, score_cols=["level_score", "rule", "anomaly_pct"], op_cols=ops, pattern_auc=False)
    for a, b in (("level", "level_score"), ("rule", "rule"), ("anomaly_pct", "anomaly_pct")):
        assert mine["auc"][b]["roc"] == pytest.approx(ref["auc"][a]["roc"], abs=1e-4)
        assert mine["auc"][b]["ap"] == pytest.approx(ref["auc"][a]["ap"], abs=1e-4)
        assert mine["auc"][b]["roc_ci"] == pytest.approx(ref["auc"][a]["roc_ci"], abs=1e-4)
    for op, mo in (("suspend", "op_existing_suspend"), ("review", "op_existing_review")):
        assert [mine["operating_points"][mo][k] for k in ("tp", "fp", "fn", "tn")] == \
            [ref["operating_points"][op][k] for k in ("tp", "fp", "fn", "tn")]


def test_data_split_and_seeds(run_result):
    r, _ = run_result
    tr = r["data"]["training"]
    assert tr["months"] == len(GENS) * 2 * 2
    assert tr["by_split"]["fit"]["months"] == len(GENS) * 1 * 2
    assert tr["by_split"]["calib"]["months"] == len(GENS) * 1 * 2
    seeds = [s for g in tr["per_generator"] for s in g["seeds"]]
    assert len(seeds) == len(set(seeds)) == len(GENS) * 2  # 생성기끼리 시드가 겹치지 않는다
    assert min(seeds) > r["args"]["eval_seeds"]  # 평가 전용 시드와 겹치지 않는다
    assert r["data"]["eval_only"]["months"] == len(T.EVAL_CONDITIONS) * 2
    assert r["data"]["z_consistency"]["train"]["z_mismatches"] == 0
    assert r["data"]["z_consistency"]["train"]["reasons_checked"] > 0
    assert r["api_calls"] == 0


def test_lofo_holds_out_whole_family(run_result):
    r, _ = run_result
    fams = r["lofo"]["per_family"]
    assert sorted(f["family"] for f in fams) == sorted(g.split("__")[0] for g in GENS)
    for f in fams:
        fold = f["fold"]
        assert fold["train_months"] == 4  # 다른 계열 생성기 2개 × fit 시드 1 × 위장 2
        assert fold["test_months"] == 4  # 시험 계열의 fit·calib 달 모두
        for m in T.MODELS:
            assert fold["thresholds"][m]["high"] >= fold["thresholds"][m]["review"]
        assert set(f["scored"]["operating_points"]) == set(T.OP_COLS)
    assert r["primary_model"] in T.MODELS


def test_eval_only_conditions_and_hybrid_rules(run_result):
    r, _ = run_result
    conds = r["eval_only"]["conditions"]
    assert [c["id"] for c in conds] == [c[0] for c in T.EVAL_CONDITIONS]
    for c in conds:
        e = c["primary"]
        assert e["population"] == c["primary_population"]
        assert set(e["auc"]) == set(T.SCORE_COLS)
        ops = e["operating_points"]
        ex = ops["op_existing_review"]
        for m in T.MODELS:
            for o in (f"op_hyb_{m}_review", f"op_hyb_{m}_review_high"):
                # 하이브리드 검토 대기열 = 기존 검토 ∪ 지도 → 재현율·오탐 모두 기존 이상
                assert ops[o]["tp"] >= ex["tp"] and ops[o]["fp"] >= ex["fp"]
            assert ops[f"op_hyb_{m}_review"]["tp"] >= ops[f"op_hyb_{m}_review_high"]["tp"]
        assert "delta_ap_ci" in e["auc"]["sup_hgb"] and "delta_recall_ci" in ops["op_hyb_hgb_review"]
        assert c["reference_check"]["found"] is True  # 시드 2개라 값은 다르다 — 전체 실행에서 all_same 을 본다
    assert r["normal_fpr"]["negatives"] == conds[0]["primary"]["neg"]
    for m in T.MODELS:
        thr = r["thresholds"]["final"][m]
        assert thr["calib_fpr_high"] <= T.HIGH_FPR + 1e-12
        assert thr["calib_fpr_review"] <= r["thresholds"]["final"]["review_fpr_target"] + 1e-12


def test_ablation_excludes_closest_holdout_scenarios(run_result):
    r, _ = run_result
    res = r["ablation_closest_holdout"]["results"]
    assert res["card_custody"]["excluded_scenarios"] == ["fixed_schedule_drain__twice_daily_fixed"]
    assert res["card_lending"]["excluded_scenarios"] == ["off_location_use__single_distant_shop_loyalty"]
    assert res["card_cashing"]["n_excluded"] == 0
    assert set(res["card_custody"]["conditions"]) == {"redteam_base", "redteam_camo_100", "redteam_camo_50"}


def test_stress_and_volume_ablation(run_result):
    r, _ = run_result
    st = r["stress_normal_only"]
    for variant in ("full_features", "no_volume_features"):
        busy = st[variant]["stress_busy_vacant"]
        assert busy["n_by_role"]["vacant"] > 0  # 손님 40가구가 더 붙은 정상 자리
        for o in T.OP_COLS:
            by = busy["ops"][o]["by_role"]
            assert sum(k for k, _n in by.values()) == busy["ops"][o]["fp"]
        # 위장 없는 정상 달의 vacant 자리는 단골이 없어 결제가 없다 → 판정 보류라 판정 대상에 없다
        assert st[variant]["stress_plain"]["n_by_role"]["vacant"] == 0
    nv = r["ablation_volume_features"]
    assert not set(T.VOLUME) & set(nv["inputs"])
    assert set(nv["conditions"]) == {c[0] for c in T.EVAL_CONDITIONS}
    assert len(nv["lofo"]["per_family"]) == len(GENS)
    # 바쁜 정상 자리를 섞은 평가: vacant 행만 더하고(중복 음성 없음) 같은 시드의 평가 달과 한 묶음
    mx = r["mixed_with_busy_normal"]["conditions"]
    for c in r["eval_only"]["conditions"]:
        m = mx[c["id"]]
        assert m["neg"] == c["primary"]["neg"] + m["added_negatives"]
        assert m["months"] == c["primary"]["n_months"] and 0 < m["added_negatives"] <= 4 * 2
    assert "n_tx" in r["eval_only"]["conditions"][0]["primary"]["auc"]  # 규모만 기준선


def test_outputs_written_without_model_files(run_result):
    r, d = run_result
    js = json.loads((d / "train_eval.json").read_text(encoding="utf-8"))
    for k in ("note", "data", "features", "models", "thresholds", "lofo", "eval_only", "normal_fpr", "ablation_closest_holdout",
              "ablation_volume_features", "stress_normal_only",
              "permutation_importance", "headline", "limitations", "source", "seconds", "stage_seconds"):
        assert k in js
    assert "합성 데이터 기준" in js["note"] and "Claude 가 탐지기 특징을 보지 않고" in js["note"]
    assert js["source"]["sha256"]["scripts/train_supervised.py"]
    assert set(js["source"]["generators_sha256"]) == set(GENS)
    for name in ("roc_pr_redteam.png", "roc_pr_existing.png", "recall_by_family.png", "feature_importance.png"):
        assert (d / "fig" / name).stat().st_size > 10000
    assert not [p for p in d.rglob("*") if p.suffix in (".pkl", ".joblib", ".pickle")]
    imp = js["permutation_importance"]
    assert {x["feature"] for x in imp["hgb"]} == set(T.FEATURE_COLS)


def test_llm_generators_never_run_in_process():
    """Claude 가 쓴 생성기는 학습 프로세스 안에서 실행하지 않는다 — 격리 하위 프로세스(LP.simulate_isolated)로만."""
    with pytest.raises(ValueError):
        T.simulate("llm", str(ROOT / "docs" / "ai" / "llm" / "patterns" / (GENS[0] + ".py")), 1, False, 1.0)
    src = (ROOT / "scripts" / "train_supervised.py").read_text(encoding="utf-8")
    assert "LP.load_module" not in src and "LP.simulate_isolated" in src


def test_hybrid_tiers_put_reasoned_review_first():
    """하이브리드: 지도로만 올라온 가게(규칙 이유 없음)는 이유 있는 '확인 필요' 뒤 — 확률이 높아도 앞서지 않는다. 정지 권고는 기존 그대로."""
    import pandas as pd

    class M:
        def __init__(self, p):
            self.p = np.asarray(p, dtype=float)

        def predict_proba(self, X):
            return np.c_[1 - self.p[:len(X)], self.p[:len(X)]]

    df = pd.DataFrame({"scored": [True] * 4, "L": [3, 2, 1, 0], "op_existing_suspend": [True, False, False, False],
                       "op_existing_review": [True, True, False, False], **{c: 0.0 for c in T.FEATURE_COLS}})
    p = [0.1, 0.05, 0.99, 0.2]
    thr = {m: {"high": 0.995, "review": 0.5} for m in T.MODELS}
    out = T.add_scores(df, {m: M(p) for m in T.MODELS}, thr)
    for m in T.MODELS:
        assert list(out["hyb_tier_" + m]) == [4, 3, 2, 0]
        assert list(out["sup_only_" + m]) == [False, False, True, False]
        h = out["hyb_" + m].to_numpy()
        assert h[0] > h[1] > h[2] > h[3]  # p=0.99 인 지도 표시가 p=0.05 인 이유 있는 확인 필요보다 뒤
        assert list(out[f"op_hyb_{m}_review"]) == [True, True, True, False]


def test_readable_reasons_rank_by_occlusion():
    class Lin:
        def predict_proba(self, X):
            z = X[:, 0] * 2.0 + X[:, 1] * 0.5
            p = 1 / (1 + np.exp(-z))
            return np.c_[1 - p, p]

    cols = ["n_tx", "evidence", "outlier"]
    r = T.readable_reasons(Lin(), np.array([[3.0, 3.0, 9.0]]), [0.0, 0.0, 0.0], cols)
    assert [x[0] for x in r[0]] == ["n_tx", "evidence"]  # 확률을 올리지 않는 특징(outlier)은 이유에 없다
    assert r[0][0][1] == "결제 건수" and r[0][0][4] > r[0][1][4] > 0


def test_combined_leak_ablation_and_proximity(run_result):
    r, _ = run_result
    comb = r["ablation_closest_holdout"]["combined"]
    a = comb["variants"]["a_drop_r1_self_reported"]
    assert a["excluded"] == sorted(GENS[:2]) and a["kept"] == [GENS[2]] and a["features"] == "전체"
    b = comb["variants"]["b_drop_r1_self_reported_no_volume"]
    assert b["excluded"] == a["excluded"] and b["features"] == "규모 특징 3개 제외"
    assert set(a["conditions"]) == {"redteam_base", "redteam_camo_100", "redteam_camo_50"}
    for name in ("random_drop_same_count", "random_drop_same_count_no_volume"):
        rc = comb["random_controls"][name]
        assert rc["n_excluded"] == 2 and 1 <= rc["n_draws"] <= 2
        assert all(len(d["excluded"]) == 2 for d in rc["draws"])
    px = r["proximity_check"]
    assert px["n_generators"] == len(GENS) and px["self_reported_r1"] == sorted(GENS[:2])
    assert set(px["holdouts"]) == set(fraud.FRAUD_PATTERNS) | set(r["eval_only"]["redteam_patterns"])
    for g in px["generators"]:
        assert g["nearest"] in px["holdouts"] and set(g["near"]) <= set(px["holdouts"])


def test_family_summary_and_preregistration(run_result):
    r, _ = run_result
    fs = r["lofo"]["family_summary"]
    for k in ("level_score", "sup_hgb", "hyb_hgb"):
        v = fs[k]["ap"]
        assert v["n_families"] == len(GENS) and v["min"] <= v["mean"] <= v["max"]
        assert v["t_ci95"][0] <= v["mean"] <= v["t_ci95"][1]
        assert set(v["per_family"]) == {g.split("__")[0] for g in GENS}
    pr = r["preregistration"]
    assert pr["evidence"].startswith("없음") and len(pr["config_sha256"]) == 64
    so = r["eval_only"]["conditions"][0]["primary"]["supervised_only"]
    assert set(so) >= {"n", "by_group", "existing_level", "existing_evidence_max"}
