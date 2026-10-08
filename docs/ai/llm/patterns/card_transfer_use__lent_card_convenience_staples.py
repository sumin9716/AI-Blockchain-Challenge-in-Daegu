# -*- coding: utf-8 -*-
"""LLM 레드팀 생성기 — card_transfer_use / lent_card_convenience_staples

대여 카드 편의점 생필품: 빌려준 카드로 성인이 편의점에서 생필품성 구매를 반복한다
근거(Claude 작성, 사람이 검증하지 않음): 언론 보도: 급식카드 대여 후 편의점 사용 사례
위장 정도: mid

본문(inject)은 Claude(claude-opus-5-5)가 탐지기 특징(app/fraud.py 의 FEATURES·detect)과 평가 결과를 보지 않고
docs/ai/평가_설계.md 부록 A 인터페이스와 이 시나리오 명세만 보고 썼다. 머리(도우미)와 꼬리(진입점)는
scripts/llm_patterns.py 가 붙인 고정 틀이다. 합성 데이터 생성용 — 실제 결제·실제 사례가 아니다.
"""
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

try:
    from app import fraud
except ImportError:  # python -I 로 직접 실행할 때 — 저장소 루트를 찾아 넣는다
    for _p in Path(__file__).resolve().parents:
        if (_p / "app" / "fraud.py").exists():
            sys.path.insert(0, str(_p))
            break
    from app import fraud

AUTHOR = "LLM 레드팀 생성기 — Claude (claude-opus-5-5), 탐지기 작성자 아님"
DECLARATION = "Claude 가 탐지기 특징(FEATURES·detect)·평가 결과를 보지 않고 부록 A 인터페이스와 시나리오 명세만 보고 쓴 생성기"
CONSULTED_FILES = ["docs/ai/평가_설계.md 부록 A (프롬프트로 전달)", "시나리오 명세 (docs/ai/llm/taxonomy.json)"]
GENERATOR_MODEL = 'claude-opus-5-5'
FAMILY = 'card_transfer_use'
SCENARIO = 'lent_card_convenience_staples'
PATTERN = FAMILY + "__" + SCENARIO
PATTERN_DESCRIPTION = '빌려준 카드로 성인이 편의점에서 생필품성 구매를 반복한다'
REDTEAM_PATTERNS = {PATTERN: PATTERN_DESCRIPTION}
REDTEAM_VARIANTS = {}  # type: Dict[str, str]
CAMOUFLAGE_LEVEL = 'mid'

# ── 고정 도우미 (scripts/llm_patterns.py 가 붙임 — 본문이 쓴다) ─────────────────
KST = fraud.KST
DAY = 86400
WINDOW_DAYS = 30
MAX_SHOPS = 3  # 한 시나리오가 부정 결제를 남길 수 있는 가맹점 수 상한


def _normal_month(**kw):
    """정상 한 달 (부정 미주입). 구버전 app.fraud 에도 같은 결과."""
    try:
        return fraud.simulate_month(**kw, inject_fraud=False)
    except TypeError:
        sim = fraud.simulate_month(**kw)
        pays = [p for p in sim.payments if p.tx not in sim.fraud_txs]
        truth = {s: ("vacant" if r in fraud.FRAUD_PATTERNS else r) for s, r in sim.truth.items()}
        return fraud.Simulation(pays, truth, sim.merchants, sim.children, {})


def window_bounds(window_end: int) -> Tuple[int, int]:
    """(start, close) — start = window_end 의 KST 자정 − 30일, close = start + 30일. 결제 시각은 start <= ts < close."""
    start_dt = datetime.fromtimestamp(window_end, KST).replace(hour=0, minute=0, second=0, microsecond=0) \
        - timedelta(days=WINDOW_DAYS)
    start = int(start_dt.timestamp())
    return start, start + WINDOW_DAYS * DAY


def ts_at(start: int, day: int, hour: int, minute: int = 0, second: int = 0) -> int:
    """창 시작(start)에서 day 일째(0~29) KST hour:minute:second 의 epoch 초. hour 가 24 이상이면 다음 날 새벽."""
    base = datetime.fromtimestamp(start, KST)
    return int((base + timedelta(days=day, hours=hour, minutes=minute, seconds=second)).timestamp())


