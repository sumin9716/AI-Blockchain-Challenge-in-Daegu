#!/usr/bin/env python3
"""LLM 레드팀 생성기 파일의 고정 틀(머리·꼬리)·정적 검사·자가 점검.

docs/ai/llm/patterns/<family>__<scenario>.py 하나 = 부정 시나리오 하나. 파일은 세 부분이다.
  머리  — 이 모듈이 붙이는 고정 도우미(장부 Ledger, 시각·가맹점·가구 도우미, 정상 한 달 받기). Claude 가 수정하지 않는다.
  본문  — Claude 가 쓴 부분: CAMOUFLAGE_NOTE 와 inject(rng, sim, ledger, truth, camouflage, intensity).
  꼬리  — 이 모듈이 붙이는 진입점: simulate_month_redteam(...) (scripts/redteam_sim.py 와 같은 인터페이스) 과 --selfcheck.

본문은 실행 전에 정적 검사(check_body)를 거친다: 허용 import 만, 파일·네트워크·리플렉션 금지, app.fraud 에서는
부록 A 의 공개 심벌(KST·BENIGN_EDGE·FRAUD_PATTERNS·Payment·Simulation·simulated_merchants)만 — 탐지기(detect·FEATURES 등)는
쓸 수 없다(블라인드 유지). 자가 점검(selfcheck)은 탐지기를 부르지 않는다.

사용:
  python -I docs/ai/llm/patterns/<id>.py --selfcheck          # 파일 꼬리가 이 모듈의 점검을 부른다
  python -I scripts/llm_patterns.py --selfcheck <파일>
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import sys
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
            if (n.module or "").split(".")[0] not in ALLOWED_IMPORTS or n.level:
                errors.append("허용되지 않은 import: from %s (줄 %d)" % (n.module, n.lineno))
        elif isinstance(n, ast.Name) and n.id in FORBIDDEN_NAMES:
            errors.append("쓸 수 없는 이름: %s (줄 %d)" % (n.id, n.lineno))
        elif isinstance(n, ast.Attribute):
            if n.attr.startswith("__") or n.attr.startswith("_"):
                errors.append("밑줄로 시작하는 속성 접근 금지: .%s (줄 %d)" % (n.attr, n.lineno))
            if isinstance(n.value, ast.Name) and n.value.id == "fraud" and n.attr not in ALLOWED_FRAUD_ATTRS:
                errors.append("app.fraud 에서 쓸 수 없는 심벌: fraud.%s (줄 %d) — 허용: %s"
                              % (n.attr, n.lineno, ", ".join(sorted(ALLOWED_FRAUD_ATTRS))))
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


def main(argv=None, module=None) -> int:
    ap = argparse.ArgumentParser(description="LLM 레드팀 생성기 자가 점검 (탐지기 미호출)")
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("path", nargs="?", help="생성기 파일 (파일 자체를 실행할 때는 생략)")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--json", action="store_true", help="마지막 줄에 JSON 결과")
    args = ap.parse_args(argv)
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
