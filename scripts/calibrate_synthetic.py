"""보정(calibration): 합성 데이터의 정상 결제 통계를 정부 공식 집계와 나란히 놓고, 공식 집계에 맞춘 프로필에서도 탐지 지표를 잰다.

docs/ai/평가_설계.md 4절. 공식 열은 docs/business/사업화_수치.json 의 id 에서 **읽어 계산**한다(손으로 적지 않음).
id 가 없거나 원문 인용(quote)이 기대 문자열을 담고 있지 않으면 멈춘다.

  .venv/bin/python scripts/calibrate_synthetic.py [--seeds 30] [--bootstrap 1000] [--business docs/business/사업화_수치.json]
                                                  [--out docs/ai/calibration.json] [--fig docs/ai/fig/calibration.png]

합성 데이터 기준이다. 공식 집계는 전국 평균(182개 지자체)·2025.1~8월 취합이고 결제 단위가 다르다(4.1 한계).
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import date
from pathlib import Path
from typing import Optional, Union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import ai_metrics_common as C  # noqa: E402
from app import fraud  # noqa: E402

OFFICIAL_MONTHS = 8  # D-F07 은 2025.1~8월 취합
REQUIRED_IDS = ["D-F05", "D-F06", "D-F07", "D-F07-COUNT", "D-F07-AMOUNT", "D-F07-CARDS", "D-F07-IMPROPER", "D-F08",
                "D-F11", "D-F14", "D-F31", "REPO-DAEGU-CONV", "CONV-SHARE"]
QUOTE_CHECKS = {"D-F06": ["2,207.4", "171.3"], "D-F08": ["4.4%", "55명"]}
PROFILE_NAMES = {"default": None, "official_2025": "official_2025"}

LIMITS = [
    "공식 집계는 전국 평균(182개 지자체 취합)이고 대구 수치가 아니다. 지자체마다 1식 단가·1일 한도·편의점 정책이 다르다.",
    "결제 단위가 다르다. 공식 '건'은 카드 결제 1건(여러 끼·여러 아동 가능)이고 시연은 1회 한도 9,000원을 결제 단위로 강제한다 — 건당 금액은 맞출 수 없고 맞추지 않는다.",
    "기간이 다르다. 공식 결제 집계는 2025.1~8월 8개월 취합, 충전·집행·미집행은 보도자료 안에서 '24년/'25.1~8월 표기가 갈린다(출처.md D-F06 주). 시연은 한 달이다.",
    "카드 수(156,548장)와 이용 아동(약 15만 명)이 비슷해 카드 1장 ≈ 아동 1명으로 보고 '카드당'을 '아동당'과 비교한다 — 가정이다.",
    "시연 설정(1회 9,000원 · 아동 1명 월 150,000원)은 바꾸지 않는다. 2024년 대구 단가 9,000원(D-F11), 2026년 단가 10,000원(D-F14).",
]


# ── 공식 집계 읽기 ──────────────────────────────────────


def load_official(business_path: Path) -> dict:
    data = json.loads(business_path.read_text(encoding="utf-8"))
    items = data["items"]
    missing = [i for i in REQUIRED_IDS if i not in items]
    if missing:
        raise KeyError(f"사업화_수치.json 에 없는 id: {missing}")
    for i, needles in QUOTE_CHECKS.items():
        quote = str(items[i].get("quote", ""))
        for needle in needles:
            if needle not in quote:
                raise SystemExit(f"{i} 의 원문 인용에 {needle!r} 가 없다 — 상수를 쓰지 않고 멈춘다: {quote[:80]}")
    for i in ("D-F07-COUNT", "D-F07-AMOUNT", "D-F07-CARDS", "D-F07-IMPROPER", "D-F11", "D-F14", "D-F31", "CONV-SHARE"):
        if not isinstance(items[i]["value"], (int, float)):
            raise SystemExit(f"{i} 의 value 가 숫자가 아니다: {items[i]['value']!r}")
    count, amount, cards = items["D-F07-COUNT"]["value"], items["D-F07-AMOUNT"]["value"], items["D-F07-CARDS"]["value"]
    # D-F06·D-F08 은 값이 문자열이다 — 값에서 숫자를 뽑고, 그 숫자가 원문 인용에도 있는지 확인한 뒤에만 쓴다(손으로 적은 상수 없음)
    f06 = [x.strip() for x in str(items["D-F06"]["value"]).split("/")]
    if len(f06) != 3:
        raise SystemExit(f"D-F06 값의 꼴이 '충전 / 집행 / 미집행' 이 아니다: {items['D-F06']['value']!r}")
    charged, _spent, unspent = (float(x.replace(",", "")) for x in f06)  # 억 원
    m08 = re.search(r"([0-9.]+)억원\(([0-9.]+)%\)", str(items["D-F08"]["value"]))
    if not m08 or f"{m08.group(2)}%" not in str(items["D-F08"].get("quote", "")):
        raise SystemExit(f"D-F08 값에서 심야 비율을 읽지 못했거나 원문 인용과 다르다: {items['D-F08']['value']!r}")
    night_share = float(m08.group(2)) / 100  # 전체 집행액 대비 금액
    return {
        "source_ids": {i: {"label": items[i]["label"], "value": items[i]["value"], "source_title": items[i].get("source_title"),
                           "published": items[i].get("published")} for i in REQUIRED_IDS},
        "per_tx_amount": {"value": amount / count, "formula": "D-F07-AMOUNT / D-F07-COUNT", "unit": "원/건"},
        "per_tx_meals": {"value": amount / count / items["D-F14"]["value"], "formula": "(D-F07-AMOUNT / D-F07-COUNT) / D-F14(10,000원)", "unit": "식/건"},
        "tx_per_card_month": {"value": count / cards / OFFICIAL_MONTHS, "formula": f"D-F07-COUNT / D-F07-CARDS / {OFFICIAL_MONTHS}", "unit": "건/카드·월"},
        "amount_per_card_month": {"value": amount / cards / OFFICIAL_MONTHS, "formula": f"D-F07-AMOUNT / D-F07-CARDS / {OFFICIAL_MONTHS}", "unit": "원/카드·월"},
        "night_amount_share": {"value": night_share, "formula": f"D-F08 '{m08.group(1)}억원(전체 집행액의 {m08.group(2)}%)' — 금액 기준", "unit": "비율"},
        "unspent_share": {"value": unspent / charged, "formula": f"D-F06 미집행 {unspent:,} / 충전 {charged:,} (억 원)", "unit": "비율"},
        "conv_merchant_share": {"value": items["CONV-SHARE"]["value"] / 100, "formula": "CONV-SHARE (대구 가맹점 1,681 / 4,659)", "unit": "비율"},
        "conv_merchant_cap": {"value": items["D-F31"]["value"] / 100, "formula": f"D-F31 복지부 권고 상한 {items['D-F31']['value']}%", "unit": "비율"},
        "improper_share": {"value": items["D-F07-IMPROPER"]["value"] / 100, "formula": "D-F07-IMPROPER (금액 기준)", "unit": "비율"},
        "false_claims": {"value": "55명 약 1.7억 원", "formula": "D-F08 정성 인용 — 월말 소진·카드깡 패턴의 현실 근거", "unit": "명·원"},
        "meal_price": {"daegu_2024": items["D-F11"]["value"], "daegu_2026": items["D-F14"]["value"]},
    }


# ── 합성 통계 ──────────────────────────────────────────


def _hour(ts: int) -> float:
    return fraud._hour(ts)


def month_stats(sim: fraud.Simulation) -> dict:
    kids = sum(sim.children.values())
    conv_ids = {m["shop_id"] for m in sim.merchants if m["type"] == "편의점"}
    out = {"conv_merchant_share": len(conv_ids) / len(sim.merchants)}
    for label, pays in (("all", sim.payments), ("normal", [p for p in sim.payments if p.tx not in sim.fraud_txs])):
        n = len(pays)
        amt = sum(p.amount for p in pays)
        hours = [_hour(p.ts) for p in pays]
        night = [(h >= 22 or h < 6) for h in hours]
        meal = [any(a <= h < b for a, b in fraud.MEAL_WINDOWS) for h in hours]
        conv = [p.shop_id in conv_ids for p in pays]
        out[label] = {
            "per_tx_amount": amt / n,
            "per_tx_meals": amt / n / C.LIMIT,
            "tx_per_child_month": n / kids,
            "amount_per_child_month": amt / kids,
            "night_amount_share": sum(p.amount for p, x in zip(pays, night) if x) / amt,
            "night_count_share": sum(night) / n,
            "meal_window_share": sum(meal) / n,
            "unspent_share": 1 - amt / (C.MONTHLY * kids),
            "conv_tx_share_count": sum(conv) / n,
            "conv_tx_share_amount": sum(p.amount for p, x in zip(pays, conv) if x) / amt,
            "at_limit_share": sum(1 for p in pays if p.amount >= C.LIMIT) / n,
            "improper_share": 0.0,
            "fraud_amount_share": sum(p.amount for p in pays if p.tx in sim.fraud_txs) / amt,
        }
    return out


def aggregate(per_seed: list) -> dict:
    """시드별 통계 → {stat: {mean, min, max}} (all / normal 각각)."""
    out = {}
    for label in ("all", "normal"):
        out[label] = {}
        for k in per_seed[0][label]:
            vals = [s[label][k] for s in per_seed]
            out[label][k] = {"mean": statistics.mean(vals), "min": min(vals), "max": max(vals)}
    out["conv_merchant_share"] = per_seed[0]["conv_merchant_share"]
    return out


ROW_SPECS = [
    # (stat, label, synthetic formula, official key, comparability text, comparable?)
    ("per_tx_amount", "건당 결제 금액", "Σ amount / n_tx (전체 · 정상만)", "per_tx_amount",
     "불가 — 시연은 1건 ≤ 9,000원. 보조 지표 '건당 ÷ 1식 단가'(공식 ÷ 10,000, 합성 ÷ 9,000)로만 참고", False),
    ("per_tx_meals", "건당 결제 ÷ 1식 단가", "per_tx_amount / 9,000", "per_tx_meals", "보조 지표 — 공식 1건이 몇 끼인지(약 {o:.1f}식)", False),
    ("tx_per_child_month", "아동당 월 결제 건수", "n_tx / Σ children", "tx_per_card_month", "카드 ≈ 아동 가정 하에 비교 가능", True),
    ("amount_per_child_month", "아동당 월 집행액", "Σ amount / Σ children", "amount_per_card_month", "같음 · 시연은 아동 1명 월 {monthly:,}원이 상한이라 공식(약 {o:,.0f}원)에 닿을 수 없음", True),
    ("night_amount_share", "심야(22~06시) 결제 비율 — 금액", "심야 결제 금액 / 전체 금액", "night_amount_share", "비교 가능 · 공식도 금액 기준", True),
    ("night_count_share", "심야 결제 비율 — 건수", "심야 결제 건수 / 전체", None, "출처 없음(공식은 금액 기준만)", False),
    ("meal_window_share", "식사 시간대 결제 비율", "MEAL_WINDOWS 안 결제 건수 / 전체", None, "출처 없음 — 내부 가정값", False),
    ("unspent_share", "미사용(미집행) 비율", "1 − Σ amount / Σ(150,000 × children)", "unspent_share", "부분 비교 — 공식은 기간 누적·미사용 카드 포함, 합성은 한 달", True),
    ("conv_merchant_share", "편의점 비중 — 가맹점 수", "40 / 120 (설계값)", "conv_merchant_share", "비교 가능(가맹점 수 기준) · 권고 상한 {cap:.0%}(D-F31)", True),
    ("conv_tx_share_count", "편의점 비중 — 결제 건수", "편의점 결제 건수 / 전체", None, "출처 없음", False),
    ("conv_tx_share_amount", "편의점 비중 — 결제 금액", "편의점 결제 금액 / 전체", None, "출처 없음", False),
    ("at_limit_share", "한도 금액(9,000원) 결제 비율", "amount ≥ 9,000 건수 / 전체", None, "출처 없음", False),
    ("improper_share", "부적정 업종 결제 비율", "설계로 0 (허용 목록 밖 결제는 컨트랙트가 거부)", "improper_share", "해당 없음 — 비교하지 않음", False),
    ("fraud_amount_share", "심은 부정 결제의 금액 비중", "fraud_txs 금액 / 전체 금액", None,
     "출처 없음 — 공식 '허위 결제 55명 약 1.7억 원'(D-F08)은 적발분이라 비중을 비교하지 않음. 합성 한 달에는 평가용으로 부정 가맹점 4곳을 "
     "일부러 심으므로 '전체'와 '정상만' 열의 차이(특히 심야 비율)는 이 비중에서 온다", False),
]


def build_rows(synth: dict, official: dict) -> list:
    rows = []
    for stat, label, formula, okey, comp, comparable in ROW_SPECS:
        comp = comp.format(o=official[okey]["value"] if okey and isinstance(official[okey]["value"], (int, float)) else 0,
                           monthly=C.MONTHLY, limit=C.LIMIT, cap=official["conv_merchant_cap"]["value"])
        row = {"stat": stat, "label": label, "synthetic_formula": formula, "comparable": comparable, "comparability": comp,
               "synthetic": {}}
        for prof, agg in synth.items():
            if stat == "conv_merchant_share":
                row["synthetic"][prof] = {"all": {"mean": agg["conv_merchant_share"], "min": agg["conv_merchant_share"], "max": agg["conv_merchant_share"]}}
            else:
                row["synthetic"][prof] = {lab: {k: round(v, 4) for k, v in agg[lab][stat].items()} for lab in ("all", "normal")}
        if okey:
            o = official[okey]
            row["official"] = {"value": round(o["value"], 4) if isinstance(o["value"], float) else o["value"], "formula": o["formula"], "unit": o["unit"]}
        else:
            row["official"] = None
        rows.append(row)
    return rows


# ── 그림 ───────────────────────────────────────────────


def plot(rows: list, fig_path: Path, seeds: int, conv_cap: Optional[float] = None) -> None:
    plt = C.plot_setup()
    P = C.PALETTE
    comparable = [r for r in rows if r["comparable"]]
    fig, axes = plt.subplots(1, len(comparable), figsize=(2.6 * len(comparable) + 1.5, 4.1))
    profs = [("default", "합성 · 기본", P["s1"]), ("official_2025", "합성 · 보정 프로필", P["s2"])]
    for ax, r in zip(axes, comparable):
        pct = r["official"]["unit"] == "비율"
        scale = 100 if pct else 1
        xs, hs, cols, errs, normals = [], [], [], [], []
        for i, (prof, _lab, col) in enumerate(profs):
            s = r["synthetic"][prof]["all"]
            xs.append(i); hs.append(s["mean"] * scale); cols.append(col)
            errs.append([(s["mean"] - s["min"]) * scale, (s["max"] - s["mean"]) * scale])
            nrm = r["synthetic"][prof].get("normal")
            normals.append(nrm["mean"] * scale if nrm else None)
        xs.append(len(profs)); hs.append(r["official"]["value"] * scale); cols.append(P["s3"]); errs.append([0, 0])
        bars = ax.bar(xs, hs, width=0.62, color=cols, linewidth=0)
        ax.errorbar(xs[:-1], hs[:-1], yerr=list(zip(*errs[:-1])), fmt="none", ecolor=P["ink2"], elinewidth=1, capsize=3)
        # 정상 결제만(심은 부정 제외)의 값 — 공식과 비교하는 것은 막대(전체)이고, 마름모는 프로필 손잡이가 바꾼 정상 분포
        nx = [x for x, v in zip(xs, normals) if v is not None and r["stat"] != "conv_merchant_share"]
        nv = [v for v in normals if v is not None][: len(nx)]
        if nx:
            ax.scatter(nx, nv, marker="D", s=26, facecolor=P["surface"], edgecolor=P["ink"], linewidth=1.1, zorder=5)
        bar_tops = [h + e[1] for h, e in zip(hs, errs)]
        tops = [max(t, (n or 0)) for t, n in zip(bar_tops, normals + [None])]
        for b, h, t, top in zip(bars, hs, bar_tops, tops):
            txt = f"{h:.1f}%" if pct else (f"{h:,.0f}" if h >= 100 else f"{h:.1f}")
            pad = max(tops) * (0.07 if top > t else 0.02)  # 마름모가 막대 위에 있으면 글자를 더 띄운다
            ax.text(b.get_x() + b.get_width() / 2, top + pad, txt, ha="center", va="bottom", fontsize=8.5, color=P["ink2"])
        ax.set_xticks(xs)
        ax.set_xticklabels(["기본", "보정", "공식"], fontsize=9)
        ax.set_title(r["label"], fontsize=9.5, color=P["ink"])
        ax.set_ylabel("%" if pct else r["official"]["unit"].replace("카드", "아동(≈카드)"), fontsize=8.5)
        ax.set_ylim(0, max(tops) * 1.3)
        ax.grid(axis="x", visible=False)
        if r["stat"] == "conv_merchant_share" and conv_cap is not None:
            ax.axhline(conv_cap * 100, color=P["muted"], linestyle=(0, (3, 3)), linewidth=1)
            ax.text(-0.3, conv_cap * 100 + 0.8, f"권고 상한 {conv_cap:.0%}", fontsize=7.5, color=P["ink2"], ha="left", zorder=6,
                    bbox={"facecolor": P["surface"], "edgecolor": "none", "pad": 1.2, "alpha": 0.9})
        if r["stat"] == "unspent_share":
            ax.text(0.5, -0.2, "1건 ≤ 9,000원 단위에서는 건수와\n동시에 맞출 수 없음(feasibility)", transform=ax.transAxes,
                    ha="center", va="top", fontsize=7.2, color=P["muted"])
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    handles = [Patch(color=c, label=l + "(전체 결제)") for _, l, c in profs]
    handles.append(Line2D([], [], marker="D", linestyle="none", markersize=5.5, markerfacecolor=P["surface"], markeredgecolor=P["ink"],
                          label="합성 · 정상 결제만(심은 부정 제외)"))
    handles.append(Patch(color=P["s3"], label="공식 집계(전국, 출처 D-F06·D-F07·D-F08·CONV-SHARE)"))
    fig.legend(handles=handles, loc="lower center", ncol=4, fontsize=8.3, bbox_to_anchor=(0.5, -0.01))
    fig.suptitle(f"합성 데이터 vs 공식 집계 — 비교 가능한 항목만 · 합성은 시드 {seeds}개 평균(오차 막대 = 최소~최대) · 합성 데이터 기준",
                 fontsize=10, color=P["ink"])
    fig.tight_layout(rect=(0, 0.1, 1, 0.94))
    fig_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_path, dpi=160)
    plt.close(fig)


# ── 실행 ───────────────────────────────────────────────


def run(seeds: int = 30, n_boot: int = 1000, business: Optional[Path] = None, out: Optional[Path] = None,
        fig: Union[Path, bool, None] = None, detection: bool = True) -> dict:
    """fig=False 면 그림을 그리지 않는다(matplotlib 이 없는 CI·테스트용)."""
    t0 = time.time()
    business = business or ROOT / "docs" / "business" / "사업화_수치.json"
    official = load_official(business)
    seed_list = list(range(1, seeds + 1))

    synth, sims = {}, {}
    for prof, key in PROFILE_NAMES.items():
        per_seed = []
        sims[prof] = {}
        for seed in seed_list:
            sim = fraud.simulate_month(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END, profile=key)
            sims[prof][seed] = sim
            per_seed.append(month_stats(sim))
        synth[prof] = aggregate(per_seed)
    rows = build_rows(synth, official)

    # 프로필 손잡이와 달성값 — 손으로 맞춘 결과를 적지 않고 측정값을 그대로 둔다
    eff = {prof: {**fraud.DEFAULT_PROFILE, **(fraud.PROFILES[key] if key else {})} for prof, key in PROFILE_NAMES.items()}
    targets = {
        "tx_per_child_month": {"knob": "visits_per_household", "target": official["tx_per_card_month"]["value"], "source": "D-F07"},
        "unspent_share": {"knob": "normal_floor", "target": official["unspent_share"]["value"], "source": "D-F06"},
        "night_amount_share": {"knob": "conv_late_night_prob", "target": official["night_amount_share"]["value"], "source": "D-F08"},
    }
    for stat, t in targets.items():
        t["achieved"] = {prof: {lab: round(synth[prof][lab][stat]["mean"], 4) for lab in ("all", "normal")} for prof in PROFILE_NAMES}
        # 목표 대비 차이(전체 열 기준 — 설계 4.2: 공식 집계에는 부정이 섞여 있으므로 '전체'가 비교 대상)
        t["gap_all"] = {prof: {"abs": round(synth[prof]["all"][stat]["mean"] - t["target"], 4),
                               "rel": round(synth[prof]["all"][stat]["mean"] / t["target"] - 1, 4)} for prof in PROFILE_NAMES}
        t["closer_than_default"] = abs(t["gap_all"]["official_2025"]["abs"]) < abs(t["gap_all"]["default"]["abs"])
    max_spend_at_target_tx = official["tx_per_card_month"]["value"] * C.LIMIT
    feasibility = (f"시연 장부 규칙(1건 ≤ {C.LIMIT:,}원 · 아동 1명 월 {C.MONTHLY:,}원)에서는 아동당 월 결제 {official['tx_per_card_month']['value']:.1f}건을 맞추면 "
                   f"월 집행액이 최대 {max_spend_at_target_tx:,.0f}원이라 미사용 비율이 {1 - max_spend_at_target_tx / C.MONTHLY:.1%} 아래로 내려갈 수 없다 — "
                   f"결제 건수(D-F07)와 미집행 비율(D-F06)은 결제 단위가 달라 동시에 맞출 수 없는 목표이며, 보정 프로필은 건수·심야 비율을 맞추고 미사용 비율은 맞추지 않는다(4.1 한계 ②).")

    result = {
        "note": "합성 데이터 기준 — 공식 집계는 전국 평균(182개 지자체) 2025.1~8월 취합이며 결제 단위가 달라 '건당 금액'은 비교하지 않는다",
        "generated": date.today().isoformat(), "git": C.git_head(), "git_dirty": C.git_dirty(),
        "args": {"seeds": seeds, "bootstrap": n_boot, "business": str(business.relative_to(ROOT)) if business.is_relative_to(ROOT) else str(business)},
        "limits": LIMITS,
        "official": {k: v for k, v in official.items() if k != "source_ids"},
        "official_source_ids": official["source_ids"],
        "profiles": {"default": "profile=None — 시연·기존 테스트와 바이트 단위로 같은 기본 동작",
                     "official_2025": "fraud.PROFILES['official_2025'] (별칭 'official-2026') — 정상 소비 분포 손잡이만 공식 집계에 맞춤, 부정 패턴·주입량·BENIGN_EDGE 불변"},
        "profile_params": {"effective": eff, "overrides": {"official_2025": fraud.PROFILES["official_2025"]}, "targets": targets, "feasibility": feasibility},
        "synthetic_columns": "시드별 값의 mean / min / max · 'all' = 심은 부정 포함(공식 집계와 같은 성격, 비교 대상) · 'normal' = 정상 결제만(프로필 조정의 손잡이)",
        "rows": rows,
    }

    if detection:
        conds = [
            ("base", {"profile": None, "camouflage": False, "intensity": 1.0}),
            ("camo_50", {"profile": None, "camouflage": True, "intensity": 0.5}),
            ("profile_official", {"profile": "official_2025", "camouflage": False, "intensity": 1.0}),
            ("profile_official_camo_50", {"profile": "official_2025", "camouflage": True, "intensity": 0.5}),
        ]
        detection_rows = []
        for cid, params in conds:
            def sim_fn(seed, params=params):
                return fraud.simulate_month(seed=seed, max_per_payment=C.LIMIT, monthly_amount=C.MONTHLY, window_end=C.END,
                                            split_style="limit", **params)
            m, _ = C.evaluate_condition(sim_fn, seed_list, set(fraud.FRAUD_PATTERNS), "scored", n_boot, 0, list(fraud.FRAUD_PATTERNS))
            detection_rows.append({"id": cid, "params": {**params, "split_style": "limit", "children": True}, **m})
        result["detection"] = {
            "note": "보정 프로필에서의 탐지 지표 — 탐지기 변경 없음, 모집단 A(판정 대상), 양성 = FRAUD_PATTERNS. 읽는 법: 프로필이 바꾸는 것은 정상 소비 분포이고, "
                    "그에 따라 월말에 남는 잔액이 달라져 월말 소진·카드깡의 주입량(fraud_tx_share_median)이 저절로 달라진다 — 탐지가 좋아진 것도 나빠진 것도 아니고 심을 수 있는 부정의 양이 달라진 것",
            "unit": "가맹점-월", "detector": "app/fraud.py detect (변경 없음)", "min_tx": fraud.MIN_TX,
            "scores": C.SCORES, "operating_points": C.OPERATING_POINTS, "ci": C.ci_spec(n_boot),
            "conditions": detection_rows,
        }
    result["seconds"] = round(time.time() - t0, 1)

    out = out or ROOT / "docs" / "ai" / "calibration.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if fig is not False:
        plot(rows, fig or ROOT / "docs" / "ai" / "fig" / "calibration.png", seeds, official["conv_merchant_cap"]["value"])
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="합성 데이터 vs 공식 집계 보정 비교표 + 보정 프로필 탐지 지표")
    p.add_argument("--seeds", type=int, default=30)
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--business", default=str(ROOT / "docs" / "business" / "사업화_수치.json"))
    p.add_argument("--out", default=str(ROOT / "docs" / "ai" / "calibration.json"))
    p.add_argument("--fig", default=str(ROOT / "docs" / "ai" / "fig" / "calibration.png"), help="그림 경로 (none 이면 그리지 않음)")
    p.add_argument("--no-detection", action="store_true", help="비교표만 (탐지 지표 생략)")
    a = p.parse_args(argv)
    r = run(a.seeds, a.bootstrap, Path(a.business), Path(a.out), False if a.fig == "none" else Path(a.fig), detection=not a.no_detection)
    print(f"{r['seconds']}초 → {a.out}, {a.fig}")
    for row in r["rows"]:
        if row["comparable"]:
            d, o = row["synthetic"]["default"]["all"]["mean"], row["synthetic"]["official_2025"]["all"]["mean"]
            print(f"  {row['label']:<22} 기본 {d:>10.4g}  보정 {o:>10.4g}  공식 {row['official']['value']:>10.4g}")
    for c in r.get("detection", {}).get("conditions", []):
        s, v = c["operating_points"]["suspend"], c["operating_points"]["review"]
        print(f"  [{c['id']}] ROC {c['auc']['level']['roc']} PR {c['auc']['level']['ap']} · 정지 권고 TP {s['tp']} FP {s['fp']} FN {s['fn']} TN {s['tn']}"
              f" · 검토 재현율 {v['recall']} · 부정 거래 비중 {c['fraud_tx_share_median']}")


if __name__ == "__main__":
    main()
