"""부정사용 탐지를 여러 시드의 모의 한 달치 거래로 평가하거나(기본), 실제 결제 파일에 돌린다(--real).

운영 설정 그대로(증명에서 공개된 아동 수 사용) 평가한다. 아동 수 유무 비교는 scripts/exp_children.py.
주의: 부정 패턴을 우리가 직접 심은 합성 데이터라 실제 성능을 뜻하지 않는다.
      "알려진 패턴을 안정적으로 잡는가", "정상인데 특이한 가맹점을 정지 권고하지 않는가"를 확인하는 용도다.
  .venv/bin/python scripts/eval_fraud.py [시드 수]                       → docs/fraud_eval.json
  .venv/bin/python scripts/eval_fraud.py --real 파일.csv [--map 매핑.json] [--out docs/fraud_real.json] [--names]
      실데이터에는 정답이 없다. 결과는 탐지율이 아니라 '검토 대기열 규모'다. 출력 JSON은 집계뿐이며
      가맹점 이름·ID는 --names 를 줄 때만 넣는다. 원본 subject 는 어디에도 쓰지 않는다(app/realdata.py).
"""
import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import fraud  # noqa: E402

END = 1790000000  # 고정 시각 — 재현 가능하게
LIMIT, MONTHLY = 9000, 150000


def run_synthetic(N: int) -> dict:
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

    out = ROOT / "docs" / "fraud_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "per_seed": per_seed}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return summary


def run_real(path: str, mapping: str, out_path: str, names: bool) -> dict:
    """실제 결제 파일을 탐지기에 넣는다. 정답이 없으므로 '얼마나 잡았나'가 아니라 '몇 곳을 사람이 봐야 하나'를 센다."""
    from app import realdata
    from app.config import load_settings

    settings = load_settings()
    ds = realdata.load_payments(path, mapping)
    if not ds.payments:
        sys.exit(f"유효한 결제가 없습니다. 버린 사유: {ds.report['dropped']} — 매핑({mapping or '추정 기본값'})을 확인하세요.")
    end = realdata.window_end(ds)
    rep = fraud.detect(ds.payments, ds.merchants, max_per_payment=settings.max_per_payment, window_end=end,
                       children=ds.children if ds.children else None)

    reasons: Counter = Counter()
    reasons_by_level: dict = {}
    by_type: dict = {}
    for r in rep["rows"]:
        for x in r["reasons"]:
            reasons[x["feature"]] += 1
            reasons_by_level.setdefault(r["level"], Counter())[x["feature"]] += 1
        by_type.setdefault(r["type"], Counter())[r["level"]] += 1
    top_reasons = [{"feature": k, "label": fraud.FEATURES[k][0], "merchants": v} for k, v in reasons.most_common()]
    queue = [r for r in rep["rows"] if r["level"] in ("정지 권고", "확인 필요")]

    result = {
        "note": "실데이터에는 정답이 없으므로 이 결과는 탐지율이 아니라 검토 대기열 규모다. 정지는 담당자가 확인하고 결정한다.",
        "settings": {"max_per_payment": settings.max_per_payment, "monthly_amount": settings.monthly_amount,
                     "note": "시연용 설정값 — 실제 사업 단가와 다르면 .env 에서 바꾼다"},
        "source": ds.report,
        "model": rep["model"],
        "inputs": rep["inputs"],
        "payments": rep["payments"],
        "window_end": end,
        "merchants_scored": rep["merchants_scored"],
        "merchants_insufficient": rep["merchants_insufficient"],
        "counts": rep["counts"],
        "review_queue": len(queue),
        "counts_by_type": {t: dict(c) for t, c in sorted(by_type.items())},
        "top_reasons": top_reasons,
        "reasons_by_level": {lv: dict(c) for lv, c in reasons_by_level.items()},
    }
    if names:
        result["rows"] = [{"rank": r["rank"], "shop_id": r["shop_id"], "name": r["name"], "type": r["type"], "level": r["level"],
                           "n_tx": r["features"]["n_tx"], "reasons": [x["label"] for x in r["reasons"]]} for r in rep["rows"]]
    else:
        result["rows_omitted"] = "가맹점 이름·ID는 --names 를 줄 때만 넣는다"

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    src = ds.report
    print(f"입력: {src['source_file']} ({src['format']}, {src['encoding']}) — {src['rows_in']}행 중 {src['rows_out']}건 사용, "
          f"버림 {src['dropped'] or '없음'}")
    print(f"기간: {src['date_range'][0]} ~ {src['date_range'][1]} · 가맹점 {src['merchants']} · 가명 {src['beneficiaries']} · "
          f"아동 수 {'있음 (' + str(src['children_covered']) + '명)' if src['children_known'] else '없음'} · 가명 키: {src['pseudonym_key_source']}")
    if src["guess"]:
        print("매핑: 추정 기본값 (default_mapping) — 실제 헤더와 다르면 --map 으로 고치세요")
    print(f"설정: 1회 한도 {settings.max_per_payment:,}원 · 월 {settings.monthly_amount:,}원 (시연용 설정값)")
    print(f"판정: 대상 {rep['merchants_scored']}곳 · 데이터 부족 {rep['merchants_insufficient']}곳 · "
          + " · ".join(f"{k} {v}" for k, v in rep["counts"].items()))
    print(f"검토 대기열(정지 권고 + 확인 필요): {len(queue)}곳")
    if top_reasons:
        print("자주 나온 이유:")
        for x in top_reasons[:6]:
            print(f"  {x['merchants']:>3}곳  {x['label']}")
    print()
    print("=" * 78)
    print("  실데이터에는 정답이 없으므로 이 결과는 탐지율이 아니라 검토 대기열 규모다.")
    print("  숫자를 '부정 N곳'으로 읽지 말 것 — 사람이 확인하기 전까지는 권고일 뿐이다.")
    print("=" * 78)
    print(f"→ {out}" + ("" if names else " (집계만 — 가맹점 이름·ID 없음)"))
    return result


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="부정사용 탐지 평가 (기본: 합성 시드 평가 / --real: 실제 결제 파일)")
    p.add_argument("seeds", nargs="?", type=int, default=30, help="합성 평가 시드 수 (기본 30)")
    p.add_argument("--real", metavar="PATH", help="실제 결제 파일 (CSV utf-8/cp949 또는 JSON 배열)")
    p.add_argument("--map", metavar="MAP.json", help="정규 필드 → 원본 컬럼 매핑 (없으면 DIP 추정 기본값)")
    p.add_argument("--out", default=str(ROOT / "docs" / "fraud_real.json"), help="--real 결과 JSON 경로")
    p.add_argument("--names", action="store_true", help="결과 JSON에 가맹점 이름·ID 포함 (기본은 집계만)")
    a = p.parse_args(argv)
    if a.real:
        run_real(a.real, a.map, a.out, a.names)
    else:
        run_synthetic(a.seeds)


if __name__ == "__main__":
    main()
