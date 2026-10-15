#!/usr/bin/env python3
"""지도학습 실험 — Claude 가 쓴 LLM 레드팀 생성기(라벨 있음)로 지도 모델을 학습하고, 기존 비지도 탐지기와 비교한다. API 호출 없음.

배경: app/fraud.py 탐지기는 라벨 없는 비지도 방식이다(가맹점-월 특징 → 업종 내 강건 z → Isolation Forest → 등급). 실데이터 라벨이
없어 지도 모델이 없었다. docs/ai/llm/patterns/ 의 생성기(Claude 가 탐지기 특징을 보지 않고 쓴 시나리오, 8계열 48개 — 생성 기록은
docs/ai/llm/generation.json)로 라벨 있는 합성 한 달을 대량으로 만들고, 탐지기가 이미 계산하는 가맹점-월 특징으로 지도 모델을 학습한다.

  데이터   생성기마다 시드 --seeds 개 × 위장 없음/있음. 강도는 시드 순서로 --intensities 를 번갈아 쓴다(기본 1.0·0.5).
           시드는 생성기마다 겹치지 않는다(100000 + 1000 × 생성기 순번 + k) — 생성기끼리 같은 정상 한 달을 공유하지 않고,
           평가 전용 시드(1~30)와도 겹치지 않는다. 마지막 --calib-seeds 개 시드의 달은 학습에 쓰지 않는 '문턱 보정용'(calib)이다.
  라벨     생성기 truth 의 부정 가맹점 = 1. 정상 가맹점·BENIGN_EDGE·vacant(빈 자리) = 0.
  특징     app.fraud.merchant_features 원값 + 업종 내 강건 z(detect 와 같은 계산 — fraud._robust_z·_excess_z 재사용, 탐지기 코드 변경 없음)
           + detect 결과의 IF 이상 점수(원값·달 안 백분위)·outlier·규칙 증거 수·이유 최대 z + 업종(편의점 여부).
           라벨에서 파생된 열(패턴·역할·부정 금액 비중)·식별자(시드·가맹점)·생성 설정(위장·강도)은 넣지 않는다.
  모델     로지스틱 회귀(표준화, class_weight=balanced) · HistGradientBoosting(class_weight=balanced). 하이퍼파라미터 고정(튜닝 없음).
  문턱     calib 달의 음성 점수로만 정한다(평가 데이터를 보지 않음): 고확신 = 음성 오탐률 ≤ 0.03%(정상 3,193건당 약 1건),
           확인 필요 = 기존 검토 대기열(이유 ≥ 1)과 같은 음성 오탐률. 판정은 p > 문턱.
  하이브리드  정지 권고는 기존 규칙 그대로 — 지도 모델은 정지 권고를 만들지 않는다(읽을 수 있는 이유 두 가지 + 사람이 확인하고 누르는 원칙).
           지도 확률이 문턱을 넘으면 '확인 필요'(검토 대기열)로 올린다. 순위 점수 = 하이브리드 등급 + 0.999 × 지도 확률.
  평가     (a) 계열 단위 교차검증(leave-one-family-out, 8겹) — 학습·문턱 모두 나머지 계열에서만
           (b) 평가 전용 수법 — 기존 3종(simulate_month 기본·위장 50%·위장 10%, 모집단 A = docs/ai/metrics.json) 과
               블라인드 레드팀 라운드 1의 4종(scripts/redteam_sim.py 기본·위장 100%·위장 50%, 모집단 B = docs/ai/redteam.json), 시드 1~30
           (c) 기본 조건 정상 가맹점-월 3,193건의 오권고
           신뢰구간: 시드-월 단위 부트스트랩(numpy default_rng(0), ai_metrics_common 과 같은 추출 순서) + 비율형은 Clopper–Pearson.
  누수 점검  생성기마다 Claude 가 스스로 적은 '가장 가까운 평가 전용 수법'(closest_holdout)이 있다. 평가 전용 수법마다 그 수법을
           가장 가깝다고 적은 시나리오를 모두 빼고 다시 학습한 모델도 낸다(ablation_closest_holdout).

합성 데이터 기준 — 실제 부정사용 탐지 성능이 아니다. 모델 파일은 저장하지 않는다(재현은 이 스크립트로).

  .venv/bin/python scripts/train_supervised.py [--seeds 12] [--calib-seeds 2] [--eval-seeds 30] [--bootstrap 1000] [--jobs 4]
      [--out docs/ai/llm/train_eval.json] [--fig docs/ai/llm/fig|none] [--cache 임시경로.pkl]
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import math
import os
import pickle
import sys
import time
import warnings
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import ai_metrics_common as C  # noqa: E402
import llm_patterns as LP  # noqa: E402
from app import fraud  # noqa: E402
from eval_metrics import RankedScore  # noqa: E402  (sklearn 과 같은 동률 처리 — 부트스트랩용 빠른 AUC·AP)

NOTE = ("합성 데이터 기준 — 실제 부정사용 탐지 성능이 아님 · 학습 데이터의 생성기는 Claude 가 탐지기 특징을 보지 않고 쓴 시나리오"
        "(docs/ai/llm/generation.json) · 평가 전용 수법은 학습에 쓰지 않음")
PATTERN_DIR = ROOT / "docs" / "ai" / "llm" / "patterns"
GENERATION = ROOT / "docs" / "ai" / "llm" / "generation.json"
REDTEAM_SIM = ROOT / "scripts" / "redteam_sim.py"
OUT = ROOT / "docs" / "ai" / "llm" / "train_eval.json"
FIG_DIR = ROOT / "docs" / "ai" / "llm" / "fig"
SEED_BASE, SEED_STRIDE = 100000, 1000
HIGH_FPR = 0.0003  # 고확신 문턱 — calib 음성 오탐률 상한(정상 가맹점-월 3,193건당 약 1건 — 이 기준 수는 평가 전용 기본 조건의 음성 수에서 왔다. 라벨 누수는 아니지만 평가 데이터 크기를 보고 정한 값)

# ── 특징 ───────────────────────────────────────────────
RAW = ["n_tx", "n_beneficiaries", "total"] + list(fraud.FEATURES)
ZF = ["z_" + k for k in fraud.FEATURES]
DET = ["anomaly_raw", "anomaly_pct", "outlier", "evidence", "max_reason_z"]
SHOP = ["is_convenience"]
FEATURE_COLS = RAW + ZF + DET + SHOP
EXCLUDED = {
    "role · family · scenario · y": "라벨 그 자체",
    "fraud_amount_share": "부정 결제(라벨)에서 계산한 값 — 설명 변수로만 기록",
    "seed · month_id · shop_id": "식별자(가맹점 120곳의 이름이 매달 같다)",
    "camouflage · intensity": "생성 설정(관측할 수 없음)",
    "level · level_score · rule": "기존 등급·점수 — 지도 입력에는 구성 요소(outlier·evidence·max_reason_z)만 넣고, 등급은 하이브리드에서 따로 결합",
    "rank": "anomaly_pct 와 같은 정보",
}
SHORT = {
    "n_tx": "결제 건수", "n_beneficiaries": "수급자 수", "total": "매출 합계",
    "at_limit_share": "한도 금액 비율", "off_meal_share": "식사 외 시간 비율", "late_night_share": "심야 비율",
    "rapid_repeat_share": "15분 내 재결제 비율", "max_burst_share": "한도 연달아 비율", "concentration_share": "집중 수급자 매출 비중",
    "month_end_share": "월말 3일 비중", "limit_split_events": "한도 쪼개기 건수", "offmeal_limit_bursts": "식사 외 한도 연달아 건수",
    "month_end_limit_repeats": "월말 한도 반복 건수", "excess_limit_meals": "아동 수 초과 한도 건수",
    "over_budget_sittings": "한 자리 예산 초과 횟수", "anomaly_raw": "IF 이상 점수(원값)", "anomaly_pct": "IF 이상 점수 백분위",
    "outlier": "IF 상위 10%", "evidence": "규칙 증거 수", "max_reason_z": "이유 최대 z", "is_convenience": "편의점 여부",
}
for _k in fraud.FEATURES:
    SHORT["z_" + _k] = "z · " + SHORT[_k]


def feature_label(c: str) -> str:
    return SHORT.get(c, c)


# ── 모델 ───────────────────────────────────────────────
MODELS = ("lr", "hgb")
MODEL_KO = {"lr": "로지스틱 회귀", "hgb": "그래디언트 부스팅"}
HYPERPARAMS = {
    "lr": {"pipeline": "StandardScaler → LogisticRegression", "C": 1.0, "class_weight": "balanced", "max_iter": 5000, "solver": "lbfgs"},
    "hgb": {"model": "HistGradientBoostingClassifier", "learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 31,
            "min_samples_leaf": 40, "l2_regularization": 1.0, "class_weight": "balanced", "early_stopping": False, "random_state": 0},
    "tuning": "없음 — 하이퍼파라미터는 실행 전에 고정했다(평가 데이터로 고르지 않음)",
}


def make_models() -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    h = HYPERPARAMS
    lr = Pipeline([("scale", StandardScaler()),
                   ("lr", LogisticRegression(C=h["lr"]["C"], class_weight=h["lr"]["class_weight"], max_iter=h["lr"]["max_iter"],
                                             solver=h["lr"]["solver"]))])
    g = {k: v for k, v in h["hgb"].items() if k != "model"}
    return {"lr": lr, "hgb": HistGradientBoostingClassifier(**g)}


SCORE_COLS = ["level_score", "rule", "anomaly_pct"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS] + ["n_tx"]
SCORE_KO = {"level_score": "(c) 기존 운영 점수 — 등급 + 0.999 × IF 백분위", "rule": "(b) 기존 규칙 점수 — 이유 수 + 최대 z / 20",
            "anomaly_pct": "(a) 기존 IF 이상 점수 백분위",
            "sup_lr": "지도 — 로지스틱 회귀 확률", "sup_hgb": "지도 — 그래디언트 부스팅 확률",
            "hyb_lr": "하이브리드(로지스틱) — 하이브리드 등급 + 0.999 × 지도 확률",
            "hyb_hgb": "하이브리드(부스팅) — 하이브리드 등급 + 0.999 × 지도 확률",
            "n_tx": "(참고) 규모만 — 결제 건수 원값. 부정 결제를 정상 위에 '추가'하는 시뮬레이터의 지름길을 재는 기준선(운영 점수 아님)"}
OP_COLS = ["op_existing_suspend", "op_existing_review"] + [
    f"op_{kind}_{m}_{lvl}" for m in MODELS for kind, lvl in (("sup", "high"), ("sup", "review"), ("hyb", "review_high"), ("hyb", "review"))]
OP_KO = {"op_existing_suspend": "기존 정지 권고(outlier ∧ (증거 ≥ 2 ∨ 결정적)) — 하이브리드의 정지 권고와 같다(지도 모델은 정지 권고를 만들지 않음)",
         "op_existing_review": "기존 검토 대기열 — 확인 필요 이상(이유 ≥ 1)"}
for _m in MODELS:
    OP_KO[f"op_sup_{_m}_high"] = f"지도({MODEL_KO[_m]}) 고확신 — p > τ_high (calib 음성 오탐률 ≤ {HIGH_FPR:.2%})"
    OP_KO[f"op_sup_{_m}_review"] = f"지도({MODEL_KO[_m]}) 확인 필요 수준 — p > τ_review (calib 음성 오탐률 = 기존 검토 대기열과 같게)"
    OP_KO[f"op_hyb_{_m}_review_high"] = f"하이브리드 검토 대기열(보수적) — 기존 검토 ∪ 지도({MODEL_KO[_m]}) 고확신"
    OP_KO[f"op_hyb_{_m}_review"] = f"하이브리드 검토 대기열 — 기존 검토 ∪ 지도({MODEL_KO[_m]}) 확인 필요 수준"

EVAL_CONDITIONS = [
    # (id, 라벨, 시뮬레이터, 설정, 기본 모집단, 기준 JSON 위치)
    ("existing_base", "기존 3종 · 기본", "existing", {"camouflage": False, "intensity": 1.0}, "scored", ("metrics", "base")),
    ("existing_camo_50", "기존 3종 · 위장 50%", "existing", {"camouflage": True, "intensity": 0.5}, "scored", ("metrics", "camo_50")),
    ("existing_camo_10", "기존 3종 · 위장 10%", "existing", {"camouflage": True, "intensity": 0.1}, "scored", ("metrics", "camo_10")),
    ("redteam_base", "레드팀 R1 · 기본", "redteam", {"camouflage": False, "intensity": 1.0}, "all", ("redteam", "redteam_base")),
    ("redteam_camo_100", "레드팀 R1 · 위장 100%", "redteam", {"camouflage": True, "intensity": 1.0}, "all", ("redteam", "redteam_camo_100")),
    ("redteam_camo_50", "레드팀 R1 · 위장 50%", "redteam", {"camouflage": True, "intensity": 0.5}, "all", ("redteam", "redteam_camo_50")),
]
FOCUS_PATTERNS = ("card_custody", "card_lending")


def _r(x, nd: int = 4):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        return [_r(v, nd) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    x = float(x)
    return None if math.isnan(x) else round(x, nd)


def _log(msg: str, verbose: bool = True) -> None:
    if verbose:
        print(msg, file=sys.stderr, flush=True)


# ── 생성기 ─────────────────────────────────────────────


def load_generators(only: Optional[Sequence[str]] = None) -> List[dict]:
    """generation.json 에서 통과한 생성기만. 파일 sha256 이 기록과 같고 정적 검사를 다시 통과해야 쓴다.
    시드 순번은 통과한 생성기 전체의 id 정렬 순서로 정한다(일부만 골라도 같은 생성기는 같은 시드)."""
    gen = json.loads(GENERATION.read_text(encoding="utf-8"))
    passed = sorted((s for s in gen["scenarios"] if s.get("status") == "passed"), key=lambda s: s["id"])
    out = []
    for g_idx, s in enumerate(passed):
        if only is not None and s["id"] not in only:
            continue
        path = ROOT / s["file"]
        text = path.read_text(encoding="utf-8")
        sha = LP.sha256_text(text)
        if sha != s["sha256"]:
            raise ValueError(f"{s['file']} 의 sha256 이 generation.json 기록과 다르다 — 통과한 파일이 아님")
        errs = LP.check_body(LP.extract_body(path))
        if errs:
            raise ValueError(f"{s['file']} 정적 검사 실패: {errs[:3]}")
        out.append({"id": s["id"], "family": s["family"], "scenario": s["scenario"], "name_ko": s.get("name_ko"),
                    "closest_holdout": s.get("closest_holdout"), "camouflage_level": s.get("camouflage_level"),
                    "shop_type": s.get("shop_type"), "model": s.get("model"), "path": str(path), "sha256": sha, "index": g_idx})
    if only is not None and len(out) != len(set(only)):
        missing = sorted(set(only) - {g["id"] for g in out})
        raise ValueError(f"통과한 생성기 목록에 없음: {missing}")
    return out


# ── 한 달 → 가맹점-월 행 ───────────────────────────────

_MODS: dict = {}


def _module(kind: str, ref: Optional[str]):
    key = (kind, ref)
    if key not in _MODS:
        if kind == "redteam":
            spec = importlib.util.spec_from_file_location("redteam_sim_for_training_eval", ref)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            _MODS[key] = mod
        else:
            raise KeyError(kind)
    return _MODS[key]


def simulate(kind: str, ref: Optional[str], seed: int, camouflage: bool, intensity: float) -> fraud.Simulation:
    """평가 전용 시뮬레이터(기존·레드팀 R1 — 저장소에 커밋되어 검토된 코드)만 같은 프로세스에서 돈다.
    Claude 가 쓴 생성기(kind == 'llm')는 여기서 실행하지 않는다 — _llm_group_job 이 격리 프로세스(LP.simulate_isolated)로 돌린다."""
    kw = dict(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, camouflage=camouflage, intensity=intensity)
    if kind == "existing":
        return fraud.simulate_month(**kw)
    if kind == "llm":
        raise ValueError("LLM 생성기는 격리 프로세스로만 실행한다(LP.simulate_isolated)")
    return _module(kind, ref).simulate_month_redteam(**kw)


def detector_z(feats: dict, merchants: dict, children_known: bool = True) -> dict:
    """detect() 와 같은 업종 내 z — 판정 대상(n_tx ≥ MIN_TX)만, 같은 순서·같은 함수(fraud._excess_z·fraud._robust_z)."""
    scored = {s: f for s, f in feats.items() if f["n_tx"] >= fraud.MIN_TX}
    names = fraud.feature_names(children_known)
    z: dict = {s: {} for s in scored}
    by_type: dict = defaultdict(list)
    for s in scored:
        by_type[merchants.get(s, {}).get("type", "기타")].append(s)
    for shops in by_type.values():
        volumes = [scored[s]["n_tx"] for s in shops]
        for k in names:
            vals = [scored[s][k] for s in shops]
            zs = fraud._excess_z(vals, volumes)[0] if k in fraud.COUNT_FEATURES else fraud._robust_z(vals)
            for s, v in zip(shops, zs):
                z[s][k] = float(v)
    return z


def month_rows(sim: fraud.Simulation, seed: int, meta: dict) -> tuple:
    """한 달의 가맹점 120곳 → 행. 탐지기는 운영 설정 그대로(아동 수 사용). 반환 (행 목록, 검사한 이유 수, z 불일치 수)."""
    merchants = {m["shop_id"]: m for m in sim.merchants}
    report = fraud.detect(sim.payments, merchants, max_per_payment=C.LIMIT, window_end=C.END, seed=seed, children=sim.children)
    feats = fraud.merchant_features(sim.payments, C.LIMIT, C.END, sim.children)
    z = detector_z(feats, merchants, True)
    rows_by = {r["shop_id"]: r for r in report["rows"]}
    n_scored = len(rows_by)
    amount: dict = defaultdict(int)
    famount: dict = defaultdict(int)
    for p in sim.payments:
        amount[p.shop_id] += p.amount
        if p.tx in sim.fraud_txs:
            famount[p.shop_id] += p.amount
    checked = mismatch = 0
    out = []
    for m in sim.merchants:
        s = m["shop_id"]
        role = sim.truth.get(s)
        pos = role is not None and role not in fraud.BENIGN_EDGE and role != "vacant"
        group = "fraud" if pos else ("benign_edge" if role in fraud.BENIGN_EDGE else "normal")
        rec = dict(meta)
        rec.update(seed=seed, shop_id=s, type=m["type"], role=role if role else "normal", group=group, y=int(pos),
                   fraud_amount_share=(famount[s] / amount[s]) if amount[s] else 0.0, is_convenience=float(m["type"] == "편의점"))
        r = rows_by.get(s)
        f = feats.get(s)
        if r is None:
            rec.update(scored=False, level="판정 보류", L=0, level_score=np.nan, rule=np.nan)
            for c in RAW + ZF + DET:
                rec[c] = np.nan
            rec["n_tx_seen"] = f["n_tx"] if f else 0
            rec.update(op_existing_suspend=False, op_existing_review=False, op_existing_note=False)
        else:
            max_z = max((x["z"] for x in r["reasons"]), default=0.0)
            for x in r["reasons"]:
                checked += 1
                mismatch += int(round(z[s][x["feature"]], 1) != x["z"])
            pct = 1.0 - (r["rank"] - 1) / n_scored
            L = C.LEVEL_RANK[r["level"]]
            rec.update(scored=True, level=r["level"], L=L, level_score=L + 0.999 * pct, rule=r["evidence"] + max_z / 20.0,
                       n_tx_seen=f["n_tx"])
            for k in RAW:
                rec[k] = float(f[k])
            for k in fraud.FEATURES:
                rec["z_" + k] = z[s].get(k, 0.0)
            rec.update(anomaly_raw=float(r["anomaly"]), anomaly_pct=pct, outlier=float(r["outlier"]), evidence=float(r["evidence"]),
                       max_reason_z=float(max_z))
            rec.update(op_existing_suspend=r["level"] == "정지 권고", op_existing_review=r["level"] in ("정지 권고", "확인 필요"),
                       op_existing_note=r["level"] != "정상")
        out.append(rec)
    return out, checked, mismatch


def _month_job(job: dict) -> tuple:
    t = time.time()
    sim = simulate(job["kind"], job.get("ref"), job["seed"], job["camouflage"], job["intensity"])
    rows, checked, mism = month_rows(sim, job["seed"], job["meta"])
    injected = sum(1 for p in sim.payments if p.tx in sim.fraud_txs)
    return rows, checked, mism, injected, time.time() - t


def _llm_group_job(group: List[dict]) -> List[tuple]:
    """생성기 하나의 달들 — 생성기 코드는 격리 하위 프로세스(python -I -B, 최소 환경, 임시 폴더, 시간 제한, 네트워크 분리·nobody)
    에서만 돌고, 돌려준 주입 결제는 이 프로세스가 장부 규칙으로 다시 검사한 뒤 정상 한 달 위에 붙인다(LP.simulate_isolated)."""
    t = time.time()
    path, pattern = group[0]["ref"], group[0]["meta"]["generator"]
    sims = LP.simulate_isolated(Path(path), [dict(seed=j["seed"], camouflage=j["camouflage"], intensity=j["intensity"],
                                                  window_end=C.END, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY)
                                             for j in group], pattern=pattern)
    out = []
    for job, sim in zip(group, sims):
        rows, checked, mism = month_rows(sim, job["seed"], job["meta"])
        out.append((rows, checked, mism, sum(1 for p in sim.payments if p.tx in sim.fraud_txs), time.time() - t))
    return out


def _any_job(task: tuple) -> List[tuple]:
    kind, payload = task
    return _llm_group_job(payload) if kind == "llm_group" else [_month_job(payload)]


def training_jobs(gens: List[dict], n_seeds: int, n_calib: int, intensities: Sequence[float]) -> List[dict]:
    jobs = []
    for g in gens:
        for k in range(n_seeds):
            seed = SEED_BASE + SEED_STRIDE * g["index"] + k
            inten = float(intensities[k % len(intensities)])
            split = "calib" if k >= n_seeds - n_calib else "fit"
            for camo in (False, True):
                mid = f"llm:{g['id']}:{seed}:{int(camo)}"
                jobs.append({"kind": "llm", "ref": g["path"], "seed": seed, "camouflage": camo, "intensity": inten,
                             "meta": {"set": "train", "month_id": mid, "generator": g["id"], "family": g["family"],
                                      "scenario": g["scenario"], "closest_holdout": g["closest_holdout"], "split": split,
                                      "camouflage": camo, "intensity": inten}})
    return jobs


def eval_jobs(eval_seeds: Sequence[int]) -> List[dict]:
    jobs = []
    for cid, _label, kind, params, _pop, _ref in EVAL_CONDITIONS:
        for seed in eval_seeds:
            jobs.append({"kind": kind, "ref": str(REDTEAM_SIM) if kind == "redteam" else None, "seed": seed, **params,
                         "meta": {"set": "eval", "condition": cid, "month_id": f"{cid}:{seed}", "split": "eval",
                                  "camouflage": params["camouflage"], "intensity": params["intensity"]}})
    return jobs


def build_rows(jobs: List[dict], n_jobs: int, verbose: bool = True) -> tuple:
    """LLM 생성기 달은 생성기마다 한 묶음(격리 프로세스 하나)으로, 평가 전용 달은 한 달씩. 결과 순서는 jobs 순서 그대로."""
    rows: list = []
    checked = mism = 0
    injected: dict = {}
    t0 = time.time()
    tasks: list = []
    for j in jobs:
        if j["kind"] == "llm":
            if tasks and tasks[-1][0] == "llm_group" and tasks[-1][1][0]["ref"] == j["ref"]:
                tasks[-1][1].append(j)
            else:
                tasks.append(("llm_group", [j]))
        else:
            tasks.append(("month", j))
    if n_jobs <= 1:
        results = map(_any_job, tasks)
    else:
        ex = ProcessPoolExecutor(max_workers=n_jobs)
        results = ex.map(_any_job, tasks, chunksize=1 if any(k == "llm_group" for k, _ in tasks) else 4)
    i = 0
    for batch in results:
        for rs, c, mm, inj, _sec in batch:
            i += 1
            rows.extend(rs)
            checked += c
            mism += mm
            injected[rs[0]["month_id"]] = inj
            if verbose and (i % 100 == 0 or i == len(jobs)):
                _log(f"  {i}/{len(jobs)} 달 ({time.time() - t0:.0f}초)", verbose)
    if n_jobs > 1:
        ex.shutdown()
    df = pd.DataFrame(rows)
    return df, {"reasons_checked": checked, "z_mismatches": mism}, injected


# ── 학습·점수 ──────────────────────────────────────────


def _X(df: pd.DataFrame, cols: Sequence[str] = FEATURE_COLS) -> np.ndarray:
    return df[list(cols)].to_numpy(dtype=float)


def fit_models(train: pd.DataFrame, cols: Sequence[str] = FEATURE_COLS) -> dict:
    tr = train[train["scored"]]
    X, y = _X(tr, cols), tr["y"].to_numpy(int)
    models = make_models()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=FutureWarning)
        for m in MODELS:
            models[m].fit(X, y)
    return models


def pick_threshold(neg_scores: np.ndarray, target_fpr: float) -> float:
    """p > τ 로 판정할 때 음성 중 표시되는 비율이 target_fpr 이하가 되는 가장 낮은 τ (동률은 표시하지 않는 쪽)."""
    s = np.sort(np.asarray(neg_scores, dtype=float))[::-1]
    if len(s) == 0:
        return float("inf")
    k = int(math.floor(target_fpr * len(s)))
    if k >= len(s):
        return float("-inf")
    return float(s[k])


def thresholds(models: dict, calib: pd.DataFrame, cols: Sequence[str] = FEATURE_COLS) -> dict:
    """calib 달의 음성(판정 대상)으로만 문턱을 정한다. 확인 필요 수준 = 같은 음성에서 기존 검토 대기열의 오탐률."""
    neg = calib[calib["scored"] & (calib["y"] == 0)]
    review_fpr = float(neg["op_existing_review"].mean()) if len(neg) else 0.0
    X = _X(neg, cols)
    out = {"calib_negatives": int(len(neg)), "calib_months": int(calib["month_id"].nunique()),
           "high_fpr_target": HIGH_FPR, "review_fpr_target": review_fpr,
           "neg_median": [float(v) for v in np.nanmedian(X, axis=0)] if len(neg) else [0.0] * len(cols)}
    for m in MODELS:
        p = models[m].predict_proba(X)[:, 1] if len(neg) else np.array([])
        hi, rv = pick_threshold(p, HIGH_FPR), pick_threshold(p, review_fpr)
        out[m] = {"high": hi, "review": rv, "calib_fpr_high": float(np.mean(p > hi)) if len(p) else None,
                  "calib_fpr_review": float(np.mean(p > rv)) if len(p) else None}
    return out


def add_scores(df: pd.DataFrame, models: dict, thr: dict, cols: Sequence[str] = FEATURE_COLS) -> pd.DataFrame:
    df = df.copy()
    mask = df["scored"].to_numpy(bool)
    X = _X(df[mask], cols)
    L = df["L"].to_numpy(int)
    sus = df["op_existing_suspend"].to_numpy(bool)
    rev = df["op_existing_review"].to_numpy(bool)
    for m in MODELS:
        p = np.full(len(df), np.nan)
        if mask.any():
            p[mask] = models[m].predict_proba(X)[:, 1]
        hi = mask & (np.nan_to_num(p, nan=-1.0) > thr[m]["high"])
        rv = mask & (np.nan_to_num(p, nan=-1.0) > thr[m]["review"])
        df["sup_" + m] = p
        df[f"op_sup_{m}_high"] = hi
        df[f"op_sup_{m}_review"] = rv
        df[f"op_hyb_{m}_review_high"] = rev | hi
        df[f"op_hyb_{m}_review"] = rev | rv
        df[f"sup_only_{m}"] = rv & ~rev  # 지도 표시(규칙 이유 없음) — 기존 등급은 정상·참고
        # 하이브리드 등급: 정지 권고 4 > 확인 필요(규칙 이유 있음) 3 > 지도 표시(규칙 이유 없음) 2 > 참고 1 > 정상 0.
        # 이유 있는 가게를 먼저 본다는 운영 원칙(검토 대기열은 '확인 필요' 다음에 '지도 표시') — 지도 확률은 같은 등급 안의 순서만 정한다
        Lh = np.where(sus, 4, np.where(rev, 3, np.where(rv, 2, np.where(L >= 1, 1, 0))))
        df["hyb_tier_" + m] = np.where(mask, Lh, -1)
        df["hyb_" + m] = np.where(mask, Lh + 0.999 * np.nan_to_num(p), np.nan)
    return df


def readable_reasons(model, X: np.ndarray, ref: Sequence[float], cols: Sequence[str], top: int = 3) -> List[list]:
    """지도 표시의 '읽을 수 있는 이유' — 특징 하나를 calib 음성 중앙값으로 바꿨을 때 확률이 얼마나 내려가는지(가림 기여도).
    내려가는 폭이 큰 특징부터 top 개: [특징, 이름, 값, 정상 중앙값, 확률 감소]. 모델 내부를 보지 않는 국소 설명이다."""
    if len(X) == 0:
        return []
    ref = np.asarray(ref, dtype=float)
    base = model.predict_proba(X)[:, 1]
    k = len(cols)
    Z = np.repeat(X, k, axis=0)
    idx = np.tile(np.arange(k), len(X))
    Z[np.arange(len(Z)), idx] = ref[idx]
    drop = (base.repeat(k) - model.predict_proba(Z)[:, 1]).reshape(len(X), k)
    out = []
    for i in range(len(X)):
        order = [j for j in np.argsort(-drop[i]) if drop[i, j] > 0][:top]
        out.append([[cols[j], feature_label(cols[j]), _r(X[i, j]), _r(ref[j]), _r(drop[i, j])] for j in order])
    return out


def supervised_only_summary(d: pd.DataFrame, models: dict, thr: dict, m: str, cols: Sequence[str] = FEATURE_COLS,
                            n_examples: int = 4) -> dict:
    """지도 모델로만 검토 대기열에 오른 가맹점-월(지도 표시) — 역할별 수, 기존 등급·이유 수, 가림 기여도로 뽑은 이유 1위 분포, 예."""
    sel = d[d[f"sup_only_{m}"].to_numpy(bool)]
    out = {"n": int(len(sel)), "by_group": {g: int((sel["group"] == g).sum()) for g in C.GROUPS},
           "vacant_busy_normal": int(((sel["role"] == "vacant") & (sel["y"] == 0)).sum()),
           "fraud_by_role": {k: int(v) for k, v in sel.loc[sel["y"] == 1, "role"].value_counts().sort_index().items()},
           "existing_level": {k: int(v) for k, v in sel["level"].value_counts().items()},
           "existing_evidence_max": int(sel["evidence"].max()) if len(sel) else 0}
    if len(sel):
        reasons = readable_reasons(models[m], _X(sel, cols), thr["neg_median"], cols)
        top1 = defaultdict(int)
        for r in reasons:
            top1[r[0][1] if r else "(없음)"] += 1
        out["top_reason"] = dict(sorted(top1.items(), key=lambda kv: -kv[1]))
        order = np.argsort(-sel["sup_" + m].to_numpy())[:n_examples]
        out["examples"] = [{"month_id": sel.iloc[i]["month_id"], "shop_id": sel.iloc[i]["shop_id"], "role": sel.iloc[i]["role"],
                            "p": _r(sel.iloc[i]["sup_" + m]), "existing_level": sel.iloc[i]["level"], "reasons": reasons[i]}
                           for i in order]
    return out


# ── 지표 ───────────────────────────────────────────────


def _conf(tp, fp, fn, tn) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "fpr": fpr}


def _ci(v: list) -> Optional[list]:
    a = np.array([x for x in v if x is not None and not math.isnan(x)], dtype=float)
    if len(a) == 0:
        return None
    return _r([float(np.quantile(a, 0.025)), float(np.quantile(a, 0.975))])


def evaluate(df: pd.DataFrame, *, population: str, n_boot: int, score_cols: Sequence[str] = SCORE_COLS,
             op_cols: Sequence[str] = OP_COLS, patterns: Optional[Sequence[str]] = None, pattern_auc: bool = True,
             pattern_auc_boot: bool = True, ref_score: str = "level_score", ref_op: str = "op_existing_review",
             boot_rng: int = 0) -> dict:
    """가맹점-월 지표. population 'scored'(A) | 'all'(B, 판정 보류 = 예측 정상·점수는 판정된 최솟값 − 1).
    부트스트랩은 달(시드-월) 단위 복원추출이며, 달 순서는 df 에 처음 나온 순서(ai_metrics_common 과 같게 시드 순)다."""
    d = df if population == "all" else df[df["scored"]]
    d = d.reset_index(drop=True)
    y = d["y"].to_numpy(int)
    month_idx, months = pd.factorize(d["month_id"], sort=False)
    M = len(months)
    S = {}
    for c in score_cols:
        v = d[c].to_numpy(dtype=float).copy()
        ok = ~np.isnan(v)
        v[~ok] = (v[ok].min() - 1.0) if ok.any() else -1.0
        S[c] = v
    R = {c: RankedScore(S[c], y, month_idx) for c in score_cols}
    F = {o: d[o].to_numpy(bool) for o in op_cols}
    pos, neg = y == 1, y == 0
    role = d["role"].to_numpy(object)
    group = d["group"].to_numpy(object)
    pats = list(patterns) if patterns is not None else sorted(set(role[pos]))
    PR = {}
    if pattern_auc:
        for p in pats:
            sel = (role == p) | neg
            if (role[sel] == p).any():
                PR[p] = {c: RankedScore(S[c][sel], y[sel], month_idx[sel]) for c in score_cols}

    def op_counts(w_row: np.ndarray, f: np.ndarray) -> tuple:
        return (float(np.sum(w_row[pos & f])), float(np.sum(w_row[neg & f])), float(np.sum(w_row[pos & ~f])),
                float(np.sum(w_row[neg & ~f])))

    ones = np.ones(M)
    point = {c: R[c].auc_ap(ones) for c in score_cols}
    boot: dict = defaultdict(list)
    rng = np.random.default_rng(boot_rng)
    for _ in range(n_boot):
        w = np.bincount(rng.integers(0, M, size=M), minlength=M).astype(float)
        w_row = w[month_idx]
        vals = {c: R[c].auc_ap(w) for c in score_cols}
        for c in score_cols:
            boot[c + ":roc"].append(vals[c][0])
            boot[c + ":ap"].append(vals[c][1])
            boot[c + ":droc"].append(vals[c][0] - vals[ref_score][0])
            boot[c + ":dap"].append(vals[c][1] - vals[ref_score][1])
        ref = _conf(*op_counts(w_row, F[ref_op]))
        for o in op_cols:
            cm = _conf(*op_counts(w_row, F[o]))
            for k in ("precision", "recall", "f1", "fpr"):
                boot[f"{o}:{k}"].append(cm[k])
            boot[f"{o}:drecall"].append(cm["recall"] - ref["recall"])
            boot[f"{o}:dfpr"].append(cm["fpr"] - ref["fpr"])
        if pattern_auc_boot:
            for p, rs in PR.items():
                for c in score_cols:
                    a = rs[c].auc_ap(w)
                    boot[f"{p}|{c}:roc"].append(a[0])
                    boot[f"{p}|{c}:ap"].append(a[1])

    auc = {}
    for c in score_cols:
        roc, ap = point[c]
        auc[c] = {"roc": _r(roc), "roc_ci": _ci(boot[c + ":roc"]), "ap": _r(ap), "ap_ci": _ci(boot[c + ":ap"])}
        if c != ref_score:
            auc[c].update({"delta_roc_vs_" + ref_score: _r(roc - point[ref_score][0]), "delta_roc_ci": _ci(boot[c + ":droc"]),
                           "delta_ap_vs_" + ref_score: _r(ap - point[ref_score][1]), "delta_ap_ci": _ci(boot[c + ":dap"])})
    n_months = M
    ops = {}
    w1 = np.ones(len(y))
    ref_c = _conf(*op_counts(w1, F[ref_op]))
    for o in op_cols:
        tp, fp, fn, tn = (int(v) for v in op_counts(w1, F[o]))
        cm = _conf(tp, fp, fn, tn)
        per = {p: [int(np.sum(F[o] & (role == p))), int(np.sum(role == p))] for p in pats}
        ops[o] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn, **{k: _r(v) for k, v in cm.items()},
                  "precision_ci_boot": _ci(boot[o + ":precision"]), "recall_ci_boot": _ci(boot[o + ":recall"]),
                  "f1_ci_boot": _ci(boot[o + ":f1"]), "fpr_ci_boot": _ci(boot[o + ":fpr"]),
                  "recall_ci_exact": _r(C.clopper_pearson(tp, tp + fn)), "fpr_ci_exact": _r(C.clopper_pearson(fp, fp + tn)),
                  "per_pattern_recall": per, "per_pattern_recall_ci_exact": {p: _r(C.clopper_pearson(k, n)) for p, (k, n) in per.items()},
                  "flagged_per_month": {g: _r(float(np.sum(F[o] & (group == g))) / max(1, n_months), 3) for g in C.GROUPS},
                  "benign_edge_flagged": {b: [int(np.sum(F[o] & (role == b))), int(np.sum(role == b))] for b in fraud.BENIGN_EDGE}}
        if o != ref_op:
            ops[o].update({"delta_recall_vs_" + ref_op: _r(cm["recall"] - ref_c["recall"]), "delta_recall_ci": _ci(boot[o + ":drecall"]),
                           "delta_fpr_vs_" + ref_op: _r(cm["fpr"] - ref_c["fpr"]), "delta_fpr_ci": _ci(boot[o + ":dfpr"])})
    per_pattern_auc = {}
    for p, rs in PR.items():
        per_pattern_auc[p] = {}
        for c in score_cols:
            roc, ap = rs[c].auc_ap(ones)
            per_pattern_auc[p][c] = {"roc": _r(roc), "ap": _r(ap)}
            if pattern_auc_boot:
                per_pattern_auc[p][c].update(roc_ci=_ci(boot[f"{p}|{c}:roc"]), ap_ci=_ci(boot[f"{p}|{c}:ap"]))
    n_pos, n_neg = int(pos.sum()), int(neg.sum())
    return {"population": population, "n_months": n_months, "n": int(len(y)), "pos": n_pos, "neg": n_neg,
            "prevalence": _r(n_pos / len(y)) if len(y) else None, "ap_random_baseline": _r(n_pos / len(y)) if len(y) else None,
            "unscored": {"n": int((~d["scored"]).sum()), "pos": int(((~d["scored"]) & pos).sum())},
            "auc": auc, "operating_points": ops, "per_pattern_auc": per_pattern_auc,
            "fraud_amount_share_median": {p: _r(float(np.median(d.loc[role == p, "fraud_amount_share"]))) for p in pats if (role == p).any()}}


# ── 단계 ───────────────────────────────────────────────


def lofo(train_df: pd.DataFrame, n_boot: int, verbose: bool = True, cols: Sequence[str] = FEATURE_COLS) -> tuple:
    """계열 단위 교차검증 — 겹마다 시험 계열을 뺀 나머지 계열의 fit 달로 학습, 나머지 계열의 calib 달로 문턱, 시험 계열의 모든 달로 평가."""
    families = sorted(train_df["family"].unique())
    parts, folds = [], []
    for fam in families:
        t = time.time()
        other = train_df[train_df["family"] != fam]
        models = fit_models(other[other["split"] == "fit"], cols)
        thr = thresholds(models, other[other["split"] == "calib"], cols)
        test = add_scores(train_df[train_df["family"] == fam], models, thr, cols)
        parts.append(test)
        folds.append({"family": fam, "train_months": int(other.loc[other["split"] == "fit", "month_id"].nunique()),
                      "train_rows": int((other["split"] == "fit").sum()), "train_pos": int(other.loc[(other["split"] == "fit") & other["scored"], "y"].sum()),
                      "test_months": int(test["month_id"].nunique()), "thresholds": _thr_json(thr), "seconds": round(time.time() - t, 1)})
        _log(f"  계열 제외 {fam}: {time.time() - t:.0f}초", verbose)
    oof = pd.concat(parts, ignore_index=True)
    per_family = []
    for fam, fold in zip(families, folds):
        d = oof[oof["family"] == fam]
        scen = sorted(d.loc[d["y"] == 1, "role"].unique())
        e = evaluate(d, population="scored", n_boot=n_boot, patterns=scen, pattern_auc=True, pattern_auc_boot=False)
        ea = evaluate(d, population="all", n_boot=0, patterns=scen, pattern_auc=False)
        hold = d.loc[d["y"] == 1].groupby("role")["closest_holdout"].first().to_dict()
        per_family.append({"family": fam, "closest_holdout_of_scenarios": hold, "fold": fold, "scored": e,
                           "all": {k: ea[k] for k in ("n", "pos", "neg", "unscored")},
                           "all_recall": {o: ea["operating_points"][o]["recall"] for o in OP_COLS}})
    pooled = evaluate(oof, population="scored", n_boot=n_boot, patterns=sorted(oof.loc[oof["y"] == 1, "role"].unique()),
                      pattern_auc=True, pattern_auc_boot=False)
    pooled_all = evaluate(oof, population="all", n_boot=0, pattern_auc=False)
    return oof, per_family, pooled, pooled_all


def _thr_json(thr: dict) -> dict:
    out = {k: _r(v, 6) if isinstance(v, float) else v for k, v in thr.items() if k not in MODELS and k != "neg_median"}
    for m in MODELS:
        out[m] = {k: _r(v, 6) for k, v in thr[m].items()}
    return out


def reference_check(cond_id: str, ref: tuple, ev: dict, ev_alt: dict) -> dict:
    """기존 비지도 점수를 이 스크립트에서 다시 계산한 값이 docs/ai/metrics.json · redteam.json 과 같은지."""
    src, rid = ref
    path = ROOT / "docs" / "ai" / ("metrics.json" if src == "metrics" else "redteam.json")
    if not path.exists():
        return {"source": str(path.relative_to(ROOT)), "found": False}
    js = json.loads(path.read_text(encoding="utf-8"))
    cond = next((c for c in js.get("conditions", []) if c.get("id") == rid), None)
    if cond is None:
        return {"source": str(path.relative_to(ROOT)), "condition": rid, "found": False}
    out = {"source": str(path.relative_to(ROOT)), "condition": rid, "found": True, "checks": {}}
    pairs = [("level", "level_score"), ("rule", "rule"), ("anomaly_pct", "anomaly_pct")]
    if src == "metrics":
        targets = [(cond, ev)]
        labels = [cond.get("population", "scored")]
    else:
        targets = [(cond, ev), (cond.get("population_scored") or {}, ev_alt)]
        labels = ["all", "scored"]
    ok = True
    for (ref_c, mine), lab in zip(targets, labels):
        for rk, mk in pairs:
            a = (ref_c.get("auc") or {}).get(rk) or {}
            for key in ("roc", "ap"):
                rv, mv = a.get(key), mine["auc"][mk][key]
                same = rv is not None and mv is not None and abs(rv - mv) <= 1e-4
                ok = ok and same
                out["checks"][f"{lab}:{rk}:{key}"] = {"reference": rv, "here": mv, "same": same}
        for op, myop in (("suspend", "op_existing_suspend"), ("review", "op_existing_review")):
            r_op = (ref_c.get("operating_points") or {}).get(op) or {}
            m_op = mine["operating_points"][myop]
            same = all(r_op.get(k) == m_op[k] for k in ("tp", "fp", "fn", "tn"))
            ok = ok and same
            out["checks"][f"{lab}:{op}:confusion"] = {"reference": [r_op.get(k) for k in ("tp", "fp", "fn", "tn")],
                                                      "here": [m_op[k] for k in ("tp", "fp", "fn", "tn")], "same": same}
    out["all_same"] = ok
    return out


def ablation(train_df: pd.DataFrame, eval_raw: Dict[str, pd.DataFrame],
             full: Dict[str, dict], n_boot: int, verbose: bool = True) -> dict:
    """평가 전용 수법 P 마다, Claude 가 P 를 가장 가깝다고 적은 시나리오(그 달 전부)를 학습·문턱 보정에서 빼고 다시 학습한다."""
    out = {}
    cond_by_kind = defaultdict(list)
    for cid, _l, kind, _p, pop, _ref in EVAL_CONDITIONS:
        cond_by_kind[kind].append((cid, pop))
    holdouts = list(fraud.FRAUD_PATTERNS) + list(_module("redteam", str(REDTEAM_SIM)).REDTEAM_PATTERNS)
    for P in holdouts:
        drop = sorted(train_df.loc[train_df["closest_holdout"] == P, "generator"].unique())
        kind = "existing" if P in fraud.FRAUD_PATTERNS else "redteam"
        entry = {"excluded_scenarios": drop, "n_excluded": len(drop)}
        if not drop:
            entry["note"] = "이 수법을 가장 가깝다고 적은 시나리오가 없어 전체 모델과 같음 — 다시 학습하지 않음"
            out[P] = entry
            continue
        t = time.time()
        keep = train_df[~train_df["generator"].isin(drop)]
        models = fit_models(keep[keep["split"] == "fit"])
        thr = thresholds(models, keep[keep["split"] == "calib"])
        entry["thresholds"] = _thr_json(thr)
        entry["conditions"] = {}
        for cid, pop in cond_by_kind[kind]:
            d = add_scores(eval_raw[cid], models, thr)
            d = d[(d["y"] == 0) | (d["role"] == P)]
            e = evaluate(d, population=pop, n_boot=n_boot, patterns=[P], pattern_auc=True, pattern_auc_boot=True)
            f = full[cid]
            row = {"population": pop, "pos": e["pos"]}
            for m in MODELS:
                for c in ("sup_" + m, "hyb_" + m):
                    row[c] = {"ablated": e["per_pattern_auc"][P][c], "full": f["per_pattern_auc"][P][c]}
                for o in (f"op_sup_{m}_high", f"op_sup_{m}_review", f"op_hyb_{m}_review_high", f"op_hyb_{m}_review"):
                    row[o] = {"ablated": e["operating_points"][o]["per_pattern_recall"][P],
                              "full": f["operating_points"][o]["per_pattern_recall"][P],
                              "ablated_normal_fp": e["operating_points"][o]["fp"], "full_normal_fp": f["operating_points"][o]["fp"]}
            row["op_existing_review"] = f["operating_points"]["op_existing_review"]["per_pattern_recall"][P]
            entry["conditions"][cid] = row
        entry["seconds"] = round(time.time() - t, 1)
        _log(f"  누수 점검 {P}: 시나리오 {len(drop)}개 제외, {time.time() - t:.0f}초", verbose)
        out[P] = entry
    return out


R1_REVIEW_OPS = ("op_existing_review", "op_sup_{m}_high", "op_sup_{m}_review", "op_hyb_{m}_review_high", "op_hyb_{m}_review")


def _fit_eval_redteam(train_df: pd.DataFrame, eval_raw: Dict[str, pd.DataFrame], drop: Sequence[str], cols: Sequence[str],
                      n_boot: int, rt_patterns: Sequence[str], pm: str) -> dict:
    """drop 생성기를 학습·문턱 보정에서 빼고 다시 학습해 레드팀 R1 세 조건을 잰다(결합 누수 점검의 한 칸)."""
    keep = train_df[~train_df["generator"].isin(list(drop))]
    fit = keep[(keep["split"] == "fit") & keep["scored"]]
    if fit["y"].nunique() < 2 or not len(keep[(keep["split"] == "calib") & keep["scored"] & (keep["y"] == 0)]):
        return {"generators_kept": int(keep["generator"].nunique()), "skipped": "남은 학습 데이터에 양성·음성이 모두 있지 않음", "conditions": {}}
    models = fit_models(keep[keep["split"] == "fit"], cols)
    thr = thresholds(models, keep[keep["split"] == "calib"], cols)
    scores = ["level_score"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS]
    ops = [o.format(m=pm) for o in R1_REVIEW_OPS]
    out = {"generators_kept": int(keep["generator"].nunique()), "conditions": {}}
    for cid, _l, kind, _p, pop, _ref in EVAL_CONDITIONS:
        if kind != "redteam":
            continue
        d = add_scores(eval_raw[cid], models, thr, cols)
        e = evaluate(d, population=pop, n_boot=n_boot, score_cols=scores, op_cols=ops, patterns=list(rt_patterns), pattern_auc=True,
                     pattern_auc_boot=n_boot > 0)
        out["conditions"][cid] = {
            "auc": {k: e["auc"][k] for k in ("sup_" + pm, "hyb_" + pm)},
            "per_pattern_auc": {P: {k: e["per_pattern_auc"][P][k] for k in ("sup_" + pm, "hyb_" + pm)} for P in e["per_pattern_auc"]},
            "per_pattern_recall": {o: e["operating_points"][o]["per_pattern_recall"] for o in ops},
            "normal_fp": {o: e["operating_points"][o]["fp"] for o in ops}, "neg": e["neg"]}
    return out


def leak_ablation(train_df: pd.DataFrame, eval_raw: Dict[str, pd.DataFrame], rt_patterns: Sequence[str], pm: str, n_boot: int,
                  n_random: int, auto_near: Sequence[str], verbose: bool = True) -> dict:
    """결합 누수 점검 — 레드팀 R1 4종 중 하나라도 '가장 가깝다'고 적은 생성기를 모두 뺀 모델 (a), (a) + 규모 특징 제외 (b),
    (a) ∪ 자동 근접 점검이 R1 근처로 판정한 생성기 제외 (c), 그리고 데이터 감소 효과를 가르는 무작위 대조군
    (같은 수의 생성기를 무작위로 뺀 모델, 전체 특징·규모 특징 제외 각각 n_random 번, numpy default_rng(0))."""
    t = time.time()
    gens = sorted(train_df["generator"].unique())
    holder = train_df.groupby("generator")["closest_holdout"].first().to_dict()
    r1 = set(rt_patterns)
    drop_a = sorted(g for g in gens if holder.get(g) in r1)
    drop_c = sorted(set(drop_a) | set(auto_near))
    nv_cols = [c for c in FEATURE_COLS if c not in VOLUME]
    out = {"method": leak_ablation.__doc__.strip(), "r1_patterns": list(rt_patterns), "n_generators": len(gens),
           "variants": {}, "random_controls": {}}
    if len(gens) - len(drop_a) < 1 or len(drop_a) == 0:
        out["note"] = "R1 근처 생성기를 빼면 학습 데이터가 남지 않거나(또는 뺄 것이 없어) 결합 점검을 하지 않음"
        return out
    specs = [("a_drop_r1_self_reported", drop_a, FEATURE_COLS, n_boot), ("b_drop_r1_self_reported_no_volume", drop_a, nv_cols, n_boot)]
    if drop_c != drop_a:
        specs.append(("c_drop_r1_self_reported_or_auto_near", drop_c, FEATURE_COLS, n_boot))
        specs.append(("d_drop_r1_self_reported_or_auto_near_no_volume", drop_c, nv_cols, n_boot))
    for name, drop, cols, nb in specs:
        r = _fit_eval_redteam(train_df, eval_raw, drop, cols, nb, rt_patterns, pm)
        if r.get("skipped"):
            out["variants"][name] = {"excluded": list(drop), "n_excluded": len(drop), "skipped": r["skipped"]}
            continue
        out["variants"][name] = {"excluded": list(drop), "n_excluded": len(drop), "features": "전체" if cols is FEATURE_COLS else "규모 특징 3개 제외",
                                 "kept": sorted(set(gens) - set(drop)), **r}
        _log(f"  결합 누수 점검 {name}: 생성기 {len(drop)}개 제외", verbose)
    rng = np.random.default_rng(0)
    for name, cols in (("random_drop_same_count", FEATURE_COLS), ("random_drop_same_count_no_volume", nv_cols)):
        draws = []
        for _ in range(n_random):
            drop = sorted(rng.choice(gens, size=len(drop_a), replace=False).tolist())
            r = _fit_eval_redteam(train_df, eval_raw, drop, cols, 0, rt_patterns, pm)
            if r.get("skipped"):
                continue
            draws.append({"excluded": drop, "n_r1_near_kept": int(sum(1 for g in gens if g not in drop and holder.get(g) in r1)), **r})
        summ = {}
        if not draws:
            out["random_controls"][name] = {"n_draws": 0, "skipped": "학습 데이터가 남는 추출이 없음"}
            continue
        for cid in draws[0]["conditions"]:
            summ[cid] = {}
            for o in draws[0]["conditions"][cid]["per_pattern_recall"]:
                summ[cid][o] = {}
                for P in rt_patterns:
                    ks = [dr["conditions"][cid]["per_pattern_recall"][o][P][0] for dr in draws]
                    summ[cid][o][P] = {"mean": _r(float(np.mean(ks)), 2), "min": int(min(ks)), "max": int(max(ks)),
                                       "of": draws[0]["conditions"][cid]["per_pattern_recall"][o][P][1]}
                summ[cid][o]["normal_fp_mean"] = _r(float(np.mean([dr["conditions"][cid]["normal_fp"][o] for dr in draws])), 2)
            summ[cid]["sup_ap"] = {P: {"mean": _r(float(np.mean([dr["conditions"][cid]["per_pattern_auc"][P]["sup_" + pm]["ap"] for dr in draws]))),
                                       "min": _r(min(dr["conditions"][cid]["per_pattern_auc"][P]["sup_" + pm]["ap"] for dr in draws)),
                                       "max": _r(max(dr["conditions"][cid]["per_pattern_auc"][P]["sup_" + pm]["ap"] for dr in draws))}
                                   for P in rt_patterns}
        out["random_controls"][name] = {"n_draws": n_random, "n_excluded": len(drop_a), "features": "전체" if cols is FEATURE_COLS else "규모 특징 3개 제외",
                                        "summary": summ, "draws": draws}
        _log(f"  무작위 대조 {name}: {n_random}번", verbose)
    out["seconds"] = round(time.time() - t, 1)
    return out


PROX_CLIP = 10.0


def proximity_check(train_df: pd.DataFrame, eval_df: pd.DataFrame, rt_patterns: Sequence[str]) -> dict:
    """자동 근접 점검 — Claude 의 자기 보고(closest_holdout) 대신, 지도 모델이 보는 입력 공간에서 생성기 양성과 평가 전용 수법 양성이 얼마나 가까운지 잰다.
    공간: 지도 입력 특징 전부(FEATURE_COLS)를 학습 데이터 calib 달의 음성(정상) 중앙값·사분위 범위로 표준화하고 ±10 에서 자름(평가 전용 데이터로 척도를 정하지 않음).
    평가 전용 수법 P 의 중심 = P 양성(그 수법이 나오는 평가 전용 세 조건)의 성분별 중앙값, 반경 = P 양성 각각과 중심 사이 거리의 중앙값.
    생성기 G 의 중심 = G 양성(학습 데이터 전체)의 중앙값. 'P 근처' = 거리/반경 ≤ 1 이고 정상 중심보다 P 중심에 더 가까움.
    평가 전용 라벨은 이 점검(누수 진단)에만 쓰고 학습에는 쓰지 않는다. 업종 내 z 특징만으로 재면 카드 맡기기·대여 양성의 중심이 정상 가게 구름 안에
    들어가(z_space_note) 근접 판정이 '정상처럼 보임'과 구별되지 않아, 원값(규모)까지 포함한 입력 공간을 쓴다."""
    cols = list(FEATURE_COLS)
    neg = train_df[train_df["scored"] & (train_df["y"] == 0) & (train_df["split"] == "calib")]
    Xn = neg[cols].to_numpy(float)
    med = np.median(Xn, axis=0)
    q75, q25 = np.percentile(Xn, [75, 25], axis=0)
    iqr = np.where(q75 - q25 > 0, q75 - q25, np.std(Xn, axis=0) + 1e-9)

    def S(X: np.ndarray) -> np.ndarray:
        return np.clip((X - med) / iqr, -PROX_CLIP, PROX_CLIP)

    normal_c = np.median(S(Xn), axis=0)
    normal_r = float(np.median(np.linalg.norm(S(Xn) - normal_c, axis=1)))
    tr = train_df[train_df["scored"] & (train_df["y"] == 1)]
    ev = eval_df[eval_df["scored"] & (eval_df["y"] == 1)]
    hold, zdiag = {}, {}
    zc = list(ZF)
    ev_neg = eval_df[eval_df["scored"] & (eval_df["y"] == 0)]
    zn = np.clip(ev_neg[zc].to_numpy(float), -PROX_CLIP, PROX_CLIP)
    zn_c = np.median(zn, axis=0)
    zn_r = float(np.median(np.linalg.norm(zn - zn_c, axis=1)))
    for P in list(fraud.FRAUD_PATTERNS) + list(rt_patterns):
        sel = ev["role"] == P
        if not sel.any():
            continue
        X = S(ev.loc[sel, cols].to_numpy(float))
        c = np.median(X, axis=0)
        hold[P] = (c, float(np.median(np.linalg.norm(X - c, axis=1))), int(sel.sum()), float(np.linalg.norm(c - normal_c)))
        Z = np.clip(ev.loc[sel, zc].to_numpy(float), -PROX_CLIP, PROX_CLIP)
        zdiag[P] = {"center_to_normal_center": _r(float(np.linalg.norm(np.median(Z, axis=0) - zn_c)), 3)}
    rows = []
    for g, d in tr.groupby("generator"):
        c = np.median(S(d[cols].to_numpy(float)), axis=0)
        dn = float(np.linalg.norm(c - normal_c))
        dist = {P: float(np.linalg.norm(c - h[0])) for P, h in hold.items()}
        ratio = {P: dist[P] / max(h[1], 1e-9) for P, h in hold.items()}
        nearest = min(ratio, key=ratio.get)
        rows.append({"generator": g, "family": d["family"].iloc[0], "self_reported": d["closest_holdout"].iloc[0], "nearest": nearest,
                     "nearest_ratio": _r(ratio[nearest], 3), "near": sorted(P for P in hold if ratio[P] <= 1.0 and dist[P] < dn),
                     "dist_to_normal_center": _r(dn, 3), "ratio": {P: _r(v, 3) for P, v in ratio.items()}, "pos_rows": int(len(d))})
    r1 = set(rt_patterns)
    auto_r1 = sorted(r["generator"] for r in rows if set(r["near"]) & r1)
    self_r1 = sorted(r["generator"] for r in rows if r["self_reported"] in r1)
    return {"method": proximity_check.__doc__.strip(), "clip": PROX_CLIP, "space": "FEATURE_COLS (calib 음성 중앙값·IQR 표준화)",
            "normal": {"radius": _r(normal_r, 3), "rows": int(len(Xn))},
            "holdouts": {P: {"radius": _r(h[1], 3), "pos_rows": h[2], "center_to_normal_center": _r(h[3], 3)} for P, h in hold.items()},
            "z_space_note": {"normal_radius": _r(zn_r, 3), "holdouts": zdiag,
                             "note": "업종 내 z 특징 12개만의 공간: 정상 가게 반경보다 중심이 정상 중심에 더 가까운 수법은 z 만으로는 정상과 구별되지 않는다"},
            "generators": rows,
            "auto_near_r1": auto_r1, "self_reported_r1": self_r1,
            "auto_near_r1_not_self_reported": sorted(set(auto_r1) - set(self_r1)),
            "self_reported_r1_not_auto_near": sorted(set(self_r1) - set(auto_r1)),
            "near_by_holdout": {P: sorted(r["generator"] for r in rows if P in r["near"]) for P in hold},
            "nearest_matches_self_report": int(sum(1 for r in rows if r["nearest"] == r["self_reported"])),
            "n_generators": len(rows)}


def family_summary(per_family: List[dict], scores: Sequence[str]) -> dict:
    """계열 단위 요약 — 계열 8개 각각의 PR AUC·ROC AUC(그 계열을 뺀 모델로 잰 값)의 평균·표준편차·최솟값·최댓값과 계열 단위 t-구간(자유도 계열 수 − 1).
    합산(pooled) PR AUC 는 서로 다른 8개 모델의 out-of-fold 점수를 한데 모아 잰 값이고, 그 CI 는 시드-월 단위 부트스트랩이라 계열 간 변동을 담지 않는다."""
    from scipy import stats

    out = {"note": family_summary.__doc__.strip()}
    for c in scores:
        for key in ("ap", "roc"):
            v = np.array([f["scored"]["auc"][c][key] for f in per_family], dtype=float)
            n = len(v)
            mean, sd = float(v.mean()), float(v.std(ddof=1)) if n > 1 else 0.0
            half = float(stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n)) if n > 1 else float("nan")
            out.setdefault(c, {})[key] = {"n_families": n, "mean": _r(mean), "sd": _r(sd), "min": _r(float(v.min())), "max": _r(float(v.max())),
                                          "t_ci95": _r([mean - half, mean + half]),
                                          "per_family": {f["family"]: _r(float(x)) for f, x in zip(per_family, v)}}
    return out


VOLUME = ["n_tx", "n_beneficiaries", "total"]
STRESS_CONDITIONS = [
    # 부정 없는 정상 한 달. 위장 자리(vacant) 4곳에는 손님 40가구가 더 붙어 있다 — '바쁘지만 정상'인 가맹점에 지도 모델이 반응하는지 본다
    ("stress_busy_vacant", "정상만 · 위장 자리(손님 40가구 추가, 부정 없음)", {"camouflage": True, "intensity": 1.0}),
    ("stress_plain", "정상만 · 기본(부정 없음)", {"camouflage": False, "intensity": 1.0}),
]


def _stress_job(job: dict) -> tuple:
    sim = fraud.simulate_month(seed=job["seed"], max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END,
                               camouflage=job["camouflage"], intensity=job["intensity"], inject_fraud=False)
    rows, checked, mism = month_rows(sim, job["seed"], job["meta"])
    return rows, checked, mism, 0, 0.0


def stress_rows(eval_seeds: Sequence[int], n_jobs: int) -> pd.DataFrame:
    jobs = [{"seed": seed, **params, "meta": {"set": "stress", "condition": cid, "month_id": f"{cid}:{seed}", "split": "stress",
                                              "camouflage": params["camouflage"], "intensity": params["intensity"]}}
            for cid, _l, params in STRESS_CONDITIONS for seed in eval_seeds]
    rows = []
    if n_jobs <= 1:
        res = list(map(_stress_job, jobs))
    else:
        with ProcessPoolExecutor(max_workers=n_jobs) as ex:
            res = list(ex.map(_stress_job, jobs, chunksize=4))
    for rs, _c, mm, _i, _t in res:
        if mm:
            raise AssertionError("stress 달에서 z 불일치")
        rows.extend(rs)
    return pd.DataFrame(rows)


def stress_eval(df: pd.DataFrame, ops: Sequence[str]) -> dict:
    """부정 없는 달의 판정 대상 가맹점-월에서 운영점마다 몇 곳이 표시되는가 — 역할별(vacant = 손님 40가구가 더 붙은 바쁜 정상 자리)."""
    out = {}
    for cid, label, params in STRESS_CONDITIONS:
        d = df[(df["condition"] == cid) & df["scored"]]
        if d["y"].sum():
            raise AssertionError("stress 달에 양성이 있음")
        roles = {"vacant": d["role"] == "vacant", "benign_edge": d["group"] == "benign_edge",
                 "other_normal": (d["role"] != "vacant") & (d["group"] != "benign_edge")}
        e = {"label": label, "params": params, "months": int(d["month_id"].nunique()), "n": int(len(d)),
             "n_by_role": {k: int(v.sum()) for k, v in roles.items()},
             "n_tx_median_by_role": {k: _r(float(d.loc[v, "n_tx"].median())) if v.any() else None for k, v in roles.items()}, "ops": {}}
        for o in ops:
            f = d[o].to_numpy(bool)
            e["ops"][o] = {"fp": int(f.sum()), "fpr": _r(float(f.mean())), "fpr_ci_exact": _r(C.clopper_pearson(int(f.sum()), len(f))),
                           "by_role": {k: [int((f & v.to_numpy(bool)).sum()), int(v.sum())] for k, v in roles.items()}}
        out[cid] = e
    return out


def feature_ablation(train_df: pd.DataFrame, eval_raw: Dict[str, pd.DataFrame], stress_df: pd.DataFrame, n_boot: int, lofo_boot: int,
                     perm_repeats: int, verbose: bool = True) -> tuple:
    """규모 특징(결제 건수·수급자 수·매출 합계)을 뺀 모델. 이 시뮬레이터는 부정 결제를 정상 위에 '추가'하고, 위장 자리에는 손님 40가구를
    더 붙이므로 '바쁜 가맹점 = 부정'이 지름길이 될 수 있다. 같은 계열 단위 교차검증·평가 전용·정상만(stress) 평가를 다시 한다.
    (원값 건수 특징·IF 점수 등 규모와 상관된 특징은 남아 있으므로 규모의 영향을 '모두' 지운 것은 아니다.)"""
    t = time.time()
    cols = [c for c in FEATURE_COLS if c not in VOLUME]
    oof, per_family, pooled, _pa = lofo(train_df, lofo_boot, verbose=False, cols=cols)
    models = fit_models(train_df[train_df["split"] == "fit"], cols)
    thr = thresholds(models, train_df[train_df["split"] == "calib"], cols)
    out = {"dropped": VOLUME, "inputs": cols, "thresholds": _thr_json(thr), "note": feature_ablation.__doc__.strip(),
           "lofo": {"pooled_auc": {k: pooled["auc"][k] for k in ["level_score"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS]},
                    "pooled_ops": {o: {k: pooled["operating_points"][o][k] for k in ("tp", "fp", "fn", "tn", "recall", "fpr", "precision", "f1")}
                                   for o in OP_COLS},
                    "per_family": [{"family": f["family"],
                                    "auc": {k: f["scored"]["auc"][k] for k in ["level_score"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS]},
                                    "ops": {o: {k: f["scored"]["operating_points"][o][k] for k in ("tp", "fp", "fn", "tn", "recall", "fpr")}
                                            for o in OP_COLS}} for f in per_family]},
           "conditions": {}}
    rt = _module("redteam", str(REDTEAM_SIM))
    scored = {}
    for cid, _l, kind, _p, pop, _ref in EVAL_CONDITIONS:
        pats = list(fraud.FRAUD_PATTERNS) if kind == "existing" else list(rt.REDTEAM_PATTERNS)
        d = add_scores(eval_raw[cid], models, thr, cols)
        scored[cid] = d
        e = evaluate(d, population=pop, n_boot=n_boot, patterns=pats, pattern_auc=True, pattern_auc_boot=False)
        out["conditions"][cid] = {
            "population": pop,
            "auc": {k: e["auc"][k] for k in ["level_score"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS] + ["n_tx"]},
            "per_pattern_auc": e["per_pattern_auc"],
            "ops": {o: {k: e["operating_points"][o][k] for k in ("tp", "fp", "fn", "tn", "recall", "fpr", "precision", "f1", "per_pattern_recall",
                                                                   "per_pattern_recall_ci_exact", "benign_edge_flagged", "flagged_per_month")}
                    for o in OP_COLS}}
    stress_scored = add_scores(stress_df, models, thr, cols)
    out["stress"] = stress_eval(stress_scored, OP_COLS)
    perm = permutation(models, pd.concat(list(scored.values()), ignore_index=True), perm_repeats, cols)
    out["permutation_importance"] = {m: perm[m][:12] for m in MODELS}
    out["seconds"] = round(time.time() - t, 1)
    _log(f"  규모 특징 제외 모델: {out['seconds']}초", verbose)
    return out, scored, per_family, stress_scored


def _busy_vacant_rows(stress: pd.DataFrame, cid: str) -> pd.DataFrame:
    """'정상만 · 위장 자리' 달에서 vacant(손님 40가구가 더 붙은 바쁜 정상 자리) 행만 — 같은 시드의 평가 달과 한 묶음(month_id)으로.
    그 달의 나머지 정상 가게는 위장 조건 평가 달의 정상 가게와 결제가 똑같아(같은 시드·inject_fraud=False) 넣으면 음성이 두 번 들어간다."""
    b = stress[(stress["condition"] == "stress_busy_vacant") & (stress["role"] == "vacant")].copy()
    b["month_id"] = [f"{cid}:{int(sd)}" for sd in b["seed"]]
    return b


def mixed_busy_eval(eval_scored: Dict[str, pd.DataFrame], nv_scored: Dict[str, pd.DataFrame], stress_scored: pd.DataFrame,
                    nv_stress: pd.DataFrame, n_boot: int, rt_patterns: Sequence[str]) -> dict:
    scores = ["level_score"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS] + ["nv_sup_" + m for m in MODELS] + \
        ["nv_hyb_" + m for m in MODELS] + ["n_tx"]
    ops = ["op_existing_review"] + [f"op_{k}_{m}_{lv}" for m in MODELS for k, lv in (("sup", "high"), ("sup", "review"), ("hyb", "review"),
                                                                                       ("nv_sup", "review"), ("nv_hyb", "review"))]
    out = {}
    for cid, label, kind, _p, pop, _ref in EVAL_CONDITIONS:
        busy, nv_busy = _busy_vacant_rows(stress_scored, cid), _busy_vacant_rows(nv_stress, cid)
        a = pd.concat([eval_scored[cid], busy], ignore_index=True)
        b = pd.concat([nv_scored[cid], nv_busy], ignore_index=True)
        for m in MODELS:
            for src, dst in (("sup_" + m, "nv_sup_" + m), ("hyb_" + m, "nv_hyb_" + m), (f"op_sup_{m}_review", f"op_nv_sup_{m}_review"),
                             (f"op_hyb_{m}_review", f"op_nv_hyb_{m}_review")):
                a[dst] = b[src].to_numpy()
        pats = list(fraud.FRAUD_PATTERNS) if kind == "existing" else list(rt_patterns)
        e = evaluate(a, population=pop, n_boot=n_boot, score_cols=scores, op_cols=ops, patterns=pats, pattern_auc=False)
        out[cid] = {"label": label + " + 같은 시드의 바쁜 정상 자리(vacant) 행", "population": pop, "n": e["n"], "pos": e["pos"], "neg": e["neg"],
                    "added_negatives": int(len(busy)), "months": e["n_months"],
                    "ap_random_baseline": e["ap_random_baseline"], "auc": e["auc"],
                    "ops": {o: {k: e["operating_points"][o][k] for k in ("tp", "fp", "fn", "tn", "recall", "fpr", "precision", "per_pattern_recall")}
                            for o in ops}}
    return out


def permutation(models: dict, data: pd.DataFrame, repeats: int, cols: Sequence[str] = FEATURE_COLS) -> dict:
    from sklearn.inspection import permutation_importance

    cols = list(cols)
    d = data[data["scored"]]
    X, y = _X(d, cols), d["y"].to_numpy(int)
    out = {"data": "평가 전용 6개 조건의 판정 대상 가맹점-월(학습에 쓰지 않음)", "n": int(len(y)), "pos": int(y.sum()),
           "scoring": "average_precision(PR AUC) 감소량", "n_repeats": repeats}
    for m in MODELS:
        r = permutation_importance(models[m], X, y, scoring="average_precision", n_repeats=repeats, random_state=0, n_jobs=1)
        order = np.argsort(-r.importances_mean)
        out[m] = [{"feature": cols[i], "label": feature_label(cols[i]), "mean": _r(r.importances_mean[i], 5),
                   "std": _r(r.importances_std[i], 5)} for i in order]
    lr = models["lr"].named_steps["lr"]
    coef = lr.coef_[0]
    order = np.argsort(-np.abs(coef))
    out["lr_standardized_coef"] = [{"feature": cols[i], "label": feature_label(cols[i]), "coef": _r(coef[i])} for i in order]
    return out


# ── 그림 ───────────────────────────────────────────────


def _curve_arrays(d: pd.DataFrame, population: str, cols: Sequence[str]) -> tuple:
    d = d if population == "all" else d[d["scored"]]
    y = d["y"].to_numpy(int)
    S = {}
    for c in cols:
        v = d[c].to_numpy(dtype=float).copy()
        ok = ~np.isnan(v)
        v[~ok] = (v[ok].min() - 1.0) if ok.any() else -1.0
        S[c] = v
    return y, S


def plot_roc_pr(curves: dict, result: dict, cond_ids: Sequence[str], primary: str, path: Path, title: str) -> None:
    from sklearn.metrics import precision_recall_curve, roc_curve

    plt = C.plot_setup()
    P = C.PALETTE
    series = [("level_score", "기존 운영 점수(비지도)", P["s1"]), ("sup_" + primary, f"지도({MODEL_KO[primary]})", P["s2"]),
              ("hyb_" + primary, f"하이브리드({MODEL_KO[primary]})", P["s3"]),
              ("nv_sup_" + primary, f"지도 · 규모 특징 제외", P["s4"])]
    conds = {c["id"]: c for c in result["eval_only"]["conditions"]}
    nv = (result.get("ablation_volume_features") or {}).get("conditions", {})

    def auc_of(cid, key, kind):
        if key.startswith("nv_"):
            return nv[cid]["auc"][key[3:]][kind]
        return conds[cid]["primary"]["auc"][key][kind]
    fig, axes = plt.subplots(2, len(cond_ids), figsize=(4.4 * len(cond_ids), 9.6), squeeze=False)
    for j, cid in enumerate(cond_ids):
        y, S = curves[cid]
        ev = conds[cid]["primary"]
        ax = axes[0, j]
        ax.plot([0, 1], [0, 1], color=P["axis"], linewidth=1)
        for key, lab, col in series:
            if key not in S:
                continue
            fpr, tpr, _ = roc_curve(y, S[key])
            ax.plot(fpr, tpr, color=col, linewidth=2, solid_capstyle="round", label=f"{lab} · {auc_of(cid, key, 'roc'):.3f}")
        ax.set_xlim(-0.01, 1.01)
        ax.set_ylim(-0.01, 1.01)
        ax.set_xlabel("거짓 양성률(정상 가맹점-월)")
        ax.set_ylabel("재현율")
        ax.set_title(f"{conds[cid]['label']} · ROC", fontsize=10)
        ax.legend(fontsize=7.5, loc="lower right", title="ROC AUC", title_fontsize=7.5)
        ax = axes[1, j]
        prev = ev["ap_random_baseline"]
        ax.axhline(prev, color=P["axis"], linewidth=1)
        ax.text(0.99, prev + 0.015, f"무작위 = 유병률 {prev:.3f}", ha="right", va="bottom", fontsize=7, color=P["muted"])
        for key, lab, col in series:
            if key not in S:
                continue
            pr, rc, _ = precision_recall_curve(y, S[key])
            ax.plot(rc, pr, color=col, linewidth=2, drawstyle="steps-post", label=f"{lab} · {auc_of(cid, key, 'ap'):.3f}")
        ax.set_xlim(-0.01, 1.01)
        ax.set_ylim(-0.01, 1.05)
        ax.set_xlabel("재현율")
        ax.set_ylabel("정밀도")
        ax.set_title(f"{conds[cid]['label']} · PR (모집단 {'B' if ev['population'] == 'all' else 'A'})", fontsize=10)
        ax.legend(fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=1, title="PR AUC(AP)", title_fontsize=7.5)
    fig.suptitle(title + "\n" + NOTE, fontsize=9.5, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.55 / 9.6))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_recall(result: dict, primary: str, path: Path) -> None:
    plt = C.plot_setup()
    P = C.PALETTE
    fams = result["lofo"]["per_family"]
    nv = result.get("ablation_volume_features") or {}
    nv_fams = {f["family"]: f for f in (nv.get("lofo") or {}).get("per_family", [])}
    conds = result["eval_only"]["conditions"]
    o_rev, o_hi = f"op_hyb_{primary}_review", f"op_hyb_{primary}_review_high"
    # (이름, 색, 계열 → 운영점 dict, 조건 → 운영점 dict)
    series = [("기존 검토 대기열(이유 ≥ 1)", P["s1"], lambda f: f["scored"]["operating_points"]["op_existing_review"],
               lambda c: c["primary"]["operating_points"]["op_existing_review"]),
              ("하이브리드 · 보수적(기존 ∪ 지도 고확신)", P["s2"], lambda f: f["scored"]["operating_points"][o_hi],
               lambda c: c["primary"]["operating_points"][o_hi]),
              ("하이브리드(기존 ∪ 지도 확인 필요 수준)", P["s3"], lambda f: f["scored"]["operating_points"][o_rev],
               lambda c: c["primary"]["operating_points"][o_rev])]
    if nv_fams:
        series.append(("하이브리드 · 규모 특징 제외(기존 ∪ 지도 확인 필요 수준)", P["s4"], lambda f: nv_fams[f["family"]]["ops"][o_rev],
                       lambda c: nv["conditions"][c["id"]]["ops"][o_rev]))
    pats = list(fraud.FRAUD_PATTERNS) + list(result["eval_only"]["redteam_patterns"])
    short = result["eval_only"]["pattern_short_names"]
    fig, axes = plt.subplots(1, 2, figsize=(16, 7.0), gridspec_kw={"width_ratios": [len(fams), len(pats)]})
    panels = [(axes[0], [f["family"].replace("_", "\n", 1) for f in fams], "(a) 계열 단위 교차검증 — 시험 계열은 학습·문턱에 쓰지 않음"),
              (axes[1], [short.get(p, p).replace(" ", "\n", 1) for p in pats],
               "(b) 평가 전용 수법 — 묶음별 세 조건 합산(기존: 기본·위장 50%·10% / 레드팀: 기본·위장 100%·50%)")]
    for j, (ax, names, ttl) in enumerate(panels):
        x = np.arange(len(names))
        w = 0.8 / len(series)
        for i, (lab, col, fam_op, cond_op) in enumerate(series):
            if j == 0:
                ops = [fam_op(f) for f in fams]
                ks = [[o["tp"], o["tp"] + o["fn"]] for o in ops]
                fp, neg = sum(o["fp"] for o in ops), sum(o["fp"] + o["tn"] for o in ops)
            else:
                ks = []
                for p in pats:
                    k = n = 0
                    for c in conds:
                        kn = cond_op(c)["per_pattern_recall"].get(p)
                        if kn:
                            k, n = k + kn[0], n + kn[1]
                    ks.append([k, n])
                fp = sum(cond_op(c)["fp"] for c in conds)
                neg = sum(cond_op(c)["fp"] + cond_op(c)["tn"] for c in conds)
            vals = [k / n if n else 0.0 for k, n in ks]
            cis = [C.clopper_pearson(k, n) for k, n in ks]
            pos = x + (i - (len(series) - 1) / 2) * w
            ax.bar(pos, [v * 100 for v in vals], width=w * 0.86, color=col, linewidth=0, label=f"{lab} · 정상 오검토율 {fp / max(1, neg):.2%}")
            ax.errorbar(pos, [v * 100 for v in vals], yerr=[[(v - ci[0]) * 100 for v, ci in zip(vals, cis)],
                                                             [(ci[1] - v) * 100 for v, ci in zip(vals, cis)]],
                        fmt="none", ecolor=P["ink2"], elinewidth=0.7, capsize=1.5)
        ax.set_xticks(x)
        ax.set_xticklabels(names, fontsize=7.8)
        ax.set_ylim(0, 105)
        ax.set_ylabel("재현율 (%) · 오차 막대 = Clopper–Pearson 95%", fontsize=8.5)
        ax.set_title(ttl, fontsize=9.5)
        ax.grid(axis="x", visible=False)
        ax.legend(fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=1)
    fig.suptitle(f"검토 대기열 재현율 — 지도 모델: {MODEL_KO[primary]} · 정지 권고는 기존 규칙 그대로\n{NOTE}", fontsize=9.5, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.55 / 7.0))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_importance(result: dict, path: Path, top: int = 15) -> None:
    plt = C.plot_setup()
    P = C.PALETTE
    imp = result["permutation_importance"]
    fig, axes = plt.subplots(1, len(MODELS), figsize=(13, 5.8))
    for ax, m, col in zip(axes, MODELS, (P["s1"], P["s2"])):
        rows = imp[m][:top][::-1]
        yv = np.arange(len(rows))
        ax.barh(yv, [r["mean"] for r in rows], height=0.62, color=col, linewidth=0,
                xerr=[r["std"] for r in rows], error_kw={"ecolor": P["ink2"], "elinewidth": 0.7, "capsize": 1.5})
        ax.set_yticks(yv)
        ax.set_yticklabels([r["label"] for r in rows], fontsize=8)
        ax.axvline(0, color=P["axis"], linewidth=1)
        ax.set_xlabel("PR AUC 감소량(특징을 뒤섞었을 때) · 오차 막대 = 반복 표준편차", fontsize=8.5)
        ax.set_title(f"{MODEL_KO[m]} — 상위 {top}개", fontsize=10)
        ax.grid(axis="y", visible=False)
    fig.suptitle(f"퍼뮤테이션 특징 중요도 — {imp['data']} (n={imp['n']}, 양성 {imp['pos']})\n{NOTE}", fontsize=9.5, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.55 / 5.8))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ── 실행 ───────────────────────────────────────────────


def _summary_of_training(df: pd.DataFrame, gens: List[dict], injected: dict) -> dict:
    sc = df[df["scored"]]
    per_gen = []
    for g in gens:
        d = df[df["generator"] == g["id"]]
        pos = d[d["y"] == 1]
        months = d["month_id"].unique()
        inj = [injected[m] for m in months if m in injected]
        per_gen.append({"id": g["id"], "family": g["family"], "closest_holdout": g["closest_holdout"],
                        "seeds": sorted({int(s) for s in d["seed"].unique()}), "months": int(len(months)),
                        "pos_shop_months": int(len(pos)), "pos_unscored": int((~pos["scored"]).sum()),
                        "injected_tx_per_month_median": _r(float(np.median(inj))) if inj else None,
                        "fraud_amount_share_median": _r(float(np.median(pos["fraud_amount_share"]))) if len(pos) else None,
                        "months_without_positive": int(sum(1 for m in months if not (d.loc[d["month_id"] == m, "y"] == 1).any()))})
    fam = {}
    for f, d in df.groupby("family"):
        fam[f] = {"generators": int(d["generator"].nunique()), "months": int(d["month_id"].nunique()),
                  "pos": int(d["y"].sum()), "pos_scored": int(d.loc[d["scored"], "y"].sum())}
    split = {}
    for s, d in df.groupby("split"):
        split[s] = {"months": int(d["month_id"].nunique()), "rows": int(len(d)), "rows_scored": int(d["scored"].sum()),
                    "pos_scored": int(d.loc[d["scored"], "y"].sum()), "neg_scored": int((d["scored"] & (d["y"] == 0)).sum())}
    return {"months": int(df["month_id"].nunique()), "rows": int(len(df)), "rows_scored": int(len(sc)),
            "pos": int(df["y"].sum()), "pos_scored": int(sc["y"].sum()), "pos_unscored": int(df.loc[~df["scored"], "y"].sum()),
            "prevalence_scored": _r(float(sc["y"].mean()), 5), "by_split": split, "by_family": fam, "per_generator": per_gen,
            "unscored_note": "판정 보류(n_tx < MIN_TX) 가맹점-월은 z·IF 가 없어 학습에서 빼고, 모집단 B 평가에서 '정상' 예측으로 센다"}


def run(n_seeds: int = 12, n_calib: int = 2, eval_seeds: int = 30, n_boot: int = 1000, jobs: int = 1,
        out: Optional[Path] = OUT, fig_dir: Optional[Path] = FIG_DIR, generators: Optional[Sequence[str]] = None,
        intensities: Sequence[float] = (1.0, 0.5), do_ablation: bool = True, perm_repeats: int = 5,
        lofo_boot: Optional[int] = None, cache: Optional[Path] = None, verbose: bool = True, n_random: int = 5) -> dict:
    t0 = time.time()
    stage: dict = {}
    if not (1 <= n_calib < n_seeds):
        raise ValueError("calib 시드 수는 1 이상, 전체 시드 수 미만이어야 한다")
    gens = load_generators(generators)
    eval_seed_list = list(range(1, eval_seeds + 1))
    key = {"gens": [g["sha256"] for g in gens], "n_seeds": n_seeds, "n_calib": n_calib, "eval_seeds": eval_seeds,
           "intensities": list(intensities), "fraud_sha": hashlib.sha256((ROOT / "app" / "fraud.py").read_bytes()).hexdigest(),
           "redteam_sha": hashlib.sha256(REDTEAM_SIM.read_bytes()).hexdigest(),
           "rows_code_sha": LP.sha256_text("".join(inspect.getsource(f) for f in (simulate, detector_z, month_rows, _month_job, _llm_group_job,
                                                                                    training_jobs, eval_jobs, load_generators, LP.simulate_isolated,
                                                                                    LP.rebuild_simulation, LP.check_body))
                                           + repr((RAW, ZF, DET, SHOP, EVAL_CONDITIONS)))}
    cached = None
    if cache and Path(cache).exists():
        with open(cache, "rb") as fh:
            cached = pickle.load(fh)
        if cached.get("key") != key:
            cached = None
    t = time.time()
    if cached:
        train_df, eval_df, zc_train, zc_eval, inj_train = (cached[k] for k in ("train_df", "eval_df", "zc_train", "zc_eval", "inj_train"))
        _log("데이터: 캐시 사용", verbose)
    else:
        _log(f"학습 데이터: 생성기 {len(gens)}개 × 시드 {n_seeds} × 위장 2", verbose)
        train_df, zc_train, inj_train = build_rows(training_jobs(gens, n_seeds, n_calib, intensities), jobs, verbose)
        _log(f"평가 전용 데이터: 조건 {len(EVAL_CONDITIONS)}개 × 시드 {eval_seeds}", verbose)
        eval_df, zc_eval, _ = build_rows(eval_jobs(eval_seed_list), jobs, verbose)
        if cache:
            with open(cache, "wb") as fh:
                pickle.dump({"key": key, "train_df": train_df, "eval_df": eval_df, "zc_train": zc_train, "zc_eval": zc_eval,
                             "inj_train": inj_train}, fh)
    stage["data"] = round(time.time() - t, 1)
    if zc_train["z_mismatches"] or zc_eval["z_mismatches"]:
        raise AssertionError(f"detect() 의 이유 z 와 다시 계산한 z 가 다름: {zc_train} {zc_eval}")

    # (a) 계열 단위 교차검증
    t = time.time()
    _log("계열 단위 교차검증", verbose)
    lb = n_boot if lofo_boot is None else lofo_boot
    oof, per_family, pooled, pooled_all = lofo(train_df, lb, verbose)
    primary = max(MODELS, key=lambda m: (pooled["auc"]["sup_" + m]["ap"] or 0.0))
    fam_summary = family_summary(per_family, ["level_score", "n_tx"] + ["sup_" + m for m in MODELS] + ["hyb_" + m for m in MODELS])
    stage["lofo"] = round(time.time() - t, 1)

    # 최종 모델 (모든 계열의 fit 달) + 문턱 (모든 계열의 calib 달)
    t = time.time()
    _log("최종 모델 학습", verbose)
    models = fit_models(train_df[train_df["split"] == "fit"])
    thr = thresholds(models, train_df[train_df["split"] == "calib"])
    stage["final_fit"] = round(time.time() - t, 1)

    # (b) 평가 전용 수법
    t = time.time()
    _log("평가 전용 수법", verbose)
    rt = _module("redteam", str(REDTEAM_SIM))
    rt_patterns = list(rt.REDTEAM_PATTERNS) + list(getattr(rt, "REDTEAM_VARIANTS", {}) or {})
    eval_raw = {cid: eval_df[eval_df["condition"] == cid].reset_index(drop=True) for cid, *_ in EVAL_CONDITIONS}
    eval_scored = {cid: add_scores(d, models, thr) for cid, d in eval_raw.items()}
    conditions, full_primary, curves = [], {}, {}
    for cid, label, kind, params, pop, ref in EVAL_CONDITIONS:
        d = eval_scored[cid]
        pats = list(fraud.FRAUD_PATTERNS) if kind == "existing" else rt_patterns
        alt = "all" if pop == "scored" else "scored"
        ev = evaluate(d, population=pop, n_boot=n_boot, patterns=pats)
        ev_alt = evaluate(d, population=alt, n_boot=n_boot, patterns=pats, pattern_auc_boot=False)
        full_primary[cid] = ev
        ev["supervised_only"] = supervised_only_summary(d if pop == "all" else d[d["scored"]], models, thr, primary)
        curves[cid] = _curve_arrays(d, pop, ["level_score", "sup_" + primary, "hyb_" + primary])
        conditions.append({"id": cid, "label": label, "simulator": "app.fraud.simulate_month" if kind == "existing" else "scripts/redteam_sim.py",
                           "params": {**params, "children": True, "detector": "변경 없음"}, "seeds": [1, eval_seeds],
                           "patterns": pats, "primary_population": pop, "primary": ev, "alt_population": alt, "alt": ev_alt,
                           "reference_check": reference_check(cid, ref, ev, ev_alt)})
        _log(f"  {cid}: 운영 PR {ev['auc']['level_score']['ap']} · 지도({primary}) PR {ev['auc']['sup_' + primary]['ap']}"
             f" · 하이브리드 PR {ev['auc']['hyb_' + primary]['ap']}", verbose)
    stage["eval_only"] = round(time.time() - t, 1)

    # (c) 정상 가맹점-월 오권고 (기본 조건 판정 대상 음성)
    base = conditions[0]["primary"]
    normal_fpr = {"condition": "existing_base (app.fraud.simulate_month 기본, 시드 1~%d, 모집단 A)" % eval_seeds,
                  "negatives": base["neg"], "expected_negatives_in_docs": 3193 if eval_seeds == 30 else None,
                  "note": "음성 = 정상 가맹점 + BENIGN_EDGE(학교 앞 인기 분식집 · 24시 편의점). 정지 권고는 하이브리드에서도 기존 규칙 그대로",
                  "ops": {o: {"fp": v["fp"], "neg": v["fp"] + v["tn"], "fpr": v["fpr"], "fpr_ci_exact": v["fpr_ci_exact"],
                              "flagged_normal_per_month": v["flagged_per_month"]["normal"],
                              "flagged_benign_edge_per_month": v["flagged_per_month"]["benign_edge"],
                              "benign_edge_flagged": v["benign_edge_flagged"]}
                          for o, v in base["operating_points"].items()},
                  "all_eval_negatives": {}}
    tot = defaultdict(lambda: [0, 0])
    for c in conditions:
        for o, v in c["primary"]["operating_points"].items():
            tot[o][0] += v["fp"]
            tot[o][1] += v["fp"] + v["tn"]
    normal_fpr["all_eval_negatives"] = {o: {"fp": k, "neg": n, "fpr": _r(k / n if n else 0.0), "fpr_ci_exact": _r(C.clopper_pearson(k, n))}
                                        for o, (k, n) in tot.items()}

    # 누수 점검
    abl = {}
    if do_ablation:
        t = time.time()
        _log("누수 점검(가장 가까운 평가 전용 수법을 적은 시나리오 제외)", verbose)
        abl = ablation(train_df, eval_raw, full_primary, n_boot, verbose)
        stage["ablation"] = round(time.time() - t, 1)

    # (c′) 정상만 — 바쁜 정상 자리(stress)
    t = time.time()
    stress_df = stress_rows(eval_seed_list, jobs)
    stress_scored = add_scores(stress_df, models, thr)
    stress_full = stress_eval(stress_scored, OP_COLS)
    stage["stress"] = round(time.time() - t, 1)

    # 규모 특징 제외
    t = time.time()
    feat_abl, nv_scored, nv_families, nv_stress = feature_ablation(train_df, eval_raw, stress_df, n_boot, lb, perm_repeats, verbose)
    for cid, pop in ((c[0], c[4]) for c in EVAL_CONDITIONS):
        y_, S_ = _curve_arrays(nv_scored[cid], pop, ["sup_" + primary, "hyb_" + primary])
        curves[cid][1]["nv_sup_" + primary] = S_["sup_" + primary]
        curves[cid][1]["nv_hyb_" + primary] = S_["hyb_" + primary]
    stage["feature_ablation"] = round(time.time() - t, 1)

    # 바쁜 정상 자리를 섞은 평가 — 평가 전용 조건의 달 + 같은 시드의 '정상만·위장 자리' 달(음성만)
    t = time.time()
    mixed = mixed_busy_eval(eval_scored, nv_scored, stress_scored, nv_stress, n_boot, rt_patterns)
    stage["mixed_busy"] = round(time.time() - t, 1)

    # 자동 근접 점검 + 결합 누수 점검(레드팀 R1 근처 생성기 전부 제외 · 규모 특징 제외 · 무작위 대조)
    prox, leak = {}, {}
    if do_ablation:
        t = time.time()
        _log("자동 근접 점검 · 결합 누수 점검", verbose)
        prox = proximity_check(train_df, eval_df, rt_patterns)
        leak = leak_ablation(train_df, eval_raw, rt_patterns, primary, n_boot, n_random, prox["auto_near_r1"], verbose)
        stage["leak_ablation"] = round(time.time() - t, 1)

    # 특징 중요도
    t = time.time()
    perm = permutation(models, pd.concat(list(eval_scored.values()), ignore_index=True), perm_repeats)
    stage["permutation"] = round(time.time() - t, 1)

    gen_meta = json.loads(GENERATION.read_text(encoding="utf-8"))
    src = C.source_fingerprint(["scripts/train_supervised.py", "app/fraud.py", "scripts/ai_metrics_common.py", "scripts/eval_metrics.py",
                                "scripts/llm_patterns.py", "scripts/redteam_sim.py", "docs/ai/llm/generation.json"])
    gen_sha = {g["id"]: g["sha256"] for g in gens}
    src["generators_sha256"] = gen_sha
    src["generators_combined_sha256"] = LP.sha256_text("".join(gen_sha[k] for k in sorted(gen_sha)))
    result = {
        "note": NOTE,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "api_calls": 0,
        "api_note": "이 스크립트는 Claude API 를 부르지 않는다. Claude 는 생성기 코드를 쓰는 데만 쓰였다(docs/ai/llm/generation.json · usage_ledger.jsonl)",
        "source": src,
        "args": {"seeds": n_seeds, "calib_seeds": n_calib, "eval_seeds": eval_seeds, "bootstrap": n_boot, "lofo_bootstrap": lb, "random_controls": n_random,
                 "intensities": list(intensities), "jobs": jobs, "generators": len(gens), "ablation": do_ablation, "perm_repeats": perm_repeats,
                 "rows_from_cache": bool(cached)},
        "generator_origin": {"label": gen_meta.get("label"), "served_models": (gen_meta.get("models") or {}).get("served"),
                             "blind_conditions": gen_meta.get("blind_conditions"), "holdout_policy": gen_meta.get("holdout_policy")},
        "data": {
            "unit": "가맹점-월 (시드 하나 = 서로 독립인 한 달, 모의 가맹점 120곳)",
            "label": "생성기 truth 의 부정 가맹점 = 1, 정상·BENIGN_EDGE·vacant = 0",
            "seed_scheme": f"시드 = {SEED_BASE} + {SEED_STRIDE} × 생성기 순번(통과한 생성기 id 정렬) + k (k = 0..{n_seeds - 1}) — 생성기끼리·평가 전용 시드(1~{eval_seeds})와 겹치지 않음",
            "camouflage": [False, True], "intensity_cycle": list(intensities),
            "split_rule": f"k < {n_seeds - n_calib} → fit(학습), 나머지 {n_calib}개 → calib(문턱 보정 전용, 학습에 쓰지 않음)",
            "training": _summary_of_training(train_df, gens, inj_train),
            "eval_only": {"months": int(eval_df["month_id"].nunique()), "rows": int(len(eval_df)), "pos": int(eval_df["y"].sum())},
            "z_consistency": {"train": zc_train, "eval": zc_eval,
                              "note": "detect() 가 이유로 낸 z(소수 1자리)와 이 스크립트가 같은 함수로 다시 계산한 z 가 모두 같다(불일치 0 이어야 실행이 이어진다)"},
        },
        "features": {"inputs": FEATURE_COLS, "n": len(FEATURE_COLS), "labels": {c: feature_label(c) for c in FEATURE_COLS},
                     "groups": {"raw": RAW, "z": ZF, "detector": DET, "shop": SHOP}, "excluded": EXCLUDED,
                     "z_note": "업종(일반음식점·편의점) 안에서 달마다 다시 잰 z — 비율 특징은 중앙값·MAD 강건 z, 건수 특징은 규모 대비 초과 건수 z(과산포 반영). detect() 와 같은 함수"},
        "models": HYPERPARAMS,
        "primary_model": primary,
        "primary_rule": "계열 단위 교차검증(학습 데이터만)의 합산 PR AUC(OOF)가 높은 쪽 — 평가 전용 데이터를 보기 전에 정해지는 규칙",
        "thresholds": {"rule": {"high": f"calib 음성 오탐률 ≤ {HIGH_FPR} (정상 가맹점-월 3,193건당 약 1건)",
                                "review": "calib 음성에서 기존 검토 대기열(이유 ≥ 1)과 같은 오탐률",
                                "decision": "p > τ", "data": "calib 달(학습에 쓰지 않은 시드)의 판정 대상 음성만 — 평가 전용 데이터를 보지 않음"},
                       "final": _thr_json(thr)},
        "hybrid": {"levels": "정지 권고(4) = 기존 정지 권고 그대로 · 확인 필요(3) = 기존 확인 필요(규칙 이유 ≥ 1) · "
                             "지도 표시(2) = 기존 등급은 정상·참고인데 지도 p > τ_review(규칙 이유 없음 — 가림 기여도 상위 특징을 이유로 붙임) · 참고(1) · 정상(0)",
                   "queue": "검토 대기열 = 확인 필요(이유 있는 가게 먼저) → 지도 표시. op_hyb_*_review 는 두 등급을 합친 대기열 전체",
                   "score": "하이브리드 등급(4·3·2·1·0) + 0.999 × 지도 확률 — 지도 확률은 같은 등급 안의 순서만 정한다(이유 없는 고확률 가게가 이유 있는 가게보다 앞서지 않음)",
                   "principle": "구조상 지도 모델은 정지 권고를 만들 수 없다 — 하이브리드의 정지 권고는 기존 규칙(읽을 수 있는 이유 두 가지 또는 결정적 증거)과 같고, "
                                "정지는 사람이 확인하고 누른다. 그래서 하이브리드의 '정상 가게 정지 권고 수'는 결과가 아니라 설계상 기존과 같다",
                   "reasons": "지도 표시의 이유 = 특징 하나를 calib 음성 중앙값으로 바꿨을 때 지도 확률이 내려가는 폭(가림 기여도) 상위 3개 — eval_only.conditions[*].primary.supervised_only",
                   "ops": {"op_hyb_*_review_high": "기존 검토 ∪ 지도 고확신(보수적)", "op_hyb_*_review": "기존 검토 ∪ 지도 확인 필요 수준(= 확인 필요 + 지도 표시)"}},
        "scores": {c: SCORE_KO[c] for c in SCORE_COLS}, "operating_points": {o: OP_KO[o] for o in OP_COLS},
        "ci": {"bootstrap": {"n": n_boot, "rng": 0, "unit": "seed-month", "note": "같은 달의 가맹점은 같은 숲·같은 업종 기준으로 묶여 독립이 아니라 달 단위로 복원추출. 차이(delta)는 같은 추출에서 짝지어 계산. "
                                                                               "계열 단위 교차검증의 합산 CI 도 달 단위라 계열 간 변동을 담지 않는다 — 계열 단위 요약은 lofo.family_summary(t-구간)"},
               "exact": "Clopper-Pearson 95% (비율형)"},
        "lofo": {"method": "leave-one-family-out — 8계열 중 하나를 시험 계열로 빼고 나머지 7계열의 fit 달로 학습, 나머지 7계열의 calib 달로 문턱, 시험 계열의 모든 달(fit·calib)로 평가",
                 "population": "A(판정 대상) 기본, B 재현율은 all_recall",
                 "pooled_note": "합산(pooled) = 계열 8개를 하나씩 뺀 서로 다른 8개 모델의 out-of-fold 점수를 한데 모아 잰 PR AUC. CI 는 시드-월 단위 부트스트랩",
                 "family_summary": fam_summary,
                 "pooled": pooled, "pooled_all": {k: pooled_all[k] for k in ("n", "pos", "neg", "unscored")},
                 "pooled_all_recall": {o: pooled_all["operating_points"][o]["recall"] for o in OP_COLS},
                 "per_family": per_family},
        "eval_only": {"note": "학습·문턱 보정에 전혀 쓰지 않은 수법. 기존 3종은 특징을 만든 팀이 심은 것(순환), 레드팀 4종은 별도 세션이 특징을 보지 않고 쓴 것",
                      "redteam_patterns": rt_patterns,
                      "pattern_short_names": {**{k: v.split(" — ")[0] for k, v in fraud.FRAUD_PATTERNS.items()},
                                              **{k: v.split(" — ")[0] for k, v in rt.REDTEAM_PATTERNS.items()}},
                      "conditions": conditions},
        "normal_fpr": normal_fpr,
        "ablation_closest_holdout": {"method": "평가 전용 수법 P 마다, Claude 가 closest_holdout = P 라고 적은 시나리오의 달을 학습·문턱 보정에서 모두 빼고 다시 학습해 P 의 재현율·AUC 를 전체 모델과 비교",
                                     "caveat": "P 하나만 뺀다 — 다른 R1 수법을 가장 가깝다고 적은(행동이 비슷한) 시나리오와 규모 특징은 남는다. 결합 점검은 combined",
                                     "results": abl, "combined": leak},
        "proximity_check": prox,
        "ablation_volume_features": feat_abl,
        "mixed_with_busy_normal": {"note": "평가 전용 조건 30달에 같은 시드의 '정상만 · 위장 자리(손님 40가구 추가, 부정 없음)' 달에서 vacant 자리(바쁜 정상 가게) 행만 "
                                           "음성으로 더해, '바쁘지만 정상'인 가맹점이 섞인 상황에서 다시 잰 지표. 그 달의 나머지 정상 가게는 위장 조건 평가 달과 결제가 같아 넣지 않는다(중복 음성 방지). "
                                           "부트스트랩은 같은 시드의 평가 달과 덧붙인 행을 한 묶음으로 복원추출한다. 레드팀 위장 조건에서는 위장 자리 4곳이 모두 부정이라 규모만으로도 맞힐 수 있던 것을 보정한다",
                                   "conditions": mixed},
        "preregistration": preregistration(n_seeds, n_calib, eval_seeds, intensities, n_boot, n_random),
        "stress_normal_only": {"note": "부정을 심지 않은 정상 한 달(시드 1~%d)에서 운영점별 표시 수. stress_busy_vacant 의 vacant 4곳은 위장 조건과 같이 손님 40가구가 더 붙은 '바쁜 정상' 가맹점 — 규모 지름길의 직접 점검" % eval_seeds,
                               "full_features": stress_full, "no_volume_features": feat_abl["stress"]},
        "permutation_importance": perm,
        "stage_seconds": stage,
    }
    result["headline"] = headline(result)
    result["limitations"] = LIMITATIONS
    figs = []
    if fig_dir:
        fig_dir = Path(fig_dir)
        t = time.time()
        plot_roc_pr(curves, result, [c[0] for c in EVAL_CONDITIONS if c[2] == "redteam"], primary, fig_dir / "roc_pr_redteam.png",
                    "평가 전용 — 블라인드 레드팀 라운드 1 (4종, 모집단 B, 시드 1~30)")
        plot_roc_pr(curves, result, [c[0] for c in EVAL_CONDITIONS if c[2] == "existing"], primary, fig_dir / "roc_pr_existing.png",
                    "평가 전용 — 기존 3종 (모집단 A, 시드 1~30)")
        plot_recall(result, primary, fig_dir / "recall_by_family.png")
        plot_importance(result, fig_dir / "feature_importance.png")
        for n in ("roc_pr_redteam.png", "roc_pr_existing.png", "recall_by_family.png", "feature_importance.png"):
            p = fig_dir / n
            figs.append(str(p.relative_to(ROOT)) if p.resolve().is_relative_to(ROOT) else str(p))
        stage["figures"] = round(time.time() - t, 1)
    result["figures"] = figs
    result["seconds"] = round(time.time() - t0, 1)
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def preregistration(n_seeds: int, n_calib: int, eval_seeds: int, intensities: Sequence[float], n_boot: int, n_random: int) -> dict:
    """사전 등록 증빙 — 이번 실행에는 없다. 설정 해시를 남겨 다음 실행에서 평가 전에 먼저 커밋할 수 있게 한다."""
    config = {"hyperparams": HYPERPARAMS, "high_fpr": HIGH_FPR, "review_rule": "calib 음성에서 기존 검토 대기열과 같은 오탐률",
              "seeds": n_seeds, "calib_seeds": n_calib, "eval_seeds": eval_seeds, "intensity_cycle": list(intensities),
              "seed_base": SEED_BASE, "seed_stride": SEED_STRIDE, "features": FEATURE_COLS, "volume_features": VOLUME,
              "primary_rule": "계열 단위 교차검증 합산 PR AUC", "bootstrap": n_boot, "random_controls": n_random,
              "eval_conditions": [list(c[:2]) + [c[2], c[3], c[4]] for c in EVAL_CONDITIONS]}
    return {"evidence": "없음 — 스크립트와 첫 결과(train_eval.json)가 같은 커밋(6138038)에 처음 들어가, 평가 전용 결과를 보기 전에 "
                        "하이퍼파라미터·문턱 규칙(HIGH_FPR)·주입 강도 순환·규모 지름길 진단 설계가 고정돼 있었는지 git 으로 보일 수 없다",
            "high_fpr_basis": "HIGH_FPR=0.0003 의 근거('정상 3,193건당 약 1건')는 평가 전용 기본 조건의 음성 수에서 왔다 — 라벨 누수는 아니지만 평가 데이터 크기를 보고 정했다",
            "config_sha256": LP.sha256_text(json.dumps(config, ensure_ascii=False, sort_keys=True, default=str)),
            "config": config,
            "next_run": "다음 실행은 이 설정(하이퍼파라미터·문턱 규칙·시드)의 해시를 평가 실행 전에 먼저 커밋한다"}


LIMITATIONS = [
    "합성 데이터 기준이다. 학습 데이터·평가 데이터 모두 같은 정상 한 달 시뮬레이터(app.fraud.simulate_month) 위에 부정 결제를 '추가'한 것이라, 실제 결제 분포·실제 부정 수법에서의 성능이 아니다.",
    "근접성 누수: 학습 데이터의 생성기는 Claude 가 탐지기 특징을 보지 않고 쓴 시나리오지만, 평가 전용 수법 7종의 행동 명세(레드팀 R1 은 시각·금액·빈도·거리까지)를 보고 썼고, "
    "조건 1에는 '카드 대여'가 예시로 있었다. 48개 중 37개가 레드팀 R1 수법을 가장 가깝다고 스스로 적었다(카드 맡기기·대여만 25개). 그래서 레드팀 R1 평가는 "
    "'처음 보는 수법' 시험이 아니라 '설명을 보고 쓴 근처 분포'에 대한 시험이다. ablation_closest_holdout.combined(결합 제외·규모 특징 제외·무작위 대조)와 "
    "proximity_check(자동 근접 점검)가 그 영향을 잰다. 다음 생성은 프롬프트 판 2(이름·계열만)로 한다(scripts/llm_redteam_gen.py PROMPT_VERSION).",
    "생성기 근거(evidence)는 Claude 가 쓴 한 줄 주장이며 사람이 확인하지 않았다. 분류 체계 첫 응답(시나리오 33개와 closest_holdout 판단)과 생성기 3개는 "
    "서버측 폴백으로 claude-opus-4-8 이 썼다(요청 모델 claude-opus-5-5 가 거절 — generation.json models.taxonomy_fallback).",
    "지도 모델의 입력은 기존 탐지기가 이미 계산하는 특징뿐이다. 특징에 없는 축(예: 가구의 평소 동네와 결제 가맹점의 거리)은 라벨을 늘려도 배울 수 없다 — 카드 대여처럼 금액·시각이 정상이고 '어디서'만 다른 수법이 그렇다.",
    "규모 지름길: 이 시뮬레이터는 부정 결제를 정상 결제 위에 '추가'하고, 위장 조건에서는 부정 자리(vacant)에 손님 40가구를 더 붙인다. 그래서 '평소보다 바쁜 가맹점'이 "
    "부정의 지름길이 되고, 지도 모델(특히 부스팅)이 결제 건수를 가장 크게 쓴다(permutation_importance). 레드팀 위장 조건에서는 위장 자리 4곳이 모두 부정이라 "
    "결제 건수 하나만으로도 PR AUC 가 기존 운영 점수보다 높다(eval_only.conditions[*].primary.auc.n_tx). 부정 없는 바쁜 정상 자리(stress_normal_only)에서 "
    "지도 모델의 '확인 필요 수준' 문턱은 그 자리 일부를 표시한다 — 실데이터에서 손님이 많은 정상 가맹점이 검토 대기열에 오를 위험이다. "
    "ablation_volume_features(규모 특징 제외)·mixed_with_busy_normal(바쁜 정상 자리를 섞은 평가)이 이 영향을 따로 잰다. 다만 원값 건수 특징·IF 점수처럼 규모와 상관된 특징이 남아 있어 규모의 영향을 모두 지운 것은 아니다.",
    "학습 생성기와 평가 전용 수법이 같은 정상 한 달 시뮬레이터와 같은 장부 규칙(가구 잔액·1회 한도)을 공유한다. 실제로는 정상 분포·수법 모두 학습 데이터와 더 멀 수 있다.",
    "운영 문턱은 calib 달(생성기 데이터)의 음성으로 정했다. 평가 전용 조건의 정상 분포가 같은 시뮬레이터라 오탐률이 비슷하게 옮겨 가지만, 실데이터에서는 다시 정해야 한다.",
    "계열 단위 교차검증의 계열 경계는 Claude 가 정한 분류다. 다른 계열의 시나리오가 결제 행동상 비슷할 수 있어(같은 평가 전용 수법을 가장 가깝다고 적은 서로 다른 계열) 계열 밖 일반화를 다소 낙관적으로 볼 수 있다.",
    "PR AUC·정밀도는 유병률(한 달 판정 대상 약 110곳 중 1~4곳) 위의 값이다. 현실의 부정 가맹점 비율은 알 수 없다.",
    "하이퍼파라미터는 고정값이며 튜닝하지 않았다. 모델 파일은 저장소에 넣지 않는다(이 스크립트로 재현). 다만 사전 등록 증빙은 없다(preregistration) — "
    "스크립트와 첫 결과가 한 커밋에 들어갔고, HIGH_FPR 의 기준 수(정상 3,193건)는 평가 전용 기본 조건의 음성 수에서 왔다.",
    "하이브리드의 '지도 표시'는 규칙 이유가 없는 가게다(기존 등급 정상·참고). 이유 있는 '확인 필요' 뒤에 두고, 가림 기여도 상위 특징을 이유로 붙이지만 "
    "그 이유는 모델의 국소 설명이지 규칙 위반의 증거가 아니다. 하이브리드의 정지 권고 수는 구조상 기존과 같다(결과가 아님).",
    "계열 단위 교차검증의 합산 PR AUC 는 서로 다른 8개 모델의 점수를 모아 잰 값이고, 그 95% CI 는 달 단위 부트스트랩이라 계열 간 변동을 담지 않는다 — "
    "계열별 값의 범위·t-구간은 lofo.family_summary.",
]


def headline(result: dict) -> dict:
    """요약 — 모두 위 표에서 다시 꺼낸 값(새 계산 없음)."""
    pm = result["primary_model"]
    lp = result["lofo"]["pooled"]
    h = {"primary_model": pm,
         "lofo_pooled": {k: {"roc": lp["auc"][k]["roc"], "roc_ci": lp["auc"][k]["roc_ci"], "ap": lp["auc"][k]["ap"], "ap_ci": lp["auc"][k]["ap_ci"]}
                         for k in ("level_score", "rule", "anomaly_pct", "sup_lr", "sup_hgb", "hyb_lr", "hyb_hgb")},
         "lofo_ap_random_baseline": lp["ap_random_baseline"],
         "lofo_review_recall": {o: [lp["operating_points"][o]["tp"], lp["operating_points"][o]["tp"] + lp["operating_points"][o]["fn"],
                                    lp["operating_points"][o]["fp"]]
                                for o in ("op_existing_review", f"op_sup_{pm}_high", f"op_sup_{pm}_review", f"op_hyb_{pm}_review_high", f"op_hyb_{pm}_review")},
         "eval_only": {}}
    for c in result["eval_only"]["conditions"]:
        e = c["primary"]
        h["eval_only"][c["id"]] = {
            "population": e["population"], "pos": e["pos"], "neg": e["neg"],
            "auc": {k: {"roc": e["auc"][k]["roc"], "roc_ci": e["auc"][k]["roc_ci"], "ap": e["auc"][k]["ap"], "ap_ci": e["auc"][k]["ap_ci"],
                        "delta_ap_ci": e["auc"][k].get("delta_ap_ci")}
                    for k in ("level_score", f"sup_{pm}", f"hyb_{pm}", "sup_lr", "sup_hgb")},
            "per_pattern_review": {o: e["operating_points"][o]["per_pattern_recall"]
                                   for o in ("op_existing_review", f"op_sup_{pm}_high", f"op_sup_{pm}_review", f"op_hyb_{pm}_review_high", f"op_hyb_{pm}_review")},
            "normal_fp": {o: e["operating_points"][o]["fp"] for o in ("op_existing_suspend", "op_existing_review", f"op_sup_{pm}_high",
                                                                       f"op_sup_{pm}_review", f"op_hyb_{pm}_review_high", f"op_hyb_{pm}_review")},
            "reference_check_all_same": c["reference_check"].get("all_same")}
    nf = result["normal_fpr"]["ops"]
    h["normal_fpr_base"] = {o: [nf[o]["fp"], nf[o]["neg"]] for o in nf}
    nv = result.get("ablation_volume_features") or {}
    if nv:
        h["no_volume"] = {"lofo_pooled": {k: {"roc": v["roc"], "ap": v["ap"], "ap_ci": v["ap_ci"]} for k, v in nv["lofo"]["pooled_auc"].items()},
                          "eval_only": {cid: {"auc": {k: {"roc": c["auc"][k]["roc"], "ap": c["auc"][k]["ap"], "ap_ci": c["auc"][k]["ap_ci"]}
                                                      for k in (f"sup_{pm}", f"hyb_{pm}")},
                                              "per_pattern_review": {o: c["ops"][o]["per_pattern_recall"]
                                                                     for o in (f"op_sup_{pm}_high", f"op_sup_{pm}_review", f"op_hyb_{pm}_review")},
                                              "normal_fp": {o: c["ops"][o]["fp"] for o in (f"op_sup_{pm}_high", f"op_sup_{pm}_review", f"op_hyb_{pm}_review")}}
                                        for cid, c in nv["conditions"].items()}}
    st = result.get("stress_normal_only") or {}
    if st:
        h["stress_busy_vacant"] = {v: {o: st[v]["stress_busy_vacant"]["ops"][o]["by_role"]
                                       for o in ("op_existing_review", f"op_sup_{pm}_high", f"op_sup_{pm}_review")}
                                   for v in ("full_features", "no_volume_features")}
    mx = result.get("mixed_with_busy_normal", {}).get("conditions", {})
    h["mixed_with_busy_normal"] = {cid: {k: {"roc": c["auc"][k]["roc"], "ap": c["auc"][k]["ap"], "ap_ci": c["auc"][k]["ap_ci"]}
                                         for k in ("level_score", f"sup_{pm}", f"hyb_{pm}", f"nv_sup_{pm}", f"nv_hyb_{pm}", "n_tx")}
                                   for cid, c in mx.items()}
    h["volume_only_auc"] = {c["id"]: {"roc": c["primary"]["auc"]["n_tx"]["roc"], "ap": c["primary"]["auc"]["n_tx"]["ap"]}
                            for c in result["eval_only"]["conditions"]}
    fs = result["lofo"].get("family_summary") or {}
    h["lofo_family"] = {k: fs[k]["ap"] for k in ("level_score", f"sup_{pm}", f"hyb_{pm}") if k in fs}
    h["supervised_only"] = {c["id"]: {k: c["primary"]["supervised_only"][k] for k in ("n", "by_group", "vacant_busy_normal", "fraud_by_role",
                                                                                       "existing_level", "existing_evidence_max", "top_reason")
                                      if k in c["primary"]["supervised_only"]}
                            for c in result["eval_only"]["conditions"]}
    comb = (result.get("ablation_closest_holdout") or {}).get("combined") or {}
    if comb:
        h["leak_combined"] = {
            name: {"n_excluded": v["n_excluded"], "features": v["features"],
                   "per_pattern_review": {cid: {o: c["per_pattern_recall"][o] for o in (f"op_sup_{pm}_high", f"op_sup_{pm}_review", f"op_hyb_{pm}_review")}
                                          for cid, c in v["conditions"].items()},
                   "per_pattern_sup_ap": {cid: {P: c["per_pattern_auc"][P][f"sup_{pm}"]["ap"] for P in c["per_pattern_auc"]}
                                          for cid, c in v["conditions"].items()},
                   "normal_fp": {cid: c["normal_fp"] for cid, c in v["conditions"].items()}}
            for name, v in comb["variants"].items() if not v.get("skipped")}
        h["leak_random_controls"] = {name: {"n_draws": v["n_draws"], "n_excluded": v["n_excluded"], "features": v["features"],
                                            "summary": v["summary"]} for name, v in comb["random_controls"].items() if v.get("n_draws")}
    px = result.get("proximity_check") or {}
    if px:
        h["proximity"] = {k: px[k] for k in ("auto_near_r1", "self_reported_r1", "auto_near_r1_not_self_reported",
                                             "self_reported_r1_not_auto_near", "nearest_matches_self_report", "n_generators")}
        h["proximity"]["near_by_holdout_counts"] = {P: len(v) for P, v in px["near_by_holdout"].items()}
    return h


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="LLM 생성기 데이터로 지도 모델 학습·평가 (API 호출 없음, 합성 데이터 기준)")
    ap.add_argument("--seeds", type=int, default=12, help="생성기마다 시드 수 (위장 없음/있음 각각)")
    ap.add_argument("--calib-seeds", type=int, default=2, help="그중 문턱 보정 전용(학습 제외) 시드 수")
    ap.add_argument("--eval-seeds", type=int, default=30)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--lofo-bootstrap", type=int, default=None, help="계열 단위 교차검증의 부트스트랩 수(기본 = --bootstrap)")
    ap.add_argument("--intensities", default="1.0,0.5", help="시드 순서로 번갈아 쓸 주입 강도")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    ap.add_argument("--generators", default=None, help="쉼표로 구분한 생성기 id (기본: 통과한 전부)")
    ap.add_argument("--no-ablation", action="store_true")
    ap.add_argument("--perm-repeats", type=int, default=5)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--fig", default=str(FIG_DIR), help="그림 폴더 (none 이면 그리지 않음)")
    ap.add_argument("--cache", default=None, help="가맹점-월 행 캐시(pickle) — 저장소 밖 경로 권장")
    ap.add_argument("--random-controls", type=int, default=5, help="결합 누수 점검의 무작위 대조 횟수")
    a = ap.parse_args(argv)
    r = run(n_seeds=a.seeds, n_calib=a.calib_seeds, eval_seeds=a.eval_seeds, n_boot=a.bootstrap, jobs=a.jobs, out=Path(a.out),
            fig_dir=None if a.fig == "none" else Path(a.fig), generators=a.generators.split(",") if a.generators else None,
            intensities=[float(x) for x in a.intensities.split(",")], do_ablation=not a.no_ablation, perm_repeats=a.perm_repeats,
            lofo_boot=a.lofo_bootstrap, cache=Path(a.cache) if a.cache else None, n_random=a.random_controls)
    h = r["headline"]
    pm = r["primary_model"]
    print(f"{r['seconds']}초 → {a.out} · 주 모델 {pm}")
    for k, v in h["lofo_pooled"].items():
        print(f"  LOFO {k}: ROC {v['roc']} {v['roc_ci']} · PR {v['ap']} {v['ap_ci']}")
    for cid, e in h["eval_only"].items():
        print(f"  [{cid}] " + " · ".join(f"{k} ROC {v['roc']} PR {v['ap']}" for k, v in e["auc"].items()))
        print(f"      검토 재현율: {e['per_pattern_review']}")
        print(f"      정상 오탐: {e['normal_fp']} · 기준 재현 {e['reference_check_all_same']}")


if __name__ == "__main__":
    main()