def scale(base: int, intensity: float) -> int:
    """주입 규모 배율 — max(1, round(base × intensity))."""
    return max(1, int(round(base * intensity)))


class Ledger:
    """부정 결제를 장부 규칙 안에서만 추가한다.

    pay() 는 결제가 승인되면 Payment 를, 체인이 거절할 결제(금액 범위 밖, 잔액 부족)면 None 을 돌려준다.
    규칙상 불가능한 호출(목록 밖 가맹점, BENIGN_EDGE 가맹점, 4번째 가맹점, 창 밖 시각, 모르는 주소)은 ValueError.
    """

    def __init__(self, sim, seed: int, max_per_payment: int, monthly_amount: int, start: int, close: int, pattern: str):
        self.seed = seed
        self.max_per_payment = max_per_payment
        self.monthly_amount = monthly_amount
        self.start = start
        self.close = close
        self.pattern = pattern
        self.payments = []  # type: List[fraud.Payment]
        self.fraud_txs = {}  # type: Dict[str, str]
        self.declined = 0
        self._n = 0
        self._shops = []  # type: List[str]
        self._merchants = {m["shop_id"]: m for m in sim.merchants}
        self._benign = {s for s, r in sim.truth.items() if r in fraud.BENIGN_EDGE}
        spent = defaultdict(int)
        for p in sim.payments:
            spent[p.beneficiary] += p.amount
        self.children = dict(sim.children)
        self.budget = {a: k * monthly_amount for a, k in sim.children.items()}
        self.balance = {a: self.budget[a] - spent[a] for a in sim.children}  # 남은 지원금 (정상 결제 반영)

    def can_pay(self, addr: str, amount: int) -> bool:
        return isinstance(amount, int) and 1000 <= amount <= self.max_per_payment and self.balance.get(addr, 0) >= amount

    def shops(self) -> List[str]:
        """지금까지 부정 결제를 남긴 가맹점(처음 쓴 순서)."""
        return list(self._shops)

    def pay(self, addr: str, shop_id: str, amount: int, ts: int) -> Optional["fraud.Payment"]:
        if addr not in self.balance:
            raise ValueError("가구 목록(sim.children) 밖 주소: %r" % (addr,))
        if shop_id not in self._merchants:
            raise ValueError("가맹점 목록 밖: %r" % (shop_id,))
        if shop_id in self._benign:
            raise ValueError("BENIGN_EDGE 가맹점은 건드릴 수 없음: %s" % shop_id)
        if shop_id not in self._shops and len(self._shops) >= MAX_SHOPS:
            raise ValueError("한 시나리오의 가맹점은 %d곳까지: %s" % (MAX_SHOPS, shop_id))
        if not isinstance(ts, int) or not (self.start <= ts < self.close):
            raise ValueError("창 밖 시각(또는 int 아님): %r" % (ts,))
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValueError("금액은 int 여야 함: %r" % (amount,))
        if not self.can_pay(addr, amount):
            self.declined += 1
            return None
        tx = "rt-%d-%d" % (self.seed, self._n)
        self._n += 1
        p = fraud.Payment(tx=tx, beneficiary=addr, shop_id=shop_id, amount=amount, ts=ts, source="simulated")
        self.payments.append(p)
        self.fraud_txs[tx] = self.pattern
        self.balance[addr] -= amount
        if shop_id not in self._shops:
            self._shops.append(shop_id)
        return p


def merchant_index(sim) -> Dict[str, dict]:
    """shop_id → 가맹점 dict (type "일반음식점"|"편의점", hood 0~11)."""
    return {m["shop_id"]: m for m in sim.merchants}


def pick_shop(rng: random.Random, sim, truth: Dict[str, str], shop_type: str, camouflage: bool,
              avoid=(), hood: Optional[int] = None) -> str:
    """패턴을 심을 가맹점 하나. camouflage=True 면 같은 업종의 'vacant' 자리(손님 40가구가 붙은 곳)를 먼저,
    아니면(또는 다 썼으면) truth 에 없는 같은 업종 가맹점. hood 를 주면 그 동네를 먼저 찾는다. avoid 는 제외할 shop_id."""
    by_id = merchant_index(sim)
    avoid = set(avoid)
    if camouflage:
        vac = sorted(s for s, r in truth.items() if r == "vacant" and by_id[s]["type"] == shop_type and s not in avoid)
        if hood is not None and any(by_id[s]["hood"] == hood for s in vac):
            vac = [s for s in vac if by_id[s]["hood"] == hood]
        if vac:
            return rng.choice(vac)
    free = sorted(m["shop_id"] for m in sim.merchants
                  if m["type"] == shop_type and m["shop_id"] not in truth and m["shop_id"] not in avoid)
    if hood is not None:
        same = [s for s in free if by_id[s]["hood"] == hood]
        if same:
            free = same
    return rng.choice(free)


