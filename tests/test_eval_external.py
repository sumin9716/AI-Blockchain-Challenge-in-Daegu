"""scripts/eval_external.py — 외부 라벨 벤치마크(docs/ai/평가_설계.md 6절).

데이터 없이 도는 검사: 빠른 ROC AUC·AP 가 sklearn 과 같은지, 강건 z 가 탐지기(_robust_z)와 같은 식인지, 작은 합성 프레임에서
파이프라인(강건 z → IF → 지표 → 경보 예산 혼동행렬)의 구조·값 범위, 가맹점-월 경로(detect 그대로)를 우리 모의 데이터에 적용한 결과,
그림 생성, 이미 받은 데이터 재사용. 실데이터 소규모 실행은 EXTDATA_DIR 에 creditcard 가 있을 때만(-I 격리 모드 하위 프로세스).
"""
import importlib.util
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("scipy")
pytest.importorskip("pandas")

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "eval_external.py"
spec = importlib.util.spec_from_file_location("eval_external", SCRIPT)
ee = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ee)

from app import fraud  # noqa: E402

END, LIMIT, MONTHLY = 1790000000, 9000, 150000


def test_ranked_matches_sklearn_with_ties_and_weights():
    from sklearn.metrics import average_precision_score, roc_auc_score

    rng = np.random.default_rng(3)
    for _ in range(4):
        n = 1500
        y = (rng.random(n) < 0.04).astype(int)
        s = np.round(rng.normal(size=n) + 1.2 * y, 1)  # 동점이 많다
        r = ee.Ranked(y, s)
        roc, ap = r.auc_ap()
        assert roc == pytest.approx(roc_auc_score(y, s), abs=1e-12)
        assert ap == pytest.approx(average_precision_score(y, s), abs=1e-12)
        w = np.bincount(rng.integers(0, n, n), minlength=n).astype(float)
        roc_w, ap_w = r.auc_ap(w)
        assert roc_w == pytest.approx(roc_auc_score(y, s, sample_weight=w), abs=1e-12)
        assert ap_w == pytest.approx(average_precision_score(y, s, sample_weight=w), abs=1e-12)
    assert all(math.isnan(v) for v in ee.Ranked(np.zeros(5, int), np.arange(5.0)).auc_ap())


def test_robust_z_is_detector_formula_fit_on_train():
    rng = np.random.default_rng(0)
    for count in (False, True):
        vals = (rng.poisson(0.4, 101) if count else rng.normal(size=101)).astype(float)
        mine = ee.RobustZ([count]).fit(vals[:, None]).transform(vals[:, None])[:, 0]
        assert np.allclose(mine, fraud._robust_z(list(vals), count=count))
    # 학습 구간 값으로 시험 구간을 변환한다(누수 없음): 시험 값이 바뀌어도 학습 통계는 그대로
    tr = rng.normal(size=(200, 2)); te = rng.normal(size=(50, 2)) + 100
    rz = ee.RobustZ([False, False]).fit(tr)
    assert np.all(rz.transform(te) == ee.Z_CLIP)
    # 그룹(업종) 안에서 따로 — 학습에 없던 그룹은 전체 값
    g = np.array(["a"] * 100 + ["b"] * 100)
    x = np.r_[rng.normal(0, 1, 100), rng.normal(50, 1, 100)][:, None]
    rz = ee.RobustZ([False]).fit(x, g)
    z = rz.transform(x, g)
    assert abs(np.median(z[:100])) < 0.2 and abs(np.median(z[100:])) < 0.2
    assert ee.RobustZ([False]).fit(x, g).transform(np.array([[25.0]]), np.array(["c"]))[0, 0] == pytest.approx(
        ee.RobustZ([False]).fit(x).transform(np.array([[25.0]]))[0, 0])


def test_stratified_subsample_keeps_rate_and_order():
    y = np.r_[np.zeros(9900, int), np.ones(100, int)]
    idx = ee.stratified_subsample(y, 1000)
    assert len(idx) == 1000 and y[idx].sum() == 10 and np.all(np.diff(idx) > 0)
    assert ee.stratified_subsample(y, None) is None and ee.stratified_subsample(y, 10 ** 6) is None


