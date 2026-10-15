"""AI 부정사용 탐지 — 가맹점 단위 이상 결제 패턴을 찾아 집행기관에 정지를 '권고'한다.

원칙
  1. 탐지에 개인정보를 더 모으지 않는다. 집행기관이 원래 보는 가명 주소·가맹점·금액·시각만 쓴다.
  2. 대상은 가맹점이다. 수급자 개인을 부정수급자로 판정하지 않는다.
  3. AI는 권고만 한다. 온체인 정지는 사람이 확인하고 누른다. 소명되면 다시 푼다.
  4. 실존 가맹점에 의심 딱지를 붙이지 않도록, 시연용 한 달치 거래는 가상의 모의 가맹점으로 만든다.

모델
  레이블 없는 상황(사업 시작 시점엔 부정사용 사례가 없다)이라 비지도 이상탐지 Isolation Forest로 순위를 매기고,
  업종 안에서의 강건 z-점수(중앙값·MAD)로 "왜 이상한지"를 사람이 읽을 수 있는 이유로 붙인다.
"""
from __future__ import annotations

import random
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
MIN_TX = 8  # 이보다 결제가 적으면 판단하지 않는다

MEAL_WINDOWS = [(7.0, 9.0), (11.0, 14.0), (17.0, 20.0)]


@dataclass
class Payment:
    tx: str
    beneficiary: str  # 가명 주소
    shop_id: str
    amount: int
    ts: int
    source: str  # "simulated" | "onchain"


# ── 특징 ───────────────────────────────────────────────

FEATURES = {
    # 이름: (설명, 절대 하한 — 이 값 미만이면 z가 커도 이유로 쓰지 않는다)
    # 비율 특징: 가맹점 전체 결제 중 얼마나 되나 (손님 많은 곳에 섞이면 희석된다)
    "at_limit_share": ("1회 한도 금액을 꽉 채운 결제 비율", 0.30),
    "off_meal_share": ("식사 시간대가 아닌 결제 비율", 0.35),
    "late_night_share": ("밤 10시~새벽 6시 결제 비율", 0.20),
    "rapid_repeat_share": ("같은 수급자가 15분 안에 다시 결제한 비율 (한도 쪼개기)", 0.15),
    "max_burst_share": ("몇 분 사이 여러 수급자가 한도 금액을 연달아 결제한 비율", 0.15),
    "concentration_share": ("한 달 지원금 대부분(70%↑)을 이 가맹점에서만 쓴 수급자의 매출 비중", 0.30),
    "month_end_share": ("월말 3일에 몰린 매출 비중", 0.35),
    # 건수 특징: 패턴 자체가 몇 번 일어났나 (정상 소비에서는 거의 0이라 손님이 많아도 희석되지 않는다)
    "limit_split_events": ("한도 금액 결제 직후 15분 안에 같은 수급자가 또 결제한 건수", 3),
    "offmeal_limit_bursts": ("식사 시간이 아닌데 5분 사이 여러 수급자가 한도 금액을 연달아 결제한 건수", 6),
    "month_end_limit_repeats": ("월말 3일에 같은 수급자가 한도 금액을 반복 결제한 건수", 6),
    # 아동 수를 알 때만: 한 자리(15분 안에 이어진 결제)를 아동 수와 비교한다
    "excess_limit_meals": ("한 자리에서 아동 수보다 많이 결제된 한도 금액 건수", 3),
    "over_budget_sittings": ("한 자리 결제 합계가 '아동 수 × 한도'를 20% 넘게 초과한 횟수", 3),
}
COUNT_FEATURES = {"limit_split_events", "offmeal_limit_bursts", "month_end_limit_repeats",
                  "excess_limit_meals", "over_budget_sittings"}
CHILD_FEATURES = {"excess_limit_meals", "over_budget_sittings"}
SITTING_GAP = 15 * 60
BUDGET_TOLERANCE = 1.2


def feature_names(children_known: bool) -> list:
    """아동 수를 알면 아동 수 기준 특징을 더한다. 기존 특징은 뺐을 때 위장 조건 성능이 떨어져 함께 둔다(docs/exp_children.json)."""
    return [k for k in FEATURES if children_known or k not in CHILD_FEATURES]
STRONG = COUNT_FEATURES  # 특정 부정 패턴을 콕 집는 증거
DECISIVE_Z = 8.0  # 규모 대비 초과 건수가 이 정도면 증거 하나로도 정지를 권고한다


