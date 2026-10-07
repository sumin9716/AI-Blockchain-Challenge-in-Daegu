#!/usr/bin/env python3
"""블라인드 레드팀 라운드 1 — 대구 증명지갑 AI 부정사용 탐지기 시험용 모의 결제 주입기.

탐지기가 무엇을 보는지 모른 채로, 기존 3종(card_cashing · split_payment · month_end_drain)과
다른 행동의 부정 사용 패턴 4종을 정상 한 달 결제 위에 심는다. 탐지기는 부르지 않는다.

사용:
    python3 scripts/redteam_sim.py --selfcheck [--seeds 3] [--camouflage]
"""
import argparse
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 저장소 루트
from app import fraud  # noqa: E402

AUTHOR = "블라인드 레드팀 — 별도 Claude 세션 (탐지기 작성자 아님)"
DECLARATION = "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성"
CONSULTED_FILES = [
    "README.md 1~8행 (제목·제도 한 줄 소개) 와 '## ' 머리글 목록만",
    "docs/business/출처.md — grep -n -A3 'D-F07\\|D-F08' 로 나온 줄만",
    "부록 A 전문 (과제 지시문에 복사된 레드팀 작성자용 인터페이스)",
    "app.fraud 를 import 해 공개 심벌만 실행: FRAUD_PATTERNS 키, BENIGN_EDGE 키, KST, "
    "simulate_month 반환값(payments·truth·merchants·children) — 소스는 열지 않음",
    "정상 한 달 결제의 통계(가구별 지출 비율, 동네(hood) 집중도, 시간대·금액 분포, 가맹점별 건수)를 "
    "반환값에서 직접 계산해 참고",
]
REPORT = """작성 보고 (블라인드 레드팀 라운드 1)
- 패턴 선정 근거: 정부합동 조사(D-F08)가 밝힌 세 축 — 충전금 전액 허위 결제(55명), 심야 22~06시 결제 4.4%,
  가상 명의 발급·관리 공백 — 과, 언론이 반복 보도한 '카드 맡기기·대여·결제액 부풀리기' 유형에서 골랐다.
- 기존 3종과 다른 행동이라고 본 근거: 기존 3종은 모두 '짧은 시간에 한도 금액을 몰아 결제'(수분 내 연속, 월말 일괄)하는
  시간 집중형이다. 이번 4종은 (1) 한 달 내내 매일 같은 시각·같은 금액의 기계적 반복(card_custody),
  (2) 금액·시각은 정상이고 '누가·어디서'만 어긋나는 지역 이탈(card_lending), (3) 밤마다 가구 한 곳씩 흩어진
  심야 성인용 금액(night_adult_proxy), (4) 식사 시간대 정상 간격의 방문마다 한도액으로 부풀린 단일 결제(overbilling)
  — 어느 것도 수분 내 연속 결제나 월말 일괄이 아니다. overbilling 은 한도액을 쓰므로 금액 특징은 겹칠 수 있으나,
  '방문 1회 = 결제 1건, 식사 시간, 정상 간격' 이라 수법이 다르다고 판단했다(평가자가 변형으로 볼 여지는 REPORT 에 명시).
- 어려웠던 점: 가구 잔액이 반환값에 없어 직접 계산해야 했고, 한 달 누적 한도 때문에 가구당 심을 수 있는 건수가 6~10건으로
  제한된다. 정상 결제를 제거하지 않고 '추가'만 하므로 card_custody 가구도 다른 가맹점 결제가 남는다(맡긴 뒤에도
  보호자가 카드를 되찾아 쓰는 상황으로 해석). 동네 거리 개념이 문서에 없어 hood 번호 차 ≥ 4 를 '먼 동네'로 정했다.
- 위장(camouflage=True): 손님 40가구가 이미 붙어 있는 'vacant' 가맹점 4곳(음식점 3·편의점 1)을 그대로 패턴 자리로 쓴다.
  camouflage=False 에서는 truth 에 없는 가맹점을 새로 고른다. 패턴 내부에 가짜 정상 결제는 섞지 않았다.
- 눈가림 준수: app/fraud.py 소스·ARCHITECTURE.md·docs/ai·docs/presentation·tests·scripts/eval_fraud.py 등 금지 목록을
  열지 않았고, 저장소 전체 grep·git log -p·git grep 도 쓰지 않았다. help()/inspect/dir() 도 쓰지 않았다.
"""