def _tiny_prep(n=4000, seed=0):
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.03).astype(int)
    X = rng.normal(size=(n, 5))
    X[y == 1, :3] += rng.normal(3.0, 0.5, size=(int(y.sum()), 3))  # 심은 이상
    g = np.where(rng.random(n) < 0.5, "A", "B")
    X[g == "B", 3] += 10  # 그룹 사이 기저 차이 (그룹 안 z 가 지운다)
    amount = np.exp(rng.normal(3, 1, n)) * (1 + 2 * y)
    return {"X": X, "features": [f"f{i}" for i in range(5)], "count_mask": [False] * 4 + [True], "y": y,
            "is_test": np.arange(n) >= int(0.7 * n), "group": g, "group_name": "g", "cat": None, "cat_names": [], "amount": amount,
            "split": {"method": "앞 70 / 뒤 30", "desc": "test"}, "feature_note": "합성 검사용", "sampling": None}


@pytest.fixture(scope="module")
def tiny_result():
    prep = _tiny_prep()
    return prep, ee.run_tabular(prep, seeds=[0, 1], n_boot=40, budgets=ee.BUDGETS, cv_folds=3)


def test_tabular_pipeline_structure_and_ranges(tiny_result):
    prep, res = tiny_result
    yt = prep["y"][prep["is_test"]]
    pos, neg = int(yt.sum()), int(len(yt) - yt.sum())
    assert res["test"] == {"rows": len(yt), "positives": pos, "positive_rate": round(pos / len(yt), 6)}
    assert set(res["methods"]) == {"robust_z_iforest", "robust_z_rule", "logreg", "amount_only"}
    for m, v in res["methods"].items():
        assert 0 <= v["roc_auc"] <= 1 and 0 <= v["ap"] <= 1
        assert v["roc_auc_ci"][0] - 1e-9 <= v["roc_auc"] <= v["roc_auc_ci"][1] + 1e-9
        assert v["ap_ci"][0] - 1e-9 <= v["ap"] <= v["ap_ci"][1] + 1e-9
        assert set(v["budgets"]) == {str(b) for b in ee.BUDGETS}
        for b, c in v["budgets"].items():
            assert c["tp"] + c["fn"] == pos and c["fp"] + c["tn"] == neg
            assert c["flagged"] == c["tp"] + c["fp"] == max(1, math.ceil(float(b) * len(yt)))
            assert c["recall_ci_exact"][0] <= c["recall"] <= c["recall_ci_exact"][1]
        assert len(v["curve"]["fpr"]) == len(v["curve"]["tpr"]) and v["curve"]["tpr"][-1] == 1.0
    ps = res["methods"]["robust_z_iforest"]["per_seed"]
    assert ps["seeds"] == [0, 1] and len(ps["roc_auc"]) == 2 and ps["roc_auc"][0] == res["methods"]["robust_z_iforest"]["roc_auc"]
    # 심은 이상은 비지도도 잘 올리고, 지도는 더 잘 올린다
    assert res["methods"]["robust_z_iforest"]["roc_auc"] > 0.9 and res["methods"]["logreg"]["roc_auc"] > 0.9
    assert res["ap_random_baseline"] == pytest.approx(pos / len(yt), abs=1e-6)
    cv = res["cv"]["methods"]
    assert set(cv) == set(res["methods"]) and all(len(v["roc_auc_folds"]) == 3 for v in cv.values())


def _sim_frame(seeds):
    import pandas as pd
    rows = []
    for i, s in enumerate(seeds, 1):
        sim = fraud.simulate_month(seed=s, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END)
        types = {m["shop_id"]: m["type"] for m in sim.merchants}
        for p in sim.payments:
            rows.append({"tx": f"{i}:{p.tx}", "card": p.beneficiary, "merchant": p.shop_id, "category": types[p.shop_id],
                         "amount_cents": p.amount, "ts": p.ts, "month": i, "is_fraud": int(p.tx in sim.fraud_txs)})
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def mm_result():
    fr = _sim_frame([1, 2, 3])
    return ee.merchant_month_eval(fr, train_months=[1, 2], test_months=[3], window_end={1: END, 2: END, 3: END}, cap=LIMIT,
                                  n_boot=20, sens_boot=10, sens_k=(1,))


