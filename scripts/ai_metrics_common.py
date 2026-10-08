"""가맹점-월 단위 표준 지표 — docs/ai/평가_설계.md 1~3절의 공통 구현.

scripts/calibrate_synthetic.py(보정 프로필)와 scripts/eval_redteam.py(블라인드 레드팀)가 함께 쓴다.
탐지기(app/fraud.py detect)는 그대로 두고 그 결과 rows 에서 점수 세 종류를 만든다.

  (a) anomaly_pct  한 달 안 Isolation Forest 이상 점수의 백분위 1 − (rank − 1) / n_scored  (anomaly_raw 는 원값)
  (b) rule         evidence + max_z / 20  (이유 수, 이유 중 최대 z)
  (c) level        L + 0.999 × anomaly_pct  (정지 권고 3 · 확인 필요 2 · 참고 1 · 정상 0)

운영점: suspend(정지 권고 = level ≥ 3) · review(확인 필요 이상 = rule ≥ 1) · note(참고 이상 = level ≥ 1) · if_only(outlier 플래그).
모집단: "scored"(판정 대상, n_tx ≥ MIN_TX — A) | "all"(전체 120곳, 보류 가맹점은 예측 '정상'·점수 최솟값 — B).
신뢰구간: 시드-월 단위 부트스트랩(복원추출, numpy default_rng 고정) + 비율형은 Clopper–Pearson 정확 구간.
합성 데이터 기준 — 실제 부정사용 탐지 성능이 아니다.
"""
from __future__ import annotations

import statistics
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Callable, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app import fraud  # noqa: E402

END, LIMIT, MONTHLY = 1790000000, 9000, 150000  # scripts/eval_fraud.py 와 같은 고정 설정

LEVEL_RANK = {"정지 권고": 3, "확인 필요": 2, "참고": 1, "정상": 0}
LEVELS = ["정지 권고", "확인 필요", "참고", "정상"]
SCORE_KEYS = ["anomaly_pct", "anomaly_raw", "rule", "level"]
SCORES = {
    "anomaly_pct": "모델 점수 — 한 달 안 Isolation Forest 이상 점수의 백분위 1 − (rank − 1) / n_scored",
    "anomaly_raw": "모델 점수 원값 −score_samples (달마다 따로 학습된 숲의 값이라 달 사이 섞임이 있음 — anomaly_pct 와의 차이가 그 크기)",
    "rule": "규칙 점수 — 이유 수 + 이유 중 최대 z / 20 (이유 없는 가맹점은 모두 0 으로 동률)",
    "level": "운영 점수 — 등급(정지 권고 3 · 확인 필요 2 · 참고 1 · 정상 0) + 0.999 × anomaly_pct (화면 목록 순서)",
}
OPERATING_POINTS = {
    "suspend": {"label": "정지 권고", "score": "level", "threshold": 3, "equivalent": "outlier ∧ (evidence ≥ 2 ∨ decisive)"},
    "review": {"label": "확인 필요 이상(검토 대기열)", "score": "rule", "threshold": 1, "equivalent": "이유 1개 이상"},
    "note": {"label": "참고 이상", "score": "level", "threshold": 1, "equivalent": "outlier ∨ 이유 ≥ 1"},
    "if_only": {"label": "IF 상위 10%만(참고선)", "score": "anomaly_pct", "threshold": 0.9, "equivalent": "rows[*].outlier"},
}
GROUPS = ["fraud", "benign_edge", "normal"]


def git_head() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def git_dirty() -> bool:
    try:
        return bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())
    except Exception:  # noqa: BLE001
        return True


def source_fingerprint(paths: list) -> dict:
    """결과를 만든 코드의 지문 — git HEAD·작업 트리 변경 여부와, 실제로 실행된 소스 파일의 sha256.

    결과 JSON 은 자기를 담은 커밋의 해시를 미리 알 수 없으므로(커밋 전에 만들어짐) 'git' 만으로는 어느 코드에서 나왔는지 확정할 수 없다.
    그래서 소스 파일 내용의 sha256 을 함께 적고, scripts/render_ai_report.py --check 가 지금 파일과 같은지 대조한다.
    """
    import hashlib
    files = {}
    for rel in paths:
        f = ROOT / rel
        files[rel] = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None
    try:
        changed = [ln[3:] for ln in subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).splitlines() if ln.strip()]
    except Exception:  # noqa: BLE001
        changed = []
    return {"git": git_head(), "git_dirty": bool(changed), "dirty_sources": sorted(r for r in paths if r in changed), "sha256": files,
            "note": "sha256 은 실행된 소스 파일 내용 — render_ai_report.py --check 가 지금 파일과 대조한다(커밋 해시는 결과를 담은 커밋보다 앞설 수밖에 없음)"}