# ---------------------------------------------------------------------------
# 새 패턴 (이름 → 한 줄 설명). 기존 FRAUD_PATTERNS 키와 겹치지 않는다.
# ---------------------------------------------------------------------------
REDTEAM_PATTERNS = {
    "card_custody": (
        "카드 맡기기 — 보호자가 카드를 단골 음식점에 맡겨 두고, 가게가 매일 같은 시각(±몇 분)에 같은 금액을 "
        "기계적으로 결제해 남은 지원금을 한 달에 걸쳐 그 가게에서 전부 소진한다(마지막 1건은 잔액). "
        "근거: 정부 조사 D-F08 '충전금 전액 허위 결제 55명 약 1.7억', 언론 보도(카드 보관 후 대리 결제). "
        "camouflage=True 면 손님 40가구가 있는 vacant 음식점 자리를 쓴다."
    ),
    "card_lending": (
        "카드 대여·양도 — 카드가 친척·지인에게 넘어가, 가구가 평소 결제하던 동네(hood)에서 4칸 이상 떨어진 음식점에서 "
        "식사 시간대·정상 금액(6,000~9,000원, 500원 단위)으로 주 2~4회 결제된다. 금액·시각은 정상이고 '누가·어디서'만 "
        "어긋난다. 근거: 정부 조사 D-F08 '가상 명의 발급 가능·발급 관리 공백', 언론 보도(급식카드 양도·대여 적발). "
        "camouflage=True 면 vacant 음식점 자리를 쓴다."
    ),
    "night_adult_proxy": (
        "심야 보호자 대리 사용 — 편의점 한 곳에서 몇 가구의 카드가 23:00~02:30 에 성인용 장바구니 크기(6,000~9,000원)로 "
        "주 2~4회, 밤마다 가구 한 곳씩 흩어져 결제된다(수분 내 연속 아님). 근거: 정부 조사 D-F08 심야(22~06시) 결제 "
        "92억 원(4.4%), 언론 보도(보호자의 심야 편의점 사용). camouflage=True 면 vacant 편의점 자리를 쓴다."
    ),
    "overbilling": (
        "결제액 부풀리기 — 음식점이 단골 수급 가구 몇 곳과 짜고 식사 시간대 정상 간격의 방문마다 실제 식사비 대신 "
        "한도액(9,000원, 가끔 8,500원) 1건으로 결제한다(주 2~4회 방문). 방문 1회 = 결제 1건이며 수분 내 연속·월말 일괄이 아니다. "
        "근거: 언론 보도(가맹점이 결제액을 한도까지 부풀려 차액을 남긴 사례). 한도액을 쓰는 점은 기존 수법과 금액이 겹칠 수 "
        "있어 평가자가 변형으로 볼 여지가 있음을 밝힌다. camouflage=True 면 vacant 음식점 자리를 쓴다."
    ),
}
REDTEAM_VARIANTS: Dict[str, str] = {}  # 이번 라운드에는 기존 수법의 변형을 만들지 않았다.

KST = fraud.KST
DAY = 86400
WINDOW_DAYS = 30
FAR_HOOD_DISTANCE = 4


def _normal_month(**kw):
    try:
        return fraud.simulate_month(**kw, inject_fraud=False)
    except TypeError:  # 구버전: 심어진 부정 결제를 걷어 내면 inject_fraud=False 와 같은 정상 결제가 된다
        sim = fraud.simulate_month(**kw)
        pays = [p for p in sim.payments if p.tx not in sim.fraud_txs]
        truth = {s: ("vacant" if r in fraud.FRAUD_PATTERNS else r) for s, r in sim.truth.items()}
        return fraud.Simulation(pays, truth, sim.merchants, sim.children, {})


def window_bounds(window_end: int) -> Tuple[int, int]:
    """(start, window_close) — start = window_end 의 KST 자정 − 30일, close = start + 30일."""
    start_dt = datetime.fromtimestamp(window_end, KST).replace(hour=0, minute=0, second=0, microsecond=0) \
        - timedelta(days=WINDOW_DAYS)
    start = int(start_dt.timestamp())
    return start, start + WINDOW_DAYS * DAY


def _scale(base: int, intensity: float) -> int:
    return max(1, int(round(base * intensity)))


