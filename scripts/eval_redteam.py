"""블라인드 레드팀 라운드 1 평가 — 특징을 보지 않은 별도 작성자의 새 부정 패턴(scripts/redteam_sim.py)에 탐지기를 **그대로** 돌린다.

docs/ai/평가_설계.md 5절. 탐지기(app/fraud.py detect)는 바꾸지 않는다(운영 설정 · 아동 수 사용).
모집단은 B(전체 120곳, 판정 보류 = 예측 '정상')를 기본으로 하고 A(판정 대상)도 함께 둔다 —
레드팀이 결제를 MIN_TX 미만으로 흩는 수법을 내면 보류가 곧 놓침이기 때문이다.

  .venv/bin/python scripts/eval_redteam.py [--seeds 30] [--bootstrap 1000] [--sim scripts/redteam_sim.py]
                                           [--postmortem docs/ai/redteam_postmortem.md] [--out docs/ai/redteam.json]
                                           [--fig docs/ai/fig/redteam.png|none] [--no-reference]
  .venv/bin/python scripts/eval_redteam.py --attach-postmortem    # 지표를 다시 계산하지 않고 사후 분석만 JSON 에 옮김
  .venv/bin/python scripts/eval_redteam.py --plot-only            # 지표를 다시 계산하지 않고 JSON 에서 그림만 다시 그림

JSON 에 넣는 것: 패턴 설명·작성자 선언·참고 파일·작성 보고(REPORT) 인용, 눈가림 순서의 git 증거(선커밋·파일 동일·
탐지기 불변 — AST 비교), 평가자 장부 점검과 작성자 selfcheck 결과, 조건별(기본·위장 100%·위장 50%) 혼동행렬·ROC/PR AUC·
패턴별 재현율·등급 분포·진단(어느 이유가 몇 번 나왔나), 같은 조건의 기존 3종 대비 지표, 사후 분석.

표기: "블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음 · 합성 데이터 기준".
결과를 본 뒤 탐지기를 고치면 그것은 라운드 2 이며, 이 파일의 라운드 1 결과는 그대로 둔다.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import ai_metrics_common as C  # noqa: E402
from app import fraud  # noqa: E402

NOTE = "블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음 · 합성 데이터 기준 — 실제 부정사용 탐지 성능이 아님"
PROMPT_PATH = ROOT / "docs" / "ai" / "redteam_prompt.md"  # 레드팀 작성자(별도 AI 세션)에게 보낸 지시문 — 저장해 둔 전송본 그대로

# 평가자(탐지기 담당)의 '변형' 판정 — 설계 5.2·부록 A.5. 라운드 1 평가 **전에** 했어야 할 판정을 검토 지적 뒤 결과를 본 상태에서 적었다.
# 그래서 머리기사는 경계 사례를 넣은 집계와 뺀 집계를 함께 쓴다. exposed_axis: 이 수법이 쓰는 행동 축이 부록 A(작성자에게 준 유일한 설계 문서)의
# 기존 수법·주의 사례 설명에 이미 드러나 있었나 — 드러난 축은 탐지기를 만든 쪽의 가정과 겹칠 수 있어 출제자 분리의 효과가 작다.
ADJUDICATION = {
    "decided_by": "평가자(탐지기 담당) — 레드팀 작성자 아님",
    "decided_when": "라운드 1 결과를 본 뒤(사전 판정이 빠졌던 것을 검토에서 지적받아 추가) — 판정이 결과의 영향을 받았을 수 있음",
    "rule": "설계 5.2·부록 A.5: 기존 3종의 시각·금액만 바꾼 같은 수법은 '변형'으로 따로 센다",
    "patterns": {
        "card_custody": {"verdict": "새 수법", "exposed_axis": None,
                         "reason": "하루 1건·매일 같은 시각·같은 금액으로 한 달에 걸쳐 나눠 쓴다 — 몇 분 사이 연속(카드깡·쪼개기)이나 월말 일괄과 행동이 다르다. "
                                   "'규칙성' 축은 부록 A 어디에도 없다"},
        "card_lending": {"verdict": "새 수법", "exposed_axis": None,
                         "reason": "금액·시각은 정상이고 결제 장소(평소 동네 밖)만 다르다. 부록 A.1 은 가맹점의 동네(hood) 필드를 알려 주었지만 동네 이탈을 수법·주의 사례로 설명하지 않았다"},
        "night_adult_proxy": {"verdict": "새 수법", "exposed_axis": "심야",
                              "reason": "여러 가구 카드가 밤마다 흩어져 성인 장바구니 금액으로 결제 — 기존 3종과 행동이 다르다. 다만 '심야' 축은 부록 A 의 정상 주의 사례"
                                        "(24시 편의점 — 심야 소액 결제가 많음)와 A.1 공식 근거(심야 4.4%)에 드러나 있었다"},
        "overbilling": {"verdict": "경계(변형 가능)", "exposed_axis": "한도 금액",
                        "reason": "방문 1회 = 결제 1건·식사 시간대·정상 간격이라 행동은 기존 3종과 다르지만, 금액 축(한도액 9,000원, 가끔 8,500원)이 A.5 카드깡·쪼개기 설명의 "
                                  "'한도 금액'·'8,000~8,900원 변형'과 겹친다. 작성자도 REPORT 에 변형으로 볼 여지를 밝혔다 — 새 수법 수에서 뺀 집계를 함께 낸다"},
    },
}
BORDERLINE = {k for k, v in ADJUDICATION["patterns"].items() if v["verdict"] != "새 수법"}

CONDITIONS = [
    ("redteam_base", {"camouflage": False, "intensity": 1.0}),
    ("redteam_camo_100", {"camouflage": True, "intensity": 1.0}),
    ("redteam_camo_50", {"camouflage": True, "intensity": 0.5}),
]


def load_redteam(path: Path):
    spec = importlib.util.spec_from_file_location("redteam_sim", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    for name in ("AUTHOR", "DECLARATION", "CONSULTED_FILES", "REDTEAM_PATTERNS", "simulate_month_redteam"):
        if not hasattr(mod, name):
            raise AttributeError(f"{path} 에 {name} 이 없다 — 부록 A.4 인터페이스를 따르지 않음")
    return mod


def pattern_commit(path: Path) -> dict:
    """패턴 파일을 담은 커밋(레드팀 작성자가 먼저 커밋한 것). 원격 브랜치가 있으면 그 머리, 없으면 이 저장소의 마지막 커밋."""
    info = {"branch": None, "commit": None, "note": None}
    for ref in ("origin/claude/redteam-blind-r1", "claude/redteam-blind-r1"):
        try:
            sha = subprocess.check_output(["git", "rev-parse", ref], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
            tracked = subprocess.check_output(["git", "ls-tree", "--name-only", ref, str(path.relative_to(ROOT))], cwd=ROOT, text=True).strip()
            if tracked:
                info.update(branch=ref, commit=sha, note="레드팀 작성자가 별도 세션에서 먼저 커밋·푸시한 브랜치의 머리")
                return info
        except Exception:  # noqa: BLE001
            continue
    try:
        sha = subprocess.check_output(["git", "log", "-1", "--format=%H", "--", str(path.relative_to(ROOT))], cwd=ROOT, text=True).strip()
        info.update(commit=sha or None, note="이 저장소에서 패턴 파일을 마지막으로 바꾼 커밋" if sha else "아직 커밋되지 않음(작업 트리)")
    except Exception:  # noqa: BLE001
        info["note"] = "git 정보를 읽지 못함"
    return info


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()


def blind_evidence(sim_path: Path, commit: Optional[str], evaluated_at: Optional[str] = None) -> dict:
    """눈가림 순서를 git 으로 확인할 수 있는 만큼 확인한다: 패턴 파일이 선커밋과 바이트 단위로 같은가,
    그 커밋이 패턴 파일 하나만 바꿨는가, 커밋 시각이 이 평가보다 앞서는가, 탐지기 코드가 그 커밋 이후 바뀌지 않았는가."""
    out: dict = {"pattern_sha256": hashlib.sha256(sim_path.read_bytes()).hexdigest()}
    if not commit:
        out["note"] = "패턴 커밋을 찾지 못해 git 확인을 건너뜀"
        return out
    rel = str(sim_path.relative_to(ROOT)) if sim_path.is_relative_to(ROOT) else None
    try:
        committed = subprocess.check_output(["git", "show", f"{commit}:{rel}"], cwd=ROOT, stderr=subprocess.DEVNULL) if rel else b""
        out["pattern_file_identical_to_commit"] = committed == sim_path.read_bytes()
        files = [f for f in _git("show", "--name-only", "--format=", commit).splitlines() if f]
        out["commit_files"] = files
        out["commit_only_touches_pattern_file"] = files == [rel]
        out["commit_time"] = _git("show", "-s", "--format=%cI", commit)
        out["commit_subject"] = _git("show", "-s", "--format=%s", commit)
        out["commit_trailers"] = [x for x in _git("show", "-s", "--format=%b", commit).splitlines() if x.startswith(("Co-Authored-By", "Claude-Session"))]
        out["commit_parent"] = _git("rev-parse", "--short", f"{commit}^")
        if evaluated_at:
            out["commit_before_evaluation"] = datetime.fromisoformat(out["commit_time"]) < datetime.fromisoformat(evaluated_at)
        out["detector_diff_vs_pattern_commit"] = detector_diff(_git("show", f"{commit}:app/fraud.py"))
    except Exception as e:  # noqa: BLE001
        out["note"] = f"git 확인 실패: {e}"
    return out


SIM_ONLY_NAMES = {"simulate_month", "DEFAULT_PROFILE", "PROFILES", "PROFILES['official-2026']", "simulated_merchants"}


def _top_level(src: str) -> dict:
    out = {}
    for node in ast.parse(src).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
            name = ast.unparse(tgt)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            name = "import:" + ast.unparse(node)
        else:
            continue
        out[name] = ast.dump(node, include_attributes=False)
    return out


def detector_diff(old_src: str) -> dict:
    """패턴 커밋 시점의 app/fraud.py 와 지금 것을 최상위 정의 단위로 비교한다(AST, 주석·공백 무시).
    시뮬레이션 쪽(simulate_month·프로필) 말고 바뀐 정의가 있으면 탐지기가 바뀐 것이다."""
    new_src = (ROOT / "app" / "fraud.py").read_text(encoding="utf-8")
    a, b = _top_level(old_src), _top_level(new_src)
    changed = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    det = [k for k in changed if k not in SIM_ONLY_NAMES]
    return {"changed_top_level": changed, "detector_changed": bool(det), "detector_names_changed": det,
            "note": "simulate_month·DEFAULT_PROFILE·PROFILES 는 시뮬레이션(정상 한 달) 쪽이라 탐지기 변경으로 세지 않는다"}


def window(window_end: int):
    today = datetime.fromtimestamp(window_end, fraud.KST).replace(hour=0, minute=0, second=0, microsecond=0)
    start = int((today - timedelta(days=30)).timestamp())
    return start, start + 30 * 86400


def ledger_violations(sim: fraud.Simulation, positives: set) -> list:
    """평가자가 따로 하는 장부 규칙 점검(레드팀의 --selfcheck 와 독립). 탐지기를 부르지 않는다."""
    errs = []
    start, close = window(C.END)
    shop_ids = {m["shop_id"] for m in sim.merchants}
    edge = {s for s, r in sim.truth.items() if r in fraud.BENIGN_EDGE}
    seen, spent = set(), defaultdict(int)
    for p in sim.payments:
        if p.tx in seen:
            errs.append(f"tx 중복 {p.tx}")
        seen.add(p.tx)
        spent[p.beneficiary] += p.amount
        if not (1000 <= p.amount <= C.LIMIT):
            errs.append(f"금액 {p.tx} {p.amount}")
        if p.shop_id not in shop_ids:
            errs.append(f"가맹점 목록 밖 {p.tx}")
        if not (start <= p.ts < close):
            errs.append(f"창 밖 {p.tx}")
        if p.source != "simulated" or p.beneficiary not in sim.children:
            errs.append(f"source·주소 {p.tx}")
        if p.tx in sim.fraud_txs:
            if sim.truth.get(p.shop_id) != sim.fraud_txs[p.tx] or sim.fraud_txs[p.tx] not in positives:
                errs.append(f"truth 불일치 {p.tx}")
            if p.shop_id in edge:
                errs.append(f"BENIGN_EDGE 침범 {p.tx}")
    for addr, k in sim.children.items():
        if spent[addr] > k * C.MONTHLY:
            errs.append(f"월 지원금 초과 {addr}")
    if set(sim.fraud_txs) - seen:
        errs.append("fraud_txs 에 없는 결제")
    return errs


def diagnostics(months: list, positives: set, order: list) -> dict:
    """패턴별로 탐지기가 무엇을 보았나 — 등급 분포, 이유(특징)로 나온 횟수, 순위, outlier 비율, 결제 수. 사후 분석의 재료(계산값)."""
    per: dict = {pat: {"levels": Counter(), "reasons": Counter(), "ranks": [], "n_scored_month": [], "outlier": 0, "n": 0,
                       "n_tx": [], "unscored": 0, "households": [], "hh_share_here": []} for pat in order}
    for _seed, sim, report in months:
        rows = {r["shop_id"]: r for r in report["rows"]}
        hh = defaultdict(set)
        spend_total: dict = defaultdict(int)
        spend_at: dict = defaultdict(int)
        for p in sim.payments:
            spend_total[p.beneficiary] += p.amount
            spend_at[(p.shop_id, p.beneficiary)] += p.amount
            if p.tx in sim.fraud_txs:
                hh[p.shop_id].add(p.beneficiary)
        for shop, role in sim.truth.items():
            if role not in positives:
                continue
            d = per[role]
            d["n"] += 1
            d["households"].append(len(hh[shop]))
            d["hh_share_here"] += [spend_at[(shop, b)] / spend_total[b] for b in hh[shop] if spend_total[b]]
            r = rows.get(shop)
            if r is None:
                d["unscored"] += 1
                d["levels"]["판정 보류"] += 1
                d["n_tx"].append(sum(1 for p in sim.payments if p.shop_id == shop))
                continue
            d["levels"][r["level"]] += 1
            d["outlier"] += int(r["outlier"])
            d["ranks"].append(r["rank"])
            d["n_scored_month"].append(len(rows))
            d["n_tx"].append(r["features"]["n_tx"])
            for x in r["reasons"]:
                d["reasons"][x["feature"]] += 1
    out = {}
    for pat, d in per.items():
        out[pat] = {"n": d["n"], "levels": dict(d["levels"]), "outlier": [d["outlier"], d["n"]], "unscored": d["unscored"],
                    "reasons_fired": dict(d["reasons"].most_common()),
                    "reason_labels": {k: fraud.FEATURES[k][0] for k in d["reasons"]},
                    "rank_median": statistics.median(d["ranks"]) if d["ranks"] else None,
                    "rank_worst": max(d["ranks"]) if d["ranks"] else None,
                    "n_scored_per_month_median": statistics.median(d["n_scored_month"]) if d["n_scored_month"] else None,
                    "n_tx_median": statistics.median(d["n_tx"]) if d["n_tx"] else None,
                    "fraud_households_median": statistics.median(d["households"]) if d["households"] else None,
                    "household_share_here": {"median": round(statistics.median(d["hh_share_here"]), 4) if d["hh_share_here"] else None,
                                             "max": round(max(d["hh_share_here"]), 4) if d["hh_share_here"] else None,
                                             "note": "부정에 쓰인 가구의 한 달 결제 중 이 가맹점 비중 — 집중도 특징(70% 선)과 비교용"}}
    return out


def headline(cond: dict, patterns: list) -> dict:
    """덱·Q&A 용 요약 — 모두 conditions 의 값에서 다시 꺼낸 것(새 계산 없음)."""
    v, s = cond["operating_points"]["review"], cond["operating_points"]["suspend"]
    rev = {p: v["per_pattern_recall"][p] for p in patterns}
    sus = {p: s["per_pattern_recall"][p] for p in patterns}
    strict = [p for p in patterns if p not in BORDERLINE]
    caught = [p for p in patterns if rev[p][0] > 0]
    axes = {p: (ADJUDICATION["patterns"].get(p) or {}).get("exposed_axis") for p in patterns}
    sc = cond.get("population_scored") or {}

    def dec(src: dict) -> dict:
        a = src.get("auc") or {}
        return {k: {"roc": (a.get(k) or {}).get("roc"), "roc_ci": (a.get(k) or {}).get("roc_ci"), "ap": (a.get(k) or {}).get("ap"),
                    "ap_ci": (a.get(k) or {}).get("ap_ci")} for k in ("level", "anomaly_pct", "rule")}
    extra = {
        "patterns_reviewed_any_excl_borderline": sum(1 for p in strict if rev[p][0] > 0), "n_patterns_excl_borderline": len(strict),
        "borderline": sorted(BORDERLINE & set(patterns)),
        "caught_patterns": caught, "caught_exposed_axes": {p: axes[p] for p in caught},
        "missed_unexposed": [p for p in patterns if rev[p][0] == 0 and not axes[p]],
        "auc_population_all": dec(cond), "auc_population_scored": dec(sc),
        "ap_random_baseline_scored": sc.get("ap_random_baseline"), "n_scored": (sc.get("scored") or {}).get("n"),
        "review_scored": {k: (sc.get("operating_points") or {}).get("review", {}).get(k) for k in ("tp", "fp", "fn", "tn", "precision", "recall", "f1")},
        "suspend_scored": {k: (sc.get("operating_points") or {}).get("suspend", {}).get(k) for k in ("tp", "fp", "fn", "tn", "precision", "recall", "f1")},
    }
    return {**extra,
        "review_recall": [v["tp"], v["tp"] + v["fn"]], "suspend_recall": [s["tp"], s["tp"] + s["fn"]],
        "per_pattern_review": rev, "per_pattern_suspend": sus,
        "patterns_reviewed_any": sum(1 for p in patterns if rev[p][0] > 0),
        "patterns_reviewed_majority": sum(1 for p in patterns if rev[p][1] and rev[p][0] * 2 >= rev[p][1]),
        "n_patterns": len(patterns),
        "false_suspend": s["fp"], "false_review": v["fp"], "negatives": s["fp"] + s["tn"],
        "level_roc": cond["auc"]["level"]["roc"], "level_roc_ci": cond["auc"]["level"]["roc_ci"],
        "level_ap": cond["auc"]["level"]["ap"], "level_ap_ci": cond["auc"]["level"]["ap_ci"],
        "anomaly_roc": cond["auc"]["anomaly_pct"]["roc"], "anomaly_ap": cond["auc"]["anomaly_pct"]["ap"],
        "ap_random_baseline": cond["ap_random_baseline"],
    }


def short_name(desc: str, key: str) -> str:
    return desc.split(" — ")[0].strip() if " — " in desc else key



def plot(result: dict, fig_path: Path) -> None:
    plt = C.plot_setup()
    P = C.PALETTE
    import numpy as np
    conds = result["conditions"]
    patterns = list(result["patterns"]) + list(result.get("variants", {}))
    import textwrap
    names = [textwrap.fill(result["pattern_short_names"].get(p, p), 6) for p in patterns] + ["전체"]
    labels = [c["label"] for c in conds]
    cols = [P["s1"], P["s2"], P["s3"]][: len(conds)]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.7), gridspec_kw={"width_ratios": [1.3, 1.3, 1]})
    for ax, op, title in zip(axes[:2], ("review", "suspend"), ("확인 필요 이상(검토 대기열)에 오른 비율", "정지 권고된 비율")):
        x = np.arange(len(patterns) + 1)
        w = 0.8 / len(conds)
        for i, (c, col, lab) in enumerate(zip(conds, cols, labels)):
            o = c["operating_points"][op]
            ks = [o["per_pattern_recall"][p] for p in patterns] + [[o["tp"], o["tp"] + o["fn"]]]
            vals = [k / max(1, n) for k, n in ks]
            cis = [o["per_pattern_recall_ci_exact"][p] for p in patterns] + [o["recall_ci_exact"]]
            pos = x + (i - (len(conds) - 1) / 2) * w
            ax.bar(pos, [v * 100 for v in vals], width=w * 0.92, color=col, linewidth=0, label=lab)
            ax.errorbar(pos, [v * 100 for v in vals], yerr=[[(v - ci[0]) * 100 for v, ci in zip(vals, cis)],
                                                             [(ci[1] - v) * 100 for v, ci in zip(vals, cis)]],
                        fmt="none", ecolor=P["ink2"], elinewidth=0.7, capsize=1.5)
            for p_, (k, n), ci in zip(pos, ks, cis):
                # 막대가 높으면 막대 안에 세로로, 낮거나 0 이면 오차 막대 위(상한 + 여백)에 가로로 — 오차 막대와 겹치지 않게
                if k / max(1, n) > 0.25:
                    ax.text(p_, 1.5, f"{k}/{n}", rotation=90, ha="center", va="bottom", fontsize=6.3, color=P["surface"])
                else:
                    ax.text(p_, ci[1] * 100 + 1.5, f"{k}/{n}", ha="center", va="bottom", fontsize=6.0, color=P["ink2"])
        ax.set_xticks(x)
        ax.set_xticklabels(names, fontsize=8.5)
        ax.set_ylim(0, 108)
        ax.set_ylabel("재현율 (%) · 오차 막대 = Clopper–Pearson 95%", fontsize=8.5)
        ax.set_title(title, fontsize=10)
        ax.grid(axis="x", visible=False)
    axes[0].legend(fontsize=8, loc="upper left", ncol=3)
    ax = axes[2]
    x = np.arange(len(conds))
    ref = {c["id"].replace("existing_", "redteam_"): c for c in result.get("reference_existing_patterns", {}).get("conditions", [])}
    for j, (key, lab, col) in enumerate((("roc", "ROC AUC", P["s1"]), ("ap", "PR AUC(AP)", P["s2"]))):
        vals = [c["auc"]["level"][key] for c in conds]
        cis = [c["auc"]["level"][f"{key}_ci"] or [v, v] for c, v in zip(conds, vals)]
        pos = x + (j - 0.5) * 0.36
        ax.bar(pos, vals, width=0.33, color=col, linewidth=0, label=f"레드팀 · {lab}")
        ax.errorbar(pos, vals, yerr=[[v - ci[0] for v, ci in zip(vals, cis)], [ci[1] - v for v, ci in zip(vals, cis)]], fmt="none",
                    ecolor=P["ink2"], elinewidth=0.8, capsize=2)
        for p_, v, ci in zip(pos, vals, cis):
            ax.text(p_, ci[1] + 0.015, f"{v:.2f}", ha="center", va="bottom", fontsize=8, color=P["ink2"])
        rv = [ref[c["id"]]["auc"]["level"][key] if c["id"] in ref else None for c in conds]
        if any(v is not None for v in rv):
            ax.scatter([p_ for p_, v in zip(pos, rv) if v is not None], [v for v in rv if v is not None], marker="_", s=180,
                       color=P["ink"], linewidth=2, zorder=5, label="기존 3종(순환 평가) · 같은 지표" if j == 0 else None)
    prev = conds[0]["ap_random_baseline"]
    ax.axhline(prev, color=P["muted"], linestyle=(0, (3, 3)), linewidth=1, label=f"무작위 AP = 유병률 {prev:.3f}")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_ylim(0, 1.3)
    ax.set_yticks([0, 0.2, 0.4, 0.6, 0.8, 1.0])
    ax.set_title("운영 점수(c)의 AUC · 오차 막대 = 시드-월 부트스트랩 95%", fontsize=10)
    ax.grid(axis="x", visible=False)
    ax.legend(fontsize=7.5, loc="upper right", ncol=1)
    fig.suptitle(f"{NOTE}\n모집단 B(전체 가맹점-월, 판정 보류 = 정상) · 한 달 4곳 양성 · 시드 {result['seeds']}개 · 탐지기 변경 없음", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_path, dpi=160)
    plt.close(fig)


def run(seeds: int = 30, n_boot: int = 1000, sim_path: Optional[Path] = None, postmortem: Optional[Path] = None,
        out: Optional[Path] = None, fig: Union[Path, bool, None] = None, reference: bool = True) -> dict:
    t0 = time.time()
    evaluated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sim_path = sim_path or ROOT / "scripts" / "redteam_sim.py"
    rt = load_redteam(sim_path)
    patterns = dict(rt.REDTEAM_PATTERNS)
    variants = dict(getattr(rt, "REDTEAM_VARIANTS", {}) or {})
    positives = set(patterns) | set(variants)
    if not (3 <= len(patterns) <= 4):
        print(f"경고: 새 패턴 수가 {len(patterns)} (규약은 3~4종)", file=sys.stderr)
    overlap = positives & set(fraud.FRAUD_PATTERNS)
    if overlap:
        raise ValueError(f"기존 FRAUD_PATTERNS 이름을 재사용함: {sorted(overlap)}")
    seed_list = list(range(1, seeds + 1))
    order = list(patterns) + list(variants)

    conditions = []
    for cid, params in CONDITIONS:
        def sim_fn(seed, params=params):
            return rt.simulate_month_redteam(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, **params)
        m_all, months = C.evaluate_condition(sim_fn, seed_list, positives, "all", n_boot, 0, order)
        m_scored = C.condition_metrics(months, positives, "scored", n_boot, 0, order)
        injected = [sum(1 for p in sim.payments if p.tx in sim.fraud_txs) for _, sim, _ in months]
        shops = [sum(1 for r in sim.truth.values() if r in positives) for _, sim, _ in months]
        violations = {seed: ledger_violations(sim, positives) for seed, sim, _ in months}
        sc_errors = {}
        if hasattr(rt, "selfcheck"):  # 레드팀 작성자의 자가 점검도 같은 설정(창 끝 = 평가의 END)으로 돌린다
            for seed in seed_list:
                with contextlib.redirect_stdout(io.StringIO()):
                    errs = rt.selfcheck(seed, params["camouflage"], max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY,
                                        window_end=C.END, intensity=params["intensity"])
                if errs:
                    sc_errors[seed] = errs[:5]
        label = {"redteam_base": "기본", "redteam_camo_100": "위장 100%", "redteam_camo_50": "위장 50%"}[cid]
        cond = {"id": cid, "label": label, "params": {**params, "children": True, "detector": "변경 없음"},
                "injected_tx_per_month": {"mean": round(sum(injected) / len(injected), 1), "min": min(injected), "max": max(injected)},
                "pattern_merchants_per_month": {"mean": round(sum(shops) / len(shops), 2), "min": min(shops), "max": max(shops)},
                "ledger_check": {"by": "평가자(scripts/eval_redteam.py ledger_violations) — 레드팀 selfcheck 와 독립",
                                 "months_with_violations": sum(1 for v in violations.values() if v),
                                 "examples": {str(k): v[:3] for k, v in violations.items() if v}},
                "author_selfcheck": {"months_failed": len(sc_errors), "examples": {str(k): v for k, v in sc_errors.items()}}
                if hasattr(rt, "selfcheck") else None,
                **m_all, "population_scored": m_scored, "diagnostics": diagnostics(months, positives, order)}
        cond["headline"] = headline(cond, order)
        conditions.append(cond)

    pc = pattern_commit(sim_path)
    declaration_expected = "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성"
    result = {
        "note": NOTE,
        "generated": date.today().isoformat(), "evaluated_at": evaluated_at, "seeds": seeds,
        "source": C.source_fingerprint(["app/fraud.py", "scripts/eval_redteam.py", "scripts/ai_metrics_common.py", "scripts/redteam_sim.py"]),
        "git": {"detector_head": C.git_head(), "detector_worktree_dirty": C.git_dirty(),
                "pattern_file": str(sim_path.relative_to(ROOT)) if sim_path.is_relative_to(ROOT) else str(sim_path),
                "pattern_commit": pc},
        "blind_protocol": {
            "label": "블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음",
            "separate_author": True,
            "author": rt.AUTHOR,
            "declaration": rt.DECLARATION,
            "declaration_expected": declaration_expected,
            "declaration_matches": rt.DECLARATION.strip() == declaration_expected,
            "consulted_files": list(rt.CONSULTED_FILES),
            "author_report": getattr(rt, "REPORT", ""),
            "given_to_author": ("과제 지시문 docs/ai/redteam_prompt.md(전송본 그대로) — 부록 A 전문 + 눈가림 규칙 + README 제도 설명·출처.md D-F07·D-F08 허용 + "
                                "정상 한 달을 받는 _normal_month 도우미 코드 + 결제 건수 힌트('패턴 1곳당 대략 10~60건 정도가 자연스럽고')"),
            "prompt_file": str(PROMPT_PATH.relative_to(ROOT)),
            "prompt_sha256": hashlib.sha256(PROMPT_PATH.read_bytes()).hexdigest() if PROMPT_PATH.exists() else None,
            "prompt_caveats": [
                "결제 건수 힌트('패턴 1곳당 대략 10~60건')는 부록 A 밖의 안내다. 탐지기의 판정 문턱(한 달 8건 미만 보류)을 아는 쪽이 쓴 문장이라, "
                "결제를 문턱 아래로 흩어 판정 보류를 만드는 회피를 쓰지 않게 이끌었을 수 있다 — 실제로 레드팀 가맹점은 모두 판정 대상이었다(보류 양성 0)",
                "작성자는 사람이 아니라 같은 계열 모델(Claude)의 별도 세션이고, 금지 파일이 들어 있는 전체 체크아웃 위에서 선언으로만 눈가림을 지켰다 — "
                "같은 계열 모델이라 탐지기 작성자와 '상식'이 겹칠 수 있어 출제자 분리 효과의 하한으로 읽는다",
                "다음 라운드는 건수 힌트 없이, 사람 외부인에게 맡긴다",
            ],
            "withheld_from_author": "app/fraud.py 소스(FEATURES·merchant_features·detect·_excess_z·_robust_z), ARCHITECTURE.md AI 절, 덱 8·B15~B17, docs/fraud_eval.json·exp_children.json, 평가_설계.md 2·3절, tests/test_fraud.py",
            "order": "레드팀이 패턴 코드를 별도 세션에서 작성·선언·커밋(pattern_commit) → 탐지기 담당이 이 스크립트로 탐지기를 그대로 실행 → 결과를 본 뒤에야 패턴 코드를 읽고 postmortem 작성",
            "enforcement": "눈가림은 코드로 강제할 수 없어 선언과 순서로 지킨다(설계 5.1). 아래 git_evidence 는 git 으로 확인할 수 있는 부분(선커밋·파일 동일·탐지기 불변)만 확인한다 — 작성자가 무엇을 읽었는지는 작성자의 선언(consulted_files·author_report)에 기댄다",
            "git_evidence": blind_evidence(sim_path, pc.get("commit"), evaluated_at),
            "detector_modified_after_results": False,
            "round": 1,
        },
        "patterns": patterns, "variants": variants, "n_patterns": len(patterns),
        "adjudication": ADJUDICATION,
        "pattern_short_names": {k: short_name(v, k) for k, v in {**patterns, **variants}.items()},
        "existing_patterns_for_overlap_check": dict(fraud.FRAUD_PATTERNS),
        "unit": "가맹점-월", "positives": "REDTEAM_PATTERNS (+ REDTEAM_VARIANTS)", "negatives": "BENIGN_EDGE + vacant + 그 밖의 정상 가맹점",
        "min_tx": fraud.MIN_TX, "population": {"default": "all", "alternatives": ["scored (population_scored)"],
                                              "note": "B(all) 는 '판정 보류된 양성을 놓침으로 센다'는 재현율 기준에서만 보수적이다. 보류 가맹점이 모두 음성이면(이번 라운드: 보류 양성 0) "
                                                      "최저 점수의 쉬운 음성이 더해져 ROC AUC 는 A(scored)보다 오른다 — 합성 조건(모집단 A)과 나란히 놓을 때는 population_scored 를 쓴다"},
        "scores": C.SCORES, "operating_points": C.OPERATING_POINTS, "ci": C.ci_spec(n_boot),
        "args": {"seeds": seeds, "bootstrap": n_boot, "sim": str(sim_path.relative_to(ROOT)) if sim_path.is_relative_to(ROOT) else str(sim_path)},
        "conditions": conditions,
        "headline": {c["id"]: c["headline"] for c in conditions},
    }

    if reference:  # 같은 조건에서 기존 3종(특징을 만든 팀이 심은 것)의 지표 — 순환 평가와의 대비용
        ref = []
        for cid, params in CONDITIONS:
            def sim_fn(seed, params=params):
                return fraud.simulate_month(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, **params)
            m, _ = C.evaluate_condition(sim_fn, seed_list, set(fraud.FRAUD_PATTERNS), "all", n_boot, 0, list(fraud.FRAUD_PATTERNS))
            ref.append({"id": cid.replace("redteam_", "existing_"), "params": {**params, "children": True}, **m,
                        "headline": headline(m, list(fraud.FRAUD_PATTERNS))})
        result["reference_existing_patterns"] = {
            "note": "대비용 — 특징을 만든 팀이 심은 기존 3종(순환 평가)에 같은 조건·같은 모집단 B 로 낸 지표. 블라인드가 아니다",
            "conditions": ref}

    pm_path = postmortem or ROOT / "docs" / "ai" / "redteam_postmortem.md"
    if pm_path.exists():
        result["postmortem"] = pm_path.read_text(encoding="utf-8").strip()
        result["postmortem_source"] = str(pm_path.relative_to(ROOT)) if pm_path.is_relative_to(ROOT) else str(pm_path)
    else:
        result["postmortem"] = ""
        result["postmortem_source"] = f"(없음 — 눈가림 해제 후 탐지기 담당이 {pm_path.name} 에 적으면 생성기가 옮긴다)"
    result["seconds"] = round(time.time() - t0, 1)

    out = out or ROOT / "docs" / "ai" / "redteam.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if fig is not False:
        plot(result, fig or ROOT / "docs" / "ai" / "fig" / "redteam.png")
    return result


def attach_postmortem(out: Path, pm_path: Path) -> dict:
    """지표는 그대로 두고 postmortem 필드만 채운다 — 사후 분석은 결과를 본 뒤에 쓰는 것이라 평가와 따로 붙인다."""
    result = json.loads(out.read_text(encoding="utf-8"))
    result["postmortem"] = pm_path.read_text(encoding="utf-8").strip()
    result["postmortem_source"] = str(pm_path.relative_to(ROOT)) if pm_path.is_relative_to(ROOT) else str(pm_path)
    result["postmortem_attached_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="블라인드 레드팀 라운드 1 평가 (탐지기 변경 없음)")
    p.add_argument("--seeds", type=int, default=30)
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--sim", default=str(ROOT / "scripts" / "redteam_sim.py"))
    p.add_argument("--postmortem", default=str(ROOT / "docs" / "ai" / "redteam_postmortem.md"))
    p.add_argument("--out", default=str(ROOT / "docs" / "ai" / "redteam.json"))
    p.add_argument("--fig", default=str(ROOT / "docs" / "ai" / "fig" / "redteam.png"), help="그림 경로 (none 이면 그리지 않음)")
    p.add_argument("--no-reference", action="store_true", help="기존 3종 대비 지표 생략")
    p.add_argument("--attach-postmortem", action="store_true",
                   help="평가를 다시 돌리지 않고 기존 --out JSON 에 --postmortem 파일 내용만 옮겨 넣는다(눈가림 해제 뒤 탐지기 담당이 쓴 사후 분석)")
    p.add_argument("--plot-only", action="store_true",
                   help="평가를 다시 돌리지 않고 기존 --out JSON 에서 그림(--fig)만 다시 그린다")
    a = p.parse_args(argv)
    if a.plot_only:
        plot(json.loads(Path(a.out).read_text(encoding="utf-8")), Path(a.fig))
        print(f"그림만 다시 그림 {a.out} → {a.fig}")
        return
    if a.attach_postmortem:
        attach_postmortem(Path(a.out), Path(a.postmortem))
        print(f"사후 분석 {a.postmortem} → {a.out}")
        return
    r = run(a.seeds, a.bootstrap, Path(a.sim), Path(a.postmortem), Path(a.out), False if a.fig == "none" else Path(a.fig),
            reference=not a.no_reference)
    print(f"{r['seconds']}초 → {a.out}, {a.fig}")
    ge = r["blind_protocol"]["git_evidence"]
    print(f"작성자 선언: {r['blind_protocol']['declaration']} (일치: {r['blind_protocol']['declaration_matches']}) · 패턴 커밋: {r['git']['pattern_commit']['commit']}"
          f" · 커밋과 동일: {ge.get('pattern_file_identical_to_commit')} · 탐지기 변경: {ge.get('detector_diff_vs_pattern_commit', {}).get('detector_changed')}")
    for c in r["conditions"]:
        s, v = c["operating_points"]["suspend"], c["operating_points"]["review"]
        print(f"  [{c['id']}] n={c['n']} pos={c['pos']} 보류={c['unscored']['n']}(양성 {c['unscored']['pos']}) · (c) ROC {c['auc']['level']['roc']} PR {c['auc']['level']['ap']}"
              f" · (a) ROC {c['auc']['anomaly_pct']['roc']} PR {c['auc']['anomaly_pct']['ap']}")
        print(f"      정지 권고 TP {s['tp']} FP {s['fp']} FN {s['fn']} TN {s['tn']} (재현율 {s['recall']}, 정밀도 {s['precision']}) · 검토 TP {v['tp']} FP {v['fp']} (재현율 {v['recall']})")
        print("      패턴별 검토/정지:", {k: f"{v['per_pattern_recall'][k][0]}/{s['per_pattern_recall'][k][0]}/{v['per_pattern_recall'][k][1]}" for k in v["per_pattern_recall"]},
              "· 부정 거래 비중", c["fraud_tx_share_by_pattern"])


if __name__ == "__main__":
    main()