# ── 한 달 → 가맹점-월 기록 ─────────────────────────────


def run_detect(sim: fraud.Simulation, seed: int, use_children: bool = True) -> dict:
    """운영 설정 그대로 탐지기를 돌린다(아동 수 사용). 탐지기 수정 없음."""
    merchants = {m["shop_id"]: m for m in sim.merchants}
    return fraud.detect(sim.payments, merchants, max_per_payment=LIMIT, window_end=END, seed=seed,
                        children=sim.children if use_children else None)


def month_records(seed: int, sim: fraud.Simulation, report: dict, positives: set, population: str = "scored") -> list:
    """한 달의 탐지 결과를 가맹점-월 기록 목록으로 바꾼다. positives: 양성으로 볼 truth 패턴 이름 집합."""
    rows = {r["shop_id"]: r for r in report["rows"]}
    n_scored = len(rows)
    amount_by_shop: dict = defaultdict(int)
    fraud_amount_by_shop: dict = defaultdict(int)
    for p in sim.payments:
        amount_by_shop[p.shop_id] += p.amount
        if p.tx in sim.fraud_txs:
            fraud_amount_by_shop[p.shop_id] += p.amount
    min_raw = min((r["anomaly"] for r in rows.values()), default=0.0) - 1.0
    out = []
    for m in sim.merchants:
        s = m["shop_id"]
        role = sim.truth.get(s)
        group = "fraud" if role in positives else ("benign_edge" if role in fraud.BENIGN_EDGE else "normal")
        r = rows.get(s)
        if r is None and population != "all":
            continue
        rec = {"seed": seed, "shop_id": s, "type": m["type"], "role": role, "group": group, "y": int(group == "fraud"),
               "scored": r is not None,
               "fraud_amount_share": (fraud_amount_by_shop[s] / amount_by_shop[s]) if amount_by_shop[s] else 0.0}
        if r is None:  # 판정 보류(MIN_TX 미만 또는 결제 없음): 예측 '정상', 점수는 최솟값 미만
            rec.update(n_tx=sum(1 for p in sim.payments if p.shop_id == s), level="정상", outlier=False, evidence=0,
                       rank=n_scored + 1, anomaly_raw=min_raw, anomaly_pct=0.0, rule=0.0, level_score=0.0)
        else:
            max_z = max((x["z"] for x in r["reasons"]), default=0.0)
            pct = 1.0 - (r["rank"] - 1) / n_scored
            rec.update(n_tx=r["features"]["n_tx"], level=r["level"], outlier=bool(r["outlier"]), evidence=r["evidence"],
                       rank=r["rank"], anomaly_raw=float(r["anomaly"]), anomaly_pct=pct,
                       rule=r["evidence"] + max_z / 20.0, level_score=LEVEL_RANK[r["level"]] + 0.999 * pct)
        rec["suspend"] = rec["level"] == "정지 권고"
        rec["review"] = rec["level"] in ("정지 권고", "확인 필요")
        rec["note"] = rec["level"] != "정상"
        rec["if_only"] = rec["outlier"]
        out.append(rec)
    return out


# ── 지표 ───────────────────────────────────────────────


def confusion(y: np.ndarray, flag: np.ndarray) -> dict:
    tp = int(np.sum((y == 1) & flag)); fp = int(np.sum((y == 0) & flag))
    fn = int(np.sum((y == 1) & ~flag)); tn = int(np.sum((y == 0) & ~flag))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision, "recall": recall, "f1": f1, "fpr": fpr}


