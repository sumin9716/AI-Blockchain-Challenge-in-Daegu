#!/usr/bin/env python3
"""LLM 레드팀 생성기 파일의 고정 틀(머리·꼬리)·정적 검사·자가 점검.

docs/ai/llm/patterns/<family>__<scenario>.py 하나 = 부정 시나리오 하나. 파일은 세 부분이다.
  머리  — 이 모듈이 붙이는 고정 도우미(장부 Ledger, 시각·가맹점·가구 도우미, 정상 한 달 받기). Claude 가 수정하지 않는다.
  본문  — Claude 가 쓴 부분: CAMOUFLAGE_NOTE 와 inject(rng, sim, ledger, truth, camouflage, intensity).
  꼬리  — 이 모듈이 붙이는 진입점: simulate_month_redteam(...) (scripts/redteam_sim.py 와 같은 인터페이스) 과 --selfcheck.

본문은 실행 전에 정적 검사(check_body)를 거친다: 허용 import 만, 파일·네트워크·리플렉션 금지, app.fraud 에서는
부록 A 의 공개 심벌(KST·BENIGN_EDGE·FRAUD_PATTERNS·Payment·Simulation·simulated_merchants)만 — 탐지기(detect·FEATURES 등)는
쓸 수 없다(블라인드 유지). 모듈 이름(random·math·…·fraud)은 속성 접근의 왼쪽에만 쓸 수 있고(다른 이름에 담아 우회 금지),
모듈마다 허용한 속성만 쓸 수 있다(typing.sys·statistics.sys 처럼 모듈이 다시 내보내는 sys 등은 막힘). sys·os·modules 같은 속성 이름과
프레임·코드 객체 속성(f_globals·gi_frame 등)도 금지. 자가 점검(selfcheck)은 탐지기를 부르지 않는다.

정적 검사는 1차 방어일 뿐이라, 생성기 코드는 실행할 때도 격리 하위 프로세스에서만 돈다(sandbox_run): python -I -B,
최소 환경 변수(키·프록시 없음), 임시 작업 폴더, 시간 제한, 메모리·파일 크기 제한, 그리고 쓸 수 있으면 네트워크 이름공간
분리(unshare -n)와 권한 낮추기(setpriv → nobody: 저장소 쓰기·.env(0600) 읽기 불가). 학습 단계(scripts/train_supervised.py)도
생성기를 이 격리 프로세스에서 돌려(--simulate) 주입 결제만 받고, 장부 규칙을 부모 프로세스에서 다시 검사한 뒤 정상 한 달 위에 붙인다.

사용:
  python -I docs/ai/llm/patterns/<id>.py --selfcheck          # 파일 꼬리가 이 모듈의 점검을 부른다
  python -I scripts/llm_patterns.py --selfcheck <파일>
  python -I scripts/llm_patterns.py --simulate <파일> < jobs.json  # 격리 실행용(부모가 sandbox_run 으로 부른다)
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAX_SHOPS = 3
MIN_INJECTED = 3          # intensity 1.0 에서 한 달 주입 결제 최소
MAX_INJECTED = 600        # intensity 1.0 에서 한 달 주입 결제 최대(상식 범위)
SELF_CHECK_ENDS = [1791298800, 1790000000]  # 2026-10-07 00:00 KST, 그리고 다른 날짜의 창 끝 하나

ALLOWED_IMPORTS = {"random", "math", "datetime", "collections", "typing", "itertools", "bisect", "statistics",
                   "functools", "heapq"}
ALLOWED_FRAUD_ATTRS = {"KST", "BENIGN_EDGE", "FRAUD_PATTERNS", "Payment", "Simulation", "simulated_merchants"}
FORBIDDEN_NAMES = {"open", "exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr", "globals", "locals",
                   "vars", "input", "breakpoint", "help", "dir", "memoryview", "exit", "quit", "print", "sys", "Path",
                   "__builtins__", "__loader__", "__spec__", "type", "object", "super"}
# 모듈마다 쓸 수 있는 속성(허용 목록). 목록 밖 속성 — 특히 typing.sys · statistics.sys · datetime.sys · collections.abc 처럼
# 모듈이 다시 내보내는 다른 모듈, typing.get_type_hints(문자열 주석을 eval) — 은 쓸 수 없다. from X import Y 도 같은 목록으로 본다.
MODULE_ATTRS = {
    "random": {"Random"},
    "math": {"ceil", "floor", "sqrt", "exp", "log", "log2", "log10", "pow", "fabs", "isclose", "isfinite", "isinf", "isnan",
             "inf", "nan", "pi", "e", "tau", "fsum", "prod", "comb", "perm", "factorial", "gcd", "lcm", "trunc", "copysign",
             "hypot", "sin", "cos", "tan", "atan", "atan2", "asin", "acos", "erf", "erfc", "gamma", "lgamma", "radians", "degrees",
             "modf", "frexp", "ldexp", "fmod", "remainder", "isqrt", "dist", "expm1", "log1p"},
    "bisect": {"bisect", "bisect_left", "bisect_right", "insort", "insort_left", "insort_right"},
    "heapq": {"heappush", "heappop", "heapify", "heapreplace", "heappushpop", "nlargest", "nsmallest", "merge"},
    "itertools": {"accumulate", "chain", "combinations", "combinations_with_replacement", "compress", "count", "cycle",
                  "dropwhile", "filterfalse", "groupby", "islice", "pairwise", "permutations", "product", "repeat", "starmap",
                  "takewhile", "tee", "zip_longest"},
    "functools": {"reduce", "partial", "lru_cache", "cache", "cmp_to_key", "total_ordering", "wraps"},
    "statistics": {"mean", "fmean", "median", "median_low", "median_high", "median_grouped", "mode", "multimode", "pstdev",
                   "pvariance", "stdev", "variance", "quantiles", "geometric_mean", "harmonic_mean", "NormalDist"},
    "collections": {"defaultdict", "Counter", "OrderedDict", "deque", "namedtuple", "ChainMap"},
    "datetime": {"datetime", "timedelta", "date", "time", "timezone"},
    "typing": {"Dict", "List", "Optional", "Set", "Tuple", "Iterable", "Iterator", "Sequence", "Callable", "Any", "Union",
               "DefaultDict", "Counter", "Mapping", "NamedTuple", "FrozenSet", "Deque", "cast"},
}
# 어느 객체에서든 금지하는 속성 이름 — 모듈·인터프리터 내부로 가는 길(프레임·코드·전역 이름공간)
FORBIDDEN_ATTRS = {"sys", "os", "modules", "builtins", "subprocess", "socket", "importlib", "system", "popen", "spawn",
                   "load_module", "exec_module", "get_type_hints", "ForwardRef", "mro", "environ", "open"}
FORBIDDEN_ATTR_PREFIXES = ("_", "f_", "gi_", "cr_", "ag_", "tb_", "co_", "func_")
RESERVED = {"fraud", "AUTHOR", "DECLARATION", "CONSULTED_FILES", "FAMILY", "SCENARIO", "PATTERN", "PATTERN_DESCRIPTION",
            "REDTEAM_PATTERNS", "REDTEAM_VARIANTS", "CAMOUFLAGE_LEVEL", "GENERATOR_MODEL", "KST", "DAY", "WINDOW_DAYS",
            "MAX_SHOPS", "window_bounds", "ts_at", "scale", "Ledger", "merchant_index", "pick_shop", "household_profile",
            "pick_households", "_normal_month", "simulate_month_redteam"}

HEADER_TEMPLATE = '''# -*- coding: utf-8 -*-
"""LLM 레드팀 생성기 — {family} / {scenario}