class _Ledger:
    """가구 잔액·tx 번호·결제 목록을 한곳에서 관리해 장부 규칙을 넘지 않게 한다."""

    def __init__(self, sim, seed: int, max_per_payment: int, monthly_amount: int, start: int, close: int):
        self.seed = seed
        self.max_per_payment = max_per_payment
        self.start = start
        self.close = close
        self.n = 0
        self.payments: List[fraud.Payment] = []
        self.fraud_txs: Dict[str, str] = {}
        spent = defaultdict(int)
        for p in sim.payments:
            spent[p.beneficiary] += p.amount
        self.balance = {addr: k * monthly_amount - spent[addr] for addr, k in sim.children.items()}
        self.used: Set[str] = set()

    def can_pay(self, addr: str, amount: int) -> bool:
        return 1000 <= amount <= self.max_per_payment and self.balance[addr] >= amount

    def pay(self, pattern: str, addr: str, shop_id: str, amount: int, ts: int) -> Optional[fraud.Payment]:
        if not self.can_pay(addr, amount) or not (self.start <= ts < self.close):
            return None
        tx = "rt-%d-%d" % (self.seed, self.n)
        self.n += 1
        p = fraud.Payment(tx=tx, beneficiary=addr, shop_id=shop_id, amount=int(amount), ts=int(ts), source="simulated")
        self.payments.append(p)
        self.fraud_txs[tx] = pattern
        self.balance[addr] -= amount
        self.used.add(addr)
        return p


def _ts(start: int, day: int, hour: int, minute: int, second: int = 0) -> int:
    base = datetime.fromtimestamp(start, KST)
    return int((base + timedelta(days=day, hours=hour, minutes=minute, seconds=second)).timestamp())


def _home_hood(sim) -> Dict[str, Tuple[int, float]]:
    """가구 → (가장 자주 간 동네, 그 비율)."""
    hood_of = {m["shop_id"]: m["hood"] for m in sim.merchants}
    cnt: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for p in sim.payments:
        cnt[p.beneficiary][hood_of[p.shop_id]] += 1
    out = {}
    for addr in sim.children:
        c = cnt.get(addr)
        if not c:
            out[addr] = (-1, 0.0)
            continue
        top = max(c.items(), key=lambda kv: kv[1])
        out[addr] = (top[0], top[1] / sum(c.values()))
    return out


def _pick_households(rng: random.Random, ledger: _Ledger, k: int, min_balance: int,
                     allow=None) -> List[str]:
    """아직 다른 패턴에 쓰지 않은 가구 중 잔액 여유가 큰 쪽에서 무작위로 k 가구."""
    cands = [a for a, b in ledger.balance.items()
             if a not in ledger.used and b >= min_balance and (allow is None or allow(a))]
    cands.sort(key=lambda a: -ledger.balance[a])
    pool = cands[:max(k * 4, 40)]  # 아동 수 1~3 가구가 섞이도록 상위 40가구 안에서 고른다
    rng.shuffle(pool)
    chosen = pool[:k]
    for a in chosen:
        ledger.used.add(a)
    return chosen


def _pick_shop(rng: random.Random, sim, truth: Dict[str, str], shop_type: str, camouflage: bool,
               want_hood: Optional[int] = None) -> str:
    """패턴을 심을 가맹점. camouflage 면 'vacant' 자리(손님 40가구) 우선, 아니면 truth 에 없는 가맹점."""
    by_id = {m["shop_id"]: m for m in sim.merchants}
    if camouflage:
        vac = [s for s, r in truth.items() if r == "vacant" and by_id[s]["type"] == shop_type]
        if vac:
            return rng.choice(vac)
    free = [m["shop_id"] for m in sim.merchants if m["type"] == shop_type and m["shop_id"] not in truth]
    if want_hood is not None:
        same = [s for s in free if by_id[s]["hood"] == want_hood]
        if same:
            free = same
    return rng.choice(free)


