"""실제 결제 파일에서 합성 평가(docs/ai/metrics.json)와 같은 단위·점수·운영점으로 지표를 낸다.

단위는 가맹점-월(달력월, 한국 시간)이고 점수 (a)(b)(c)·운영점 OP1~OP3·IF 상위 10% 의 정의는 scripts/eval_metrics.py 를 그대로 쓴다.

- 기본(라벨 없음): 실데이터에는 정답이 없으므로 라벨이 필요 없는 칸만 낸다 — 달마다 판정 대상·보류 가맹점 수,
  등급별 월평균 가맹점 수(검토 부담), 운영점별 월평균 걸린 가맹점 수. 탐지율이 아니다.
- --labels 확인결과.csv (열: shop_id,label[,month] — label 1 = 부정 확인, 0 = 정상 확인, month = YYYY-MM):
  담당자 확인 결과가 쌓이면 같은 정의로 ROC AUC · PR AUC · 운영점 혼동행렬 · 신뢰구간을 낸다.
  확인은 탐지기가 올린 가맹점 위주로 이루어지므로(확인 편향) 놓친 부정은 보이지 않는다 — 결과 JSON 에 그대로 적는다.

  .venv/bin/python scripts/eval_real_metrics.py --real 반출본.csv --map mapping.json \\
      [--labels 확인결과.csv] [--unlabeled drop|negative] [--bootstrap 1000] [--out docs/ai/real_metrics.json]

개인정보: app/realdata.py 의 정책 그대로(매핑에 없는 컬럼은 읽지 않음, 회원 식별값은 HMAC 가명). 결과에는 집계만 남고 가맹점 ID 도 넣지 않는다.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from app import fraud, realdata  # noqa: E402
import eval_metrics as em  # noqa: E402

POS, NEG = "confirmed_fraud", "confirmed_normal"


def month_key(ts: int) -> str:
    return datetime.fromtimestamp(ts, fraud.KST).strftime("%Y-%m")


def next_month_start(key: str) -> int:
    y, m = int(key[:4]), int(key[5:])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return int(datetime(y, m, 1, tzinfo=fraud.KST).timestamp())


def load_labels(path: str, prefix: str) -> Dict[Tuple[Optional[str], str], int]:
    """(month 또는 None, shop_id) → 0/1. shop_id 는 원본 그대로 또는 접두어가 붙은 값 모두 받는다."""
    out: Dict[Tuple[Optional[str], str], int] = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            sid = (row.get("shop_id") or "").strip()
            lab = (row.get("label") or "").strip()
            if not sid or lab not in ("0", "1"):
                raise ValueError(f"라벨 파일 행이 올바르지 않습니다(shop_id,label[,month], label 은 0/1): {row}")
            if prefix and not sid.startswith(prefix):
                sid = prefix + sid
            mon = (row.get("month") or "").strip() or None
            out[(mon, sid)] = int(lab)
    return out


def run(real: str, mapping: Optional[str] = None, labels: Optional[str] = None, unlabeled: str = "drop",
        bootstrap: int = 1000, max_per_payment: Optional[int] = None) -> dict:
    from app.config import load_settings

    limit = max_per_payment or load_settings().max_per_payment
    ds = realdata.load_payments(real, mapping)
    if not ds.payments:
        raise SystemExit(f"유효한 결제가 없습니다. 버린 사유: {ds.report['dropped']}")
    prefix = ds.report["mapping_used"]["shop_id_prefix"]
    by_month: Dict[str, list] = defaultdict(list)
    for p in ds.payments:
        by_month[month_key(p.ts)].append(p)
    months = sorted(by_month)
    last_end = realdata.window_end(ds)
    lab = load_labels(labels, prefix) if labels else None
    merchants_list = list(ds.merchants.values())

    rows_all = []
    month_info = []
    for i, mk in enumerate(months):
        pays = by_month[mk]
        end = min(next_month_start(mk), last_end + 1) if mk == months[-1] else next_month_start(mk)
        rep = fraud.detect(pays, ds.merchants, max_per_payment=limit, window_end=end, seed=i,
                           children=ds.children if ds.children else None)
        truth = {}
        if lab is not None:
            for m in merchants_list:
                v = lab.get((mk, m["shop_id"]), lab.get((None, m["shop_id"])))
                if v is not None:
                    truth[m["shop_id"]] = POS if v == 1 else NEG
        active = {p.shop_id for p in pays}
        sim = SimpleNamespace(truth=truth, payments=pays, fraud_txs={}, merchants=[m for m in merchants_list if m["shop_id"] in active])
        rows = em.month_rows(sim, rep, {POS}, i)
        if lab is not None:
            for r in rows:
                r["labeled"] = r["shop_id"] in truth
        rows_all.extend(rows)
        month_info.append({"month": mk, "payments": len(pays), "merchants_active": len(active),
                           "scored": rep["merchants_scored"], "insufficient": rep["merchants_insufficient"], "counts": rep["counts"]})

    n_months = len(months)
    scored = [r for r in rows_all if r["scored"]]
    lv = {name: round(sum(1 for r in scored if r["level_name"] == name) / n_months, 4) for name in em.LEVELS}
    lv[em.UNSCORED] = round(sum(1 for r in rows_all if not r["scored"]) / n_months, 4)
    ops = {}
    for op, spec in em.OPERATING_POINTS.items():
        if op == "suspend":
            hit = sum(1 for r in scored if r["level_name"] == "정지 권고")
        elif op == "review":
            hit = sum(1 for r in scored if r["evidence"] >= 1)
        elif op == "note":
            hit = sum(1 for r in scored if em.LEVEL_ORD.get(r["level_name"], -1) >= 1)
        else:
            hit = sum(1 for r in scored if r["outlier"])
        ops[op] = {"label": spec["label"], "flagged_per_month": round(hit / n_months, 4), "flagged_total": hit}

    out = {
        "note": "실데이터 — 라벨이 없으면 탐지율이 아니라 검토 대기열 규모다. 정지는 담당자가 확인하고 결정한다.",
        "unit": "가맹점-월 (달력월, 한국 시간)",
        "definitions": "scripts/eval_metrics.py 의 점수·운영점 정의를 그대로 씀 (docs/ai/평가_설계.md 2절)",
        "settings": {"max_per_payment": limit, "min_tx": fraud.MIN_TX},
        "source": {k: ds.report[k] for k in ("rows_in", "rows_out", "dropped", "merchants", "beneficiaries", "children_known", "pseudonym_key_source", "date_range") if k in ds.report},
        "months": month_info,
        "merchant_months": {"total": len(rows_all), "scored": len(scored), "unscored": len(rows_all) - len(scored)},
        "levels_per_month": lv,
        "operating_points_unlabeled": ops,
    }
    if lab is not None:
        use = [r for r in rows_all if r.get("labeled")] if unlabeled == "drop" else rows_all
        pos = sum(r["y"] for r in use if r["scored"])
        neg = sum(1 for r in use if r["scored"] and not r["y"])
        out["labels"] = {"file_rows": len(lab), "unlabeled": unlabeled, "used_merchant_months": len(use), "scored_pos": pos, "scored_neg": neg,
                         "bias_note": "확인은 탐지기가 올린 가맹점 위주로 이루어지므로(확인 편향) 놓친 부정은 음성 또는 제외로 들어간다 — 재현율이 실제보다 높게 보일 수 있다"
                                      + (" · unlabeled=negative 는 확인하지 않은 가맹점을 모두 정상으로 본다는 가정" if unlabeled == "negative" else "")}
        if pos and neg:
            ca = em.CondArrays(use, "scored", list(range(n_months)))
            out["labeled_metrics"] = em.condition_metrics(ca, bootstrap if n_months > 1 else 0, 0, [POS])
            out["labeled_metrics"].pop("per_month", None)
        else:
            out["labeled_metrics"] = None
            out["labels"]["why_no_metrics"] = "판정 대상 가맹점-월에 양성과 음성이 모두 있어야 ROC·PR 을 낼 수 있다"
    return out


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="실제 결제 파일 → 합성 평가와 같은 정의의 가맹점-월 지표 (라벨이 있으면 ROC·PR·혼동행렬)")
    p.add_argument("--real", required=True, help="실제 결제 파일 (CSV utf-8/cp949 또는 JSON 배열)")
    p.add_argument("--map", default=None, help="매핑 JSON (없으면 DIP 추정 기본값)")
    p.add_argument("--labels", default=None, help="담당자 확인 결과 CSV: shop_id,label[,month]")
    p.add_argument("--unlabeled", choices=["drop", "negative"], default="drop", help="라벨 없는 가맹점-월: 제외(기본) 또는 정상으로 봄")
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--out", default=str(ROOT / "docs" / "ai" / "real_metrics.json"))
    a = p.parse_args(argv)
    res = run(a.real, a.map, a.labels, a.unlabeled, a.bootstrap)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    mm = res["merchant_months"]
    print(f"가맹점-월 {mm['total']} (판정 {mm['scored']} · 보류 {mm['unscored']}), {len(res['months'])}개월")
    print("등급별 월평균: " + " · ".join(f"{k} {v}" for k, v in res["levels_per_month"].items()))
    print("운영점 월평균: " + " · ".join(f"{v['label']} {v['flagged_per_month']}" for v in res["operating_points_unlabeled"].values()))
    lm = res.get("labeled_metrics")
    if lm:
        a_ = lm["auc"]["level"]
        s = lm["operating_points"]["suspend"]
        print(f"라벨 지표 — 운영 점수 ROC AUC {a_['roc']} · PR AUC {a_['ap']} · 정지 권고 TP/FP/FN/TN {s['tp']}/{s['fp']}/{s['fn']}/{s['tn']}")
    elif "labels" in res:
        print(f"라벨 지표 없음: {res['labels'].get('why_no_metrics')}")
    else:
        print("라벨 없음 — 탐지율이 아니라 검토 대기열 규모입니다.")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