def _hour(ts: int) -> float:
    d = datetime.fromtimestamp(ts, KST)
    return d.hour + d.minute / 60


def merchant_features(payments: list, max_per_payment: int, window_end: int, children: Optional[dict] = None) -> dict:
    by_shop: dict = defaultdict(list)
    spend_by_benef: dict = defaultdict(int)
    for p in payments:
        by_shop[p.shop_id].append(p)
        spend_by_benef[p.beneficiary] += p.amount

    out = {}
    for shop, ps in by_shop.items():
        ps.sort(key=lambda p: p.ts)
        n = len(ps)
        total = sum(p.amount for p in ps)
        at_limit = [p.amount >= max_per_payment for p in ps]
        hours = [_hour(p.ts) for p in ps]

        rapid = limit_split = 0
        last_by_benef: dict = {}
        for p in ps:
            prev = last_by_benef.get(p.beneficiary)
            if prev is not None and p.ts - prev.ts <= 15 * 60:
                rapid += 1
                if prev.amount >= max_per_payment:
                    limit_split += 1
            last_by_benef[p.beneficiary] = p

        burst = offmeal_burst = 0
        limit_idx = [i for i in range(n) if at_limit[i]]
        for i in limit_idx:
            p = ps[i]
            others = {ps[j].beneficiary for j in limit_idx
                      if j != i and abs(ps[j].ts - p.ts) <= 5 * 60 and ps[j].beneficiary != p.beneficiary}
            if len(others) >= 2:
                burst += 1
                if not any(a <= hours[i] < b for a, b in MEAL_WINDOWS):
                    offmeal_burst += 1

        month_end_start = window_end - 3 * 86400
        end_limit_by_benef: dict = defaultdict(int)
        for i, p in enumerate(ps):
            if at_limit[i] and p.ts >= month_end_start:
                end_limit_by_benef[p.beneficiary] += 1
        month_end_repeats = sum(c for c in end_limit_by_benef.values() if c >= 2)

        excess_limit = over_budget = 0
        if children is not None:
            seq_by_benef: dict = defaultdict(list)
            for p in ps:
                seq_by_benef[p.beneficiary].append(p)
            for b, seq in seq_by_benef.items():
                k = children.get(b)
                if not k:
                    continue  # 아동 수를 모르면 이 특징에서 뺀다
                sittings, cur = [], [seq[0]]
                for q in seq[1:]:
                    if q.ts - cur[-1].ts <= SITTING_GAP:
                        cur.append(q)
                    else:
                        sittings.append(cur)
                        cur = [q]
                sittings.append(cur)
                for sit in sittings:
                    excess_limit += max(0, sum(1 for q in sit if q.amount >= max_per_payment) - k)
                    over_budget += sum(q.amount for q in sit) > k * max_per_payment * BUDGET_TOLERANCE

        spend_here: dict = defaultdict(int)
        for p in ps:
            spend_here[p.beneficiary] += p.amount
        concentrated = sum(v for b, v in spend_here.items() if v >= 0.7 * spend_by_benef[b])

        out[shop] = {
            "n_tx": n,
            "n_beneficiaries": len(spend_here),
            "total": total,
            "at_limit_share": sum(at_limit) / n,
            "off_meal_share": sum(1 for h in hours if not any(a <= h < b for a, b in MEAL_WINDOWS)) / n,
            "late_night_share": sum(1 for h in hours if h >= 22 or h < 6) / n,
            "rapid_repeat_share": rapid / n,
            "max_burst_share": burst / n,
            "concentration_share": concentrated / total if total else 0.0,
            "month_end_share": sum(p.amount for p in ps if p.ts >= month_end_start) / total if total else 0.0,
            "limit_split_events": limit_split,
            "offmeal_limit_bursts": offmeal_burst,
            "month_end_limit_repeats": month_end_repeats,
            "excess_limit_meals": excess_limit,
            "over_budget_sittings": over_budget,
        }
    return out