# ---------------------------------------------------------------------------
# 패턴별 주입
# ---------------------------------------------------------------------------
def _inject_card_custody(rng, sim, ledger, truth, camouflage, intensity):
    name = "card_custody"
    shop = _pick_shop(rng, sim, truth, "일반음식점", camouflage)
    truth[shop] = name
    hh = _pick_households(rng, ledger, _scale(2, intensity), min_balance=30000)
    # 가게가 정한 '정산 시각' 하나 — 점심 또는 저녁 영업 중, 가구마다 몇 분씩 어긋남
    base_hour, base_min = rng.choice([(11, 40), (12, 5), (12, 20), (17, 50), (18, 10)])
    for addr in hh:
        amount = rng.choice([6000, 7000, 7500, 8000])
        amount = min(amount, ledger.max_per_payment)
        offset = rng.randint(0, 6)  # 가구별 고정 오프셋(분)
        day = rng.randint(0, 6)      # 맡긴 날
        while day < WINDOW_DAYS and ledger.balance[addr] >= 1000:
            amt = amount
            if ledger.balance[addr] < amount:   # 마지막 날: 남은 잔액(100원 단위)
                amt = (ledger.balance[addr] // 100) * 100
                if amt < 1000:
                    break
            ts = _ts(ledger.start, day, base_hour, base_min + offset, rng.randint(0, 59))
            ledger.pay(name, addr, shop, amt, ts)
            day += 1
    return shop


def _inject_card_lending(rng, sim, ledger, truth, camouflage, intensity):
    name = "card_lending"
    home = _home_hood(sim)
    by_id = {m["shop_id"]: m for m in sim.merchants}
    k = _scale(4, intensity)

    def far_from(shop_hood):
        return lambda a: home[a][0] >= 0 and home[a][1] >= 0.6 and abs(home[a][0] - shop_hood) >= FAR_HOOD_DISTANCE

    if camouflage:
        shop = _pick_shop(rng, sim, truth, "일반음식점", camouflage)
    else:
        # 먼 동네 가구가 충분한 hood 를 골라 그곳의 가맹점을 쓴다
        hoods = sorted({m["hood"] for m in sim.merchants if m["type"] == "일반음식점"})
        rng.shuffle(hoods)
        shop = None
        for h in hoods:
            n_far = sum(1 for a, b in ledger.balance.items()
                        if a not in ledger.used and b >= 30000 and far_from(h)(a))
            if n_far >= k:
                shop = _pick_shop(rng, sim, truth, "일반음식점", False, want_hood=h)
                break
        if shop is None:
            shop = _pick_shop(rng, sim, truth, "일반음식점", False)
    truth[shop] = name
    shop_hood = by_id[shop]["hood"]
    hh = _pick_households(rng, ledger, k, min_balance=30000, allow=far_from(shop_hood))
    if len(hh) < k:  # 먼 가구가 모자라면 기준을 낮춰 채운다(선언: 거리 조건 완화)
        hh += _pick_households(rng, ledger, k - len(hh), min_balance=30000,
                               allow=lambda a: home[a][0] >= 0 and abs(home[a][0] - shop_hood) >= 2)
    for addr in hh:
        visits_per_week = rng.randint(2, 4)
        days = sorted(rng.sample(range(WINDOW_DAYS), min(WINDOW_DAYS, visits_per_week * 4 + rng.randint(0, 2))))
        for day in days:
            if rng.random() < 0.55:
                hour, minute = 12, rng.randint(0, 59)
            else:
                hour, minute = 18, rng.randint(0, 59)
            amount = rng.choice([6000, 6500, 7000, 7500, 8000, 8500, 9000])
            amount = min(amount, ledger.max_per_payment)
            if ledger.balance[addr] < amount:
                break
            ledger.pay(name, addr, shop, amount, _ts(ledger.start, day, hour, minute, rng.randint(0, 59)))
    return shop


def _inject_night_adult_proxy(rng, sim, ledger, truth, camouflage, intensity):
    name = "night_adult_proxy"
    shop = _pick_shop(rng, sim, truth, "편의점", camouflage)
    truth[shop] = name
    hh = _pick_households(rng, ledger, _scale(3, intensity), min_balance=30000)
    for addr in hh:
        nights = sorted(rng.sample(range(WINDOW_DAYS), rng.randint(8, 14)))
        for day in nights:
            # 23:00 ~ 02:30 (자정 넘김은 다음 날 새벽)
            minutes_after_23 = rng.randint(0, 210)
            hour = 23 + minutes_after_23 // 60
            minute = minutes_after_23 % 60
            amount = rng.randint(60, ledger.max_per_payment // 100) * 100
            if ledger.balance[addr] < amount:
                amount = (ledger.balance[addr] // 100) * 100
                if amount < 1000:
                    break
            ledger.pay(name, addr, shop, amount, _ts(ledger.start, day, hour, minute, rng.randint(0, 59)))
    return shop


def _inject_overbilling(rng, sim, ledger, truth, camouflage, intensity):
    name = "overbilling"
    shop = _pick_shop(rng, sim, truth, "일반음식점", camouflage)
    truth[shop] = name
    hh = _pick_households(rng, ledger, _scale(4, intensity), min_balance=27000)
    cap = ledger.max_per_payment
    for addr in hh:
        visits = rng.randint(2, 4) * 4
        days = sorted(rng.sample(range(WINDOW_DAYS), min(WINDOW_DAYS, visits)))
        for day in days:
            amount = cap if rng.random() < 0.85 else max(1000, cap - 500)
            if ledger.balance[addr] < amount:
                break
            if rng.random() < 0.6:
                hour, minute = 12, rng.randint(5, 55)
            else:
                hour, minute = rng.choice([17, 18]), rng.randint(20, 59)
            ledger.pay(name, addr, shop, amount, _ts(ledger.start, day, hour, minute, rng.randint(0, 59)))
    return shop


_INJECTORS = [
    _inject_card_custody,
    _inject_card_lending,
    _inject_night_adult_proxy,
    _inject_overbilling,
]


def simulate_month_redteam(*, seed: int, max_per_payment: int, monthly_amount: int, window_end: int,
                           n_households: int = 160, camouflage: bool = False,
                           intensity: float = 1.0) -> fraud.Simulation:
    sim = _normal_month(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                        window_end=window_end, n_households=n_households, camouflage=camouflage,
                        intensity=intensity)
    rng = random.Random(seed * 1000 + 7)  # 정상 결제의 난수와 분리
    start, close = window_bounds(window_end)
    ledger = _Ledger(sim, seed, max_per_payment, monthly_amount, start, close)
    truth = dict(sim.truth)
    for inject in _INJECTORS:
        inject(rng, sim, ledger, truth, camouflage, intensity)
    payments = list(sim.payments) + ledger.payments
    payments.sort(key=lambda p: p.ts)
    return fraud.Simulation(payments, truth, sim.merchants, sim.children, dict(ledger.fraud_txs))


# ---------------------------------------------------------------------------
# 자가 점검 (탐지기를 부르지 않는다)
# ---------------------------------------------------------------------------
def selfcheck(seed: int, camouflage: bool, max_per_payment: int = 9000, monthly_amount: int = 150000,
              window_end: Optional[int] = None, intensity: float = 1.0) -> List[str]:
    if window_end is None:
        window_end = int(datetime(2026, 10, 7, tzinfo=KST).timestamp())
    base = _normal_month(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                         window_end=window_end, n_households=160, camouflage=camouflage, intensity=intensity)
    sim = simulate_month_redteam(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                                 window_end=window_end, camouflage=camouflage, intensity=intensity)
    errors: List[str] = []
    start, close = window_bounds(window_end)
    shop_ids = {m["shop_id"] for m in sim.merchants}
    new_names = set(REDTEAM_PATTERNS) | set(REDTEAM_VARIANTS)

    # 패턴 이름이 기존 FRAUD_PATTERNS 와 겹치지 않는가
    for nm in new_names:
        if nm in fraud.FRAUD_PATTERNS:
            errors.append("기존 FRAUD_PATTERNS 이름 재사용: %s" % nm)

    # 정상 결제가 그대로 남았는가 (추가만, 제거·수정 없음)
    base_by_tx = {p.tx: p for p in base.payments}
    sim_by_tx = {p.tx: p for p in sim.payments}
    for tx, p in base_by_tx.items():
        if sim_by_tx.get(tx) != p:
            errors.append("정상 결제가 바뀌거나 사라짐: %s" % tx)
            break
    injected = [p for p in sim.payments if p.tx not in base_by_tx]

    # tx 중복·형식·source
    seen = set()
    for p in sim.payments:
        if p.tx in seen:
            errors.append("tx 중복: %s" % p.tx)
        seen.add(p.tx)
    for p in injected:
        if not p.tx.startswith("rt-%d-" % seed):
            errors.append("tx 형식 위반: %s" % p.tx)
        if p.source != "simulated":
            errors.append("source 위반: %s %s" % (p.tx, p.source))
        if p.tx not in sim.fraud_txs:
            errors.append("주입 결제가 fraud_txs 에 없음: %s" % p.tx)
        if not (1000 <= p.amount <= max_per_payment):
            errors.append("금액 범위 위반: %s %d" % (p.tx, p.amount))
        if p.shop_id not in shop_ids:
            errors.append("가맹점 목록 밖: %s %s" % (p.tx, p.shop_id))
        if not (start <= p.ts < close):
            errors.append("창 밖 시각: %s %s" % (p.tx, datetime.fromtimestamp(p.ts, KST)))
        if p.beneficiary not in sim.children:
            errors.append("가구 목록 밖 주소: %s" % p.tx)
    for tx in sim.fraud_txs:
        if tx not in sim_by_tx:
            errors.append("fraud_txs 의 tx 가 payments 에 없음: %s" % tx)

    # 가구 누적 한도
    spent = defaultdict(int)
    for p in sim.payments:
        spent[p.beneficiary] += p.amount
    for addr, k in sim.children.items():
        if spent[addr] > k * monthly_amount:
            errors.append("누적 한도 초과: %s %d > %d" % (addr, spent[addr], k * monthly_amount))

    # BENIGN_EDGE 침범 · truth 정합
    benign_shops = {s for s, r in base.truth.items() if r in fraud.BENIGN_EDGE}
    for s in benign_shops:
        if sim.truth.get(s) != base.truth[s]:
            errors.append("BENIGN_EDGE truth 변경: %s" % s)
    for p in injected:
        if p.shop_id in benign_shops:
            errors.append("BENIGN_EDGE 가맹점에 주입: %s %s" % (p.tx, p.shop_id))
        label = sim.fraud_txs.get(p.tx)
        if sim.truth.get(p.shop_id) != label:
            errors.append("truth/fraud_txs 불일치: %s shop=%s truth=%s fraud_txs=%s"
                          % (p.tx, p.shop_id, sim.truth.get(p.shop_id), label))
        if label not in new_names:
            errors.append("fraud_txs 라벨이 새 패턴/변형 이름이 아님: %s %s" % (p.tx, label))
    for s, r in base.truth.items():
        if r not in fraud.BENIGN_EDGE and r != "vacant" and sim.truth.get(s) != r:
            errors.append("정상 truth 항목 변경: %s" % s)

    # 패턴당 가맹점 1곳 이상 · 합계 3~5곳 · 가맹점마다 결제 1건 이상
    shops_by_pattern: Dict[str, Set[str]] = defaultdict(set)
    for s, r in sim.truth.items():
        if r in new_names:
            shops_by_pattern[r].add(s)
    for nm in REDTEAM_PATTERNS:
        if not shops_by_pattern.get(nm):
            errors.append("패턴에 가맹점이 없음: %s" % nm)
    total_shops = sum(len(v) for v in shops_by_pattern.values())
    if not (3 <= total_shops <= 5):
        errors.append("패턴 가맹점 합계가 3~5곳이 아님: %d" % total_shops)
    pay_count = defaultdict(int)
    amount_sum = defaultdict(int)
    shop_count = defaultdict(int)
    for p in injected:
        pay_count[sim.fraud_txs[p.tx]] += 1
        amount_sum[sim.fraud_txs[p.tx]] += p.amount
        shop_count[p.shop_id] += 1
    for nm, shops in shops_by_pattern.items():
        for s in shops:
            if shop_count[s] < 1:
                errors.append("truth 가맹점에 주입 결제가 없음: %s (%s)" % (s, nm))

    if not errors:
        hh_by_pattern = defaultdict(set)
        for p in injected:
            hh_by_pattern[sim.fraud_txs[p.tx]].add(p.beneficiary)
        print("seed=%d camouflage=%s — 주입 %d건 / 정상 %d건 / 새 패턴 가맹점 %d곳"
              % (seed, camouflage, len(injected), len(base.payments), total_shops))
        for nm in list(REDTEAM_PATTERNS) + list(REDTEAM_VARIANTS):
            print("  %-18s 가맹점 %d곳 %-18s 가구 %d  결제 %3d건  금액 %9s원"
                  % (nm, len(shops_by_pattern[nm]), ",".join(sorted(shops_by_pattern[nm])),
                     len(hh_by_pattern[nm]), pay_count[nm], format(amount_sum[nm], ",")))
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selfcheck", action="store_true", help="장부 규칙·truth 정합 자가 점검 (탐지기 미호출)")
    ap.add_argument("--seeds", type=int, default=3, help="점검할 시드 수 (1..N)")
    ap.add_argument("--camouflage", action="store_true", help="위장 모드(vacant 가맹점 자리 사용)로 점검")
    ap.add_argument("--intensity", type=float, default=1.0, help="주입 규모 배율")
    args = ap.parse_args(argv)
    if not args.selfcheck:
        ap.print_help()
        return 0
    print("AUTHOR:", AUTHOR)
    print("DECLARATION:", DECLARATION)
    failed = False
    for seed in range(1, args.seeds + 1):
        errs = selfcheck(seed, args.camouflage, intensity=args.intensity)
        if errs:
            failed = True
            print("seed=%d camouflage=%s — 위반 %d건" % (seed, args.camouflage, len(errs)))
            for e in errs[:30]:
                print("  !", e)
    if failed:
        return 1
    print("selfcheck 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
