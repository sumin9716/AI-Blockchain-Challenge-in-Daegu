"""덱 전용 그림 — 보조 B23 의 운영 순서 ROC·PR 곡선(조건 3개, 글자 14pt 상당 · 합성 데이터 기준).

보고서용 docs/ai/fig/roc_pr_conditions.png 는 6조건을 10×4.3인치에 그려 덱 크기(폭 약 4.5인치)로 줄이면 범례가 4pt 안팎이라
읽히지 않는다. 그래서 덱에 놓일 크기 그대로(인치 = 슬라이드 인치) 다시 그린다.

- 곡선: scripts/eval_metrics.py 의 run() 으로 같은 시드·조건을 다시 돌려 얻는다(부트스트랩 생략 — 곡선만 필요). 탐지기·지표 코드는 그대로 쓴다.
- 범례의 AUC: docs/ai/metrics.json 에서 읽는다. 다시 돌린 AUC 가 저장된 값과 다르면 멈춘다(그림과 표가 어긋나지 않게).
- 옆에 b23_roc_pr.json 을 남겨 덱 생성기(docs/presentation/build_deck.js)가 그림에 쓴 값이 지금 metrics.json 과 같은지 확인한다.

  .venv/bin/python scripts/deck_figures.py [--jobs 4] [--out docs/presentation/fig]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import eval_metrics as EM  # noqa: E402

CONDS = ["base", "camo_50", "camo_10"]
LABEL = {"base": "기본(포화)", "camo_50": "위장 50%", "camo_10": "위장 10%"}
COLOR = {"base": "#898781", "camo_50": "#2a78d6", "camo_10": "#eb6834"}
STYLE = {"base": dict(lw=2.0, ls=(0, (4, 2))), "camo_50": dict(lw=2.4), "camo_10": dict(lw=2.8)}
FS = 14  # 덱 본문 글꼴과 같은 크기(그림을 같은 인치로 놓으므로 pt 그대로)


def b23_roc_pr(out_dir: Path, jobs: int = 1, seeds: Optional[int] = None, cache: Optional[Path] = None) -> dict:
    stored = json.loads((ROOT / "docs" / "ai" / "metrics.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in stored["conditions"]}
    seeds = seeds or stored["seeds"]
    res = EM.run(seeds=seeds, conditions=CONDS, bootstrap=0, jobs=jobs, verbose=False, cache=cache)
    fresh = {c["id"]: c for c in res.metrics["conditions"]}
    used = {}
    for cid in CONDS:
        a, b = by_id[cid]["auc"]["level"], fresh[cid]["auc"]["level"]
        if seeds == stored["seeds"] and (abs(a["roc"] - b["roc"]) > 1e-4 or abs(a["ap"] - b["ap"]) > 1e-4):
            sys.exit(f"{cid}: 다시 돌린 AUC({b['roc']}, {b['ap']})가 metrics.json({a['roc']}, {a['ap']})과 다릅니다 — 그림을 그리지 않습니다")
        used[cid] = {"roc": a["roc"], "ap": a["ap"], "prevalence": by_id[cid]["prevalence"]}

    plt = EM._setup_matplotlib()
    plt.rcParams.update({"font.size": FS, "axes.labelsize": FS, "xtick.labelsize": FS - 2, "ytick.labelsize": FS - 2,
                         "legend.fontsize": FS - 1, "axes.titlesize": FS})
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(4.53, 5.15))
    for cid in CONDS:
        ca = res.arrays[cid]
        fpr, tpr, rec, prec = EM._curves(ca, "level")
        u = used[cid]
        ax1.plot(fpr, tpr, color=COLOR[cid], label=f"{LABEL[cid]}  {u['roc']:.2f}", **STYLE[cid])
        ax2.step(rec, prec, where="post", color=COLOR[cid], label=f"{LABEL[cid]}  {u['ap']:.2f}", **STYLE[cid])
        f_, r_, p_ = EM._op_point(ca, "suspend")
        ax1.plot([f_], [r_], marker="o", ms=8, mfc="white", mec=COLOR[cid], mew=2, ls="none", zorder=5)
        ax2.plot([r_], [p_], marker="o", ms=8, mfc="white", mec=COLOR[cid], mew=2, ls="none", zorder=5)
    ax1.plot([0, 1], [0, 1], color=EM.GRID, lw=1, ls="--")
    ax1.plot([], [], marker="o", ms=8, mfc="white", mec=EM.INK, ls="none", label="정지 권고")
    prev = max(u["prevalence"] for u in used.values())
    ax2.axhline(prev, color=EM.INK2, lw=1, ls=(0, (2, 2)))
    ax2.text(0.52, prev + 0.03, f"무작위 {prev:.2f}", color=EM.INK2, fontsize=FS - 2, ha="left", va="bottom")
    ax1.set_xlabel("위양성률 FPR", labelpad=1)
    ax1.set_ylabel("재현율")
    ax2.set_xlabel("재현율", labelpad=1)
    ax2.set_ylabel("정밀도")
    for ax in (ax1, ax2):
        ax.set_xlim(-0.02, 1.02)
        ax.set_ylim(-0.02, 1.06)
        ax.set_xticks([0, 0.5, 1])
        ax.set_yticks([0, 0.5, 1])
        ax.set_xticklabels(["0", "0.5", "1"])
        ax.set_yticklabels(["0", "0.5", "1"])
    ax1.legend(loc="lower right", title="ROC AUC", title_fontsize=FS - 1, handlelength=1.6, borderaxespad=0.2, labelspacing=0.25)
    ax2.legend(loc="lower left", title="PR AUC(AP)", title_fontsize=FS - 1, handlelength=1.6, borderaxespad=0.2, labelspacing=0.25)
    fig.suptitle("운영 순서 곡선 · 합성 데이터 기준", fontsize=FS, color=EM.INK, x=0.02, ha="left")
    fig.tight_layout(pad=0.3, h_pad=0.6)
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / "b23_roc_pr.png"
    fig.savefig(png, dpi=200, facecolor="white")
    plt.close(fig)
    meta = {"figure": "b23_roc_pr.png", "made_by": "scripts/deck_figures.py", "size_in": [4.53, 5.15], "seeds": seeds,
            "metrics_generated": stored.get("generated"), "conditions": used,
            "note": "합성 데이터 기준 — 범례 값은 docs/ai/metrics.json 에서 읽음(다시 돌린 곡선의 AUC 가 같은지 확인)"}
    (out_dir / "b23_roc_pr.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def main(argv: Optional[List[str]] = None) -> None:
    p = argparse.ArgumentParser(description="덱 전용 그림(보조 B23 ROC·PR) — 합성 데이터 기준")
    p.add_argument("--out", default=str(ROOT / "docs" / "presentation" / "fig"))
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--seeds", type=int, default=None, help="기본은 metrics.json 의 시드 수(다르면 AUC 대조를 건너뜀 — 시험용)")
    p.add_argument("--cache", default=None, help="eval_metrics 행 캐시 pickle (저장소 밖)")
    a = p.parse_args(argv)
    meta = b23_roc_pr(Path(a.out), jobs=a.jobs, seeds=a.seeds, cache=Path(a.cache) if a.cache else None)
    vals = ", ".join("{} ROC {:.3f} AP {:.3f}".format(k, v["roc"], v["ap"]) for k, v in meta["conditions"].items())
    print(f"그림 → {Path(a.out) / meta['figure']} ({vals})")


if __name__ == "__main__":
    main()