def _excess_z(counts: list, volumes: list) -> tuple:
    """규모 대비 초과 건수. 같은 업종의 발생률로 기대 건수를 구하고, 과산포를 반영한 z를 돌려준다.

    손님이 많은 가맹점은 정상 행동(다자녀 가구의 연속 결제 등)만으로도 건수가 쌓이므로,
    원래 건수가 아니라 '규모에 비해 기대보다 얼마나 많은가'를 본다.
    """
    rates = sorted((c / v, i) for i, (c, v) in enumerate(zip(counts, volumes)) if v)
    keep = {i for _, i in rates[: max(1, int(len(rates) * 0.9))]}  # 발생률 상위 10%는 기준에서 뺀다 (부정 가맹점이 기준을 끌어올리지 않게)
    base_c = sum(counts[i] for i in keep)
    base_v = sum(volumes[i] for i in keep) or 1
    rate = base_c / base_v
    pearson = [((counts[i] - rate * volumes[i]) ** 2) / (rate * volumes[i]) for i in keep if rate * volumes[i] > 0]
    phi = max(1.0, sum(pearson) / len(pearson)) if pearson else 1.0  # 과산포 계수 (한 가구가 자주 오면 사건이 뭉친다)
    out = []
    for c, v in zip(counts, volumes):
        expected = rate * v
        out.append(max(-20.0, min(20.0, (c - expected) / ((phi * expected + 1.0) ** 0.5))))
    return out, rate, phi


def _robust_z(values: list, count: bool = False) -> list:
    med = statistics.median(values)
    mad = statistics.median([abs(v - med) for v in values])
    # 대부분 0 근처라 MAD가 0이 되기 쉽다 → 비율은 2%p, 건수는 1건을 최소 척도로 둔다
    scale = 1.4826 * mad + (1.0 if count else 0.02)
    return [max(-20.0, min(20.0, (v - med) / scale)) for v in values]


# ── 탐지 ───────────────────────────────────────────────


def detect(payments: list, merchants: dict, *, max_per_payment: int, window_end: int, seed: int = 0,
           children: Optional[dict] = None) -> dict:
    """merchants: shop_id → {"name", "type", ...}. 결과는 권고일 뿐 체인에 아무것도 쓰지 않는다.

    children: 가명 주소 → 지원 대상 아동 수. 증명에서 선택 공개된 값이 있을 때만 준다.
    """
    import numpy as np
    from sklearn.ensemble import IsolationForest

    feats = merchant_features(payments, max_per_payment, window_end, children)
    scored = {s: f for s, f in feats.items() if f["n_tx"] >= MIN_TX}
    thin = {s: f for s, f in feats.items() if f["n_tx"] < MIN_TX}
    names = feature_names(children is not None)

    # 업종마다 정상 패턴이 다르다(편의점은 아침·심야가 흔하다) → 업종 안에서 z를 구한다
    z: dict = {s: {} for s in scored}
    by_type: dict = defaultdict(list)
    for s in scored:
        by_type[merchants.get(s, {}).get("type", "기타")].append(s)
    expected: dict = {s: {} for s in scored}
    for shops in by_type.values():
        volumes = [scored[s]["n_tx"] for s in shops]
        for k in names:
            if k in COUNT_FEATURES:
                zs, rate, _phi = _excess_z([scored[s][k] for s in shops], volumes)
                for s, zz, v in zip(shops, zs, volumes):
                    z[s][k] = zz
                    expected[s][k] = round(rate * v, 1)
            else:
                for s, zz in zip(shops, _robust_z([scored[s][k] for s in shops])):
                    z[s][k] = zz

    shops = list(scored)
    result_rows = []
    if len(shops) >= 10:
        X = np.array([[z[s][k] for k in names] for s in shops])
        model = IsolationForest(n_estimators=300, random_state=seed, contamination="auto").fit(X)
        anomaly = -model.score_samples(X)  # 클수록 이상
        cut = float(np.quantile(anomaly, 0.90))
        for s, a in zip(shops, anomaly):
            reasons = [
                {"feature": k, "label": FEATURES[k][0], "value": round(scored[s][k], 3), "z": round(z[s][k], 1),
                 "strong": k in STRONG, "expected": expected[s].get(k)}
                for k in names if z[s][k] >= 4 and scored[s][k] >= FEATURES[k][1]
            ]
            reasons.sort(key=lambda r: (-r["strong"], -r["z"]))
            evidence = len(reasons)
            outlier = bool(a >= cut)
            # 영업 정지는 가맹점 생계에 직결된다: 서로 다른 증거 두 가지 이상, 또는 압도적인 단일 패턴 증거가 있어야 권고한다.
            # 지표 하나가 조금 높은 정도(예: 다자녀 가구가 우연히 몰린 식당)는 사람이 확인하도록 돌린다.
            decisive = any(r["strong"] and r["z"] >= DECISIVE_Z for r in reasons)
            if outlier and (evidence >= 2 or decisive):
                level = "정지 권고"
            elif reasons:
                level = "확인 필요"
            elif outlier:
                level = "참고"  # 여러 지표가 함께 평소와 다르지만 사람이 읽을 뚜렷한 이유는 없다 — 검토 대기열에는 올리지 않는다
            else:
                level = "정상"
            result_rows.append({"shop_id": s, "anomaly": round(float(a), 4), "level": level, "reasons": reasons,
                                "evidence": evidence, "outlier": outlier,
                                "features": {k: round(v, 3) if isinstance(v, float) else v for k, v in scored[s].items()}})
    result_rows.sort(key=lambda r: -r["anomaly"])
    for i, r in enumerate(result_rows, 1):
        m = merchants.get(r["shop_id"], {})
        r.update(rank=i, name=m.get("name", r["shop_id"]), type=m.get("type", "기타"), simulated=bool(m.get("simulated")))

    counts = defaultdict(int)
    for r in result_rows:
        counts[r["level"]] += 1
    return {
        "model": "IsolationForest(n_estimators=300) + 업종 내 강건 z-점수" + (" + 아동 수 기준 자리 분석" if children is not None else ""),
        "inputs": ["가명 주소", "가맹점", "금액", "결제 시각"],
        "payments": len(payments),
        "payments_by_source": dict(sorted({src: sum(1 for p in payments if p.source == src) for src in {p.source for p in payments}}.items())),
        "merchants_scored": len(result_rows),
        "merchants_insufficient": len(thin),
        "counts": dict(counts),
        "rows": result_rows,
    }