def auc_pair(y: np.ndarray, s: np.ndarray) -> tuple:
    """(ROC AUC, average precision). 한 부류뿐이면 (None, None)."""
    from sklearn.metrics import average_precision_score, roc_auc_score
    if y.min() == y.max():
        return None, None
    return float(roc_auc_score(y, s)), float(average_precision_score(y, s))


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> list:
    """정확 이항(Clopper–Pearson) 95% 구간. n = 0 이면 [0, 1]."""
    from scipy.stats import beta
    if n <= 0:
        return [0.0, 1.0]
    lo = float(beta.ppf(alpha / 2, k, n - k + 1)) if k > 0 else 0.0
    hi = float(beta.ppf(1 - alpha / 2, k + 1, n - k)) if k < n else 1.0
    return [lo, hi]


def _q(values: list, q: float) -> Optional[float]:
    if not values:
        return None
    return float(np.quantile(np.array(values, dtype=float), q))


def _r(x, nd: int = 4):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        return [_r(v, nd) for v in x]
    return round(float(x), nd)


def condition_metrics(months: list, positives: set, population: str = "scored", n_boot: int = 1000,
                      boot_rng: int = 0, patterns: Optional[list] = None) -> dict:
    """months: [(seed, sim, report)] → 설계 3.5 구조의 조건 결과(값만, id·params 는 호출자가 붙인다)."""
    t0 = time.time()
    recs_by_seed: dict = {}
    for seed, sim, report in months:
        recs_by_seed[seed] = month_records(seed, sim, report, positives, population)
    seeds = sorted(recs_by_seed)
    all_recs = [r for s in seeds for r in recs_by_seed[s]]
    pattern_names = patterns or sorted({r["role"] for r in all_recs if r["y"] == 1})
    # 판정 보류 가맹점의 점수는 조건 전체(모든 달)의 판정된 가맹점 최솟값 − 1 — 설계 1.3 '최솟값 미만'.
    # 달마다 따로 잡으면 여러 달을 합칠 때 다른 달의 판정된 점수보다 높아질 수 있고(anomaly_raw), 규칙 점수 0 과 동률이 된다(rule).
    for key in ("anomaly_raw", "anomaly_pct", "rule", "level_score"):
        vals = [r[key] for r in all_recs if r["scored"]]
        floor = (min(vals) - 1.0) if vals else -1.0
        for r in all_recs:
            if not r["scored"]:
                r[key] = floor

    # 시드별 배열 (부트스트랩이 시드-월 단위로 다시 뽑는다)
    arr: dict = {}
    for s in seeds:
        rs = recs_by_seed[s]
        arr[s] = {"y": np.array([r["y"] for r in rs], dtype=int),
                  **{k: np.array([r[k if k != "level" else "level_score"] for r in rs], dtype=float) for k in SCORE_KEYS},
                  **{op: np.array([r[op] for r in rs], dtype=bool) for op in OPERATING_POINTS}}

    def pooled(sel: list) -> dict:
        y = np.concatenate([arr[s]["y"] for s in sel])
        out = {}
        for k in SCORE_KEYS:
            out[k] = auc_pair(y, np.concatenate([arr[s][k] for s in sel]))
        for op in OPERATING_POINTS:
            out[op] = confusion(y, np.concatenate([arr[s][op] for s in sel]))
        return out

    point = pooled(seeds)

    # 부트스트랩
    rng = np.random.default_rng(boot_rng)
    boot: dict = defaultdict(list)
    for _ in range(n_boot):
        sel = [seeds[i] for i in rng.integers(0, len(seeds), size=len(seeds))]
        b = pooled(sel)
        for k in SCORE_KEYS:
            if b[k][0] is not None:
                boot[f"{k}:roc"].append(b[k][0]); boot[f"{k}:ap"].append(b[k][1])
        for op in OPERATING_POINTS:
            for m in ("precision", "recall", "f1", "fpr"):
                boot[f"{op}:{m}"].append(b[op][m])

    def ci(key: str) -> Optional[list]:
        v = boot.get(key)
        return _r([_q(v, 0.025), _q(v, 0.975)]) if v else None

    # 시드별 분포
    per_month: dict = {k: {"roc": [], "ap": []} for k in SCORE_KEYS}
    for s in seeds:
        for k in SCORE_KEYS:
            roc, ap = auc_pair(arr[s]["y"], arr[s][k])
            if roc is not None:
                per_month[k]["roc"].append(roc); per_month[k]["ap"].append(ap)

    n_pos = int(sum(r["y"] for r in all_recs)); n_neg = len(all_recs) - n_pos
    scored = [r for r in all_recs if r["scored"]]
    unscored = [r for r in all_recs if not r["scored"]]
    prevalence = n_pos / len(all_recs) if all_recs else 0.0

    auc = {}
    for k in SCORE_KEYS:
        roc, ap = point[k]
        auc[k] = {"roc": _r(roc), "roc_ci": ci(f"{k}:roc"), "ap": _r(ap), "ap_ci": ci(f"{k}:ap"),
                  "per_month": {"roc_median": _r(_q(per_month[k]["roc"], 0.5)), "roc_min": _r(_q(per_month[k]["roc"], 0.0)),
                                "roc_max": _r(_q(per_month[k]["roc"], 1.0)), "roc_q1": _r(_q(per_month[k]["roc"], 0.25)),
                                "roc_q3": _r(_q(per_month[k]["roc"], 0.75)),
                                "ap_median": _r(_q(per_month[k]["ap"], 0.5)), "ap_min": _r(_q(per_month[k]["ap"], 0.0)),
                                "ap_max": _r(_q(per_month[k]["ap"], 1.0))}}

    # 순위 지표
    p_at_k, r_top, worst = [], [], 0
    for s in seeds:
        rs = recs_by_seed[s]
        k = sum(r["y"] for r in rs)
        if k:
            p_at_k.append(sum(1 for r in rs if r["y"] == 1 and r["rank"] <= k) / k)
            r_top.append(sum(1 for r in rs if r["y"] == 1 and r["if_only"]) / k)
            worst = max(worst, max(r["rank"] for r in rs if r["y"] == 1))
    ranking = {"precision_at_k": _r(statistics.mean(p_at_k)) if p_at_k else None, "k": "한 달 양성 수",
               "recall_at_top10pct": _r(statistics.mean(r_top)) if r_top else None, "worst_fraud_rank": worst,
               "worst_fraud_rank_note": "보류 가맹점은 n_scored + 1 로 센다"}

    # 운영점
    n_months = len(seeds)
    ops = {}
    for op, spec in OPERATING_POINTS.items():
        c = point[op]
        per_pat = {pat: [sum(1 for r in all_recs if r["role"] == pat and r[op]), sum(1 for r in all_recs if r["role"] == pat)]
                   for pat in pattern_names}
        edge: dict = {name: defaultdict(int) for name in fraud.BENIGN_EDGE}
        for r in all_recs:
            if r["group"] == "benign_edge":
                edge[r["role"]][r["level"] if r["scored"] else "데이터 부족"] += 1
        flagged_per_group = {g: sum(1 for r in all_recs if r["group"] == g and r[op]) / n_months for g in GROUPS}
        ops[op] = {**spec, **{k: (_r(v) if isinstance(v, float) else v) for k, v in c.items()},
                   "recall_ci_boot": ci(f"{op}:recall"), "recall_ci_exact": _r(clopper_pearson(c["tp"], c["tp"] + c["fn"])),
                   "fpr_ci_boot": ci(f"{op}:fpr"), "fpr_ci_exact": _r(clopper_pearson(c["fp"], c["fp"] + c["tn"])),
                   "precision_ci_boot": ci(f"{op}:precision"), "f1_ci_boot": ci(f"{op}:f1"),
                   "precision_ci_exact": _r(clopper_pearson(c["tp"], c["tp"] + c["fp"])) if c["tp"] + c["fp"] else None,
                   "per_pattern_recall": per_pat,
                   "per_pattern_recall_ci_exact": {pat: _r(clopper_pearson(v[0], v[1])) for pat, v in per_pat.items()},
                   "benign_edge_levels": {k: dict(v) for k, v in edge.items()},
                   "flagged_per_month": {g: _r(v, 2) for g, v in flagged_per_group.items()}}

    levels_per_month = {}
    for lv in LEVELS + ["판정 보류"]:
        levels_per_month[lv] = {g: _r(sum(1 for r in all_recs if r["group"] == g and
                                          ((r["level"] == lv and r["scored"]) if lv != "판정 보류" else not r["scored"])) / n_months, 2)
                                for g in GROUPS}

    shares = [r["fraud_amount_share"] for r in all_recs if r["y"] == 1]
    by_pat_share = {pat: _r(_q([r["fraud_amount_share"] for r in all_recs if r["role"] == pat], 0.5)) for pat in pattern_names}

    return {
        "n_months": n_months, "population": population,
        "scored": {"n": len(scored), "pos": sum(r["y"] for r in scored), "neg": sum(1 - r["y"] for r in scored)},
        "unscored": {"n": len(unscored), "pos": sum(r["y"] for r in unscored), "neg": sum(1 - r["y"] for r in unscored)},
        "n": len(all_recs), "pos": n_pos, "neg": n_neg, "prevalence": _r(prevalence),
        "ap_random_baseline": _r(prevalence),
        "fraud_tx_share_median": _r(_q(shares, 0.5)), "fraud_tx_share_by_pattern": by_pat_share,
        "fraud_tx_share_note": "부정 가맹점 매출 중 심은 부정 거래의 금액 비중(중앙값) — 탐지 입력이 아니라 숨김 정도의 설명 변수",
        "auc": auc, "ranking": ranking, "operating_points": ops, "levels_per_month": levels_per_month,
        "seconds": round(time.time() - t0, 1),
    }