{name_ko}: {description}
근거(Claude 작성, 사람이 검증하지 않음): {evidence}
위장 정도: {camouflage_level}

본문(inject)은 Claude({model})가 탐지기 특징(app/fraud.py 의 FEATURES·detect)과 평가 결과를 보지 않고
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

AUTHOR = "LLM 레드팀 생성기 — Claude ({model}), 탐지기 작성자 아님"
DECLARATION = "Claude 가 탐지기 특징(FEATURES·detect)·평가 결과를 보지 않고 부록 A 인터페이스와 시나리오 명세만 보고 쓴 생성기"
CONSULTED_FILES = ["docs/ai/평가_설계.md 부록 A (프롬프트로 전달)", "시나리오 명세 (docs/ai/llm/taxonomy.json)"]
GENERATOR_MODEL = {model!r}
FAMILY = {family!r}
SCENARIO = {scenario!r}
PATTERN = FAMILY + "__" + SCENARIO
PATTERN_DESCRIPTION = {description!r}
REDTEAM_PATTERNS = {{PATTERN: PATTERN_DESCRIPTION}}
REDTEAM_VARIANTS = {{}}  # type: Dict[str, str]
CAMOUFLAGE_LEVEL = {camouflage_level!r}
'''

HELPERS = '''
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
    start_dt = datetime.fromtimestamp(window_end, KST).replace(hour=0, minute=0, second=0, microsecond=0) \\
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
'''

FOOTER = '''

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
'''


# ── 조립 ──────────────────────────────────────────────


def assemble(meta: dict, body: str) -> str:
    """meta: family, scenario, name_ko, description, evidence, camouflage_level, model."""
    def clean(v):  # 독스트링 안에 들어가도 안전하게
        return " ".join(str(v).replace("\\", "/").replace('"""', "'''").split())

    header = HEADER_TEMPLATE.format(**{k: clean(meta[k]) for k in ("family", "scenario", "name_ko", "description",
                                                                    "evidence", "camouflage_level", "model")})
    return header + HELPERS + "\n" + body.strip() + "\n" + FOOTER