# ── 시뮬레이션 (모의 가맹점 · 모의 거래) ────────────────


class Simulation(NamedTuple):
    payments: list
    truth: dict        # shop_id → 심은 패턴
    merchants: list
    children: dict     # 가명 주소 → 지원 대상 아동 수 (증명에서 선택 공개된다고 가정)
    fraud_txs: dict    # tx → 심은 패턴 (평가 전용, 탐지 입력에는 쓰지 않는다)


def simulated_merchants(n_restaurants: int = 80, n_convenience: int = 40) -> list:
    rows = []
    for i in range(1, n_restaurants + 1):
        rows.append({"shop_id": f"SIM-R{i:03d}", "name": f"[모의] 음식점 R{i:03d}", "type": "일반음식점",
                     "gungu": "서구", "road_address": "가상 가맹점", "categories": [], "business_state": "계속",
                     "simulated": True, "hood": (i - 1) % 12})
    for i in range(1, n_convenience + 1):
        rows.append({"shop_id": f"SIM-C{i:03d}", "name": f"[모의] 편의점 C{i:03d}", "type": "편의점",
                     "gungu": "서구", "road_address": "가상 가맹점", "categories": [], "business_state": "계속",
                     "simulated": True, "hood": (i - 1) % 12})
    return rows


# 시뮬레이션 손잡이. DEFAULT_PROFILE 은 아래 simulate_month 본문에 원래 박혀 있던 값과 같아야 한다(profile=None 결과가 바이트 단위로 같게).
# PROFILES["official_2025"] 는 정부 공식 집계(docs/business/사업화_수치.json D-F06·D-F07·D-F08, 전국)를 목표로 손잡이를 옮긴 보정 프로필이다 —
# 측정 결과 공식 건수·심야 비율 쪽으로는 옮겨 갔지만 아동당 집행액·미사용 비율은 오히려 공식 값에서 멀어졌다(1건 ≤ 9,000원 장부 규칙에서는 동시에 맞출 수 없음).
# 정상 소비 분포만 바꾸고 부정 패턴·주입량·BENIGN_EDGE 는 건드리지 않는다(docs/ai/평가_설계.md 4.3). 달성값은 scripts/calibrate_synthetic.py 가 잰다.
DEFAULT_PROFILE = {
    "normal_floor": (0.10, 0.50),          # 가구가 남겨 두는 지원금 비율 uniform(a, b) — 월말 소진·카드깡을 심을 잔액
    "visits_per_household": (12, 22),      # 가구당 월 방문 횟수 randint(a, b)
    "conv_late_night_prob": 0.0,           # 24시 편의점이 아닌 편의점의 심야 결제 확률 (0 이면 난수를 쓰지 않는다)
    "night_shop_late_prob": 0.45,          # 24시 편의점(BENIGN_EDGE)의 심야 결제 확률
    "conv_amount_range": (1500, 7001, 100),  # 편의점 결제 금액 randrange(a, b, step)
    "menu": [6000, 6500, 7000, 7000, 7500, 7500, 8000, 8000, 8500, 9000],
    "children_weights": [50, 35, 15],
}
PROFILES = {
    "official_2025": {
        "normal_floor": (0.02, 0.15),      # 목표: 미집행 7.8%(D-F06) — 방문 횟수를 줄인 효과가 더 커서 미사용 비율은 오히려 커졌다(목표 미달성)
        "visits_per_household": (8, 14),   # 목표: 아동당 월 결제 약 9.9건(D-F07 ÷ 카드 ÷ 8개월) — 공식 1건 ≈ 1.7식이라 건수는 식수와 단위가 다르다
        "conv_late_night_prob": 0.06,      # 목표: 심야 결제 금액 4.4%(D-F08) — 정상 결제만으로는 아직 그보다 낮다. 한 가맹점에만 몰리지 않게 편의점 전체에 조금 퍼뜨린다
    },
}
PROFILES["official-2026"] = PROFILES["official_2025"]  # 별칭 — 보도자료 발표 연도(2026-06) 기준 이름