def test_merchant_month_runs_detector_unchanged_on_our_simulation(mm_result):
    r = mm_result
    t = r["test"]
    assert r["cap_cents"] == LIMIT and t["months"] == 1 and 3 <= t["positives"] <= 4  # 심은 부정 4곳(건수 3건 미만이면 음성)
    assert set(t["methods"]) == {"detector_level", "detector_anomaly_pct", "detector_rule", "logreg", "mean_amount"}
    assert t["methods"]["detector_level"]["roc_auc"] >= 0.9  # 아동 수 없이도 우리 모의 부정은 위로 올린다
    for op, o in t["operating_points"].items():
        assert o["tp"] + o["fn"] == t["positives"] and o["fp"] + o["tn"] == t["n"] - t["positives"]
    assert t["operating_points"]["suspend"]["flagged"] <= t["operating_points"]["review"]["flagged"] <= t["operating_points"]["note"]["flagged"]
    assert sum(v["n"] for v in t["flagged_by_fraud_count"].values()) == t["n"]
    assert set(t["diagnostic_within_category"]["methods"]) == set(t["methods"])
    a = r["all_months_detector_only"]
    assert a["months"] == 3 and set(a["methods"]) == {"detector_level", "detector_anomaly_pct", "detector_rule"}
    assert set(r["sensitivity"]) == {"k1"} and r["sensitivity"]["k1"]["positives"] >= a["positives"]


def test_figures_and_summary_from_result(tmp_path, tiny_result, mm_result):
    pytest.importorskip("matplotlib")
    _, res = tiny_result
    result = {"datasets": {
        "creditcard": {"status": "ok", "unit": "거래", "result": res},
        "sparkov": {"status": "ok", "unit": "거래", "result": res},
        "sparkov_mm": {"status": "ok", "unit": "가맹점-월", "result": mm_result},
    }}
    result = ee._clean(result)
    result["summary"] = ee.build_summary(result)
    comp = {x["dataset"]: x for x in ee.build_comparison(result)}
    assert set(comp) == {"creditcard", "sparkov", "sparkov_mm"}
    for x in comp.values():
        assert x["beats_trivial_pr"] in (True, False) and x["beats_trivial_roc"] in (True, False)  # 자명 기준선을 ROC·PR 둘 다로
        assert x["nature"] and x["bootstrap_unit"]
    assert {r["dataset"] for r in result["summary"]} == {"creditcard", "sparkov", "sparkov_mm"}
    assert all(r["prevalence"] is not None for r in result["summary"])
    made = ee.make_figures(result, tmp_path)
    assert len(made) == 5 and all(Path(p).stat().st_size > 10_000 for p in made)


def test_download_reuses_existing_files_without_network(tmp_path):
    folder = tmp_path / "openml_creditcard"
    folder.mkdir()
    (folder / "creditcard.arff").write_text("@relation x\n@data\n")
    rep = ee.download(tmp_path, ["creditcard"])
    assert rep == [{"dataset": "creditcard", "status": "재사용(이미 있음)"}]
    meta = ee.file_meta(tmp_path, [folder / "creditcard.arff"])
    assert meta[0]["path"] == "openml_creditcard/creditcard.arff" and len(meta[0]["sha256"]) == 64


def test_cli_refuses_data_dir_inside_repo():
    p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--data-dir", str(ROOT / "docs"), "--datasets", "creditcard"],
                       capture_output=True, text=True, cwd=str(ROOT), timeout=120)
    assert p.returncode != 0 and "저장소 밖" in p.stderr


_EXT = os.environ.get("EXTDATA_DIR")


@pytest.mark.skipif(not _EXT or not ((Path(_EXT) / "openml_creditcard" / "creditcard.arff").is_file()
                                      or (Path(_EXT) / "kaggle_mlg_ulb_creditcard" / "creditcard.csv").is_file()),
                    reason="외부 데이터 없음 (EXTDATA_DIR 에 creditcard 가 있을 때만)")
def test_cli_on_real_creditcard_small(tmp_path):
    out = tmp_path / "external.json"
    cmd = [sys.executable, "-I", str(SCRIPT), "--datasets", "creditcard", "--max-rows", "20000", "--seeds", "2", "--bootstrap", "30",
           "--cv-folds", "0", "--out", str(out), "--fig-dir", "none"]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(tmp_path), env={**os.environ, "EXTDATA_DIR": _EXT}, timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["note"] == ee.NOTE and d["args"]["max_rows"] == 20000
    e = d["datasets"]["creditcard"]
    assert e["status"] == "ok" and e["sampling"]["rows_after"] <= 20001 and len(e["files"][0]["sha256"]) == 64
    assert e["license"] and e["citation"] and e["result"]["split"]["method"] == "시간순 70/30"
    assert 0.5 < e["result"]["methods"]["logreg"]["roc_auc"] <= 1.0
    assert {r["method"] for r in d["summary"]} == {"robust_z_iforest", "robust_z_rule", "logreg", "amount_only"}