def helpers_source() -> str:
    """프롬프트에 보여 줄 고정 틀(머리 도우미 + 꼬리)."""
    return HELPERS + "\n# ... (여기에 당신이 쓴 본문이 들어간다) ...\n" + FOOTER


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── 정적 검사 ─────────────────────────────────────────


def check_body(body: str) -> List[str]:
    """Claude 가 쓴 본문의 정적 검사. 위반 메시지 목록(비면 통과)."""
    errors = []  # type: List[str]
    try:
        tree = ast.parse(body)
    except SyntaxError as exc:
        return ["문법 오류: %s (줄 %s)" % (exc.msg, exc.lineno)]
    # 모듈 객체를 가리키는 이름: 머리가 넣은 random·fraud + 본문이 import 한 이름(별칭 포함)
    module_names = {"random": "random", "fraud": "fraud"}  # type: Dict[str, str]
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                module_names[(a.asname or a.name).split(".")[0]] = a.name.split(".")[0]
    attr_values = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    has_inject, has_note = False, False
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) \
                and isinstance(node.value.value, str):
            continue
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if node.name in RESERVED:
                errors.append("고정 틀의 이름을 다시 정의함: %s" % node.name)
            if isinstance(node, ast.FunctionDef) and node.name == "inject":
                has_inject = True
                args = [a.arg for a in node.args.args]
                if args[:6] != ["rng", "sim", "ledger", "truth", "camouflage", "intensity"]:
                    errors.append("inject 인자는 (rng, sim, ledger, truth, camouflage, intensity) 여야 함: %s" % args)
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        if n.id in RESERVED:
                            errors.append("고정 틀의 이름을 다시 정의함: %s" % n.id)
                        if n.id == "CAMOUFLAGE_NOTE":
                            has_note = True
            continue
        errors.append("최상위에는 import·상수·함수·클래스만 둘 수 있음 (줄 %d: %s)" % (node.lineno, type(node).__name__))
    if not has_inject:
        errors.append("def inject(rng, sim, ledger, truth, camouflage, intensity) 가 없음")
    if not has_note:
        errors.append("CAMOUFLAGE_NOTE 상수가 없음")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    errors.append("허용되지 않은 import: %s (줄 %d)" % (a.name, n.lineno))
        elif isinstance(n, ast.ImportFrom):
            mod = n.module or ""
            if mod.split(".")[0] not in ALLOWED_IMPORTS or n.level or "." in mod:
                errors.append("허용되지 않은 import: from %s (줄 %d)" % (n.module, n.lineno))
            else:
                for a in n.names:
                    if a.name not in MODULE_ATTRS.get(mod, set()):
                        errors.append("from %s 에서 가져올 수 없는 이름: %s (줄 %d)" % (mod, a.name, n.lineno))
        elif isinstance(n, ast.Name) and n.id in FORBIDDEN_NAMES:
            errors.append("쓸 수 없는 이름: %s (줄 %d)" % (n.id, n.lineno))
        elif isinstance(n, ast.Name) and n.id in module_names and id(n) not in attr_values \
                and not isinstance(n.ctx, ast.Store):
            errors.append("모듈 이름 %s 는 속성 접근(%s.이름)으로만 쓸 수 있음 (줄 %d)" % (n.id, n.id, n.lineno))
        elif isinstance(n, ast.Attribute):
            if n.attr.startswith(FORBIDDEN_ATTR_PREFIXES):
                errors.append("금지된 속성 접근(밑줄·프레임·코드 객체): .%s (줄 %d)" % (n.attr, n.lineno))
            if n.attr in FORBIDDEN_ATTRS:
                errors.append("금지된 속성 이름: .%s (줄 %d)" % (n.attr, n.lineno))
            if isinstance(n.value, ast.Name) and n.value.id in module_names:
                mod = module_names[n.value.id]
                if mod == "fraud":
                    if n.attr not in ALLOWED_FRAUD_ATTRS:
                        errors.append("app.fraud 에서 쓸 수 없는 심벌: fraud.%s (줄 %d) — 허용: %s"
                                      % (n.attr, n.lineno, ", ".join(sorted(ALLOWED_FRAUD_ATTRS))))
                elif n.attr not in MODULE_ATTRS.get(mod, set()):
                    errors.append("%s 모듈에서 쓸 수 없는 속성: %s.%s (줄 %d)" % (mod, n.value.id, n.attr, n.lineno))
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            errors.append("global/nonlocal 금지 (줄 %d)" % n.lineno)
        elif isinstance(n, (ast.AsyncFunctionDef, ast.Await)):
            errors.append("async 금지 (줄 %d)" % n.lineno)
    return sorted(set(errors), key=errors.index)


