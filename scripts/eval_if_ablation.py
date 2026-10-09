"""AI 부정사용 탐지 — Isolation Forest 조건 기여 비교(IF 를 뺀 판 vs 지금 판). 합성 데이터 기준 — 실제 부정사용 탐지 성능이 아니다.

지금 판(app/fraud.py detect 그대로):  정지 권고 = outlier ∧ (evidence ≥ 2 ∨ decisive)
규칙만 판(이 파일의 rule_only_level):  정지 권고 = evidence ≥ 2 ∨ decisive        — IF 조건(outlier)만 뺀다
  확인 필요 = 이유 1개 이상인데 정지 권고가 아님 · 정상 = 그 밖. IF 가 없으니 '참고'(outlier 인데 이유 없음) 등급은 없고 정상이 된다.
  이유(reasons)·evidence·decisive 는 업종 안 z 와 절대 하한으로만 정해져 IF 와 무관하다 → detect 결과의 reasons 를 그대로 쓰고
  등급만 다시 매긴다(IF 난수 시드를 바꿔도 이유가 같음은 tests/test_if_ablation.py 가 확인). app/fraud.py 는 바꾸지 않는다.

같은 조건 · 같은 시드
  합성 16조건   scripts/eval_metrics.py CONDITIONS · 시드 1..N · 모집단 scored(판정 대상, docs/ai/metrics.json 과 같음) · 양성 FRAUD_PATTERNS
  레드팀 R1 3조건 scripts/eval_redteam.py CONDITIONS · scripts/redteam_sim.py · 시드 1..N · 모집단 all(판정 보류 = 정상, docs/ai/redteam.json 과 같음)
  지금 판 숫자는 metrics.json · redteam.json 과 같아야 한다 — reference_check 가 대조한다.

순위 점수(PR AUC = average precision · ROC AUC)
  지금 판  (c)  = 등급 L(정지 권고 3 · 확인 필요 2 · 참고 1 · 정상 0) + 0.999 × IF 백분위   — metrics.json 의 level 과 같은 값
  규칙만 판 (c_rule) = 등급 L′(3 · 2 · 0) + 규칙 점수 / 100                                   — IF 를 전혀 쓰지 않음
           규칙 점수 = 이유 수 + 이유 중 최대 z / 20 (≤ 14 라 /100 해도 등급을 넘지 않는다). 이유 없는 가맹점은 모두 동률.
  (진단)   (c_rule_if) = L′ + 0.999 × IF 백분위 — IF 를 '조건'에서만 빼고 '순서'에는 남긴 판. 조건 효과와 순서 효과를 가른다.
  참고     (b) 규칙 점수 · (a) IF 백분위 — 두 판 공통.
신뢰구간: 시드-월 부트스트랩(numpy default_rng(0), 두 판에 같은 표본 → 차이도 짝지어) · 비율은 Clopper–Pearson.

  .venv/bin/python scripts/eval_if_ablation.py [--seeds 30] [--bootstrap 1000] [--jobs 4] [--out docs/ai/ablation_if.json]
                                               [--conditions all|base,camo_10,...] [--redteam-conditions all|redteam_base,...|none]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import ai_metrics_common as C  # noqa: E402
import eval_metrics as EM  # noqa: E402
import eval_redteam as ER  # noqa: E402
from app import fraud  # noqa: E402

NOTE = ("합성 데이터 기준 — 실제 부정사용 탐지 성능이 아님. IF 조건(outlier)을 정지 권고 규칙에서 뺀 판과 지금 판을 같은 조건·같은 시드로 비교한 것 — "
        "탐지기(app/fraud.py)는 바꾸지 않았고, '규칙만' 판은 이 스크립트 안에서 detect 결과의 이유(reasons)로 등급만 다시 매긴 비교용이다")
SUSPEND, REVIEW, NOTE_LV, NORMAL, UNSCORED = "정지 권고", "확인 필요", "참고", "정상", "판정 보류"
LEVEL_RANK = {SUSPEND: 3, REVIEW: 2, NOTE_LV: 1, NORMAL: 0, UNSCORED: 0}
VERSIONS = {
    "current": {"label": "지금 판 (IF 조건 포함)", "rule": "정지 권고 = outlier ∧ (evidence ≥ 2 ∨ decisive) — app/fraud.py detect 그대로",
                "score": "s_cur", "level": "level_cur",
                "score_def": "(c) 등급 L(3·2·1·0) + 0.999 × IF 백분위 — docs/ai/metrics.json 의 level 점수와 같다"},
    "rule_only": {"label": "규칙만 (IF 조건 뺌)", "rule": "정지 권고 = evidence ≥ 2 ∨ decisive — IF 조건 없음, '참고' 등급 없음(정상)",
                  "score": "s_rule", "level": "level_rule",
                  "score_def": "(c_rule) 등급 L′(3·2·0) + 규칙 점수/100 — IF 를 전혀 쓰지 않는다(이유 없는 가맹점은 모두 동률)"},
}
DIAG_SCORES = {
    "s_rule_if": "(진단) 규칙만 등급 L′ + 0.999 × IF 백분위 — IF 를 조건에서만 빼고 순서에는 남긴 판(조건 효과와 순서 효과를 가르려고)",
    "rule": "(b) 규칙 점수 = 이유 수 + 최대 z/20 — IF 무관, 두 판 공통",
    "anomaly_pct": "(a) IF 백분위 — 두 판 공통",
}
CAMO10 = "camo_10"
SHORT_LABELS = {"card_cashing": "카드깡", "split_payment": "쪼개기", "month_end_drain": "월말 몰아 쓰기"}  # 덱 표기(코드 설명은 fraud.FRAUD_PATTERNS)


# ── 비교용 등급 함수 (app/fraud.py 는 그대로) ───────────────


def is_decisive(reasons: list) -> bool:
    """app/fraud.py detect 의 decisive 와 같은 정의 — 강한 증거(건수 특징) 하나의 z 가 DECISIVE_Z 이상."""
    return any(r["strong"] and r["z"] >= fraud.DECISIVE_Z for r in reasons)


def current_level(outlier: bool, reasons: list) -> str:
    """detect 의 등급 규칙을 그대로 다시 쓴 것 — run() 이 detect 결과와 행마다 같은지 확인한다(어긋나면 중단)."""
    evidence = len(reasons)
    if outlier and (evidence >= 2 or is_decisive(reasons)):
        return SUSPEND
    if reasons:
        return REVIEW
    if outlier:
        return NOTE_LV
    return NORMAL


def rule_only_level(reasons: list) -> str:
    """IF 조건(outlier)을 뺀 판: 정지 권고 = evidence ≥ 2 ∨ decisive. IF 가 없으니 '참고'는 없다."""
    if len(reasons) >= 2 or is_decisive(reasons):
        return SUSPEND
    if reasons:
        return REVIEW
    return NORMAL


# ── 시뮬레이션 + 탐지 → 가맹점-월 기록 ─────────────────────

_RT: dict = {}


def _redteam_module():
    if "mod" not in _RT:
        _RT["mod"] = ER.load_redteam(ROOT / "scripts" / "redteam_sim.py")
    return _RT["mod"]


def month_records(seed: int, sim: fraud.Simulation, rep: dict, positives: set, population: str) -> list:
    rows = {r["shop_id"]: r for r in rep["rows"]}
    n_scored = len(rows)
    total_amt: dict = defaultdict(int)
    fraud_amt: dict = defaultdict(int)
    n_tx: dict = defaultdict(int)
    for p in sim.payments:
        total_amt[p.shop_id] += p.amount
        n_tx[p.shop_id] += 1
        if p.tx in sim.fraud_txs:
            fraud_amt[p.shop_id] += p.amount
    out = []
    for m in sim.merchants:
        s = m["shop_id"]
        role = sim.truth.get(s)
        group = "fraud" if role in positives else ("benign_edge" if role in fraud.BENIGN_EDGE else "normal")
        r = rows.get(s)
        if r is None and population != "all":
            continue
        rec = {"seed": seed, "shop_id": s, "role": role if group != "normal" else None, "group": group, "y": int(group == "fraud"),
               "scored": r is not None, "n_tx": n_tx[s],
               "fraud_share": (fraud_amt[s] / total_amt[s]) if (group == "fraud" and total_amt[s]) else None}
        if r is None:
            rec.update(outlier=False, evidence=0, decisive=False, reasons=[], level_cur=UNSCORED, level_rule=UNSCORED, level_detect=UNSCORED,
                       anomaly_pct=None, rule=None)
        else:
            lc, lr = current_level(bool(r["outlier"]), r["reasons"]), rule_only_level(r["reasons"])
            pct = 1.0 - (r["rank"] - 1) / n_scored
            max_z = max((x["z"] for x in r["reasons"]), default=0.0)
            rule = r["evidence"] + max_z / 20.0
            rec.update(outlier=bool(r["outlier"]), evidence=int(r["evidence"]), decisive=is_decisive(r["reasons"]),
                       reasons=[x["feature"] for x in r["reasons"]], level_cur=lc, level_rule=lr, level_detect=r["level"],
                       anomaly_pct=pct, rule=rule,
                       s_cur=LEVEL_RANK[lc] + 0.999 * pct, s_rule=LEVEL_RANK[lr] + rule / 100.0, s_rule_if=LEVEL_RANK[lr] + 0.999 * pct)
        out.append(rec)
    return out


def _run_job(job: tuple) -> tuple:
    kind, cond_id, seed, params = job
    if kind == "synthetic":
        sim = EM._simulate("default", seed, params)
        positives = set(fraud.FRAUD_PATTERNS)
        population = "scored"
        use_children = bool(params["children"])
    else:
        rt = _redteam_module()
        sim = rt.simulate_month_redteam(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, **params)
        positives = set(rt.REDTEAM_PATTERNS) | set(getattr(rt, "REDTEAM_VARIANTS", {}) or {})
        population = "all"
        use_children = True
    rep = C.run_detect(sim, seed, use_children)
    return kind, cond_id, seed, month_records(seed, sim, rep, positives, population)


# ── 조건 하나의 지표 (두 판) ──────────────────────────────


def _r(x, nd: int = 4):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        return [_r(v, nd) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if np.isnan(x) else round(float(x), nd) + 0.0  # + 0.0: -0.0 을 0.0 으로
    return x


def _ci(values: list) -> Optional[list]:
    v = np.array([x for x in values if not np.isnan(x)], dtype=float)
    if len(v) == 0:
        return None
    return _r([float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))])


def _op_block(recs: list, flag, patterns: list, n_months: int, exact: bool = True) -> dict:
    tp = sum(1 for r in recs if r["y"] == 1 and flag(r))
    fp = sum(1 for r in recs if r["y"] == 0 and flag(r))
    pos = sum(r["y"] for r in recs)
    neg = len(recs) - pos
    per_pat = {p: [sum(1 for r in recs if r["role"] == p and flag(r)), sum(1 for r in recs if r["role"] == p)] for p in patterns}
    fp_by_group = {g: sum(1 for r in recs if r["group"] == g and flag(r)) for g in ("normal", "benign_edge")}
    out = {"tp": tp, "fp": fp, "fn": pos - tp, "tn": neg - fp, "per_pattern": per_pat, "fp_by_group": fp_by_group,
           "fp_per_month": _r(fp / n_months if n_months else 0.0, 3),
           "recall": _r(tp / pos if pos else None), "precision": _r(tp / (tp + fp) if tp + fp else None),
           "fpr": _r(fp / neg if neg else None)}
    if exact:
        out["recall_ci_exact"] = _r(C.clopper_pearson(tp, pos))
        out["fpr_ci_exact"] = _r(C.clopper_pearson(fp, neg))
    return out


def condition_result(recs: list, seeds: list, patterns: list, n_boot: int, rng_seed: int = 0) -> dict:
    n_months = len(seeds)
    month_of = {s: i for i, s in enumerate(seeds)}
    # 판정 보류 행(모집단 all)의 점수: 조건 전체 판정 행의 최솟값 − 1 (eval_metrics · ai_metrics_common 과 같은 규칙)
    score_keys = ["s_cur", "s_rule", "s_rule_if", "rule", "anomaly_pct"]
    floors = {}
    for k in score_keys:
        vals = [r[k] for r in recs if r["scored"]]
        floors[k] = (min(vals) - 1.0) if vals else -1.0
    y = np.array([r["y"] for r in recs], dtype=int)
    month = np.array([month_of[r["seed"]] for r in recs], dtype=int)
    S = {k: np.array([r[k] if r["scored"] else floors[k] for r in recs], dtype=float) for k in score_keys}
    ranked = {k: EM.RankedScore(S[k], y, month) for k in score_keys}
    ones = np.ones(n_months)
    point = {k: ranked[k].auc_ap(ones) for k in score_keys}
    W = EM._month_weights(np.random.default_rng(rng_seed), n_months, n_boot) if n_boot > 0 else np.zeros((0, n_months))
    boots = {k: np.array([ranked[k].auc_ap(w) for w in W]) if n_boot > 0 else np.zeros((0, 2)) for k in score_keys}

    def auc_entry(k: str) -> dict:
        e = {"roc": _r(point[k][0]), "ap": _r(point[k][1])}
        if n_boot > 0:
            e["roc_ci"] = _ci(list(boots[k][:, 0]))
            e["ap_ci"] = _ci(list(boots[k][:, 1]))
        return e

    pos = int(y.sum())
    out: dict = {"n": len(recs), "pos": pos, "neg": len(recs) - pos, "prevalence": _r(pos / len(recs) if recs else None),
                 "unscored": {"n": sum(1 for r in recs if not r["scored"]), "pos": sum(r["y"] for r in recs if not r["scored"])},
                 "versions": {}}
    for v, spec in VERSIONS.items():
        lk = spec["level"]
        e = {
            "suspend": _op_block(recs, lambda r, lk=lk: r[lk] == SUSPEND, patterns, n_months),
            "review_only": _op_block(recs, lambda r, lk=lk: r[lk] == REVIEW, patterns, n_months, exact=False),
            "review_queue": _op_block(recs, lambda r, lk=lk: r[lk] in (SUSPEND, REVIEW), patterns, n_months, exact=False),
            "levels": {g: dict(Counter(r[lk] for r in recs if r["group"] == g)) for g in ("fraud", "benign_edge", "normal")},
            "auc": auc_entry(spec["score"]),
        }
        out["versions"][v] = e
    out["diagnostic_auc"] = {k: auc_entry(k) for k in ("s_rule_if", "rule", "anomaly_pct")}

    # 짝지은 차이(규칙만 − 지금 판): 같은 시드-월 표본
    d_ap = boots["s_rule"][:, 1] - boots["s_cur"][:, 1] if n_boot > 0 else np.zeros(0)
    d_roc = boots["s_rule"][:, 0] - boots["s_cur"][:, 0] if n_boot > 0 else np.zeros(0)
    cur, rule = out["versions"]["current"], out["versions"]["rule_only"]
    out["delta_rule_only_minus_current"] = {
        "suspend_tp": rule["suspend"]["tp"] - cur["suspend"]["tp"],
        "suspend_fp": rule["suspend"]["fp"] - cur["suspend"]["fp"],
        "suspend_fp_normal": rule["suspend"]["fp_by_group"]["normal"] - cur["suspend"]["fp_by_group"]["normal"],
        "suspend_fp_benign_edge": rule["suspend"]["fp_by_group"]["benign_edge"] - cur["suspend"]["fp_by_group"]["benign_edge"],
        "suspend_per_pattern": {p: rule["suspend"]["per_pattern"][p][0] - cur["suspend"]["per_pattern"][p][0] for p in patterns},
        "ap": _r(point["s_rule"][1] - point["s_cur"][1]), "ap_ci_paired": _ci(list(d_ap)) if n_boot > 0 else None,
        "roc": _r(point["s_rule"][0] - point["s_cur"][0]), "roc_ci_paired": _ci(list(d_roc)) if n_boot > 0 else None,
    }

    # IF 조건이 바꾼 가맹점: 규칙만 판에서 정지 권고인데 지금 판에서는 아님(IF 상위 10% 밖이라 확인 필요로 내려간 곳)
    promoted = [r for r in recs if r["level_rule"] == SUSPEND and r["level_cur"] != SUSPEND]
    demoted = [r for r in recs if r["level_cur"] == SUSPEND and r["level_rule"] != SUSPEND]
    note_to_normal = [r for r in recs if r["level_cur"] == NOTE_LV]
    eligible = [r for r in recs if r["level_rule"] == SUSPEND]
    groups = ("fraud", "benign_edge", "normal")
    out["if_condition_effect"] = {
        "note": "규칙 조건(evidence ≥ 2 ∨ decisive)을 채운 가맹점 중 IF 상위 10%(outlier) 밖이라 지금 판에서 정지 권고가 아닌(확인 필요로 내려간) 곳",
        "rule_eligible": {g: sum(1 for r in eligible if r["group"] == g) for g in groups},
        "rule_eligible_outlier": [sum(1 for r in eligible if r["outlier"]), len(eligible)],
        "rule_eligible_min_anomaly_pct": {g: _r(min((r["anomaly_pct"] for r in eligible if r["group"] == g), default=None)) for g in groups},
        "rule_eligible_min_anomaly_pct_note": "규칙 조건을 채운 가맹점의 그 달 IF 백분위 최솟값 — 0.9 근처면 IF 조건이 곧 걸리기 시작한다는 뜻(여유)",
        "blocked_by_if": {"fraud_by_pattern": {p: sum(1 for r in promoted if r["role"] == p) for p in patterns},
                          "benign_edge_by_case": dict(Counter(r["role"] for r in promoted if r["group"] == "benign_edge")),
                          "normal": sum(1 for r in promoted if r["group"] == "normal"),
                          "normal_reasons": dict(Counter(f for r in promoted if r["group"] == "normal" for f in r["reasons"]).most_common()),
                          "levels_in_current": dict(Counter(r["level_cur"] for r in promoted))},
        "current_suspend_not_in_rule_only": len(demoted),
        "note_level_becomes_normal": {g: sum(1 for r in note_to_normal if r["group"] == g) for g in ("fraud", "benign_edge", "normal")},
        "note_level_becomes_normal_note": "'참고'(outlier 인데 이유 없음)는 검토 대기열에 오르지 않아 운영점 수치에는 영향이 없다 — 순위(PR AUC)에만 영향",
    }
    shares: dict = defaultdict(list)
    for r in recs:
        if r["fraud_share"] is not None:
            shares[r["role"]].append(r["fraud_share"])
    out["fraud_tx_share_median_by_pattern"] = {p: _r(statistics.median(shares[p])) if shares[p] else None for p in patterns}
    return out


def camo10_breakdown(recs: list, patterns: list) -> dict:
    """숨김 10%(위장 10%) 조건의 정지 권고가 어느 패턴에서 나왔나 — 두 판, 사례 목록·이유 포함."""
    def by_pattern(lk: str) -> dict:
        return {p: [sum(1 for r in recs if r["role"] == p and r[lk] == SUSPEND), sum(1 for r in recs if r["role"] == p)] for p in patterns}

    cur_cases = [r for r in recs if r["y"] == 1 and r["level_cur"] == SUSPEND]
    out = {
        "condition": CAMO10, "label": EM.CONDITION_LABELS.get(CAMO10, CAMO10), "params": EM.CONDITIONS[CAMO10],
        "pattern_labels": {p: SHORT_LABELS.get(p) or fraud.FRAUD_PATTERNS[p].split(" — ")[0] for p in patterns},
        "pattern_labels_code": {p: fraud.FRAUD_PATTERNS[p] for p in patterns},
        "current_suspend_total": len(cur_cases),
        "current_suspend_by_pattern": by_pattern("level_cur"),
        "rule_only_suspend_by_pattern": by_pattern("level_rule"),
        "current_false_suspend": sum(1 for r in recs if r["y"] == 0 and r["level_cur"] == SUSPEND),
        "rule_only_false_suspend": sum(1 for r in recs if r["y"] == 0 and r["level_rule"] == SUSPEND),
        "levels_by_pattern": {p: {"current": dict(Counter(r["level_cur"] for r in recs if r["role"] == p)),
                                  "rule_only": dict(Counter(r["level_rule"] for r in recs if r["role"] == p))} for p in patterns},
        "reasons_fired_in_current_suspend": dict(Counter(f for r in cur_cases for f in r["reasons"]).most_common()),
        "reason_labels": {k: fraud.FEATURES[k][0] for k in fraud.FEATURES},
        "decisive_in_current_suspend": sum(1 for r in cur_cases if r["decisive"]),
        "current_suspend_cases": [{"seed": r["seed"], "shop_id": r["shop_id"], "pattern": r["role"], "evidence": r["evidence"],
                                   "decisive": r["decisive"], "reasons": r["reasons"]} for r in sorted(cur_cases, key=lambda r: (r["seed"], r["shop_id"]))],
    }
    return out


# ── 지금 판이 기존 결과와 같은가 ───────────────────────────


def reference_check(conditions: list, seeds: int) -> dict:
    """지금 판 숫자가 docs/ai/metrics.json(합성)·redteam.json(레드팀)과 같은지 — 같은 조건·같은 시드를 다시 돌렸다는 확인."""
    out = {}
    for kind, fname in (("synthetic", "metrics.json"), ("redteam", "redteam.json")):
        path = ROOT / "docs" / "ai" / fname
        mine = [c for c in conditions if c["kind"] == kind]
        if not mine:
            continue
        if not path.exists():
            out[kind] = {"file": f"docs/ai/{fname}", "status": "skipped", "reason": "파일 없음"}
            continue
        ref = json.loads(path.read_text(encoding="utf-8"))
        if int(ref.get("seeds") or 0) != seeds:
            out[kind] = {"file": f"docs/ai/{fname}", "status": "skipped", "reason": f"시드 수가 다름({ref.get('seeds')} ≠ {seeds})"}
            continue
        ref_by = {c["id"]: c for c in ref["conditions"]}
        mism = []
        for c in mine:
            rc = ref_by.get(c["id"])
            if rc is None:
                mism.append(f"{c['id']}: 기준 파일에 없음")
                continue
            cur = c["versions"]["current"]
            rs, rv = rc["operating_points"]["suspend"], rc["operating_points"]["review"]
            for k in ("tp", "fp", "fn", "tn"):
                if cur["suspend"][k] != rs[k]:
                    mism.append(f"{c['id']}: suspend.{k} {cur['suspend'][k]} ≠ {rs[k]}")
            if cur["suspend"]["per_pattern"] != rs["per_pattern_recall"]:
                mism.append(f"{c['id']}: suspend 패턴별 다름")
            if cur["review_queue"]["per_pattern"] != rv["per_pattern_recall"] or cur["review_queue"]["fp"] != rv["fp"]:
                mism.append(f"{c['id']}: review 다름")
            for k in ("roc", "ap"):
                a, b = cur["auc"][k], rc["auc"]["level"][k]
                if a is None or b is None or abs(a - b) > 1e-4:
                    mism.append(f"{c['id']}: level {k} {a} ≠ {b}")
        out[kind] = {"file": f"docs/ai/{fname}", "status": "ok" if not mism else "mismatch", "compared": len(mine),
                     "fields": "정지 권고 TP·FP·FN·TN·패턴별, 확인 필요 이상 패턴별·FP, (c) ROC·PR AUC", "mismatches": mism,
                     "reference_source_sha256": (ref.get("source") or {}).get("sha256")}
    return out


# ── 요약 (덱·질의응답용 — 모두 conditions 값에서 다시 꺼낸 것) ──


def _sum_block(conds: list) -> dict:
    def tot(v: str, op: str, k: str) -> int:
        return sum(c["versions"][v][op][k] for c in conds)

    def fpg(v: str, g: str) -> int:
        return sum(c["versions"][v]["suspend"]["fp_by_group"][g] for c in conds)

    aps = {v: [c["versions"][v]["auc"]["ap"] for c in conds] for v in VERSIONS}
    ids = [c["id"] for c in conds]
    d = [c["delta_rule_only_minus_current"] for c in conds]
    eff = [c["if_condition_effect"] for c in conds]
    blocked = sum(sum(e["blocked_by_if"]["fraud_by_pattern"].values()) + e["blocked_by_if"]["normal"]
                  + sum(e["blocked_by_if"]["benign_edge_by_case"].values()) for e in eff)
    mins = [v for e in eff for v in e["rule_eligible_min_anomaly_pct"].values() if v is not None]
    return {
        "conditions": len(conds), "condition_ids": ids,
        "if_condition_changed_suspend": blocked,
        "rule_eligible": {g: sum(e["rule_eligible"][g] for e in eff) for g in ("fraud", "benign_edge", "normal")},
        "rule_eligible_min_anomaly_pct": _r(min(mins)) if mins else None,
        "ap_if_order_only_equals_current": sum(1 for c in conds if c["diagnostic_auc"]["s_rule_if"]["ap"] == c["versions"]["current"]["auc"]["ap"]),
        "positives": sum(c["pos"] for c in conds), "negatives": sum(c["neg"] for c in conds),
        "suspend_tp": {v: tot(v, "suspend", "tp") for v in VERSIONS},
        "suspend_fp": {v: tot(v, "suspend", "fp") for v in VERSIONS},
        "suspend_fp_normal": {v: fpg(v, "normal") for v in VERSIONS},
        "suspend_fp_benign_edge": {v: fpg(v, "benign_edge") for v in VERSIONS},
        "review_queue_tp": {v: tot(v, "review_queue", "tp") for v in VERSIONS},
        "review_queue_fp": {v: tot(v, "review_queue", "fp") for v in VERSIONS},
        "review_queue_identical": all(c["versions"]["current"]["review_queue"] == c["versions"]["rule_only"]["review_queue"] for c in conds),
        "conditions_rule_only_more_suspend_tp": [i for i, x in zip(ids, d) if x["suspend_tp"] > 0],
        "conditions_rule_only_more_suspend_fp": [i for i, x in zip(ids, d) if x["suspend_fp"] > 0],
        "ap_median": {v: _r(statistics.median(a)) if a else None for v, a in aps.items()},
        "ap_by_condition": {i: {v: c["versions"][v]["auc"]["ap"] for v in VERSIONS} for i, c in zip(ids, conds)},
        "conditions_rule_only_ap_higher": [i for i, x in zip(ids, d) if (x["ap"] or 0) > 0],
        "conditions_rule_only_ap_lower": [i for i, x in zip(ids, d) if (x["ap"] or 0) < 0],
        "conditions_ap_diff_ci_excludes_0": [i for i, x in zip(ids, d) if x["ap_ci_paired"] and (x["ap_ci_paired"][0] > 0 or x["ap_ci_paired"][1] < 0)],
    }


def _fmt_pp(pp: dict, labels: dict) -> str:
    return " · ".join(f"{labels.get(p, p)} {h}/{t}" for p, (h, t) in pp.items())


def headline(conditions: list, camo: Optional[dict], rt_labels: dict) -> dict:
    syn = [c for c in conditions if c["kind"] == "synthetic"]
    rt = [c for c in conditions if c["kind"] == "redteam"]
    out: dict = {}
    reading: List[str] = []
    for key, conds, name in (("synthetic", syn, "합성"), ("redteam_r1", rt, "블라인드 레드팀 R1")):
        if not conds:
            continue
        s = out[key] = _sum_block(conds)
        reading.append(
            f"{name} {s['conditions']}조건 합계: IF 조건을 빼면 정지 권고 맞힌 수 {s['suspend_tp']['current']} → {s['suspend_tp']['rule_only']}"
            f"(양성 {s['positives']}), 정상 가게 오권고 {s['suspend_fp']['current']} → {s['suspend_fp']['rule_only']}"
            f"(그중 주의 사례 {s['suspend_fp_benign_edge']['current']} → {s['suspend_fp_benign_edge']['rule_only']}). "
            f"확인 필요 이상(검토 대기열)은 두 판이 {'같다' if s['review_queue_identical'] else '다르다'}.")
        reading.append(
            f"{name}: IF 조건이 정지 권고 여부를 바꾼 가맹점-월 {s['if_condition_changed_suspend']}곳 — 규칙 조건을 채운 가맹점-월 "
            f"{sum(s['rule_eligible'].values())}곳(부정 {s['rule_eligible']['fraud']} · 정상 {s['rule_eligible']['normal'] + s['rule_eligible']['benign_edge']})"
            + (f"이 모두 IF 상위 10% 안(그 달 IF 백분위 최저 {s['rule_eligible_min_anomaly_pct']})." if s['if_condition_changed_suspend'] == 0 else "."))
        reading.append(
            f"{name} 운영 점수 PR AUC 조건별 중앙값: 지금 판 {s['ap_median']['current']} · 규칙만 {s['ap_median']['rule_only']} "
            f"(규칙만이 높은 조건 {len(s['conditions_rule_only_ap_higher'])} · 낮은 조건 {len(s['conditions_rule_only_ap_lower'])} · "
            f"짝지은 부트스트랩 95% 구간이 0을 벗어난 조건 {len(s['conditions_ap_diff_ci_excludes_0'])}). "
            f"IF 를 순서에만 남긴 진단 점수의 PR AUC 는 {s['conditions']}조건 중 {s['ap_if_order_only_equals_current']}조건에서 지금 판과 같다.")
    if camo:
        lab = camo["pattern_labels"]
        out["camo_10"] = {k: camo[k] for k in ("label", "current_suspend_total", "current_suspend_by_pattern", "rule_only_suspend_by_pattern",
                                                "current_false_suspend", "rule_only_false_suspend")}
        only = [p for p, (h, _t) in camo["current_suspend_by_pattern"].items() if h > 0]
        reading.append(
            f"{camo['label']} 조건의 정지 권고 {camo['current_suspend_total']}건 패턴별: {_fmt_pp(camo['current_suspend_by_pattern'], lab)}"
            + (f" — 모두 {lab[only[0]]}" if len(only) == 1 else "")
            + f". 규칙만 판: {_fmt_pp(camo['rule_only_suspend_by_pattern'], lab)} (정상 가게 오권고 {camo['current_false_suspend']} → {camo['rule_only_false_suspend']}).")
        lv = camo["levels_by_pattern"]
        reading.append(
            f"{camo['label']} 지금 판 등급: "
            + " · ".join(f"{lab[p]} " + "·".join(f"{k} {n}" for k, n in sorted(lv[p]['current'].items(), key=lambda kv: -LEVEL_RANK.get(kv[0], 0)))
                         for p in lv)
            + " — '참고'(IF 상위 10%인데 이유 없음)는 검토 대기열에 오르지 않는다.")
    out["reading"] = reading
    out["reading_note"] = "위 문장은 숫자에서 자동으로 만든 것(손으로 쓴 해석 아님) · 합성 데이터 기준 · 레드팀은 같은 계열 모델의 별도 세션이 만든 라운드 1"
    return out


# ── 실행 ────────────────────────────────────────────────


def _pick(grid: list, wanted: Optional[List[str]]) -> list:
    if wanted is None or wanted == ["all"]:
        return list(grid)
    unknown = [c for c in wanted if c not in grid]
    if unknown:
        raise SystemExit(f"모르는 조건: {unknown} — 가능한 조건: {list(grid)}")
    return [c for c in grid if c in wanted]


def run(seeds: int = 30, n_boot: int = 1000, jobs: int = 1, conditions: Optional[List[str]] = None,
        redteam_conditions: Optional[List[str]] = None, verbose: bool = True, rng_seed: int = 0) -> dict:
    """redteam_conditions: None/['all'] = 3조건 모두, [] = 레드팀 생략."""
    t0 = time.time()
    seed_list = list(range(1, seeds + 1))
    syn_ids = _pick(list(EM.CONDITIONS), conditions)
    if not EM.supports_profile():
        syn_ids = [c for c in syn_ids if not EM.CONDITIONS[c].get("profile")]
    rt_grid = dict(ER.CONDITIONS)
    rt_ids = [] if redteam_conditions == [] else _pick(list(rt_grid), redteam_conditions)
    rt = _redteam_module() if rt_ids else None
    rt_patterns = (list(rt.REDTEAM_PATTERNS) + list(getattr(rt, "REDTEAM_VARIANTS", {}) or {})) if rt else []

    job_list = [("synthetic", c, s, EM.CONDITIONS[c]) for c in syn_ids for s in seed_list]
    job_list += [("redteam", c, s, rt_grid[c]) for c in rt_ids for s in seed_list]
    if jobs > 1:
        import multiprocessing

        with multiprocessing.get_context("fork").Pool(jobs) as pool:
            results = pool.map(_run_job, job_list, chunksize=1)
    else:
        results = []
        for i, job in enumerate(job_list, 1):
            results.append(_run_job(job))
            if verbose and (i % 20 == 0 or i == len(job_list)):
                print(f"  시뮬레이션+탐지 {i}/{len(job_list)} ({time.time() - t0:.0f}초)", file=sys.stderr)
    t_sim = time.time() - t0

    recs: Dict[tuple, list] = defaultdict(list)
    level_mismatch = 0
    for kind, cid, _seed, rows in sorted(results, key=lambda x: (x[0], x[1], x[2])):
        for r in rows:
            if r["level_cur"] != r["level_detect"]:
                level_mismatch += 1
        recs[(kind, cid)].extend(rows)
    if level_mismatch:
        raise RuntimeError(f"current_level 이 detect 등급과 {level_mismatch}행에서 다르다 — app/fraud.py 등급 규칙이 바뀌었으면 이 스크립트를 맞춰야 한다")

    conds_out = []
    for kind, ids, pats in (("synthetic", syn_ids, list(fraud.FRAUD_PATTERNS)), ("redteam", rt_ids, rt_patterns)):
        for cid in ids:
            params = EM.CONDITIONS[cid] if kind == "synthetic" else {**rt_grid[cid], "children": True}
            entry = {"id": cid, "kind": kind, "label": EM.CONDITION_LABELS.get(cid, cid), "params": params,
                     "population": "scored" if kind == "synthetic" else "all"}
            entry.update(condition_result(recs[(kind, cid)], seed_list, pats, n_boot, rng_seed))
            conds_out.append(entry)
            if verbose:
                cu, ro = entry["versions"]["current"], entry["versions"]["rule_only"]
                print(f"  {cid:<26} 정지 권고 TP {cu['suspend']['tp']}→{ro['suspend']['tp']} FP {cu['suspend']['fp']}→{ro['suspend']['fp']} "
                      f"· AP {cu['auc']['ap']}→{ro['auc']['ap']}", file=sys.stderr)

    camo = camo10_breakdown(recs[("synthetic", CAMO10)], list(fraud.FRAUD_PATTERNS)) if CAMO10 in syn_ids else None
    rt_labels = {k: ER.short_name(v, k) for k, v in (rt.REDTEAM_PATTERNS.items() if rt else [])}
    source = C.source_fingerprint(["app/fraud.py", "scripts/eval_if_ablation.py", "scripts/eval_metrics.py", "scripts/eval_redteam.py",
                                   "scripts/ai_metrics_common.py", "scripts/redteam_sim.py"])
    source["note"] = "sha256 은 실행된 소스 파일 내용 — tests/test_if_ablation.py 가 지금 파일과 대조한다(커밋 해시는 결과를 담은 커밋보다 앞설 수밖에 없음)"
    result = {
        "note": NOTE,
        "generated": date.today().isoformat(),
        "source": source,
        "detector_changed": False,
        "args": {"seeds": seeds, "bootstrap": n_boot, "conditions": syn_ids, "redteam_conditions": rt_ids, "rng": f"numpy.random.default_rng({rng_seed})"},
        "seeds": seeds,
        "versions": {v: {k: spec[k] for k in ("label", "rule", "score_def")} for v, spec in VERSIONS.items()},
        "diagnostic_scores": DIAG_SCORES,
        "definitions": {
            "evidence": "이유(reasons) 수 — 업종 안 z ≥ 4 이고 절대 하한 이상인 특징 (IF 와 무관)",
            "decisive": f"강한 증거(건수 특징) 하나의 z ≥ {fraud.DECISIVE_Z}",
            "outlier": "그 달 IF 이상 점수가 90% 분위수 이상(상위 10%)",
            "suspend": "정지 권고 — 맞힌 수 = 부정 가맹점-월 중 정지 권고, 오권고 = 정상(주의 사례 포함) 가맹점-월 중 정지 권고",
            "review_only": "확인 필요(정지 권고 아님) 등급만",
            "review_queue": "확인 필요 이상(정지 권고 + 확인 필요) = 이유 1개 이상 — IF 와 무관해 두 판이 같아야 한다",
            "population": "합성 = scored(판정 대상, metrics.json 과 같음) · 레드팀 = all(전체 120곳, 판정 보류 = 정상 · redteam.json 과 같음)",
            "unit": "가맹점-월 (시드 하나 = 독립인 한 달, 가맹점 120곳 · 한 달 양성 4곳)",
        },
        "conditions": conds_out,
        "camo_10_suspend_breakdown": camo,
        "redteam_pattern_labels": rt_labels,
        "checks": {"current_level_equals_detect_rows": True,
                   "reference": reference_check(conds_out, seeds)},
        "headline": headline(conds_out, camo, rt_labels),
        "caveats": [
            "합성 데이터 기준 — 부정 패턴을 만든 팀이 특징도 만든 순환 평가(합성 16조건). 레드팀 R1 은 같은 계열 모델의 별도 세션이 특징을 보지 않고 만든 4종",
            "'규칙만' 판은 비교용으로만 이 스크립트 안에 있다 — 운영 규칙(app/fraud.py)은 바꾸지 않았다",
            "(c_rule) 은 이유가 없는 가맹점을 모두 동률로 두므로 PR AUC 가 '규칙으로 못 보는 가맹점'을 구분하지 못한다 — IF 순서만 남긴 진단 점수(diagnostic_auc.s_rule_if)를 함께 둔다",
            "같은 시드의 정상 한 달을 조건끼리 공유하므로 조건 합계는 독립 증거의 합이 아니다",
        ],
        "seconds": {"simulate_detect": round(t_sim, 1), "total": round(time.time() - t0, 1)},
    }
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="IF 조건 기여 비교 — 지금 판 vs 규칙만 판 (합성 데이터 기준)")
    p.add_argument("--seeds", type=int, default=30)
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--jobs", type=int, default=1, help="시뮬레이션+탐지 병렬 프로세스 수 (결과는 같음)")
    p.add_argument("--conditions", default="all", help="합성 조건: all 또는 쉼표 목록")
    p.add_argument("--redteam-conditions", default="all", help="레드팀 조건: all · 쉼표 목록 · none")
    p.add_argument("--out", default=str(ROOT / "docs" / "ai" / "ablation_if.json"))
    a = p.parse_args(argv)
    conds = None if a.conditions == "all" else [c.strip() for c in a.conditions.split(",") if c.strip()]
    rtc = [] if a.redteam_conditions == "none" else (None if a.redteam_conditions == "all" else
                                                    [c.strip() for c in a.redteam_conditions.split(",") if c.strip()])
    res = run(seeds=a.seeds, n_boot=a.bootstrap, jobs=a.jobs, conditions=conds, redteam_conditions=rtc)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{res['seconds']['total']}초 → {out}")
    for line in res["headline"]["reading"]:
        print("  " + line)
    for kind, chk in res["checks"]["reference"].items():
        print(f"  기준 대조 {kind}: {chk['status']}" + (f" {chk['mismatches'][:3]}" if chk.get("mismatches") else ""))


if __name__ == "__main__":
    main()
