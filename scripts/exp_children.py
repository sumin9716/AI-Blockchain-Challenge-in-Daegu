"""실험: 증명에서 '지원 대상 아동 수'를 선택 공개하면 한도 쪼개기 탐지가 나아지는가.

A. 탐지 — 같은 모의 거래에 기존 탐지기와 아동 수를 아는 탐지기를 나란히 돌린다.
   회피 수법(한도를 살짝 피해 8,000~8,900원으로 쪼개기)과 위장(손님 많은 가맹점)을 함께 본다.
B. 차단 — 컨트랙트가 '30분 안에 아동 수 × 1회 한도'를 넘는 결제를 거부한다면
   부정 금액을 얼마나 막고, 정상 결제를 얼마나 억울하게 거절하는가.

합성 데이터 실험이다. 실제 성능을 뜻하지 않는다.
  .venv/bin/python scripts/exp_children.py [시드 수]   → docs/exp_children.json
"""
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import fraud  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
END, LIMIT, MONTHLY = 1790000000, 9000, 150000
CONDITIONS = [("기본", False, 1.0)] + [(f"위장·{int(i * 100)}%", True, i) for i in (1.0, 0.5, 0.3, 0.1)]


def run_detection():
    rows = []
    for style in ("limit", "evasive"):
        for label, camo, intensity in CONDITIONS:
            agg = {d: defaultdict(int) for d in ("기존", "아동 수")}
            for seed in range(1, N + 1):
                sim = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END,
                                           camouflage=camo, intensity=intensity, split_style=style)
                merchants = {m["shop_id"]: m for m in sim.merchants}
                for name, children in (("기존", None), ("아동 수", sim.children)):
                    rep = fraud.detect(sim.payments, merchants, max_per_payment=LIMIT, window_end=END, seed=seed, children=children)
                    ev = fraud.evaluate(rep, sim.truth)
                    a = agg[name]
                    for info in ev["fraud_ranks"].values():
                        pat = info["pattern"]
                        a[f"{pat}_total"] += 1
                        a[f"{pat}_rec"] += info["level"] == "정지 권고"
                        a[f"{pat}_review"] += info["level"] in ("정지 권고", "확인 필요")
                    a["fraud_total"] += ev["fraud_total"]
                    a["fraud_rec"] += ev["fraud_recommended"]
                    a["false_rec"] += len(ev["false_recommendations"])
                    a["popular_lunch_rec"] += ev["benign_edge_levels"]["popular_lunch"] == "정지 권고"
                    a["normal_reviews"] += sum(1 for r in rep["rows"] if r["level"] == "확인 필요" and sim.truth.get(r["shop_id"]) not in fraud.FRAUD_PATTERNS)
            for name, a in agg.items():
                rows.append({
                    "split_style": style, "condition": label, "detector": name,
                    "split_recommended": f'{a["split_payment_rec"]}/{a["split_payment_total"]}',
                    "split_reviewed": f'{a["split_payment_review"]}/{a["split_payment_total"]}',
                    "card_cashing_reviewed": f'{a["card_cashing_review"]}/{a["card_cashing_total"]}',
                    "month_end_reviewed": f'{a["month_end_drain_review"]}/{a["month_end_drain_total"]}',
                    "all_fraud_recommended": f'{a["fraud_rec"]}/{a["fraud_total"]}',
                    "false_recommendations": a["false_rec"],
                    "popular_lunch_recommended": a["popular_lunch_rec"],
                    "normal_reviews_per_month": round(a["normal_reviews"] / N, 1),
                })
    return rows


def cap_effect(sim, tolerance: float, window: int = 30 * 60) -> dict:
    """수급자별 30분 창에서 합계가 아동 수 × 한도 × 허용치를 넘는 결제를 거부한다고 가정한다."""
    state: dict = {}
    legit = legit_rejected = 0
    legit_benef_hit: set = set()
    legit_amount_rejected = 0
    fraud_amount = defaultdict(int)
    fraud_blocked = defaultdict(int)
    for p in sim.payments:  # 시간순
        k = sim.children[p.beneficiary]
        start, spent = state.get(p.beneficiary, (None, 0))
        if start is None or p.ts - start >= window:
            start, spent = p.ts, 0
        allowed = spent + p.amount <= k * LIMIT * tolerance
        if allowed:
            spent += p.amount
        state[p.beneficiary] = (start, spent)
        role = sim.fraud_txs.get(p.tx)
        if role:
            fraud_amount[role] += p.amount
            if not allowed:
                fraud_blocked[role] += p.amount
        else:
            legit += 1
            if not allowed:
                legit_rejected += 1
                legit_amount_rejected += p.amount
                legit_benef_hit.add(p.beneficiary)
    return {"legit": legit, "legit_rejected": legit_rejected, "legit_amount_rejected": legit_amount_rejected,
            "legit_beneficiaries_hit": len(legit_benef_hit), "beneficiaries": len(sim.children),
            "fraud_amount": dict(fraud_amount), "fraud_blocked": dict(fraud_blocked)}


def run_cap():
    rows = []
    for style in ("limit", "evasive"):
        for tol in (1.0, 1.2, 1.5):
            tot = defaultdict(int)
            f_amt, f_blk = defaultdict(int), defaultdict(int)
            for seed in range(1, N + 1):
                sim = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END,
                                           camouflage=True, split_style=style)
                e = cap_effect(sim, tol)
                for k in ("legit", "legit_rejected", "legit_amount_rejected", "legit_beneficiaries_hit", "beneficiaries"):
                    tot[k] += e[k]
                for r, v in e["fraud_amount"].items():
                    f_amt[r] += v
                for r, v in e["fraud_blocked"].items():
                    f_blk[r] += v
            rows.append({
                "split_style": style, "tolerance": tol,
                "legit_payments_rejected_pct": round(100 * tot["legit_rejected"] / tot["legit"], 2),
                "legit_beneficiaries_hit_pct": round(100 * tot["legit_beneficiaries_hit"] / tot["beneficiaries"], 1),
                "legit_amount_rejected_per_month": round(tot["legit_amount_rejected"] / N),
                "fraud_amount_blocked_pct": {r: round(100 * f_blk[r] / f_amt[r], 1) for r in f_amt},
            })
    return rows


if __name__ == "__main__":
    t0 = time.time()
    detection = run_detection()
    cap = run_cap()
    out = {"note": "합성 데이터 실험 — 실제 성능이 아님", "seeds": N, "seconds": round(time.time() - t0, 1),
           "detection": detection, "cap_policy": cap}
    path = Path(__file__).resolve().parents[1] / "docs" / "exp_children.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out['seconds']}초 → {path}")