def extract_body(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    a = text.index("# ── 생성기 본문 (Claude 작성)")
    a = text.index("\n", a) + 1
    b = text.index("# ── 진입점 (scripts/llm_patterns.py 가 붙임)")
    return text[a:b].strip()


# ── 자가 점검 (탐지기를 부르지 않는다) ──────────────────


def load_module(path: Path, name: Optional[str] = None):
    spec = importlib.util.spec_from_file_location(name or ("llm_pattern_" + path.stem), str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_run(mod, seed: int, camouflage: bool, intensity: float, window_end: int, max_per_payment: int = 9000,
               monthly_amount: int = 150000) -> dict:
    from app import fraud

    errors = []  # type: List[str]
    base = mod._normal_month(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                             window_end=window_end, n_households=160, camouflage=camouflage, intensity=intensity)
    sim = mod.simulate_month_redteam(seed=seed, max_per_payment=max_per_payment, monthly_amount=monthly_amount,
                                     window_end=window_end, camouflage=camouflage, intensity=intensity)
    pattern = mod.PATTERN
    start, close = mod.window_bounds(window_end)
    shop_ids = {m["shop_id"] for m in sim.merchants}
    base_by_tx = {p.tx: p for p in base.payments}
    sim_by_tx = {}
    for p in sim.payments:
        if p.tx in sim_by_tx:
            errors.append("tx 중복: %s" % p.tx)
        sim_by_tx[p.tx] = p
    for tx, p in base_by_tx.items():
        if sim_by_tx.get(tx) != p:
            errors.append("정상 결제가 바뀌거나 사라짐: %s" % tx)
            break
    injected = [p for p in sim.payments if p.tx not in base_by_tx]
    for p in injected:
        if not p.tx.startswith("rt-%d-" % seed):
            errors.append("tx 형식 위반: %s" % p.tx)
        if p.source != "simulated":
            errors.append("source 위반: %s" % p.tx)
        if sim.fraud_txs.get(p.tx) != pattern:
            errors.append("주입 결제의 fraud_txs 라벨이 %s 가 아님: %s" % (pattern, p.tx))
        if not (1000 <= p.amount <= max_per_payment):
            errors.append("금액 범위 위반: %s %d" % (p.tx, p.amount))
        if p.shop_id not in shop_ids:
            errors.append("가맹점 목록 밖: %s" % p.shop_id)
        if not (start <= p.ts < close):
            errors.append("창 밖 시각: %s" % p.tx)
        if p.beneficiary not in sim.children:
            errors.append("가구 목록 밖 주소: %s" % p.tx)
    for tx in sim.fraud_txs:
        if tx not in sim_by_tx:
            errors.append("fraud_txs 의 tx 가 payments 에 없음: %s" % tx)
    spent = defaultdict(int)
    for p in sim.payments:
        spent[p.beneficiary] += p.amount
    for addr, k in sim.children.items():
        if spent[addr] > k * monthly_amount:
            errors.append("가구 월 한도 초과: %d > %d" % (spent[addr], k * monthly_amount))
            break
    benign = {s for s, r in base.truth.items() if r in fraud.BENIGN_EDGE}
    for s in benign:
        if sim.truth.get(s) != base.truth[s]:
            errors.append("BENIGN_EDGE truth 변경: %s" % s)
    shops = sorted(s for s, r in sim.truth.items() if r == pattern)
    inj_shops = sorted({p.shop_id for p in injected})
    if shops != inj_shops:
        errors.append("truth 의 패턴 가맹점 %s 와 주입 결제 가맹점 %s 가 다름" % (shops, inj_shops))
    if any(s in benign for s in inj_shops):
        errors.append("BENIGN_EDGE 가맹점에 주입")
    if not (1 <= len(shops) <= MAX_SHOPS):
        errors.append("패턴 가맹점 수가 1~%d곳이 아님: %d" % (MAX_SHOPS, len(shops)))
    for s, r in base.truth.items():
        if r not in fraud.BENIGN_EDGE and r != "vacant" and sim.truth.get(s) != r:
            errors.append("기존 truth 항목 변경: %s" % s)
    for s, r in sim.truth.items():
        if s not in base.truth and r != pattern:
            errors.append("다른 라벨이 새로 붙음: %s=%s" % (s, r))
    if intensity == 1.0 and not (MIN_INJECTED <= len(injected) <= MAX_INJECTED):
        errors.append("intensity 1.0 의 한 달 주입 결제 수 %d 가 %d~%d 범위 밖" % (len(injected), MIN_INJECTED, MAX_INJECTED))
    per_shop = defaultdict(int)
    for p in injected:
        per_shop[p.shop_id] += 1
    digest = hashlib.sha256(json.dumps(sorted((p.tx, p.beneficiary, p.shop_id, p.amount, p.ts) for p in injected))
                            .encode("utf-8")).hexdigest()
    return {"seed": seed, "camouflage": camouflage, "intensity": intensity, "window_end": window_end,
            "injected": len(injected), "shops": len(shops), "shop_types": sorted({
                next(m["type"] for m in sim.merchants if m["shop_id"] == s) for s in shops}),
            "vacant_used": sum(1 for s in shops if base.truth.get(s) == "vacant"),
            "households": len({p.beneficiary for p in injected}), "amount": sum(p.amount for p in injected),
            "per_shop_min": min(per_shop.values()) if per_shop else 0, "digest": digest, "errors": errors}


def selfcheck(mod, seeds: int = 3) -> dict:
    """장부 규칙·결제 수·라벨 형식·결정성. 반환: {ok, errors, warnings, runs, digest, elapsed_s}."""
    from app import fraud

    t0 = time.time()
    errors, warnings, runs = [], [], []  # type: List[str], List[str], List[dict]
    pattern = getattr(mod, "PATTERN", "")
    import re

    if not re.match(r"^[a-z][a-z0-9_]*__[a-z][a-z0-9_]*$", pattern or ""):
        errors.append("PATTERN 형식 위반: %r" % pattern)
    if pattern in fraud.FRAUD_PATTERNS or pattern in fraud.BENIGN_EDGE or pattern == "vacant":
        errors.append("기존 라벨 이름 재사용: %s" % pattern)
    for name in ("AUTHOR", "DECLARATION", "CONSULTED_FILES", "REDTEAM_PATTERNS", "simulate_month_redteam"):
        if not hasattr(mod, name):
            errors.append("모듈에 %s 가 없음" % name)
    configs = [(s, c, 1.0, SELF_CHECK_ENDS[(s - 1) % len(SELF_CHECK_ENDS)]) for s in range(1, seeds + 1)
               for c in (False, True)]
    configs += [(1, False, 0.5, SELF_CHECK_ENDS[0]), (2, True, 2.0, SELF_CHECK_ENDS[0])]
    for seed, camo, inten, end in configs:
        try:
            r = _check_run(mod, seed, camo, inten, end)
        except Exception as exc:  # 본문 실행 오류 — 마지막 몇 줄만 돌려준다
            tb = traceback.format_exc().strip().splitlines()
            errors.append("seed=%d camouflage=%s intensity=%s 실행 오류: %s: %s\n%s"
                          % (seed, camo, inten, type(exc).__name__, exc, "\n".join(tb[-8:])))
            break
        for e in r.pop("errors"):
            errors.append("seed=%d camouflage=%s intensity=%s: %s" % (seed, camo, inten, e))
        runs.append(r)
        if len(errors) > 20:
            break
    if not errors:
        again = _check_run(mod, 1, False, 1.0, SELF_CHECK_ENDS[0])
        if again["digest"] != runs[0]["digest"]:
            errors.append("같은 시드로 두 번 돌린 결과가 다름(비결정적) — rng 만 쓰고 set 순회 대신 sorted 를 쓰세요")
        lo = next((r["injected"] for r in runs if r["intensity"] == 0.5), None)
        hi = next((r["injected"] for r in runs if r["intensity"] == 2.0), None)
        base1 = [r["injected"] for r in runs if r["intensity"] == 1.0]
        if lo is not None and hi is not None and hi < lo:
            warnings.append("intensity 2.0 주입 수(%d)가 0.5(%d)보다 적음" % (hi, lo))
        if base1 and max(base1) == min(base1) and hi == base1[0]:
            warnings.append("intensity 를 바꿔도 주입 수가 같음")
    digest = hashlib.sha256("".join(r["digest"] for r in runs).encode("utf-8")).hexdigest()
    return {"ok": not errors, "pattern": pattern, "errors": errors, "warnings": warnings, "runs": runs,
            "digest": digest, "elapsed_s": round(time.time() - t0, 2)}


# ── 격리 실행 (생성기 코드는 이 하위 프로세스에서만 돈다) ─────────────────

SANDBOX_UID = 65534  # nobody
SANDBOX_MEM_BYTES = 4 * 1024 ** 3
_SANDBOX_INFO = None  # type: Optional[dict]


def _works(cmd: List[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def sandbox_info() -> dict:
    """이 기계에서 쓸 수 있는 격리 수단(한 번만 확인)."""
    global _SANDBOX_INFO
    if _SANDBOX_INFO is None:
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        unshare, setpriv = shutil.which("unshare"), shutil.which("setpriv")
        net = bool(unshare) and _works([unshare, "-n", "true"])
        drop = is_root and bool(setpriv) and _works([setpriv, "--reuid=%d" % SANDBOX_UID, "--regid=%d" % SANDBOX_UID,
                                                     "--clear-groups", "--no-new-privs", "true"])
        _SANDBOX_INFO = {
            "interpreter": "python -I -B (환경 변수·사용자 site 무시, 바이트코드 쓰지 않음)",
            "env": "PATH·LANG·LC_ALL·HOME(임시 폴더)만 — 키·프록시 변수 없음",
            "cwd": "임시 폴더(실행 뒤 삭제)",
            "network_namespace": "unshare -n (네트워크 없음)" if net else None,
            "privileges": ("setpriv → nobody(%d), no_new_privs — 저장소 쓰기·.env(0600) 읽기 불가" % SANDBOX_UID) if drop else None,
            "rlimits": {"address_space_bytes": SANDBOX_MEM_BYTES, "file_size_bytes": 0, "core": 0, "cpu_s": "시간 제한 + 5"},
            "_prefix": ([unshare, "-n"] if net else [])
                       + ([setpriv, "--reuid=%d" % SANDBOX_UID, "--regid=%d" % SANDBOX_UID, "--clear-groups", "--no-new-privs"]
                          if drop else []),
            "_drop": drop,
        }
    return _SANDBOX_INFO


def sandbox_summary() -> dict:
    return {k: v for k, v in sandbox_info().items() if not k.startswith("_")}


def sandbox_run(argv: List[str], *, timeout: float, stdin: Optional[str] = None) -> "subprocess.CompletedProcess":
    """생성기 코드를 실행하는 하위 프로세스. argv 는 python 인자(스크립트 경로부터). TimeoutExpired 는 그대로 올린다."""
    info = sandbox_info()
    work = tempfile.mkdtemp(prefix="llm_sandbox_")
    if info["_drop"]:
        os.chown(work, SANDBOX_UID, SANDBOX_UID)
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": work,
           "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    cpu = int(timeout) + 5

    def limits() -> None:  # 자식 프로세스에서 exec 직전에
        import resource

        for res, val in ((resource.RLIMIT_AS, SANDBOX_MEM_BYTES), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0),
                         (resource.RLIMIT_CPU, cpu)):
            try:
                resource.setrlimit(res, (val, val))
            except (ValueError, OSError):
                pass

    try:
        return subprocess.run(info["_prefix"] + [sys.executable, "-I", "-B"] + list(argv), cwd=work, env=env, input=stdin,
                              capture_output=True, text=True, timeout=timeout,
                              preexec_fn=limits if os.name == "posix" else None)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def window_bounds(window_end: int):
    """머리의 window_bounds 와 같은 계산 — (start, close)."""
    from datetime import timedelta

    from app import fraud

    start_dt = datetime.fromtimestamp(window_end, fraud.KST).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=30)
    start = int(start_dt.timestamp())
    return start, start + 30 * 86400


def _simulate_child(path: Path, jobs: List[dict]) -> dict:
    """격리 프로세스 안: 정적 검사 → 모듈 실행 → 달마다 주입 결제(정렬된 순서)와 패턴 가맹점만 돌려준다."""
    errs = check_body(extract_body(path))
    if errs:
        return {"ok": False, "errors": ["정적 검사: " + e for e in errs[:5]]}
    mod = load_module(path)
    out = []
    for j in jobs:
        sim = mod.simulate_month_redteam(seed=int(j["seed"]), max_per_payment=int(j["max_per_payment"]),
                                         monthly_amount=int(j["monthly_amount"]), window_end=int(j["window_end"]),
                                         camouflage=bool(j["camouflage"]), intensity=float(j["intensity"]))
        inj = [[p.tx, p.beneficiary, p.shop_id, int(p.amount), int(p.ts)] for p in sim.payments if p.tx in sim.fraud_txs]
        out.append({"seed": int(j["seed"]), "injected": inj, "shops": [s for s, r in sim.truth.items() if r == mod.PATTERN]})
    return {"ok": True, "pattern": mod.PATTERN, "results": out}


def rebuild_simulation(normal, result: dict, *, seed: int, pattern: str, max_per_payment: int, monthly_amount: int,
                       window_end: int):
    """격리 프로세스가 돌려준 주입 결제(신뢰하지 않음)를 장부 규칙으로 다시 검사하고 정상 한 달 위에 붙인다.
    꼬리의 simulate_month_redteam 과 같은 결과(결제 순서·truth 순서 포함)를 만든다. 규칙 위반이면 ValueError."""
    from app import fraud

    start, close = window_bounds(window_end)
    merchants = {m["shop_id"] for m in normal.merchants}
    benign = {s for s, r in normal.truth.items() if r in fraud.BENIGN_EDGE}
    normal_tx = {p.tx for p in normal.payments}
    shops = list(result.get("shops") or [])
    if not (1 <= len(shops) <= MAX_SHOPS) or len(set(shops)) != len(shops):
        raise ValueError("패턴 가맹점 수가 1~%d곳이 아님: %r" % (MAX_SHOPS, shops))
    for s in shops:
        if s not in merchants or s in benign:
            raise ValueError("가맹점 목록 밖이거나 BENIGN_EDGE: %r" % (s,))
    spent = defaultdict(int)
    for p in normal.payments:
        spent[p.beneficiary] += p.amount
    seen, injected, last_ts = set(), [], None
    for row in result.get("injected") or []:
        tx, ben, shop, amount, ts = row
        if not (isinstance(tx, str) and tx.startswith("rt-%d-" % seed)) or tx in seen or tx in normal_tx:
            raise ValueError("tx 형식·중복 위반: %r" % (tx,))
        if ben not in normal.children or shop not in shops:
            raise ValueError("가구·가맹점 위반: %r" % (row,))
        if isinstance(amount, bool) or not isinstance(amount, int) or not (1000 <= amount <= max_per_payment):
            raise ValueError("금액 범위 위반: %r" % (row,))
        if isinstance(ts, bool) or not isinstance(ts, int) or not (start <= ts < close):
            raise ValueError("창 밖 시각: %r" % (row,))
        if last_ts is not None and ts < last_ts:
            raise ValueError("주입 결제가 시각 순이 아님")
        last_ts = ts
        spent[ben] += amount
        if spent[ben] > normal.children[ben] * monthly_amount:
            raise ValueError("가구 월 한도 초과: %s" % ben)
        seen.add(tx)
        injected.append(fraud.Payment(tx=tx, beneficiary=ben, shop_id=shop, amount=amount, ts=ts, source="simulated"))
    if sorted({p.shop_id for p in injected}) != sorted(shops):
        raise ValueError("패턴 가맹점과 주입 결제 가맹점이 다름")
    if not injected:
        raise ValueError("주입 결제가 없음")
    truth = dict(normal.truth)
    for s in shops:
        if truth.get(s) not in (None, "vacant"):
            raise ValueError("기존 라벨이 붙은 가맹점: %s=%s" % (s, truth.get(s)))
        truth[s] = pattern
    payments = list(normal.payments) + injected
    payments.sort(key=lambda p: p.ts)
    return fraud.Simulation(payments, truth, normal.merchants, normal.children, {p.tx: pattern for p in injected})


def simulate_isolated(path: Path, jobs: List[dict], *, pattern: str, timeout: Optional[float] = None) -> list:
    """생성기 하나의 여러 달을 격리 프로세스에서 돌리고, 부모에서 검사·재구성한 fraud.Simulation 목록을 돌려준다.
    jobs: [{seed, camouflage, intensity, window_end, max_per_payment, monthly_amount}]"""
    from app import fraud

    timeout = timeout or max(120.0, 10.0 * len(jobs))
    proc = sandbox_run([str(Path(__file__).resolve()), "--simulate", str(Path(path).resolve()), "--json"], timeout=timeout,
                       stdin=json.dumps(jobs))
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    try:
        out = json.loads(lines[-1]) if lines else None
    except ValueError:
        out = None
    if not out or not out.get("ok"):
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-6:])
        raise RuntimeError("격리 실행 실패 %s (exit %d): %s %s" % (Path(path).name, proc.returncode,
                                                             (out or {}).get("errors"), tail))
    if out.get("pattern") != pattern:
        raise ValueError("생성기 PATTERN 이 기대와 다름: %r != %r" % (out.get("pattern"), pattern))
    sims = []
    for j, r in zip(jobs, out["results"]):
        if int(r["seed"]) != int(j["seed"]):
            raise ValueError("결과 순서가 다름")
        normal = fraud.simulate_month(seed=int(j["seed"]), max_per_payment=int(j["max_per_payment"]),
                                      monthly_amount=int(j["monthly_amount"]), window_end=int(j["window_end"]), n_households=160,
                                      camouflage=bool(j["camouflage"]), intensity=float(j["intensity"]), inject_fraud=False)
        sims.append(rebuild_simulation(normal, r, seed=int(j["seed"]), pattern=pattern, max_per_payment=int(j["max_per_payment"]),
                                       monthly_amount=int(j["monthly_amount"]), window_end=int(j["window_end"])))
    if len(sims) != len(jobs):
        raise ValueError("결과 수가 다름")
    return sims


