"""부정사용 탐지를 여러 시드의 모의 한 달치 거래로 평가한다.

운영 설정 그대로(증명에서 공개된 아동 수 사용) 평가한다. 아동 수 유무 비교는 scripts/exp_children.py.
주의: 부정 패턴을 우리가 직접 심은 합성 데이터라 실제 성능을 뜻하지 않는다.
      "알려진 패턴을 안정적으로 잡는가", "정상인데 특이한 가맹점을 정지 권고하지 않는가"를 확인하는 용도다.
  .venv/bin/python scripts/eval_fraud.py [시드 수]   → docs/fraud_eval.json
"""
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import fraud  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
END = 1790000000  # 고정 시각 — 재현 가능하게
LIMIT, MONTHLY = 9000, 150000

per_seed = []
recall_hits = recall_total = 0
false_recs = Counter()
edge_levels: dict = {name: Counter() for name in fraud.BENIGN_EDGE}
pattern_hits: dict = {name: [0, 0] for name in fraud.FRAUD_PATTERNS}
ranks = []
t0 = time.time()
for seed in range(1, N + 1):
    pays, truth, merchants, children, _ = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END)
    rep = fraud.detect(pays, {m["shop_id"]: m for m in merchants}, max_per_payment=LIMIT, window_end=END, seed=seed, children=children)
    ev = fraud.evaluate(rep, truth)
    recall_hits += ev["fraud_recommended"]
    recall_total += ev["fraud_total"]
    if ev["false_recommendations"]:
        false_recs[seed] += len(ev["false_recommendations"])
    for name, level in ev["benign_edge_levels"].items():
        edge_levels[name][level] += 1
    for info in ev["fraud_ranks"].values():
        pattern_hits[info["pattern"]][1] += 1
        pattern_hits[info["pattern"]][0] += info["level"] == "정지 권고"
        ranks.append(info["rank"])
    base_normal_reviews = sum(1 for r in rep["rows"] if r["level"] == "확인 필요" and truth.get(r["shop_id"]) not in fraud.FRAUD_PATTERNS)
    per_seed.append({"seed": seed, "payments": rep["payments"], "counts": rep["counts"], "normal_reviews": base_normal_reviews, **ev})

normal_merchants = sum(sum(p["counts"].values()) for p in per_seed) - recall_total
summary = {
    "note": "합성 데이터 평가 — 실제 부정사용 탐지 성능이 아님",
    "seeds": N,
    "seconds": round(time.time() - t0, 1),
    "fraud_recommended": f"{recall_hits}/{recall_total}",
    "by_pattern": {k: f"{v[0]}/{v[1]}" for k, v in pattern_hits.items()},
    "fraud_rank_worst": max(r for r in ranks if r is not None),
    "false_recommendations_total": sum(false_recs.values()),
    "non_fraud_merchant_evaluations": normal_merchants,
    "seeds_with_false_recommendation": sorted(false_recs),
    "benign_edge_levels": {k: dict(v) for k, v in edge_levels.items()},
    "normal_reviews_per_month": round(sum(p["normal_reviews"] for p in per_seed) / N, 1),
    "merchants_scored_per_month": round(sum(sum(p["counts"].values()) for p in per_seed) / N, 1),
}
# 스트레스: 부정 가맹점을 평소 손님 많은 곳으로 위장하고, 부정 거래량을 줄여 가며 어디서 놓치는지 본다
stress = []
for intensity in (1.0, 0.5, 0.3, 0.2, 0.1):
    hits = total = false = review_hits = normal_reviews = note_hits = normal_notes = 0
    by_pat: dict = {name: [0, 0] for name in fraud.FRAUD_PATTERNS}
    by_pat_review: dict = {name: 0 for name in fraud.FRAUD_PATTERNS}
    fraud_share = []
    for seed in range(1, N + 1):
        pays, truth, merchants, children, _ = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY,
                                                                   window_end=END, intensity=intensity, camouflage=True)
        rep = fraud.detect(pays, {m["shop_id"]: m for m in merchants}, max_per_payment=LIMIT, window_end=END, seed=seed, children=children)
        ev = fraud.evaluate(rep, truth)
        hits += ev["fraud_recommended"]; total += ev["fraud_total"]; false += len(ev["false_recommendations"])
        feats = {r["shop_id"]: r for r in rep["rows"]}
        for info in ev["fraud_ranks"].values():
            by_pat[info["pattern"]][1] += 1
            by_pat[info["pattern"]][0] += info["level"] == "정지 권고"
            if info["level"] in ("정지 권고", "확인 필요"):
                review_hits += 1
                by_pat_review[info["pattern"]] += 1
            if info["level"] in ("정지 권고", "확인 필요", "참고"):
                note_hits += 1
        normal_reviews += sum(1 for r in rep["rows"] if r["level"] == "확인 필요" and truth.get(r["shop_id"]) not in fraud.FRAUD_PATTERNS)
        normal_notes += sum(1 for r in rep["rows"] if r["level"] == "참고" and truth.get(r["shop_id"]) not in fraud.FRAUD_PATTERNS)
        # 부정 가맹점 매출 중 부정 거래가 차지하는 비율(대략): 위장 트래픽 대비 주입량
        for s, role in truth.items():
            if role in fraud.FRAUD_PATTERNS and s in feats:
                f = feats[s]["features"]
                fraud_share.append(f["at_limit_share"])
    flagged_or_check = None
    stress.append({
        "intensity": intensity,
        "fraud_recommended": f"{hits}/{total}",
        "by_pattern": {k: f"{v[0]}/{v[1]}" for k, v in by_pat.items()},
        "false_recommendations": false,
        "fraud_flagged_any": f"{review_hits}/{total}",
        "by_pattern_flagged_any": {k: f"{v}/{by_pat[k][1]}" for k, v in by_pat_review.items()},
        "normal_reviews_per_month": round(normal_reviews / N, 1),
        "fraud_flagged_incl_note": f"{note_hits}/{total}",
        "normal_notes_per_month": round(normal_notes / N, 1),
        "median_at_limit_share_of_fraud_merchants": round(sorted(fraud_share)[len(fraud_share) // 2], 2) if fraud_share else None,
    })
summary["stress_camouflaged"] = stress

out = Path(__file__).resolve().parents[1] / "docs" / "fraud_eval.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps({"summary": summary, "per_seed": per_seed}, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=1))