def evaluate_condition(sim_fn: Callable[[int], fraud.Simulation], seeds: list, positives: set, population: str = "scored",
                       n_boot: int = 1000, boot_rng: int = 0, patterns: Optional[list] = None, use_children: bool = True) -> dict:
    """sim_fn(seed) → Simulation 을 시드마다 만들고 탐지기를 그대로 돌려 condition_metrics 를 낸다."""
    t0 = time.time()
    months = []
    for seed in seeds:
        sim = sim_fn(seed)
        months.append((seed, sim, run_detect(sim, seed, use_children)))
    out = condition_metrics(months, positives, population, n_boot, boot_rng, patterns)
    out["seconds_total"] = round(time.time() - t0, 1)
    return out, months


CI_SPEC = {"bootstrap": {"n": None, "rng": 0, "unit": "seed-month", "note": "같은 달의 가맹점은 같은 숲·같은 업종 기준으로 묶여 독립이 아니라 시드-월 단위로 복원추출"},
           "exact": "Clopper-Pearson 95% (비율형 — 포화된 비율에서 부트스트랩이 [1,1]·[0,0] 으로 무너지는 것을 보완; 음성이 군집이라 명목보다 좁을 수 있음)"}


def ci_spec(n_boot: int, rng: int = 0) -> dict:
    out = {"bootstrap": dict(CI_SPEC["bootstrap"]), "exact": CI_SPEC["exact"]}
    out["bootstrap"]["n"] = n_boot
    out["bootstrap"]["rng"] = rng
    return out


