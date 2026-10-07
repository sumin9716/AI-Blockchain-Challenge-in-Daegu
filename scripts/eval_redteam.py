"""블라인드 레드팀 라운드 1 평가 — 특징을 보지 않은 별도 작성자의 새 부정 패턴(scripts/redteam_sim.py)에 탐지기를 **그대로** 돌린다.

docs/ai/평가_설계.md 5절. 탐지기(app/fraud.py detect)는 바꾸지 않는다(운영 설정 · 아동 수 사용).
모집단은 B(전체 120곳, 판정 보류 = 예측 '정상')를 기본으로 하고 A(판정 대상)도 함께 둔다 —
레드팀이 결제를 MIN_TX 미만으로 흩는 수법을 내면 보류가 곧 놓침이기 때문이다.

  .venv/bin/python scripts/eval_redteam.py [--seeds 30] [--bootstrap 1000] [--sim scripts/redteam_sim.py]
                                           [--postmortem docs/ai/redteam_postmortem.md] [--out docs/ai/redteam.json] [--fig docs/ai/fig/redteam.png]

표기: "블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음 · 합성 데이터 기준".
결과를 본 뒤 탐지기를 고치면 그것은 라운드 2 이며, 이 파일의 라운드 1 결과는 그대로 둔다.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import ai_metrics_common as C  # noqa: E402
from app import fraud  # noqa: E402

NOTE = "블라인드 레드팀 라운드 1 — 패턴 설계자가 특징을 보지 않음 · 합성 데이터 기준 — 실제 부정사용 탐지 성능이 아님"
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


def plot(result: dict, fig_path: Path) -> None:
    plt = C.plot_setup()
    P = C.PALETTE
    import numpy as np
    conds = result["conditions"]
    patterns = list(result["patterns"]) + list(result.get("variants", {}))
    labels = [c["label"] for c in conds]
    cols = [P["s1"], P["s2"], P["s3"]][: len(conds)]
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.3), gridspec_kw={"width_ratios": [1.25, 1.25, 1]})
    for ax, op, title in zip(axes[:2], ("review", "suspend"), ("확인 필요 이상(검토 대기열)에 오른 비율", "정지 권고된 비율")):
        x = np.arange(len(patterns) + 1)
        w = 0.8 / len(conds)
        for i, (c, col, lab) in enumerate(zip(conds, cols, labels)):
            o = c["operating_points"][op]
            vals = [o["per_pattern_recall"][p][0] / max(1, o["per_pattern_recall"][p][1]) for p in patterns] + [o["recall"]]
            cis = [o["per_pattern_recall_ci_exact"][p] for p in patterns] + [o["recall_ci_exact"]]
            err = [[v - ci[0] for v, ci in zip(vals, cis)], [ci[1] - v for v, ci in zip(vals, cis)]]
            pos = x + (i - (len(conds) - 1) / 2) * w
            ax.bar(pos, [v * 100 for v in vals], width=w * 0.92, color=col, linewidth=0, label=lab)
            ax.errorbar(pos, [v * 100 for v in vals], yerr=[[e * 100 for e in err[0]], [e * 100 for e in err[1]]], fmt="none",
                        ecolor=P["ink2"], elinewidth=0.8, capsize=2)
        ax.set_xticks(x)
        ax.set_xticklabels(patterns + ["전체"], fontsize=8.5, rotation=12)
        ax.set_ylim(0, 112)
        ax.set_ylabel("재현율 (%) · 오차 막대 = Clopper–Pearson 95%", fontsize=8.5)
        ax.set_title(title, fontsize=10)
        ax.grid(axis="x", visible=False)
    axes[0].legend(fontsize=8, loc="lower left")
    ax = axes[2]
    x = np.arange(len(conds))
    for j, (key, lab, col) in enumerate((("roc", "ROC AUC", P["s1"]), ("ap", "PR AUC(AP)", P["s2"]))):
        vals = [c["auc"]["level"][key] for c in conds]
        cis = [c["auc"]["level"][f"{key}_ci"] or [v, v] for c, v in zip(conds, vals)]
        pos = x + (j - 0.5) * 0.36
        ax.bar(pos, vals, width=0.33, color=col, linewidth=0, label=lab)
        ax.errorbar(pos, vals, yerr=[[v - ci[0] for v, ci in zip(vals, cis)], [ci[1] - v for v, ci in zip(vals, cis)]], fmt="none",
                    ecolor=P["ink2"], elinewidth=0.8, capsize=2)
        for p_, v in zip(pos, vals):
            ax.text(p_, v + 0.015, f"{v:.2f}", ha="center", va="bottom", fontsize=8, color=P["ink2"])
    prev = conds[0]["ap_random_baseline"]
    ax.axhline(prev, color=P["muted"], linestyle=(0, (3, 3)), linewidth=1)
    ax.text(len(conds) - 0.55, prev + 0.015, f"무작위 AP = 유병률 {prev:.3f}", fontsize=7.5, color=P["muted"], ha="right")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_ylim(0, 1.12)
    ax.set_title("운영 점수(c)의 AUC · 오차 막대 = 시드-월 부트스트랩 95%", fontsize=10)
    ax.grid(axis="x", visible=False)
    ax.legend(fontsize=8, loc="lower left")
    fig.suptitle(f"{NOTE} · 모집단 B(전체 가맹점, 보류 = 정상) · 시드 {result['seeds']}개", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_path, dpi=160)
    plt.close(fig)


def run(seeds: int = 30, n_boot: int = 1000, sim_path: Optional[Path] = None, postmortem: Optional[Path] = None,
        out: Optional[Path] = None, fig: Optional[Path] = None, reference: bool = True) -> dict:
    t0 = time.time()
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
        label = {"redteam_base": "기본", "redteam_camo_100": "위장 100%", "redteam_camo_50": "위장 50%"}[cid]
        conditions.append({"id": cid, "label": label, "params": {**params, "children": True, "detector": "변경 없음"},
                           "injected_tx_per_month": {"mean": round(sum(injected) / len(injected), 1), "min": min(injected), "max": max(injected)},
                           "pattern_merchants_per_month": {"mean": round(sum(shops) / len(shops), 2), "min": min(shops), "max": max(shops)},
                           **m_all, "population_scored": m_scored})

    result = {
        "note": NOTE,
        "generated": date.today().isoformat(), "seeds": seeds,
        "git": {"detector_head": C.git_head(), "detector_worktree_dirty": C.git_dirty(),
                "pattern_file": str(sim_path.relative_to(ROOT)) if sim_path.is_relative_to(ROOT) else str(sim_path),
                "pattern_commit": pattern_commit(sim_path)},
        "blind_protocol": {
            "separate_author": True,
            "author": rt.AUTHOR,
            "declaration": rt.DECLARATION,
            "declaration_expected": "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성",
            "declaration_matches": rt.DECLARATION.strip() == "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성",
            "consulted_files": list(rt.CONSULTED_FILES),
            "author_report": getattr(rt, "REPORT", ""),
            "given_to_author": "docs/ai/평가_설계.md 부록 A 전문만(과제 지시문에 복사) + README 제도 설명 + 출처.md D-F07·D-F08",
            "withheld_from_author": "app/fraud.py 소스(FEATURES·merchant_features·detect·_excess_z·_robust_z), ARCHITECTURE.md AI 절, 덱 8·B15~B17, docs/fraud_eval.json·exp_children.json, 평가_설계.md 2·3절, tests/test_fraud.py",
            "order": "레드팀이 패턴 코드를 별도 세션에서 작성·선언·커밋(pattern_commit) → 탐지기 담당이 이 스크립트로 탐지기를 그대로 실행 → 결과를 본 뒤에야 패턴 코드를 읽고 postmortem 작성",
            "enforcement": "눈가림은 코드로 강제할 수 없어 선언과 순서로 지킨다(설계 5.1). 작성자 세션 기록은 pattern_commit 의 PR·세션 링크에 남아 있다",
            "detector_modified_after_results": False,
            "round": 1,
        },
        "patterns": patterns, "variants": variants, "n_patterns": len(patterns),
        "existing_patterns_for_overlap_check": dict(fraud.FRAUD_PATTERNS),
        "unit": "가맹점-월", "positives": "REDTEAM_PATTERNS (+ REDTEAM_VARIANTS)", "negatives": "BENIGN_EDGE + vacant + 그 밖의 정상 가맹점",
        "min_tx": fraud.MIN_TX, "population": {"default": "all", "alternatives": ["scored (population_scored)"]},
        "scores": C.SCORES, "operating_points": C.OPERATING_POINTS, "ci": C.ci_spec(n_boot),
        "args": {"seeds": seeds, "bootstrap": n_boot, "sim": str(sim_path)},
        "conditions": conditions,
    }

    if reference:  # 같은 조건에서 기존 3종(특징을 만든 팀이 심은 것)의 지표 — 순환 평가와의 대비용
        ref = []
        for cid, params in CONDITIONS:
            def sim_fn(seed, params=params):
                return fraud.simulate_month(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, **params)
            m, _ = C.evaluate_condition(sim_fn, seed_list, set(fraud.FRAUD_PATTERNS), "all", n_boot, 0, list(fraud.FRAUD_PATTERNS))
            ref.append({"id": cid.replace("redteam_", "existing_"), "params": {**params, "children": True}, **m})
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
    plot(result, fig or ROOT / "docs" / "ai" / "fig" / "redteam.png")
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="블라인드 레드팀 라운드 1 평가 (탐지기 변경 없음)")
    p.add_argument("--seeds", type=int, default=30)
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--sim", default=str(ROOT / "scripts" / "redteam_sim.py"))
    p.add_argument("--postmortem", default=str(ROOT / "docs" / "ai" / "redteam_postmortem.md"))
    p.add_argument("--out", default=str(ROOT / "docs" / "ai" / "redteam.json"))
    p.add_argument("--fig", default=str(ROOT / "docs" / "ai" / "fig" / "redteam.png"))
    p.add_argument("--no-reference", action="store_true", help="기존 3종 대비 지표 생략")
    a = p.parse_args(argv)
    r = run(a.seeds, a.bootstrap, Path(a.sim), Path(a.postmortem), Path(a.out), Path(a.fig), reference=not a.no_reference)
    print(f"{r['seconds']}초 → {a.out}, {a.fig}")
    print(f"작성자 선언: {r['blind_protocol']['declaration']} (일치: {r['blind_protocol']['declaration_matches']}) · 패턴 커밋: {r['git']['pattern_commit']['commit']}")
    for c in r["conditions"]:
        s, v = c["operating_points"]["suspend"], c["operating_points"]["review"]
        print(f"  [{c['id']}] n={c['n']} pos={c['pos']} 보류={c['unscored']['n']}(양성 {c['unscored']['pos']}) · (c) ROC {c['auc']['level']['roc']} PR {c['auc']['level']['ap']}"
              f" · (a) ROC {c['auc']['anomaly_pct']['roc']} PR {c['auc']['anomaly_pct']['ap']}")
        print(f"      정지 권고 TP {s['tp']} FP {s['fp']} FN {s['fn']} TN {s['tn']} (재현율 {s['recall']}, 정밀도 {s['precision']}) · 검토 TP {v['tp']} FP {v['fp']} (재현율 {v['recall']})")
        print("      패턴별 검토/정지:", {k: f"{v['per_pattern_recall'][k][0]}/{s['per_pattern_recall'][k][0]}/{v['per_pattern_recall'][k][1]}" for k in v["per_pattern_recall"]},
              "· 부정 거래 비중", c["fraud_tx_share_by_pattern"])


if __name__ == "__main__":
    main()
