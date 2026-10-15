# -*- coding: utf-8 -*-
"""LLM 레드팀 생성기 — merchant_collusion_billing / owner_household_self_dealing

점주 가족 카드 자전 결제: 수급 가구인 음식점주 본인·친척 가구 카드를 자기 가게 단말기로 손님 없는 시간에 결제해 매출로 정산받는다
근거(Claude 작성, 사람이 검증하지 않음): 행정안전부·지자체의 지역사랑상품권 부정유통 점검에서 가맹점주가 가족·지인 명의로 자기 가게 결제를 꾸며 환전한 유형이 단속 대상으로 알려짐
위장 정도: high

본문(inject)은 Claude(claude-opus-4-8)가 탐지기 특징(app/fraud.py 의 FEATURES·detect)과 평가 결과를 보지 않고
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

AUTHOR = "LLM 레드팀 생성기 — Claude (claude-opus-4-8), 탐지기 작성자 아님"
DECLARATION = "Claude 가 탐지기 특징(FEATURES·detect)·평가 결과를 보지 않고 부록 A 인터페이스와 시나리오 명세만 보고 쓴 생성기"
CONSULTED_FILES = ["docs/ai/평가_설계.md 부록 A (프롬프트로 전달)", "시나리오 명세 (docs/ai/llm/taxonomy.json)"]
GENERATOR_MODEL = 'claude-opus-4-8'
FAMILY = 'merchant_collusion_billing'
SCENARIO = 'owner_household_self_dealing'
PATTERN = FAMILY + "__" + SCENARIO
PATTERN_DESCRIPTION = '수급 가구인 음식점주 본인·친척 가구 카드를 자기 가게 단말기로 손님 없는 시간에 결제해 매출로 정산받는다'
REDTEAM_PATTERNS = {PATTERN: PATTERN_DESCRIPTION}
REDTEAM_VARIANTS = {}  # type: Dict[str, str]
CAMOUFLAGE_LEVEL = 'high'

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

# 시나리오: 점주 가족 카드 자전 결제 (owner_household_self_dealing)
# 수급 가구인 음식점주 본인·친척 가구 카드를 자기 가게 단말기로 브레이크타임에 결제해 매출로 정산받는다.

CAMOUFLAGE_NOTE = "camouflage=True 면 정상 손님 40가구가 붙은 vacant 음식점에 심고, 휴무 요일을 뺀 주 4~5일 브레이크타임(15:00~16:30) 무작위 시각·3~9천원 무작위 금액으로 가족 가구가 하루 1건씩 결제하며 잔액의 80%에서 멈춘다"

SHOP_TYPE = "일반음식점"
BREAK_START_HOUR = 15      # 브레이크타임 시작 15:00
BREAK_WINDOW_MIN = 90      # 15:00~16:30
STOP_RATIO = 0.8           # 주입 시점 잔액의 80% 에서 멈춤
MIN_BALANCE = 40000        # 가족 가구 후보 최소 잔액
MAX_FAMILY = 8             # intensity 가 커도 가족 가구는 이 정도까지


def _weekday(start, day):
    # day 일째 정오의 KST 요일 (0=월)
    return datetime.fromtimestamp(ts_at(start, day, 12), KST).weekday()


def _pick_family(rng, sim, ledger, shop_hood, n):
    # 점주 가족 가구: k>=2 이고 같은 동네 가구 우선 → k>=2 → 아무 가구
    prof = household_profile(sim)
    chosen = []  # type: List[str]
    tiers = [
        lambda a: ledger.children[a] >= 2 and prof[a]["home_hood"] == shop_hood,
        lambda a: ledger.children[a] >= 2,
        None,
    ]
    for allow in tiers:
        if len(chosen) >= n:
            break
        got = pick_households(rng, ledger, n - len(chosen), min_balance=MIN_BALANCE,
                              allow=allow, exclude=chosen)
        chosen.extend(got)
    return chosen[:n]


def _work_days(rng, start, closed_wd):
    # 휴무 요일을 뺀 주 4~5일. 창 전체(day 0~29)에서 평일 집합을 고른다.
    days = []  # type: List[int]
    # 주 단위(7일)로 끊어서 휴무를 제외한 요일 중 4~5일을 뽑는다
    for wk in range(0, 30, 7):
        avail = [d for d in range(wk, min(wk + 7, 30)) if _weekday(start, d) != closed_wd]
        if not avail:
            continue
        rng.shuffle(avail)
        take = min(len(avail), rng.choice([4, 5]))
        days.extend(sorted(avail[:take]))
    return sorted(days)


def inject(rng, sim, ledger, truth, camouflage, intensity):
    # 가게 1곳 (shop_type 일반음식점) 선택 — camouflage 면 손님 40가구 붙은 vacant
    shop = pick_shop(rng, sim, truth, SHOP_TYPE, camouflage)
    by_id = merchant_index(sim)
    shop_hood = by_id[shop]["hood"]

    # 가족 가구 수: 기본 1~2곳, intensity 로 늘림
    n_family = min(MAX_FAMILY, scale(rng.choice([1, 2]), intensity))
    family = _pick_family(rng, sim, ledger, shop_hood, n_family)
    if not family:
        return

    # 고정 휴무 요일 하나 (예: 월요일 등 무작위)
    closed_wd = rng.randint(0, 6)
    work_days = _work_days(rng, ledger.start, closed_wd)
    if not work_days:
        return

    # 가구별 멈춤 한도 = 주입 시점 잔액의 80%
    stop_limit = {a: int(ledger.balance[a] * STOP_RATIO) for a in family}
    spent_rt = defaultdict(int)  # 이번 패턴으로 쓴 금액

    # 휴무일 결제 0 보장 위해 가구마다 동일한 영업일 집합을 공유
    for day in work_days:
        for addr in sorted(family):
            if spent_rt[addr] >= stop_limit[addr]:
                continue  # 잔액 80% 도달 → 멈춤(잔액은 남긴다)
            # 브레이크타임 15:00~16:30 안 무작위 시각
            off = rng.randint(0, BREAK_WINDOW_MIN * 60 - 1)
            hour = BREAK_START_HOUR + off // 3600
            minute = (off % 3600) // 60
            second = off % 60
            ts = ts_at(ledger.start, day, hour, minute, second)
            # 금액 3,000~9,000원 1,000원 단위 무작위 (한도 범위 안으로)
            hi = min(9000, ledger.max_per_payment)
            amt = rng.randrange(3000, hi + 1, 1000)
            # 남은 멈춤 여유·잔액 안으로 조정
            room = min(amt, stop_limit[addr] - spent_rt[addr], ledger.balance[addr])
            if room < 3000:
                continue
            amt = (room // 1000) * 1000
            if amt < 3000:
                continue
            p = ledger.pay(addr, shop, amt, ts)
            if p is not None:
                spent_rt[addr] += amt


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