# ── 그림 공통 (matplotlib Agg · 한글 글꼴) ─────────────────

PALETTE = {"s1": "#2a78d6", "s2": "#eb6834", "s3": "#1baf7a", "s4": "#eda100",
           "ink": "#0b0b0b", "ink2": "#52514e", "muted": "#898781", "grid": "#e1e0d9", "axis": "#c3c2b7", "surface": "#fcfcfb"}
CJK_FONT_FILES = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]


def plot_setup():
    """Agg 백엔드 + Noto Sans CJK KR. 글꼴이 없으면 경고만 내고 기본 글꼴로 그린다(한글이 깨질 수 있음)."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    family = None
    for f in CJK_FONT_FILES:
        if Path(f).exists():
            font_manager.fontManager.addfont(f)
            family = "Noto Sans CJK KR"
    if family is None:
        for cand in ("Noto Sans CJK KR", "Noto Serif CJK KR", "NanumGothic"):
            if any(x.name == cand for x in font_manager.fontManager.ttflist):
                family = cand
                break
    if family is None:
        print("경고: 한글 글꼴(Noto Sans CJK KR)을 찾지 못해 기본 글꼴로 그립니다", file=sys.stderr)
    else:
        plt.rcParams["font.family"] = family
    plt.rcParams.update({"axes.unicode_minus": False, "figure.facecolor": PALETTE["surface"], "axes.facecolor": PALETTE["surface"],
                         "axes.edgecolor": PALETTE["axis"], "axes.labelcolor": PALETTE["ink2"], "xtick.color": PALETTE["muted"],
                         "ytick.color": PALETTE["muted"], "text.color": PALETTE["ink"], "axes.grid": True, "grid.color": PALETTE["grid"],
                         "grid.linewidth": 0.6, "axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False,
                         "font.size": 10, "legend.frameon": False})
    return plt