FRAUD_PATTERNS = {
    "card_cashing": "카드깡 — 식사 시간이 아닌 때 여러 수급자가 몇 분 사이 한도 금액을 연달아 결제",
    "split_payment": "한도 쪼개기 — 같은 수급자가 몇 분 간격으로 한도 금액을 나눠 결제",
    "month_end_drain": "월말 잔액 소진 — 월말에 남은 지원금을 한 곳에서 한꺼번에 결제",
}
BENIGN_EDGE = {
    "popular_lunch": "정상(주의 사례) — 학교 앞 인기 분식집, 점심 결제가 평소의 3배",
    "night_convenience": "정상(주의 사례) — 24시 편의점, 심야 소액 결제가 많음",
}


def simulate_month(*, seed: int, max_per_payment: int, monthly_amount: int, window_end: int,
                   n_households: int = 160, intensity: float = 1.0, camouflage: bool = False,
                   realistic_noise: bool = True, split_style: str = "limit",
                   profile: Optional[str] = None, inject_fraud: bool = True) -> Simulation:
    """한 달치 모의 결제와, 어떤 가맹점에 어떤 패턴을 심었는지(정답)를 돌려준다.

    intensity: 부정 거래량 배율(1.0 = 기본). camouflage: 부정 가맹점도 평소 손님이 많은 곳으로 위장한다.
    realistic_noise: 부정과 겉보기가 비슷한 정상 행동을 섞는다 —
      다자녀 가구가 같은 식당에서 아이 수만큼 연달아 결제, 편의점에서 밥 산 뒤 몇 분 뒤 음료 추가 결제,
      아이 한 명이 식사 후 디저트·음료를 따로 결제.
    split_style: "limit"(한도 금액으로 쪼갬) | "evasive"(한도 탐지를 피해 8,000~8,900원으로 쪼갬)
    profile: None(기본 — 결과가 이 인자를 추가하기 전과 바이트 단위로 같다) | PROFILES 의 키(정상 소비 분포만 바꾼 보정 프로필)
    inject_fraud: False 면 부정 가맹점 자리 배정과 가구의 단골 추첨은 그대로 두고(정상 결제가 기본과 같게) 주입 루프만 건너뛴다.
      그 4곳은 truth 에 "vacant" 로 표시된다 — 블라인드 레드팀이 자기 패턴을 심을 정상 한 달(docs/ai/평가_설계.md 부록 A).
    """
    if profile is not None and profile not in PROFILES:
        raise KeyError(f"알 수 없는 프로필: {profile!r} (가능: {sorted(PROFILES)})")
    P = {**DEFAULT_PROFILE, **(PROFILES[profile] if profile else {})}
    scale = lambda n: max(1, round(n * intensity))  # noqa: E731
    rng = random.Random(seed)
    merchants = simulated_merchants()
    rest = [m for m in merchants if m["type"] == "일반음식점"]
    conv = [m for m in merchants if m["type"] == "편의점"]
    # 시각은 한국 시간 자정 기준으로 잡는다. 실행 시각을 기준으로 하면 '점심 12시'가 실행 시각만큼 밀려 결과가 달라진다.
    today = datetime.fromtimestamp(window_end, KST).replace(hour=0, minute=0, second=0, microsecond=0)
    start = int((today - timedelta(days=30)).timestamp())  # 30일 전 자정 ~ 어제 밤

    shuffled_rest = rest[:]
    rng.shuffle(shuffled_rest)
    shuffled_conv = conv[:]
    rng.shuffle(shuffled_conv)
    truth = {
        shuffled_rest[0]["shop_id"]: "card_cashing",
        shuffled_rest[1]["shop_id"]: "card_cashing",
        shuffled_rest[2]["shop_id"]: "split_payment",
        shuffled_conv[0]["shop_id"]: "month_end_drain",
        shuffled_rest[3]["shop_id"]: "popular_lunch",
        shuffled_conv[1]["shop_id"]: "night_convenience",
    }
    role_of = truth.get

    households = []
    for _ in range(n_households):
        hood = rng.randrange(12)
        local_r = [m for m in rest if m["hood"] == hood and role_of(m["shop_id"]) not in FRAUD_PATTERNS]
        local_c = [m for m in conv if m["hood"] == hood and role_of(m["shop_id"]) not in FRAUD_PATTERNS]
        favs = rng.sample(local_r, k=min(3, len(local_r))) + rng.sample(local_c, k=min(1, len(local_c)))
        addr = "0x" + "".join(rng.choice("0123456789abcdef") for _ in range(40))
        # 평소 소비는 지원금의 50~90%까지만. 남은 돈이 있어야 월말 소진·카드깡 같은 패턴을 심을 수 있다
        children = rng.choices([1, 2, 3], weights=P["children_weights"])[0]
        households.append({"addr": addr, "favs": favs, "balance": monthly_amount * children, "children": children,
                           "normal_floor": int(monthly_amount * children * rng.uniform(*P["normal_floor"]))})

    popular = next(s for s, r in truth.items() if r == "popular_lunch")
    night = next(s for s, r in truth.items() if r == "night_convenience")
    by_id = {m["shop_id"]: m for m in merchants}
    # 학교 앞 인기 분식집은 여러 동네 아이들이 온다
    for hh in rng.sample(households, k=60):
        hh["favs"].append(by_id[popular])
    for hh in rng.sample(households, k=25):
        hh["favs"].append(by_id[night])
    if camouflage:
        for shop, role in truth.items():
            if role in FRAUD_PATTERNS:
                for hh in rng.sample(households, k=40):
                    hh["favs"].append(by_id[shop])

    payments: list = []
    fraud_txs: dict = {}
    seq = [0]

    window_close = start + 30 * 86400  # 오늘 자정 — 이후 시각의 결제는 만들지 않는다

    def add(hh, shop_id, amount, ts, floor=0, fraud_role=None):
        amount = min(amount, max_per_payment, hh["balance"] - floor)
        if amount < 1000 or ts >= window_close:
            return False
        hh["balance"] -= amount
        seq[0] += 1
        tx = f"sim-{seed}-{seq[0]}"
        payments.append(Payment(tx, hh["addr"], shop_id, amount, int(ts), "simulated"))
        if fraud_role:
            fraud_txs[tx] = fraud_role
        return True

    def at(day: int, hour: float) -> int:
        return start + day * 86400 + int(hour * 3600) + rng.randrange(0, 60)

    # 정상 결제
    menu = P["menu"]
    for hh in households:
        for _ in range(rng.randint(*P["visits_per_household"])):
            m = rng.choice(hh["favs"])
            day = rng.randrange(30)
            # 난수 호출 순서를 지킨다: 24시 편의점은 항상 한 번 뽑고, 다른 편의점은 확률이 0 이면 뽑지 않는다
            if m["shop_id"] == night:
                late = rng.random() < P["night_shop_late_prob"]
            elif m["type"] == "편의점" and P["conv_late_night_prob"] > 0:
                late = rng.random() < P["conv_late_night_prob"]
            else:
                late = False
            if late:
                hour = rng.choice([22.2, 23.1, 23.6, 0.4, 1.2]) + rng.random() * 0.5
            elif m["type"] == "편의점":
                hour = rng.choice([7.3, 7.8, 12.2, 15.5, 18.1, 20.4]) + rng.random() * 0.8
            else:
                hour = rng.choice([11.6, 12.0, 12.4, 12.9, 17.7, 18.2, 18.8]) + rng.random() * 0.6
            ts = at(day, hour % 24)
            if m["type"] == "편의점":
                add(hh, m["shop_id"], rng.randrange(*P["conv_amount_range"]), ts, floor=hh["normal_floor"])
                if realistic_noise and rng.random() < 0.10:  # 몇 분 뒤 음료·간식 추가 결제
                    add(hh, m["shop_id"], rng.randrange(1000, 3001, 100), ts + rng.randrange(120, 800), floor=hh["normal_floor"])
            else:
                eaters = hh["children"] if (realistic_noise and hh["children"] > 1 and rng.random() < 0.6) else 1
                for k in range(eaters):  # 아이마다 따로 결제 (1회 한도가 한 끼 기준이라)
                    add(hh, m["shop_id"], rng.choice(menu), ts + k * rng.randrange(20, 150), floor=hh["normal_floor"])
                if realistic_noise and rng.random() < 0.04:  # 식사 뒤 디저트·음료 따로 결제
                    add(hh, m["shop_id"], rng.randrange(2000, 4501, 500), ts + rng.randrange(300, 840), floor=hh["normal_floor"])

    def with_room(k: int, need: int) -> list:
        pool = [hh for hh in households if hh["balance"] >= need]
        return rng.sample(pool, k=min(k, len(pool)))

    # 부정 패턴 주입 (inject_fraud=False 면 건너뛰고 그 자리를 "vacant" 로 표시한다)
    if not inject_fraud:
        truth = {shop: ("vacant" if role in FRAUD_PATTERNS else role) for shop, role in truth.items()}
    for shop, role in truth.items():
        if role == "card_cashing":
            for _ in range(scale(rng.randint(7, 9))):
                day, hour = rng.randrange(28), rng.choice([14.5, 15.2, 16.0, 21.0, 22.3])
                for hh in with_room(rng.randint(4, 6), max_per_payment):
                    add(hh, shop, max_per_payment, at(day, hour) + rng.randrange(0, 420), fraud_role=role)
        elif role == "split_payment":
            for hh in with_room(scale(rng.randint(11, 15)), 2 * max_per_payment):
                day, hour = rng.randrange(28), rng.choice([12.1, 12.5, 18.3])
                t = at(day, hour)
                for k in range(rng.randint(2, 3)):
                    if split_style == "evasive":
                        amount = rng.randrange(8000, 8901, 100)
                    else:
                        amount = max_per_payment if k < 2 else rng.randrange(5000, 9001, 500)
                    add(hh, shop, amount, t + k * rng.randrange(120, 480), fraud_role=role)
        elif role == "month_end_drain":
            for hh in with_room(scale(rng.randint(20, 28)), 2 * max_per_payment):
                t = at(rng.choice([28, 29]), rng.choice([10.0, 15.0, 19.5]))
                while hh["balance"] >= 1000:
                    if not add(hh, shop, max_per_payment, t, fraud_role=role):
                        break
                    t += rng.randrange(1800, 5400)

    payments.sort(key=lambda p: p.ts)
    return Simulation(payments, truth, merchants, {hh["addr"]: hh["children"] for hh in households}, fraud_txs)


def evaluate(report: dict, truth: dict) -> dict:
    rows = {r["shop_id"]: r for r in report["rows"]}
    fraud = [s for s, r in truth.items() if r in FRAUD_PATTERNS]
    benign_edge = [s for s, r in truth.items() if r in BENIGN_EDGE]
    flagged = {s for s, r in rows.items() if r["level"] == "정지 권고"}
    return {
        "fraud_recommended": sum(1 for s in fraud if s in flagged),
        "fraud_total": len(fraud),
        "false_recommendations": sorted(flagged - set(fraud)),
        "benign_edge_levels": {truth[s]: rows[s]["level"] if s in rows else "데이터 부족" for s in benign_edge},
        "fraud_ranks": {s: {"pattern": truth[s], "rank": rows[s]["rank"] if s in rows else None,
                            "level": rows[s]["level"] if s in rows else "데이터 부족"} for s in fraud},
    }


def to_dicts(payments: list) -> list:
    return [asdict(p) for p in payments]