def main(argv=None, module=None) -> int:
    ap = argparse.ArgumentParser(description="LLM 레드팀 생성기 자가 점검 (탐지기 미호출)")
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--simulate", action="store_true", help="표준 입력의 달 목록을 돌려 주입 결제만 JSON 으로 (격리 실행용)")
    ap.add_argument("path", nargs="?", help="생성기 파일 (파일 자체를 실행할 때는 생략)")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--json", action="store_true", help="마지막 줄에 JSON 결과")
    args = ap.parse_args(argv)
    if args.simulate:
        if module is not None or not args.path:
            ap.error("--simulate 는 scripts/llm_patterns.py --simulate <파일> 로만")
        try:
            res = _simulate_child(Path(args.path), json.loads(sys.stdin.read() or "[]"))
        except Exception as exc:  # 생성기 실행 오류 — 부모가 실패로 처리
            res = {"ok": False, "errors": ["%s: %s" % (type(exc).__name__, exc)]}
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if not args.selfcheck:
        ap.print_help()
        return 0
    errors = []
    if module is None:
        if not args.path:
            ap.error("파일 경로가 필요합니다")
        path = Path(args.path)
        try:
            errors = ["정적 검사: " + e for e in check_body(extract_body(path))]
        except ValueError:
            errors = ["고정 틀 표지를 찾지 못함"]
        module = load_module(path) if not errors else None
    else:
        try:
            errors = ["정적 검사: " + e for e in check_body(extract_body(Path(module.__file__)))]
        except (ValueError, OSError):
            errors = ["고정 틀 표지를 찾지 못함"]
    result = selfcheck(module, args.seeds) if not errors else {"ok": False, "errors": errors, "warnings": [], "runs": []}
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("pattern:", result.get("pattern"), "→", "통과" if result["ok"] else "실패")
        for r in result["runs"]:
            print("  seed=%(seed)d camouflage=%(camouflage)s intensity=%(intensity)s  주입 %(injected)d건  가맹점 %(shops)d곳"
                  "  가구 %(households)d  금액 %(amount)d원" % r)
        for e in result["errors"][:30]:
            print("  !", e)
        for w in result["warnings"]:
            print("  ?", w)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