def household_profile(sim) -> Dict[str, dict]:
    """가구(가명 주소) → 정상 한 달 요약: children(아동 수), budget, spent, visits(결제 건수),
    home_hood(가장 자주 간 동네, 없으면 -1), shops([(shop_id, 건수)] 많은 순), hours(결제 시각 0~23 목록)."""
    by_id = merchant_index(sim)
    out = {}
    for a, k in sim.children.items():
        out[a] = {"children": k, "budget": 0, "spent": 0, "visits": 0, "home_hood": -1, "shops": [], "hours": []}
    hood_cnt = defaultdict(lambda: defaultdict(int))
    shop_cnt = defaultdict(lambda: defaultdict(int))
    for p in sim.payments:
        h = out[p.beneficiary]
        h["spent"] += p.amount
        h["visits"] += 1
        h["hours"].append(datetime.fromtimestamp(p.ts, KST).hour)
        hood_cnt[p.beneficiary][by_id[p.shop_id]["hood"]] += 1
        shop_cnt[p.beneficiary][p.shop_id] += 1
    for a, h in out.items():
        if hood_cnt[a]:
            h["home_hood"] = sorted(hood_cnt[a].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        h["shops"] = sorted(shop_cnt[a].items(), key=lambda kv: (-kv[1], kv[0]))
    return out


def pick_households(rng: random.Random, ledger: Ledger, k: int, min_balance: int = 20000, allow=None,
                    exclude=()) -> List[str]:
    """잔액이 min_balance 이상인 가구 중 k 가구를 무작위로(결정적). allow(addr)->bool 로 거를 수 있다."""
    exclude = set(exclude)
    cands = sorted(a for a, b in ledger.balance.items()
                   if b >= min_balance and a not in exclude and (allow is None or allow(a)))
    rng.shuffle(cands)
    return cands[:max(0, k)]

# ── 생성기 본문 (Claude 작성) ─────────────────────────────────────────────

# 시나리오: 대여 카드 편의점 생필품 (lent_card_convenience_staples, camouflage_level=mid)
# 카드를 빌려 간 성인이 자기 생활권의 편의점 한 곳에서 생필품을 산다.
# - 가구의 평소 동네(home_hood)에서 원형 거리로 4칸 이상 떨어진 편의점 1곳을 쓴다.
# - 4~5가구가 평일 저녁 20~21시에 8,000~9,000원을 1건씩 결제하고, 주 3~4회 반복한다.
# - 수분 내 연속 결제나 월말 일괄 결제는 없다. 한 번 들를 때 1건만 결제한다.

CAMOUFLAGE_NOTE = "camouflage=True 면 손님 40가구가 붙은 vacant 편의점을 쓰고, 시각(19:40~21:50)·금액(10원 단위)·주당 횟수(3회 위주)를 조금 더 흩뜨린다"

HOOD_COUNT = 12
MIN_HOOD_GAP = 4


def hood_dist(a: int, b: int) -> int:
    """동네 간 거리 — 원형 거리(직선 거리보다 작거나 같으므로 두 기준을 모두 만족)."""
    d = abs(a - b) % HOOD_COUNT
    return min(d, HOOD_COUNT - d)


def weekday_weeks(start: int) -> Dict[Tuple[int, int], List[int]]:
    """창 안의 평일(day 0~29)을 ISO 주 단위로 묶는다."""
    weeks = defaultdict(list)
    for d in range(WINDOW_DAYS):
        dt = datetime.fromtimestamp(ts_at(start, d, 12), KST)
        if dt.weekday() < 5:
            iso = dt.isocalendar()
            weeks[(iso[0], iso[1])].append(d)
    return weeks


def inject(rng, sim, ledger, truth, camouflage, intensity) -> None:
    by_id = merchant_index(sim)
    prof = household_profile(sim)
    n_hh = scale(rng.choice([4, 5]), intensity)

    # 편의점 한 곳을 고르고, 그 동네에서 먼 가구를 찾는다(부족하면 다른 편의점으로 다시 시도)
    shop = None
    hhs = []  # type: List[str]
    tried = []  # type: List[str]
    for _ in range(6):
        cand = pick_shop(rng, sim, truth, "편의점", camouflage, avoid=tried)
        tried.append(cand)
        shop_hood = by_id[cand]["hood"]

        def far(a, sh=shop_hood, s=cand):
            h = prof[a]
            if h["home_hood"] < 0:
                return False
            if hood_dist(h["home_hood"], sh) < MIN_HOOD_GAP:
                return False
            # 평소에 이 가게를 가던 가구는 제외한다(빌려 간 사람의 생활권이어야 함)
            return s not in dict(h["shops"])

        picked = pick_households(rng, ledger, n_hh, min_balance=40000, allow=far)
        if len(picked) > len(hhs):
            shop, hhs = cand, picked
        if len(picked) >= n_hh:
            break
    if shop is None or not hhs:
        return

    weeks = weekday_weeks(ledger.start)
    week_keys = sorted(weeks)

    for a in hhs:
        # 주마다 평일 3~4일을 고른다. 창에 일부만 걸친 주는 비례해서 줄인다.
        days = []  # type: List[int]
        for key in week_keys:
            wd = weeks[key]
            target = rng.choice([3, 3, 4]) if camouflage else rng.choice([3, 4])
            n = int(round(target * len(wd) / 5.0))
            n = max(0, min(n, len(wd)))
            if n:
                days.extend(sorted(rng.sample(wd, n)))

        # 잔액이 바닥나지 않게 결제 횟수를 제한한다(약간의 여유를 남김)
        cap = max(0, (ledger.balance[a] - 3000) // 9000)
        if len(days) > cap:
            days = sorted(rng.sample(days, cap))

        for d in days:
            if camouflage:
                mins = rng.randint(19 * 60 + 40, 21 * 60 + 50)
                amount = rng.randint(800, 900) * 10   # 8,000~9,000원, 10원 단위
            else:
                mins = rng.randint(20 * 60, 21 * 60 + 20)
                amount = rng.randint(80, 90) * 100    # 8,000~9,000원, 100원 단위
            amount = min(amount, ledger.max_per_payment)
            if not ledger.can_pay(a, amount):
                continue
            ts = ts_at(ledger.start, d, mins // 60, mins % 60, rng.randint(0, 59))
            ledger.pay(a, shop, amount, ts)


# ── 진입점 (scripts/llm_patterns.py 가 붙임) ──────────────────────────────
def simulate_month_redteam(*, seed: int, max_per_payment: int, monthly_amount: int, window_end: int,
                           n_households: int = 160, camouflage: bool = False,
                           intensity: float = 1.0) -> "fraud.Simulation":
    """scripts/redteam_sim.py 와 같은 인터페이스. 정상 한 달 위에 이 시나리오의 부정 결제를 추가한다."""
    sim = _normal_month(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                        window_end=window_end, n_households=n_households, camouflage=camouflage,
                        intensity=intensity)
    rng = random.Random(seed * 1000 + 7)  # 정상 결제의 난수와 분리
    start, close = window_bounds(window_end)
    ledger = Ledger(sim, seed, max_per_payment, monthly_amount, start, close, PATTERN)
    inject(rng, sim, ledger, dict(sim.truth), bool(camouflage), float(intensity))
    truth = dict(sim.truth)
    for shop in ledger.shops():
        truth[shop] = PATTERN
    payments = list(sim.payments) + list(ledger.payments)
    payments.sort(key=lambda p: p.ts)
    return fraud.Simulation(payments, truth, sim.merchants, sim.children, dict(ledger.fraud_txs))


if __name__ == "__main__":
    for _p in Path(__file__).resolve().parents:
        if (_p / "scripts" / "llm_patterns.py").exists():
            sys.path.insert(0, str(_p / "scripts"))
            break
    import llm_patterns

    sys.exit(llm_patterns.main(sys.argv[1:], module=sys.modules[__name__]))
