"""AI 부정사용 탐지 — 표준 지표 (혼동행렬 · ROC AUC · PR AUC · 95% 신뢰구간). 설계: docs/ai/평가_설계.md 2~3절.

합성 데이터 기준이다 — 실제 부정사용 탐지 성능이 아니다. 탐지기(app/fraud.py detect)는 바꾸지 않고, 결과 rows 에서
세 점수(모델 anomaly_pct · 규칙 rule · 운영 level)를 만들어 가맹점-월 단위로 지표를 낸다.

  .venv/bin/python scripts/eval_metrics.py [--seeds 30] [--conditions all|base,camo_50,...] [--bootstrap 1000]
      [--population scored|all] [--out docs/ai/metrics.json] [--fig docs/ai/fig|none] [--jobs 1]
  .venv/bin/python scripts/eval_metrics.py --sim redteam --out /저장소 밖/redteam_cmp.json   # 비교용(모집단 all). 공식 레드팀 결과는 scripts/eval_redteam.py

단위: (시드, 가맹점) = 가맹점-월. 양성 = truth ∈ FRAUD_PATTERNS(레드팀은 REDTEAM_PATTERNS), 음성 = 그 밖(BENIGN_EDGE 포함).
모집단 scored(기본) = n_tx ≥ MIN_TX 로 판정된 가맹점-월. all = 가맹점 120 × 시드 — 판정 보류는 '정상' 예측, 점수는 최솟값 미만.
신뢰구간: 시드-월 단위 부트스트랩(복원추출, numpy default_rng(0)) 과 비율형 지표의 Clopper–Pearson 정확 구간.
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import math
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import fraud  # noqa: E402

END, LIMIT, MONTHLY = 1790000000, 9000, 150000  # scripts/eval_fraud.py 와 같은 고정값
LEVELS = ["정지 권고", "확인 필요", "참고", "정상"]
LEVEL_ORD = {name: 3 - i for i, name in enumerate(LEVELS)}
UNSCORED = "데이터 부족"
GROUPS = ("fraud", "benign_edge", "normal")

SCORES = {
    "anomaly_pct": "(a) 모델 점수 — 한 달 안 Isolation Forest 이상 점수의 백분위 1 − (rank − 1) / n_scored",
    "anomaly_raw": "(a′) 모델 점수 원값 −score_samples — 달마다 따로 학습된 숲의 값이라 달 사이 섞임의 크기를 보는 참고",
    "rule": "(b) 규칙 점수 — 이유(reasons) 수 + 최대 z / 20 (이유가 없으면 0 으로 동률)",
    "level": "(c) 운영 점수 — 등급 L(정지 권고 3 · 확인 필요 2 · 참고 1 · 정상 0) + 0.999 × anomaly_pct",
    "level_ordinal": "(c′) 등급 서열 L 만 (점 4개짜리 ROC)",
}
DIAG_SCORES = {
    "suspend_then_ai": "(진단) 정지 권고를 맨 앞에, 나머지는 모두 AI 순위(IF 백분위)로 — 3·[정지 권고] + 0.999 × anomaly_pct. "
                       "운영 순서 (c) 가 AI 점수 (a) 보다 PR AUC 가 낮은 이유(이유가 붙은 정상 가게가 먼저 올라옴)를 재 보는 대안 정렬. 운영 규칙 아님 — 결과를 본 뒤 추가",
}
RANKED_SCORES = ("anomaly_pct", "anomaly_raw", "rule", "level")  # 순위 지표를 내는 점수 (서열만인 c′ 는 동률이 커서 제외)
OPERATING_POINTS = {
    "suspend": {"label": "정지 권고", "score": "level", "threshold": 3,
                "equivalent": "outlier ∧ (evidence ≥ 2 ∨ decisive) — (a)와 (b)의 결합이라 (a)의 곡선 위에 놓이지 않음"},
    "review": {"label": "확인 필요 이상", "score": "rule", "threshold": 1, "equivalent": "이유 1개 이상 (검토 대기열)"},
    "note": {"label": "참고 이상", "score": "level", "threshold": 1, "equivalent": "outlier ∨ 이유 ≥ 1"},
    "if_only": {"label": "IF 상위 10%만", "score": "anomaly_pct", "threshold": 0.9,
                "equivalent": "rows[*].outlier (달 안의 90% 분위수 컷을 그대로 씀)"},
}


def _cond(camouflage: bool, intensity: float, split_style: str, children: bool, profile: Optional[str] = None) -> dict:
    return {"camouflage": camouflage, "intensity": intensity, "split_style": split_style, "children": children, "profile": profile}


CONDITIONS = {
    "base": _cond(False, 1.0, "limit", True),
    "camo_100": _cond(True, 1.0, "limit", True),
    "camo_50": _cond(True, 0.5, "limit", True),
    "camo_30": _cond(True, 0.3, "limit", True),
    "camo_20": _cond(True, 0.2, "limit", True),
    "camo_10": _cond(True, 0.1, "limit", True),
    "evasive_base": _cond(False, 1.0, "evasive", True),
    "evasive_camo_100": _cond(True, 1.0, "evasive", True),
    "evasive_camo_50": _cond(True, 0.5, "evasive", True),
    "base_nochild": _cond(False, 1.0, "limit", False),
    "camo_100_nochild": _cond(True, 1.0, "limit", False),
    "camo_50_nochild": _cond(True, 0.5, "limit", False),
    "evasive_base_nochild": _cond(False, 1.0, "evasive", False),
    "evasive_camo_100_nochild": _cond(True, 1.0, "evasive", False),
    "profile_official": _cond(False, 1.0, "limit", True, "official_2025"),
    "profile_official_camo_50": _cond(True, 0.5, "limit", True, "official_2025"),
}
REDTEAM_CONDITIONS = {
    "redteam_base": _cond(False, 1.0, "limit", True),
    "redteam_camo_100": _cond(True, 1.0, "limit", True),
    "redteam_camo_50": _cond(True, 0.5, "limit", True),
}
CONDITION_LABELS = {
    "base": "기본", "camo_100": "위장 100%", "camo_50": "위장 50%", "camo_30": "위장 30%", "camo_20": "위장 20%", "camo_10": "위장 10%",
    "evasive_base": "회피형 쪼개기", "evasive_camo_100": "회피형·위장 100%", "evasive_camo_50": "회피형·위장 50%",
    "base_nochild": "기본·아동 수 미사용", "camo_100_nochild": "위장 100%·아동 수 미사용", "camo_50_nochild": "위장 50%·아동 수 미사용",
    "evasive_base_nochild": "회피형·아동 수 미사용", "evasive_camo_100_nochild": "회피형·위장 100%·아동 수 미사용",
    "profile_official": "보정 프로필(건수·심야 쪽)", "profile_official_camo_50": "보정 프로필(건수·심야 쪽)·위장 50%",
    "redteam_base": "레드팀 기본", "redteam_camo_100": "레드팀·위장 100%", "redteam_camo_50": "레드팀·위장 50%",
}


# ── 통계 도우미 ───────────────────────────────────────────


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> list:
    """정확 이항 95% 구간. 포화된 비율(120/120, 0/3193)에서 부트스트랩이 [1,1]·[0,0] 으로 무너지는 것을 보완한다."""
    from scipy.stats import beta

    if n <= 0:
        return [None, None]
    lo = 0.0 if k <= 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k >= n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return [lo, hi]


class RankedScore:
    """점수 하나를 한 번 정렬해 두고, 시드-월 가중치(부트스트랩 복원추출 횟수)만 바꿔 ROC AUC · AP 를 빠르게 다시 계산한다.

    동률은 sklearn 과 같게 다룬다: ROC 는 동률 쌍에 0.5, AP 는 서로 다른 점수값마다 한 점(계단식, 사다리꼴 보간 없음).
    """

    def __init__(self, score: np.ndarray, y: np.ndarray, month: np.ndarray):
        order = np.argsort(-score, kind="stable")
        s = score[order]
        change = np.concatenate(([True], s[1:] != s[:-1]))
        self.gid = np.cumsum(change) - 1
        self.n_groups = int(self.gid[-1]) + 1 if len(s) else 0
        self.y = y[order].astype(float)
        self.month = month[order]

    def auc_ap(self, w_month: np.ndarray) -> tuple:
        if self.n_groups == 0:
            return (float("nan"), float("nan"))
        w = w_month[self.month]
        tp = np.bincount(self.gid, weights=w * self.y, minlength=self.n_groups)
        fp = np.bincount(self.gid, weights=w * (1.0 - self.y), minlength=self.n_groups)
        ctp, cfp = np.cumsum(tp), np.cumsum(fp)
        pos, neg = ctp[-1], cfp[-1]
        if pos <= 0 or neg <= 0:
            return (float("nan"), float("nan"))
        auc = float(np.sum(fp * (ctp - 0.5 * tp)) / (pos * neg))
        denom = ctp + cfp
        prec = np.divide(ctp, denom, out=np.zeros_like(ctp), where=denom > 0)
        rec = ctp / pos
        ap = float(np.sum(np.diff(np.concatenate(([0.0], rec))) * prec))
        return auc, ap


def _topk_hits(score: np.ndarray, y: np.ndarray, k: int) -> float:
    """상위 k 안의 양성 수. 동률은 무작위 추첨의 기댓값(비례 배분)으로 센다."""
    if k <= 0 or len(score) == 0:
        return 0.0
    if k >= len(score):
        return float(y.sum())
    order = np.argsort(-score, kind="stable")
    s, yy = score[order], y[order]
    v = s[k - 1]
    above, tie = s > v, s == v
    return float(yy[above].sum() + (k - above.sum()) * yy[tie].sum() / tie.sum())


def _percentile_ci(values: np.ndarray) -> list:
    v = values[~np.isnan(values)]
    if len(v) == 0:
        return [None, None]
    return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]


def _r(x, nd: int = 4):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        return [_r(v, nd) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if math.isnan(x) else round(float(x), nd)
    return x


def _git(args: list) -> str:
    try:
        return subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True, text=True, timeout=10).stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


# ── 시뮬레이션 + 탐지 → 가맹점-월 행 ─────────────────────────


def _sim_kwargs(params: dict) -> dict:
    kw = {"camouflage": params["camouflage"], "intensity": params["intensity"]}
    if params.get("split_style") and params["split_style"] != "limit":
        kw["split_style"] = params["split_style"]
    if params.get("profile"):
        kw["profile"] = params["profile"]
    return kw


def supports_profile() -> bool:
    return "profile" in inspect.signature(fraud.simulate_month).parameters


def month_rows(sim, rep: dict, positives, seed: int) -> list:
    """한 달의 가맹점 120곳 모두를 행으로 만든다. 판정된 가맹점에는 세 점수와 등급을, 보류 가맹점에는 scored=False 만."""
    truth = sim.truth
    n_tx = defaultdict(int)
    total_amt = defaultdict(int)
    fraud_amt = defaultdict(int)
    for p in sim.payments:
        n_tx[p.shop_id] += 1
        total_amt[p.shop_id] += p.amount
        if p.tx in sim.fraud_txs:
            fraud_amt[p.shop_id] += p.amount
    scored = {r["shop_id"]: r for r in rep["rows"]}
    n_scored = len(rep["rows"])
    rows = []
    for m in sim.merchants:
        s = m["shop_id"]
        role = truth.get(s)
        pos = role in positives
        group = "fraud" if pos else ("benign_edge" if role in fraud.BENIGN_EDGE else "normal")
        row = {"seed": seed, "shop_id": s, "y": int(pos), "pattern": role if (pos or group == "benign_edge") else None,
               "group": group, "n_tx": n_tx[s],
               "fraud_share": (fraud_amt[s] / total_amt[s]) if (pos and total_amt[s]) else None}
        r = scored.get(s)
        if r is None:
            row.update(scored=False, level_name=UNSCORED, outlier=False, evidence=0, decisive=False)
        else:
            max_z = max((x["z"] for x in r["reasons"]), default=0.0)
            pct = 1.0 - (r["rank"] - 1) / n_scored
            lv = LEVEL_ORD[r["level"]]
            row.update(scored=True, level_name=r["level"], outlier=bool(r["outlier"]), evidence=int(r["evidence"]),
                       decisive=any(x["strong"] and x["z"] >= fraud.DECISIVE_Z for x in r["reasons"]),
                       anomaly_raw=float(r["anomaly"]), anomaly_pct=pct, rule=r["evidence"] + max_z / 20.0,
                       level=lv + 0.999 * pct, level_ordinal=float(lv),
                       suspend_then_ai=(3.0 if r["level"] == "정지 권고" else 0.0) + 0.999 * pct)
        rows.append(row)
    return rows


_SIM_FN: Dict[str, Callable] = {}


def _simulate(sim: str, seed: int, params: dict):
    if sim == "default":
        return fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END, **_sim_kwargs(params))
    fn = _SIM_FN.get(sim) or load_redteam().simulate_month_redteam
    return fn(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END,
              camouflage=params["camouflage"], intensity=params["intensity"])


def _run_one(job: tuple) -> tuple:
    cond_id, seed, params, sim, positives = job
    simulation = _simulate(sim, seed, params)
    merchants = {m["shop_id"]: m for m in simulation.merchants}
    rep = fraud.detect(simulation.payments, merchants, max_per_payment=LIMIT, window_end=END, seed=seed,
                       children=simulation.children if params["children"] else None)
    return cond_id, seed, month_rows(simulation, rep, positives, seed)


def load_redteam():
    """scripts/redteam_sim.py 를 경로로 읽는다(레드팀 작성자가 따로 커밋하는 파일)."""
    if "redteam" in _SIM_FN:
        return _SIM_FN["redteam_module"]
    path = ROOT / "scripts" / "redteam_sim.py"
    if not path.exists():
        sys.exit(f"레드팀 패턴 파일이 없습니다: {path} (docs/ai/평가_설계.md 5절·부록 A)")
    spec = importlib.util.spec_from_file_location("redteam_sim", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _SIM_FN["redteam"] = mod.simulate_month_redteam
    _SIM_FN["redteam_module"] = mod
    return mod


# ── 조건 하나의 지표 ────────────────────────────────────────


class CondArrays:
    """조건 하나의 가맹점-월 행을 numpy 배열로. population='all' 이면 보류 행을 포함하고 점수는 최솟값 미만으로 둔다."""

    def __init__(self, rows: list, population: str, seeds: list):
        self.population = population
        self.seeds = list(seeds)
        self.all_rows = rows
        use = rows if population == "all" else [r for r in rows if r["scored"]]
        self.rows = use
        self.n = len(use)
        month_of = {s: i for i, s in enumerate(self.seeds)}
        self.month = np.array([month_of[r["seed"]] for r in use], dtype=int)
        self.y = np.array([r["y"] for r in use], dtype=int)
        self.scored = np.array([r["scored"] for r in use], dtype=bool)
        self.group = np.array([r["group"] for r in use])
        self.pattern = np.array([r["pattern"] or "" for r in use])
        self.level_name = np.array([r["level_name"] for r in use])
        self.scores: Dict[str, np.ndarray] = {}
        scored_rows = [r for r in use if r["scored"]]
        for k in list(SCORES) + list(DIAG_SCORES):
            vals = [r[k] for r in scored_rows if k in r]
            floor = (min(vals) - 1.0) if vals else -1.0
            self.scores[k] = np.array([r.get(k, floor) if r["scored"] else floor for r in use], dtype=float)
        self.pred = {
            "suspend": np.array([r["level_name"] == "정지 권고" for r in use], dtype=bool),
            "review": np.array([r["evidence"] >= 1 for r in use], dtype=bool),
            "note": np.array([r["scored"] and LEVEL_ORD.get(r["level_name"], -1) >= 1 for r in use], dtype=bool),
            "if_only": np.array([r["outlier"] for r in use], dtype=bool),
        }
        self.n_months = len(self.seeds)
        self.outliers_per_month = np.bincount(self.month, weights=self.pred["if_only"].astype(float), minlength=self.n_months)


def _month_weights(rng: np.random.Generator, n_months: int, n_boot: int) -> np.ndarray:
    draws = rng.integers(0, n_months, size=(n_boot, n_months))
    return np.stack([np.bincount(d, minlength=n_months).astype(float) for d in draws])


def _op_stats(tp: float, fp: float, fn: float, tn: float) -> dict:
    precision = tp / (tp + fp) if tp + fp > 0 else None
    recall = tp / (tp + fn) if tp + fn > 0 else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else (0.0 if precision is not None and recall is not None else None)
    fpr = fp / (fp + tn) if fp + tn > 0 else None
    return {"precision": precision, "recall": recall, "f1": f1, "fpr": fpr}


def condition_metrics(ca: CondArrays, n_boot: int, rng_seed: int, patterns: list, full: bool = True) -> dict:
    rng = np.random.default_rng(rng_seed)
    ones = np.ones(ca.n_months)
    W = _month_weights(rng, ca.n_months, n_boot) if (full and n_boot > 0) else np.zeros((0, ca.n_months))

    pos_mask = ca.y == 1
    out: dict = {
        "population": ca.population,
        "n_months": ca.n_months,
        "seeds": ca.seeds,
        "scored": {"n": int(ca.scored.sum()), "pos": int((ca.scored & pos_mask).sum()), "neg": int((ca.scored & ~pos_mask).sum())},
        "unscored": {"n": int((~ca.scored).sum()), "pos": int((~ca.scored & pos_mask).sum()), "neg": int((~ca.scored & ~pos_mask).sum())},
    }
    # 모집단 all 로 계산하지 않을 때도 보류 수는 전체 행에서 센다(A 와 B 의 차이 n_unscored)
    all_unscored = [r for r in ca.all_rows if not r["scored"]]
    out["n_unscored_total"] = {"n": len(all_unscored), "pos": sum(r["y"] for r in all_unscored)}
    out["prevalence"] = (int(pos_mask.sum()) / ca.n) if ca.n else None

    shares = [r["fraud_share"] for r in ca.rows if r["fraud_share"] is not None]
    by_pat_share = defaultdict(list)
    for r in ca.rows:
        if r["fraud_share"] is not None:
            by_pat_share[r["pattern"]].append(r["fraud_share"])
    out["fraud_tx_share"] = {
        "note": "부정 가맹점 매출(금액) 중 심은 부정 거래의 비중 — 조건별 숨김 정도의 설명 변수, 탐지 입력에는 쓰지 않음",
        "median": _r(float(np.median(shares))) if shares else None,
        "min": _r(min(shares)) if shares else None, "max": _r(max(shares)) if shares else None,
        "by_pattern_median": {p: _r(float(np.median(v))) for p, v in sorted(by_pat_share.items())},
    }

    # ── 곡선 지표
    auc: dict = {}
    per_month_records = {s: {"roc": [], "ap": []} for s in SCORES}
    for name in SCORES:
        rs = RankedScore(ca.scores[name], ca.y, ca.month)
        roc, ap = rs.auc_ap(ones)
        entry = {"roc": _r(roc), "ap": _r(ap)}
        if full and n_boot > 0:
            boots = np.array([rs.auc_ap(w) for w in W])
            entry["roc_ci"] = _r(_percentile_ci(boots[:, 0]))
            entry["ap_ci"] = _r(_percentile_ci(boots[:, 1]))
        if full:
            rocs, aps = [], []
            for i in range(ca.n_months):
                w = np.zeros(ca.n_months)
                w[i] = 1.0
                a, b = rs.auc_ap(w)
                rocs.append(a)
                aps.append(b)
            per_month_records[name] = {"roc": rocs, "ap": aps}
            rr, aa = np.array(rocs), np.array(aps)
            ok = ~np.isnan(rr)
            entry["per_month"] = {
                "n_months_evaluable": int(ok.sum()),
                "roc_median": _r(float(np.median(rr[ok]))) if ok.any() else None, "roc_min": _r(float(rr[ok].min())) if ok.any() else None,
                "roc_max": _r(float(rr[ok].max())) if ok.any() else None,
                "roc_q1": _r(float(np.percentile(rr[ok], 25))) if ok.any() else None, "roc_q3": _r(float(np.percentile(rr[ok], 75))) if ok.any() else None,
                "ap_median": _r(float(np.median(aa[ok]))) if ok.any() else None, "ap_min": _r(float(aa[ok].min())) if ok.any() else None,
                "ap_max": _r(float(aa[ok].max())) if ok.any() else None,
                "ap_q1": _r(float(np.percentile(aa[ok], 25))) if ok.any() else None, "ap_q3": _r(float(np.percentile(aa[ok], 75))) if ok.any() else None,
            }
        auc[name] = entry
    out["auc"] = auc
    if full:
        diag = {}
        for name in DIAG_SCORES:
            rs = RankedScore(ca.scores[name], ca.y, ca.month)
            roc, ap = rs.auc_ap(ones)
            e = {"roc": _r(roc), "ap": _r(ap)}
            if n_boot > 0:
                boots = np.array([rs.auc_ap(w) for w in W])
                e["roc_ci"] = _r(_percentile_ci(boots[:, 0]))
                e["ap_ci"] = _r(_percentile_ci(boots[:, 1]))
            diag[name] = e
        out["diagnostic_auc"] = diag

    # ── 순위 지표 (시드별 → 평균·최악)
    if full:
        ranking: dict = {}
        for name in RANKED_SCORES:
            p4, r10, worst = [], [], []
            for i in range(ca.n_months):
                m = ca.month == i
                s, yy = ca.scores[name][m], ca.y[m]
                if yy.sum() == 0:
                    continue
                p4.append(_topk_hits(s, yy, 4) / 4.0)
                k10 = int(ca.outliers_per_month[i])
                r10.append(_topk_hits(s, yy, k10) / float(yy.sum()))
                worst.append(max(int((s >= v).sum()) for v in s[yy == 1]))  # 동률은 최악(뒤) 순위
            ranking[name] = {
                "precision_at_4_mean": _r(float(np.mean(p4))) if p4 else None, "precision_at_4_min": _r(min(p4)) if p4 else None,
                "recall_at_top10pct_mean": _r(float(np.mean(r10))) if r10 else None, "recall_at_top10pct_min": _r(min(r10)) if r10 else None,
                "worst_fraud_rank_max": max(worst) if worst else None, "worst_fraud_rank_mean": _r(float(np.mean(worst))) if worst else None,
            }
        out["ranking"] = ranking

    # ── 운영점
    pats = list(patterns)
    ops: dict = {}
    per_month_ops: dict = {}
    for op in OPERATING_POINTS:
        pred = ca.pred[op]
        tp_m = np.bincount(ca.month, weights=(pred & pos_mask).astype(float), minlength=ca.n_months)
        fp_m = np.bincount(ca.month, weights=(pred & ~pos_mask).astype(float), minlength=ca.n_months)
        fn_m = np.bincount(ca.month, weights=(~pred & pos_mask).astype(float), minlength=ca.n_months)
        tn_m = np.bincount(ca.month, weights=(~pred & ~pos_mask).astype(float), minlength=ca.n_months)
        per_month_ops[op] = np.stack([tp_m, fp_m, fn_m, tn_m], axis=1)
        tp, fp, fn, tn = (int(v.sum()) for v in (tp_m, fp_m, fn_m, tn_m))
        e = {"tp": tp, "fp": fp, "fn": fn, "tn": tn}
        e.update({k: _r(v) for k, v in _op_stats(tp, fp, fn, tn).items()})
        if full:
            e["recall_ci_exact"] = _r(clopper_pearson(tp, tp + fn))
            e["fpr_ci_exact"] = _r(clopper_pearson(fp, fp + tn))
            e["precision_ci_exact"] = _r(clopper_pearson(tp, tp + fp))
            if n_boot > 0:
                bs = {k: [] for k in ("precision", "recall", "f1", "fpr")}
                for w in W:
                    st = _op_stats(*(float(v) for v in (w @ per_month_ops[op])))
                    for k in bs:
                        bs[k].append(float("nan") if st[k] is None else st[k])
                for k in bs:
                    e[f"{k}_ci_boot"] = _r(_percentile_ci(np.array(bs[k])))
            per_pat = {}
            for p in pats:
                m = ca.pattern == p
                hit, tot = int((pred & m).sum()), int(m.sum())
                per_pat[p] = [hit, tot]
            e["per_pattern_recall"] = per_pat
            e["per_pattern_recall_ci_exact"] = {p: _r(clopper_pearson(h, t)) for p, (h, t) in per_pat.items()}
            # 등급별 월평균 검토 부담: 이 운영점에서 걸린 가맹점 수를 집단별로 월평균
            q = {}
            for g in GROUPS:
                cnt = np.bincount(ca.month, weights=(pred & (ca.group == g)).astype(float), minlength=ca.n_months)
                q[g] = _r(float(cnt.mean()))
                if n_boot > 0:
                    q[f"{g}_ci_boot"] = _r(_percentile_ci(np.array([(w @ cnt) / w.sum() for w in W])))
            e["queue_per_month"] = q
        ops[op] = e
    out["operating_points"] = ops

    # ── 등급 × 집단 월평균, 주의 사례 등급 분포
    if full:
        lv = {}
        for name in LEVELS + ([UNSCORED] if ca.population == "all" else []):
            lv[name] = {g: _r(float(((ca.level_name == name) & (ca.group == g)).sum() / ca.n_months)) for g in GROUPS}
        out["levels_per_month"] = lv
        bel: dict = {}
        for r in ca.all_rows:
            if r["group"] == "benign_edge":
                bel.setdefault(r["pattern"], defaultdict(int))[r["level_name"]] += 1
        out["benign_edge_levels"] = {k: dict(v) for k, v in sorted(bel.items())}
        out["per_month"] = []
        for i, seed in enumerate(ca.seeds):
            m = ca.month == i
            rec = {"seed": seed, "n": int(m.sum()), "pos": int(ca.y[m].sum()), "scored": int(ca.scored[m].sum()),
                   "unscored_total": sum(1 for r in ca.all_rows if r["seed"] == seed and not r["scored"])}
            for name in SCORES:
                rec[f"roc_{name}"] = _r(per_month_records[name]["roc"][i])
                rec[f"ap_{name}"] = _r(per_month_records[name]["ap"][i])
            for op in OPERATING_POINTS:
                rec[op] = [int(v) for v in per_month_ops[op][i]]
            out["per_month"].append(rec)
    return out


# ── 유병률 민감도 · 대구 규모 환산 ─────────────────────────────

PREV_SENS_CONDITIONS = ("base", "camo_50", "camo_10", "evasive_camo_50", "profile_official_camo_50")
PREV_TARGETS = (0.009, 0.005)  # 한 달 부정 1곳(약 0.9%) · 0.5%


def prevalence_sensitivity(ca: CondArrays, ks=(1, 2), draws: int = 200, rng_seed: int = 0) -> dict:
    """PR AUC·정밀도는 유병률(한 달 약 110곳 중 4곳 = 약 3.6%)에 좌우된다 — 양성을 달마다 k곳만 남기는 부분표본으로 다시 잰다.

    1) 부분표본: 달마다 양성 4곳 중 k곳을 무작위로 남기고(음성은 그대로) 합산 ROC·PR AUC 와 운영점 정밀도·재현율을 draws 번 → 평균과 2.5·97.5 백분위
       (추첨 변동 범위 — 시드-월 CI 가 아님). 2) 해석적 환산: 합산 재현율 R·FPR 이 그대로라고 보고 유병률 π 에서 정밀도 = Rπ / (Rπ + FPR(1−π)).
       정지 권고는 FPR 이 0 이라 점추정이 1 이 되므로 FPR 정확 구간 상한으로 정밀도 하한도 함께 낸다.
    """
    from sklearn.metrics import average_precision_score, roc_auc_score

    rng = np.random.default_rng(rng_seed)
    pos_idx_by_month = [np.flatnonzero((ca.month == i) & (ca.y == 1)) for i in range(ca.n_months)]
    neg_idx = np.flatnonzero(ca.y == 0)
    out: dict = {"base_prevalence": _r(float(ca.y.mean())) if ca.n else None, "draws": draws, "rng": f"numpy.random.default_rng({rng_seed})",
                 "subsample": {}, "analytic": {}}
    for k in ks:
        rec: dict = defaultdict(list)
        for _ in range(draws):
            keep = [neg_idx] + [rng.choice(ix, size=min(k, len(ix)), replace=False) for ix in pos_idx_by_month if len(ix)]
            idx = np.concatenate(keep)
            y = ca.y[idx]
            for sc in ("level", "anomaly_pct", "rule"):
                rec[f"{sc}:roc"].append(roc_auc_score(y, ca.scores[sc][idx]))
                rec[f"{sc}:ap"].append(average_precision_score(y, ca.scores[sc][idx]))
            for op in ("suspend", "review"):
                f = ca.pred[op][idx]
                tp, fp = int((f & (y == 1)).sum()), int((f & (y == 0)).sum())
                rec[f"{op}:precision"].append(tp / (tp + fp) if tp + fp else float("nan"))
                rec[f"{op}:recall"].append(tp / int(y.sum()))
        prev = (k * sum(1 for ix in pos_idx_by_month if len(ix))) / (len(neg_idx) + k * sum(1 for ix in pos_idx_by_month if len(ix)))
        out["subsample"][f"k{k}"] = {"positives_per_month": k, "prevalence": _r(prev),
                                     **{key: {"mean": _r(float(np.nanmean(v))), "range": _r(_percentile_ci(np.array(v, dtype=float)))}
                                        for key, v in rec.items()}}
    for op in ("suspend", "review"):
        pred = ca.pred[op]
        tp, fp = int((pred & (ca.y == 1)).sum()), int((pred & (ca.y == 0)).sum())
        R = tp / max(1, int(ca.y.sum()))
        fpr = fp / max(1, int((ca.y == 0).sum()))
        fpr_hi = clopper_pearson(fp, int((ca.y == 0).sum()))[1]
        e = {"recall": _r(R), "fpr": _r(fpr), "fpr_upper_exact": _r(fpr_hi)}
        for pi in (out["base_prevalence"] or 0.0,) + PREV_TARGETS:
            prec = R * pi / (R * pi + fpr * (1 - pi)) if (R * pi + fpr * (1 - pi)) > 0 else None
            low = R * pi / (R * pi + fpr_hi * (1 - pi)) if (R * pi + fpr_hi * (1 - pi)) > 0 else None
            e[f"precision_at_{pi:.4f}"] = {"point": _r(prec), "lower_with_fpr_upper": _r(low)}
        out["analytic"][op] = e
    return out


def daegu_scale(conditions_out: list, business: Path) -> dict:
    """정상 가게 오권고·검토 부담을 대구 급식카드 가맹점 수(D-F18)에 비례로 대 본 크기 감각 — 판정 대상 비율·업종 구성이 달라 단순 비례다."""
    try:
        items = json.loads(business.read_text(encoding="utf-8"))["items"]
        n_shops = int(items["D-F18"]["value"])
        label = items["D-F18"]["label"]
    except Exception as e:  # noqa: BLE001
        return {"status": "skipped", "reason": f"사업화_수치.json D-F18 을 읽지 못함: {e}"}
    out = {"source_id": "D-F18", "label": label, "merchants": n_shops,
           "note": "합성 한 달의 음성(정상) 가맹점-월 FPR × 대구 가맹점 수 — 판정 대상 비율·업종 구성·실제 행동이 달라 크기 감각용 단순 비례(합성 데이터 기준)",
           "conditions": {}}
    for c in conditions_out:
        if c["id"] not in ("base", "camo_50", "camo_10", "profile_official"):
            continue
        sus, rev = c["operating_points"]["suspend"], c["operating_points"]["review"]
        out["conditions"][c["id"]] = {
            "suspend_fpr": sus["fpr"], "suspend_fpr_upper_exact": sus.get("fpr_ci_exact", [None, None])[1],
            "monthly_false_suspend_point": _r((sus["fpr"] or 0) * n_shops, 1),
            "monthly_false_suspend_upper": _r((sus.get("fpr_ci_exact", [0, 0])[1] or 0) * n_shops, 1),
            "review_fpr": rev["fpr"], "monthly_normal_review_point": _r((rev["fpr"] or 0) * n_shops, 1),
            "monthly_normal_review_ci_exact": _r([(x or 0) * n_shops for x in rev.get("fpr_ci_exact", [0, 0])], 1),
        }
    return out


# ── 실행 ────────────────────────────────────────────────────


class Result:
    def __init__(self, metrics: dict, rows: Dict[str, list], arrays: Dict[str, CondArrays]):
        self.metrics, self.rows, self.arrays = metrics, rows, arrays


def _condition_grid(sim: str, conditions: Optional[List[str]]) -> tuple:
    grid = REDTEAM_CONDITIONS if sim == "redteam" else CONDITIONS
    wanted = list(grid) if not conditions or conditions == ["all"] else list(conditions)
    unknown = [c for c in wanted if c not in grid]
    if unknown:
        sys.exit(f"모르는 조건: {unknown} — 가능한 조건: {list(grid)}")
    skipped = {}
    if sim == "default" and not supports_profile():
        for c in wanted:
            if grid[c].get("profile"):
                skipped[c] = "simulate_month 에 profile 인자가 없음 (docs/ai/평가_설계.md 4.3 — 보정 꾸러미 미반영)"
    return [c for c in wanted if c not in skipped], skipped, grid


def run(seeds: int = 30, conditions: Optional[List[str]] = None, bootstrap: int = 1000, population: Optional[str] = None,
        sim: str = "default", jobs: int = 1, rng_seed: int = 0, verbose: bool = True, cache: Optional[Path] = None) -> Result:
    """조건 격자 × 시드를 돌려 metrics.json 구조의 dict 와 조건별 가맹점-월 행을 돌려준다.

    cache: 시뮬레이션+탐지 결과 행을 저장/재사용하는 pickle 경로(저장소 밖, 그림만 다시 그릴 때). 조건·시드·탐지기 커밋이 같을 때만 재사용.
    """
    import pickle

    t0 = time.time()
    population = population or ("all" if sim == "redteam" else "scored")
    if population not in ("scored", "all"):
        sys.exit("--population 은 scored 또는 all")
    cond_ids, skipped, grid = _condition_grid(sim, conditions)
    seed_list = list(range(1, seeds + 1))
    if sim == "redteam":
        mod = load_redteam()
        positives = set(mod.REDTEAM_PATTERNS)
        patterns = list(mod.REDTEAM_PATTERNS)
    else:
        positives = set(fraud.FRAUD_PATTERNS)
        patterns = list(fraud.FRAUD_PATTERNS)

    detector_commit = _git(["log", "-1", "--format=%h", "--", "app/fraud.py"])
    cache_key = {"sim": sim, "seeds": seed_list, "conditions": {c: grid[c] for c in cond_ids}, "detector_commit": detector_commit}
    rows: Dict[str, list] = {}
    cache_used = False
    if cache and Path(cache).exists():
        try:
            saved = pickle.loads(Path(cache).read_bytes())
            if saved.get("key") == cache_key:
                rows = saved["rows"]
                cache_used = True
                if verbose:
                    print(f"  캐시 재사용: {cache}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            rows = {}
    if not rows:
        jobs_list = [(c, s, grid[c], sim, positives) for c in cond_ids for s in seed_list]
        rows = {c: [] for c in cond_ids}
        if jobs > 1:
            import multiprocessing

            with multiprocessing.get_context("fork").Pool(jobs) as pool:
                results = pool.map(_run_one, jobs_list, chunksize=1)
        else:
            results = []
            for i, job in enumerate(jobs_list, 1):
                results.append(_run_one(job))
                if verbose and (i % 10 == 0 or i == len(jobs_list)):
                    print(f"  시뮬레이션+탐지 {i}/{len(jobs_list)} ({time.time() - t0:.0f}초)", file=sys.stderr)
        for cond_id, _seed, month in results:
            rows[cond_id].extend(month)
        if cache:
            Path(cache).parent.mkdir(parents=True, exist_ok=True)
            Path(cache).write_bytes(pickle.dumps({"key": cache_key, "rows": rows}))
    t_sim = time.time() - t0

    conditions_out = []
    arrays: Dict[str, CondArrays] = {}
    for c in cond_ids:
        ca = CondArrays(rows[c], population, seed_list)
        arrays[c] = ca
        entry = {"id": c, "label": CONDITION_LABELS.get(c, c), "params": grid[c]}
        entry.update(condition_metrics(ca, bootstrap, rng_seed, patterns, full=True))
        alt = "scored" if population == "all" else "all"
        alt_entry = condition_metrics(CondArrays(rows[c], alt, seed_list), 0, rng_seed, patterns, full=False)
        entry["alt_population"] = {k: alt_entry[k] for k in ("population", "scored", "unscored", "prevalence", "auc", "operating_points")}
        if c in PREV_SENS_CONDITIONS and sim == "default":
            entry["prevalence_sensitivity"] = prevalence_sensitivity(ca, rng_seed=rng_seed)
        conditions_out.append(entry)
        if verbose:
            op1, lv = entry["operating_points"]["suspend"], entry["auc"]["level"]
            print(f"  {c:<26} OP1 TP/FP/FN/TN={op1['tp']}/{op1['fp']}/{op1['fn']}/{op1['tn']}  "
                  f"(c) ROC={lv['roc']} AP={lv['ap']}  (a) ROC={entry['auc']['anomaly_pct']['roc']} AP={entry['auc']['anomaly_pct']['ap']}", file=sys.stderr)

    note = ("블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음 · 합성 데이터 기준 (실제 성능 아님)" if sim == "redteam"
            else "합성 데이터 기준 — 실제 부정사용 탐지 성능이 아님 (부정 패턴을 만든 팀이 특징도 만든 순환 평가)")
    sys.path.insert(0, str(ROOT / "scripts"))
    import ai_metrics_common as _common  # noqa: E402

    source = _common.source_fingerprint(["app/fraud.py", "scripts/eval_metrics.py"] + (["scripts/redteam_sim.py"] if sim == "redteam" else []))
    metrics = {
        "note": note,
        "generated": date.today().isoformat(),
        "git": _git(["rev-parse", "--short", "HEAD"]),
        "git_dirty": source["git_dirty"],
        "source": source,
        "detector_commit": detector_commit,
        "args": {"seeds": seeds, "conditions": cond_ids, "bootstrap": bootstrap, "population": population, "sim": sim},
        "seeds": seeds,
        "detector": "app/fraud.py detect (변경 없음) — IsolationForest(n_estimators=300) + 업종 내 강건 z, 운영 설정(children 사용은 조건별 params.children)",
        "unit": "가맹점-월 (시드 하나 = 서로 독립인 한 달, 가맹점 120곳)",
        "positives": "REDTEAM_PATTERNS" if sim == "redteam" else "FRAUD_PATTERNS",
        "negatives": "BENIGN_EDGE + 그 밖의 정상 가맹점",
        "patterns": patterns,
        "min_tx": fraud.MIN_TX,
        "population": {"default": population, "alternatives": ["all" if population == "scored" else "scored"],
                       "scored": "n_tx ≥ MIN_TX 로 판정된 가맹점-월만", "all": "가맹점 120 × 시드 — 보류는 '정상' 예측, 점수는 최솟값 미만"},
        "scores": SCORES,
        "operating_points": OPERATING_POINTS,
        "ranking_note": "precision@4 · recall@상위 10%(달 안의 outlier 수 = IF 컷) · 부정 가맹점 최악 순위 — 동률은 top-k 는 비례 배분, 순위는 최악(뒤)",
        "ci": {"bootstrap": {"n": bootstrap, "rng": f"numpy.random.default_rng({rng_seed})", "unit": "seed-month (시드-월 복원추출)",
                             "percentiles": [2.5, 97.5]},
               "exact": "Clopper-Pearson 95% (scipy.stats.beta) — 음성이 시드로 군집이라 명목보다 좁을 수 있음"},
        "conditions_skipped": skipped,
        "seconds": {"simulate_detect": round(t_sim, 1), "total": round(time.time() - t0, 1), "rows_from_cache": cache_used},
        "conditions": conditions_out,
        "diagnostic_scores": DIAG_SCORES,
        "prevalence_sensitivity_note": ("conditions[*].prevalence_sensitivity — PR AUC·정밀도는 유병률 가정(한 달 약 110곳 중 4곳) 위의 값이다. "
                                        "양성을 달마다 1·2곳만 남긴 부분표본과, 재현율·FPR 을 그대로 둔 해석적 환산(유병률 0.9%·0.5%)을 함께 둔다"),
    }
    if sim == "default":
        metrics["daegu_scale"] = daegu_scale(conditions_out, ROOT / "docs" / "business" / "사업화_수치.json")
    if sim == "redteam":
        mod = load_redteam()
        metrics["redteam"] = {
            "patterns": dict(mod.REDTEAM_PATTERNS),
            "author": getattr(mod, "AUTHOR", None),
            "declaration": getattr(mod, "DECLARATION", None),
            "references": getattr(mod, "REFERENCES", None),
            "pattern_commit": _git(["log", "-1", "--format=%h", "--", "scripts/redteam_sim.py"]),
        }
    return Result(metrics, rows, arrays)


# ── 그림 ────────────────────────────────────────────────────

# dataviz 기준 팔레트(검증된 기본값): 범주 슬롯 순서 고정, 순차 색은 파랑 한 가지 밝음→어두움
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
SEQ_BLUE = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e6e5e1"
_FONT = {"ok": None}


def _setup_matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager
    from matplotlib import pyplot as plt

    if _FONT["ok"] is None:
        candidates = [p for p in font_manager.findSystemFonts(fontext="ttf") + font_manager.findSystemFonts(fontext="otf")
                      if "NotoSansCJK" in Path(p).name or "NotoSerifCJK" in Path(p).name]
        for p in Path("/usr/share/fonts/opentype/noto").glob("Noto*CJK*.ttc"):
            candidates.append(str(p))
        for p in candidates:
            try:
                font_manager.fontManager.addfont(p)
            except Exception:  # noqa: BLE001
                pass
        names = {f.name for f in font_manager.fontManager.ttflist}
        _FONT["ok"] = next((n for n in ("Noto Sans CJK KR", "Noto Serif CJK KR") if n in names), None)
        if _FONT["ok"] is None:
            print("경고: Noto Sans/Serif CJK KR 글꼴이 없어 그림 라벨을 영문으로 대체합니다", file=sys.stderr)
    plt.rcParams.update({
        "font.family": _FONT["ok"] or "DejaVu Sans", "font.size": 9.5, "axes.titlesize": 10.5, "axes.labelsize": 9.5,
        "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
        "legend.frameon": False, "legend.fontsize": 8.5, "figure.dpi": 100, "savefig.dpi": 170, "axes.unicode_minus": False,
        "figure.facecolor": "white", "axes.facecolor": "white",
    })
    return plt


def T(ko: str, en: str) -> str:
    return ko if _FONT["ok"] else en


def _curves(ca: CondArrays, score: str) -> tuple:
    from sklearn.metrics import precision_recall_curve, roc_curve

    s, y = ca.scores[score], ca.y
    fpr, tpr, _ = roc_curve(y, s)
    prec, rec, _ = precision_recall_curve(y, s)
    return fpr, tpr, rec, prec


def _op_point(ca: CondArrays, op: str) -> tuple:
    pred, pos = ca.pred[op], ca.y == 1
    tp, fp, fn, tn = (pred & pos).sum(), (pred & ~pos).sum(), (~pred & pos).sum(), (~pred & ~pos).sum()
    rec = tp / (tp + fn) if tp + fn else 0.0
    return fp / (fp + tn) if fp + tn else 0.0, rec, tp / (tp + fp) if tp + fp else 1.0


_OP_MARK = {"suspend": ("o", "OP1 정지 권고 — (c) 위의 점, (a)·(b) 곡선 위에는 없음", "OP1 suspend — on (c) only, not on (a)/(b)"), "review": ("s", "OP2 확인 필요 이상", "OP2 review+"),
            "note": ("^", "OP3 참고 이상", "OP3 note+"), "if_only": ("D", "참고선 IF 상위 10%", "IF top-10% only")}


def fig_roc_pr_scores(result: Result, cond_id: str, path: Path) -> None:
    """한 조건에서 세 점수 (a)(b)(c) 의 ROC·PR 곡선과 운영점. OP1 은 (a)·(b) 곡선 위에 놓이지 않는다(결합 규칙)."""
    plt = _setup_matplotlib()
    ca = result.arrays[cond_id]
    m = next(c for c in result.metrics["conditions"] if c["id"] == cond_id)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.3))
    names = [("anomaly_pct", T("(a) 모델 점수 IF 백분위", "(a) IF percentile")), ("rule", T("(b) 규칙 점수", "(b) rule score")),
             ("level", T("(c) 운영 점수(등급+모델)", "(c) operating score"))]
    styles = [dict(lw=3.2, alpha=0.55), dict(lw=1.6), dict(lw=1.6, ls=(0, (4, 2)))]  # 겹치는 곡선이 가려지지 않게 굵기·점선을 달리한다
    for i, (sc, lab) in enumerate(names):
        fpr, tpr, rec, prec = _curves(ca, sc)
        a = m["auc"][sc]
        ax1.plot(fpr, tpr, color=SERIES[i], label=f"{lab} · AUC {a['roc']:.3f}", **styles[i])
        ax2.step(rec, prec, where="post", color=SERIES[i], label=f"{lab} · AP {a['ap']:.3f}", **styles[i])
    ops_on = {"anomaly_pct": ["if_only", "review", "note"], "rule": ["review"], "level": ["suspend", "review", "note"]}
    seen = set()
    for i, (sc, _lab) in enumerate(names):
        for op in ops_on[sc]:
            fpr_, rec_, prec_ = _op_point(ca, op)
            mk, ko, en = _OP_MARK[op]
            lab = T(ko, en) if op not in seen else None
            seen.add(op)
            ax1.plot([fpr_], [rec_], marker=mk, ms=7, mfc="white", mec=INK, mew=1.2, ls="none", label=lab, zorder=5)
            ax2.plot([rec_], [prec_], marker=mk, ms=7, mfc="white", mec=INK, mew=1.2, ls="none", zorder=5)
    ax1.plot([0, 1], [0, 1], color=GRID, lw=1, ls="--")
    ax1.set_xlabel(T("위양성률 FPR", "False positive rate")); ax1.set_ylabel(T("재현율 TPR", "True positive rate"))
    ax1.set_title(T("ROC — 점수별", "ROC by score"), loc="left", color=INK)
    prev = m["prevalence"] or 0
    ax2.axhline(prev, color=GRID, lw=1, ls="--")
    ax2.text(0.99, prev + 0.015, T(f"무작위 기준선 = 유병률 {prev:.3f}", f"random baseline = prevalence {prev:.3f}"), color=INK2, fontsize=8, ha="right")
    ax2.set_xlabel(T("재현율", "Recall")); ax2.set_ylabel(T("정밀도", "Precision"))
    ax2.set_title(T("PR — 점수별", "PR by score"), loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.set_xlim(-0.02, 1.02); ax.set_ylim(-0.02, 1.05)
    ax1.legend(loc="lower right", fontsize=7.8)
    ax2.legend(loc="center left", bbox_to_anchor=(0.0, 0.42), fontsize=7.8)
    sc_n = m["scored"]
    fig.suptitle(T(f"{m['label']} — 가맹점-월 {sc_n['n']:,}건(양성 {sc_n['pos']}) · 시드 {m['n_months']} · 합성 데이터 기준 (실제 성능 아님)",
                   f"{cond_id} — {sc_n['n']:,} merchant-months ({sc_n['pos']} pos), {m['n_months']} seeds · synthetic data"),
                 fontsize=9.5, color=INK2, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_roc_pr_conditions(result: Result, cond_ids: list, path: Path, score: str = "level") -> None:
    """조건별 (c) 운영 점수 곡선을 겹쳐 그리고 OP1 을 점으로 찍는다."""
    plt = _setup_matplotlib()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.3))
    for i, c in enumerate(cond_ids[:8]):
        ca = result.arrays[c]
        m = next(x for x in result.metrics["conditions"] if x["id"] == c)
        fpr, tpr, rec, prec = _curves(ca, score)
        a = m["auc"][score]
        lab = T(m["label"], c)
        ax1.plot(fpr, tpr, color=SERIES[i], lw=1.6, label=f"{lab} · AUC {a['roc']:.3f}")
        ax2.step(rec, prec, where="post", color=SERIES[i], lw=1.6, label=f"{lab} · AP {a['ap']:.3f}")
        f_, r_, p_ = _op_point(ca, "suspend")
        ax1.plot([f_], [r_], marker="o", ms=6, mfc="white", mec=SERIES[i], mew=1.4, ls="none", zorder=5)
        ax2.plot([r_], [p_], marker="o", ms=6, mfc="white", mec=SERIES[i], mew=1.4, ls="none", zorder=5)
    ax1.plot([0, 1], [0, 1], color=GRID, lw=1, ls="--")
    ax1.plot([], [], marker="o", ms=6, mfc="white", mec=INK, ls="none", label=T("○ = OP1 정지 권고", "○ = OP1 suspend"))
    ax1.set_xlabel(T("위양성률 FPR", "False positive rate")); ax1.set_ylabel(T("재현율 TPR", "True positive rate"))
    ax2.set_xlabel(T("재현율", "Recall")); ax2.set_ylabel(T("정밀도", "Precision"))
    ax1.set_title(T("ROC — 운영 점수 (c), 조건별", "ROC — operating score (c) by condition"), loc="left", color=INK)
    ax2.set_title(T("PR — 운영 점수 (c), 조건별", "PR — operating score (c) by condition"), loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.set_xlim(-0.02, 1.02); ax.set_ylim(-0.02, 1.05)
    ax1.legend(loc="lower right", fontsize=7.8)
    ax2.legend(loc="lower left", fontsize=7.8)
    fig.suptitle(T(f"조건별 곡선 — 시드 {result.metrics['seeds']} · 가맹점-월 단위 · 합성 데이터 기준 (실제 성능 아님)",
                   f"By condition — {result.metrics['seeds']} seeds · merchant-month · synthetic data"), fontsize=9.5, color=INK2, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_confusion(result: Result, cond_ids: list, path: Path, op: str = "suspend") -> None:
    """운영점 혼동행렬 히트맵 — 조건마다 한 칸. 칸 색은 비율(행 기준) 순차 파랑, 숫자는 합산 건수."""
    import matplotlib.colors as mcolors

    plt = _setup_matplotlib()
    n = len(cond_ids)
    fig, axes = plt.subplots(1, n, figsize=(3.4 * n + 0.6, 3.6), squeeze=False)
    cmap = mcolors.LinearSegmentedColormap.from_list("seqblue", [SEQ_BLUE[0], SEQ_BLUE[-1]])
    lab = OPERATING_POINTS[op]["label"]
    for ax, c in zip(axes[0], cond_ids):
        m = next(x for x in result.metrics["conditions"] if x["id"] == c)
        e = m["operating_points"][op]
        mat = np.array([[e["tp"], e["fn"]], [e["fp"], e["tn"]]], dtype=float)
        rows_sum = mat.sum(axis=1, keepdims=True)
        share = np.divide(mat, rows_sum, out=np.zeros_like(mat), where=rows_sum > 0)
        ax.imshow(share, cmap=cmap, vmin=0, vmax=1)
        for i in range(2):
            for j in range(2):
                v = int(mat[i, j])
                ax.text(j, i, f"{v:,}\n({share[i, j]:.1%})", ha="center", va="center", fontsize=9.5,
                        color="white" if share[i, j] > 0.55 else INK)
        ax.set_xticks([0, 1]); ax.set_yticks([0, 1])
        ax.set_xticklabels([T(f"예측 {lab}", f"pred {op}"), T("예측 아님", "pred no")])
        ax.set_yticklabels([T("부정(심음)", "fraud"), T("정상", "normal")])
        ax.grid(False)
        for sp in ax.spines.values():
            sp.set_visible(False)
        rec = e["recall"] if e["recall"] is not None else float("nan")
        prec = e["precision"] if e["precision"] is not None else float("nan")
        ax.set_title(T(f"{m['label']}\n재현율 {rec:.3f} · 정밀도 {prec:.3f} · FPR {e['fpr']:.4f}",
                       f"{c}\nrecall {rec:.3f} · precision {prec:.3f} · FPR {e['fpr']:.4f}"), fontsize=9, color=INK, loc="left")
    fig.suptitle(T(f"운영점 {lab} 혼동행렬 — 가맹점-월 합산, 시드 {result.metrics['seeds']} · 합성 데이터 기준 (실제 성능 아님)",
                   f"Confusion at {op} — pooled merchant-months, {result.metrics['seeds']} seeds · synthetic data"),
                 fontsize=9.5, color=INK2, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_pattern_recall(result: Result, cond_ids: list, path: Path, ops: tuple = ("suspend", "review")) -> None:
    """패턴별 재현율 막대(운영점별 패널) — 오차 막대는 Clopper–Pearson 95%."""
    plt = _setup_matplotlib()
    patterns = result.metrics["patterns"]
    fig, axes = plt.subplots(1, len(ops), figsize=(5.2 * len(ops) + 0.5, 4.0), squeeze=False, sharey=True)
    width = 0.8 / len(patterns)
    x = np.arange(len(cond_ids))
    for ax, op in zip(axes[0], ops):
        for j, p in enumerate(patterns):
            vals, lo, hi = [], [], []
            for c in cond_ids:
                m = next(z for z in result.metrics["conditions"] if z["id"] == c)
                hit, tot = m["operating_points"][op]["per_pattern_recall"][p]
                v = hit / tot if tot else 0.0
                ci = m["operating_points"][op]["per_pattern_recall_ci_exact"][p]
                vals.append(v); lo.append(v - (ci[0] or 0)); hi.append((ci[1] or 0) - v)
            pos = x + (j - (len(patterns) - 1) / 2) * width
            ax.bar(pos, vals, width * 0.92, color=SERIES[j], label=p, edgecolor="white", linewidth=1)
            ax.errorbar(pos, vals, yerr=[lo, hi], fmt="none", ecolor=INK2, elinewidth=0.9, capsize=2)
            for xx, v in zip(pos, vals):  # 값 라벨은 막대 안 바닥에 — 위쪽은 오차 막대가 차지한다
                ax.text(xx, 0.02 if v > 0.12 else v + 0.02, f"{v:.2f}", ha="center", va="bottom", fontsize=6.8,
                        color="white" if v > 0.12 else INK2, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels([T(CONDITION_LABELS.get(c, c), c) for c in cond_ids], rotation=20, ha="right", fontsize=8)
        ax.set_ylim(0, 1.06)
        ax.set_ylabel(T("재현율 (잡은 수 / 심은 수)", "Recall (hit / planted)"))
        ax.set_title(T(f"운영점 {OPERATING_POINTS[op]['label']}", f"OP {op}"), loc="left", color=INK)
        ax.grid(axis="x", visible=False)
    fig.legend(*axes[0][0].get_legend_handles_labels(), loc="upper right", bbox_to_anchor=(0.99, 0.995), ncol=len(patterns), fontsize=8, borderaxespad=0)
    fig.suptitle(T(f"패턴별 재현율 — 시드 {result.metrics['seeds']} · 오차 막대 Clopper–Pearson 95% · 합성 데이터 기준 (실제 성능 아님)",
                   f"Recall by pattern — {result.metrics['seeds']} seeds · Clopper–Pearson 95% · synthetic data"), fontsize=9.5, color=INK2, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_auc_by_condition(result: Result, cond_ids: list, path: Path) -> None:
    """조건 × {ROC AUC, PR AUC} — 점수 (a)·(c), 오차 막대는 시드-월 부트스트랩 95%."""
    plt = _setup_matplotlib()
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 4.2), sharey=False)
    scores = [("anomaly_pct", T("(a) 모델 점수", "(a) IF percentile")), ("level", T("(c) 운영 점수", "(c) operating score"))]
    x = np.arange(len(cond_ids))
    for ax, (key, title) in zip(axes, [("roc", "ROC AUC"), ("ap", T("PR AUC (AP)", "PR AUC (AP)"))]):
        for j, (sc, lab) in enumerate(scores):
            vals, lo, hi = [], [], []
            for c in cond_ids:
                m = next(z for z in result.metrics["conditions"] if z["id"] == c)
                a = m["auc"][sc]
                v = a[key] if a[key] is not None else float("nan")
                ci = a.get(f"{key}_ci") or [v, v]
                vals.append(v); lo.append(v - (ci[0] if ci[0] is not None else v)); hi.append((ci[1] if ci[1] is not None else v) - v)
            off = (j - 0.5) * 0.22
            ax.errorbar(x + off, vals, yerr=[lo, hi], fmt="o", ms=5, color=SERIES[j], ecolor=SERIES[j], elinewidth=1.2, capsize=3, label=lab)
        if key == "ap":
            prevs = [next(z for z in result.metrics["conditions"] if z["id"] == c)["prevalence"] or 0 for c in cond_ids]
            ax.plot(x, prevs, ls="--", color=GRID, lw=1, label=T("무작위 기준선(유병률)", "random baseline (prevalence)"))
        ax.set_xticks(x)
        ax.set_xticklabels([T(CONDITION_LABELS.get(c, c), c) for c in cond_ids], rotation=30, ha="right", fontsize=7.5)
        ax.set_ylim(0, 1.05)
        ax.set_title(title, loc="left", color=INK)
        ax.grid(axis="x", visible=False)
        ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=3, fontsize=8, borderaxespad=0)
    fig.suptitle(T(f"조건별 AUC — 시드 {result.metrics['seeds']} · 오차 막대 시드-월 부트스트랩 95% · 합성 데이터 기준 (실제 성능 아님)",
                   f"AUC by condition — {result.metrics['seeds']} seeds · seed-month bootstrap 95% · synthetic data"), fontsize=9.5, color=INK2, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def make_figures(result: Result, out_dir: Path) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    ids = [c["id"] for c in result.metrics["conditions"]]
    sim = result.metrics["args"]["sim"]
    made = []

    def pick(*cands):
        return [c for c in cands if c in ids]

    if sim == "redteam":
        fig_roc_pr_conditions(result, ids, out_dir / "roc_pr_redteam.png"); made.append("roc_pr_redteam.png")
        fig_confusion(result, ids, out_dir / "confusion_suspend_redteam.png"); made.append("confusion_suspend_redteam.png")
        fig_pattern_recall(result, ids, out_dir / "redteam_recall.png"); made.append("redteam_recall.png")
        fig_auc_by_condition(result, ids, out_dir / "auc_by_condition_redteam.png"); made.append("auc_by_condition_redteam.png")
        return made
    for c in pick("base", "camo_50"):
        fig_roc_pr_scores(result, c, out_dir / f"roc_pr_{c}.png"); made.append(f"roc_pr_{c}.png")
    camo = pick("base", "camo_100", "camo_50", "camo_30", "camo_20", "camo_10") or ids[:8]
    fig_roc_pr_conditions(result, camo, out_dir / "roc_pr_conditions.png"); made.append("roc_pr_conditions.png")
    ev = pick("evasive_base", "evasive_camo_100", "evasive_camo_50", "evasive_base_nochild", "evasive_camo_100_nochild", "profile_official", "profile_official_camo_50")
    if ev:
        fig_roc_pr_conditions(result, ev, out_dir / "roc_pr_conditions_evasive.png"); made.append("roc_pr_conditions_evasive.png")
    fig_confusion(result, pick("base", "camo_50", "camo_10") or ids[:3], out_dir / "confusion_suspend.png"); made.append("confusion_suspend.png")
    fig_confusion(result, pick("base", "camo_50", "camo_10") or ids[:3], out_dir / "confusion_review.png", op="review"); made.append("confusion_review.png")
    fig_pattern_recall(result, camo, out_dir / "pattern_recall.png"); made.append("pattern_recall.png")
    if ev:
        fig_pattern_recall(result, ev, out_dir / "pattern_recall_evasive.png"); made.append("pattern_recall_evasive.png")
    fig_auc_by_condition(result, ids, out_dir / "auc_by_condition.png"); made.append("auc_by_condition.png")
    return made


# ── CLI ─────────────────────────────────────────────────────


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="AI 부정사용 탐지 표준 지표 (합성 데이터 기준)")
    p.add_argument("--seeds", type=int, default=30, help="시드 수 (기본 30, 테스트는 2~3)")
    p.add_argument("--conditions", default="all", help="all 또는 쉼표 목록 (예: base,camo_50)")
    p.add_argument("--bootstrap", type=int, default=1000, help="시드-월 부트스트랩 횟수 (0 이면 생략)")
    p.add_argument("--population", choices=["scored", "all"], default=None, help="기본 scored (레드팀은 all)")
    p.add_argument("--sim", choices=["default", "redteam"], default="default")
    p.add_argument("--out", default=None, help="결과 JSON (기본 docs/ai/metrics.json). --sim redteam 은 꼭 지정(공식 레드팀 결과는 eval_redteam.py)")
    p.add_argument("--fig", default=str(ROOT / "docs" / "ai" / "fig"), help="그림 폴더 (none 이면 생략)")
    p.add_argument("--jobs", type=int, default=1, help="시뮬레이션+탐지 병렬 프로세스 수 (결과는 같음)")
    p.add_argument("--cache", default=None, help="시뮬레이션+탐지 행 캐시 pickle (저장소 밖 경로 — 그림만 다시 그릴 때)")
    a = p.parse_args(argv)
    conditions = None if a.conditions == "all" else [c.strip() for c in a.conditions.split(",") if c.strip()]
    res = run(seeds=a.seeds, conditions=conditions, bootstrap=a.bootstrap, population=a.population, sim=a.sim, jobs=a.jobs,
              cache=Path(a.cache) if a.cache else None)
    if a.sim == "redteam" and not a.out:
        # docs/ai/redteam.json 은 scripts/eval_redteam.py 가 만든다(눈가림 기록·git 증거·사후 분석 포함). 구조가 다른 이 결과로 덮어쓰지 않는다
        sys.exit("레드팀 지표는 scripts/eval_redteam.py 로 냅니다. 이 스크립트의 --sim redteam 은 비교용이며 --out 을 꼭 주어야 합니다(저장소 밖 경로 권장)")
    out = Path(a.out) if a.out else ROOT / "docs" / "ai" / "metrics.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if a.sim == "redteam" and out.exists():
        try:  # 사람이 적은 사후 분석(postmortem)은 다시 돌려도 지우지 않는다
            prev = json.loads(out.read_text(encoding="utf-8"))
            if prev.get("postmortem"):
                res.metrics["postmortem"] = prev["postmortem"]
        except Exception:  # noqa: BLE001
            pass
    if a.fig.lower() != "none":
        made = make_figures(res, Path(a.fig))
        res.metrics["figures"] = made
    out.write_text(json.dumps(res.metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{res.metrics['seconds']['total']}초 → {out}" + (f" · 그림 {len(res.metrics.get('figures', []))}장 → {a.fig}" if a.fig.lower() != "none" else ""))


if __name__ == "__main__":
    main()
