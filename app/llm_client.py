"""프로젝트용 Claude API 공용 헬퍼 — 모든 Claude 호출은 이 모듈을 거친다.

하는 일
- 키 읽기: DAEGU_ANTHROPIC_API_KEY (환경 변수 → 저장소 .env 순). allow_legacy=True 일 때만 기존 ANTHROPIC_API_KEY 도 받는다
  (app/matching.py 하위 호환). 읽은 키는 os.environ 에 넣지 않고, 출력·로그·원장·예외 메시지에 쓰지 않는다.
- 주소 고정: base_url 은 DAEGU_ANTHROPIC_BASE_URL(https 만) 또는 https://api.anthropic.com.
  ANTHROPIC_BASE_URL(이 컨테이너에서는 Claude Code 자체용 프록시)은 읽지 않는다 — 키를 다른 주소로 보내지 않기 위해서다.
- 단가표·비용: 모델별 입력/출력 $/1M, 캐시 읽기 0.1배·캐시 쓰기 1.25배, 배치 0.5배.
- 사용량 원장: 호출마다 docs/ai/llm/usage_ledger.jsonl 에 한 줄(시각·목적·모델·토큰·비용). 키·프롬프트 원문은 넣지 않는다.
  LLM_USAGE_LEDGER 로 경로를 바꿀 수 있다(테스트는 임시 파일). call(ledger=..., budget_usd=...) 로 호출마다 다른 원장·상한을
  쓸 수 있다 — 앱의 AI 복지 매칭은 연구 원장(고정 증빙)을 더럽히지 않게 gitignore 된 var/ 아래 앱 원장과 앱 예산을 쓴다(app_ledger_path).
- 원장 비용은 '원장 기준 보수적 추정'이다: 팀 규칙대로 캐시 읽기 0.1배(공개 단가보다 클 수 있음), 서버측 폴백이면 usage.iterations 의
  시도별 모델 단가로 합산, 실패한 스트리밍 호출처럼 청구 여부를 알 수 없으면 예약액(최대 비용)을 cost_estimated=true 로 남긴다.
- 예산 상한: 원장 누적 + 진행 중 호출의 예약액 + 이번 호출의 최대 비용(입력 추정 + max_tokens 전부 출력)이
  LLM_BUDGET_USD(기본 80 — 앱 원장 상한 5와 합쳐 85)를 넘으면 **호출 전에** BudgetExceeded. 서버측 폴백(betas/fallbacks)이 켜져 있으면 최대 비용을
  (요청 모델·폴백 후보 중 가장 비싼 단가) × 2 로 잡는다 — 거절된 시도와 폴백 시도가 따로 청구되기 때문이다.
- 테스트 중 차단: pytest 실행 중에는 실제 클라이언트를 만들지 않는다. 테스트는 set_client_factory()/fake_client() 로
  가짜 클라이언트를 넣어야 하고, 실제 원장 파일에도 쓰지 않는다.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
DOTENV = ROOT / ".env"
DEFAULT_LEDGER = ROOT / "docs" / "ai" / "llm" / "usage_ledger.jsonl"   # 연구(레드팀 생성기) 원장 — 커밋된 증빙
DEFAULT_APP_LEDGER = ROOT / "var" / "llm_usage_app.jsonl"              # 앱(AI 복지 매칭) 원장 — gitignore
DEFAULT_APP_BUDGET_USD = 5.0
DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_BUDGET_USD = 80.0   # 연구 원장 상한 — 앱 원장(DEFAULT_APP_BUDGET_USD 5)과 합쳐 크레딧 전체 85달러를 넘지 않게

KEY_ENV = "DAEGU_ANTHROPIC_API_KEY"
LEGACY_KEY_ENV = "ANTHROPIC_API_KEY"
BASE_URL_ENV = "DAEGU_ANTHROPIC_BASE_URL"

# 모델별 (입력, 출력) 달러 / 1M 토큰. 앞의 넷은 요청 모델로 쓸 수 있는 단가, 뒤의 셋은 서버측 폴백이 응답할 수 있는 모델의 공개 단가.
PRICES: Dict[str, Tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
}
UNKNOWN_MODEL_PRICE = max(PRICES.values())  # 표에 없는 모델은 가장 비싼 단가로 (보수적으로) 센다
# 서버측 폴백(fallbacks)이 이어 받을 수 있는 모델 — 예약액 계산용. 표에 없는 요청 모델은 Opus 계열 후보로 본다
FALLBACK_TARGETS: Dict[str, Tuple[str, ...]] = {
    "claude-opus-5-5": ("claude-opus-5", "claude-opus-4-8"),
    "claude-fable-5-1": ("claude-opus-5", "claude-opus-4-8"),
    "claude-sonnet-5-5": ("claude-sonnet-5",),
}
DEFAULT_FALLBACK_TARGETS = ("claude-opus-5", "claude-opus-4-8")
CACHE_READ_MULT = 0.10
CACHE_WRITE_MULT = 1.25
BATCH_MULT = 0.50

_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


class BudgetExceeded(RuntimeError):
    """누적 비용이 예산 상한을 넘으려 해서 호출하지 않았다."""


class LLMBlockedInTests(RuntimeError):
    """pytest 실행 중 실제 API 클라이언트를 만들려고 했다."""


class MissingAPIKey(RuntimeError):
    """DAEGU_ANTHROPIC_API_KEY(또는 허용된 경우 ANTHROPIC_API_KEY)가 없다."""


# ── 키·주소 ─────────────────────────────────────────────


def redact(text: Any) -> str:
    """문자열에 키처럼 생긴 부분이 있으면 가린다(오류 메시지를 기록할 때 쓴다)."""
    return _KEY_PATTERN.sub("sk-ant-***", str(text))


def _dotenv_value(name: str, path: Optional[Path] = None) -> str:
    """저장소 .env 에서 값 하나만 읽는다. os.environ 에는 넣지 않는다."""
    path = path or DOTENV
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.split(" #", 1)[0].strip().strip('"').strip("'")
    return ""


def _lookup(name: str, dotenv: Optional[Path] = None) -> str:
    return (os.environ.get(name) or "").strip() or _dotenv_value(name, dotenv)


def load_api_key(allow_legacy: bool = False, dotenv: Optional[Path] = None) -> Optional[str]:
    """DAEGU_ANTHROPIC_API_KEY 우선. allow_legacy 면 ANTHROPIC_API_KEY 도 받는다. 없으면 None."""
    key = _lookup(KEY_ENV, dotenv)
    if not key and allow_legacy:
        key = _lookup(LEGACY_KEY_ENV, dotenv)
    return key or None


def api_key_available(allow_legacy: bool = False, dotenv: Optional[Path] = None) -> bool:
    return load_api_key(allow_legacy, dotenv) is not None


def key_source(allow_legacy: bool = False, dotenv: Optional[Path] = None) -> str:
    """키가 어디서 왔는지 이름만 돌려준다(값은 돌려주지 않는다)."""
    for name in (KEY_ENV,) + ((LEGACY_KEY_ENV,) if allow_legacy else ()):
        if (os.environ.get(name) or "").strip():
            return "env:" + name
        if _dotenv_value(name, dotenv):
            return ".env:" + name
    return "none"


def base_url(dotenv: Optional[Path] = None) -> str:
    """프로젝트 API 호출 주소. ANTHROPIC_BASE_URL 은 일부러 읽지 않는다."""
    url = _lookup(BASE_URL_ENV, dotenv) or DEFAULT_BASE_URL
    if not url.startswith("https://"):
        raise ValueError(f"{BASE_URL_ENV} 는 https:// 주소여야 합니다")
    return url.rstrip("/")


# ── 클라이언트 ─────────────────────────────────────────

_client_factory: Optional[Callable[..., Any]] = None


def under_pytest() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules or "_pytest" in sys.modules


def set_client_factory(factory: Optional[Callable[..., Any]]) -> None:
    """가짜 클라이언트 주입(테스트용). factory(**client_options) 가 messages/beta.messages 를 가진 객체를 돌려준다."""
    global _client_factory
    _client_factory = factory


@contextlib.contextmanager
def fake_client(client: Any) -> Iterator[Any]:
    previous = _client_factory
    set_client_factory(lambda **_: client)
    try:
        yield client
    finally:
        set_client_factory(previous)


def get_client(*, allow_legacy: bool = False, max_retries: int = 2, timeout: float = 600.0) -> Any:
    """키·주소를 고정한 anthropic.Anthropic. pytest 중에는 주입된 가짜만 돌려준다."""
    if _client_factory is not None:
        return _client_factory(max_retries=max_retries, timeout=timeout)
    if under_pytest():
        raise LLMBlockedInTests("pytest 실행 중에는 실제 Claude API 를 부르지 않습니다 — set_client_factory 로 가짜를 넣으세요")
    key = load_api_key(allow_legacy)
    if not key:
        raise MissingAPIKey(f"{KEY_ENV} 가 없습니다 (.env 또는 환경 변수)")
    return _make_client(key, max_retries=max_retries, timeout=timeout)


def _make_client(key: str, *, max_retries: int, timeout: float) -> Any:
    """주소를 명시해 만든다 — SDK 가 ANTHROPIC_BASE_URL 환경 변수를 읽지 않게. 네트워크 호출은 하지 않는다."""
    import anthropic

    client = anthropic.Anthropic(api_key=key, base_url=base_url(), max_retries=max_retries, timeout=timeout)
    if getattr(client, "auth_token", None):  # 환경의 ANTHROPIC_AUTH_TOKEN 이 같이 실려 나가지 않게
        client.auth_token = None
    return client


# ── 비용 ──────────────────────────────────────────────


def price(model: str) -> Tuple[float, float]:
    return PRICES.get(model, UNKNOWN_MODEL_PRICE)


def _get(obj: Any, name: str, default: Any = 0) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _tokens(usage: Any) -> Dict[str, int]:
    return {
        "input_tokens": int(_get(usage, "input_tokens", 0) or 0),
        "output_tokens": int(_get(usage, "output_tokens", 0) or 0),
        "cache_creation_input_tokens": int(_get(usage, "cache_creation_input_tokens", 0) or 0),
        "cache_read_input_tokens": int(_get(usage, "cache_read_input_tokens", 0) or 0),
    }


def cost_usd(model: str, usage: Any, batch: bool = False) -> float:
    """usage(SDK 객체 또는 dict)의 달러 비용. 서버측 폴백으로 여러 모델이 돌았으면 usage.iterations 를 모델별로 센다."""
    iterations = _get(usage, "iterations", None)
    parts = []
    if iterations:
        for it in iterations:
            m = _get(it, "model", None) or model
            parts.append((m, _tokens(it)))
    if not parts or sum(sum(t.values()) for _, t in parts) == 0:
        parts = [(model, _tokens(usage))]
    total = 0.0
    for m, t in parts:
        p_in, p_out = price(m)
        total += (t["input_tokens"] * p_in
                  + t["cache_creation_input_tokens"] * p_in * CACHE_WRITE_MULT
                  + t["cache_read_input_tokens"] * p_in * CACHE_READ_MULT
                  + t["output_tokens"] * p_out) / 1_000_000
    return total * (BATCH_MULT if batch else 1.0)


def estimate_input_tokens(kwargs: Dict[str, Any]) -> int:
    """호출 전 입력 토큰 상한 추정 — UTF-8 바이트 / 2 (한글 1자 ≈ 1.5토큰, 영문은 과대 추정). 보수적으로 크게 잡는다."""
    parts = []
    for name in ("system", "messages", "tools"):
        if name in kwargs:
            parts.append(json.dumps(kwargs[name], ensure_ascii=False, default=str))
    fmt = kwargs.get("output_format")
    if fmt is not None and hasattr(fmt, "model_json_schema"):
        parts.append(json.dumps(fmt.model_json_schema(), ensure_ascii=False))
    return sum(len(p.encode("utf-8")) for p in parts) // 2 + 200


def uses_fallback(kwargs: Dict[str, Any]) -> bool:
    return bool(kwargs.get("fallbacks")) or any("fallback" in str(b) for b in (kwargs.get("betas") or []))


def max_call_cost(kwargs: Dict[str, Any], batch: bool = False) -> float:
    """호출 하나의 최대 비용(예약액). 폴백이 켜져 있으면 거절된 시도 + 폴백 시도 두 번을 가장 비싼 후보 단가로."""
    model = kwargs.get("model", "")
    candidates = [model]
    attempts = 1
    if uses_fallback(kwargs):
        candidates += list(FALLBACK_TARGETS.get(model, DEFAULT_FALLBACK_TARGETS))
        attempts = 2
    p_in = max(price(m)[0] for m in candidates)
    p_out = max(price(m)[1] for m in candidates)
    est = (estimate_input_tokens(kwargs) * p_in + int(kwargs.get("max_tokens", 0)) * p_out) / 1_000_000 * attempts
    return est * (BATCH_MULT if batch else 1.0)


# ── 원장 ──────────────────────────────────────────────

_lock = threading.Condition()
_reserved: Dict[str, float] = {}   # 원장 경로 → 진행 중 호출의 예약액 합
_inflight: Dict[str, int] = {}     # 원장 경로 → 진행 중 호출 수


def _guard(path: Path) -> Path:
    if under_pytest() and path.resolve() in (DEFAULT_LEDGER.resolve(), DEFAULT_APP_LEDGER.resolve()):
        raise LLMBlockedInTests("pytest 실행 중에는 실제 사용량 원장에 쓰지 않습니다 — LLM_USAGE_LEDGER·LLM_APP_USAGE_LEDGER 를 임시 파일로")
    return path


def ledger_path(override: Optional[Path] = None) -> Path:
    """연구 원장(기본). override 를 주면 그 경로(테스트 중 실제 원장이면 거부)."""
    return _guard(Path(override) if override is not None else Path(os.environ.get("LLM_USAGE_LEDGER") or DEFAULT_LEDGER))


def app_ledger_path() -> Path:
    """앱(AI 복지 매칭) 원장 — 연구 원장과 따로. 기본 var/llm_usage_app.jsonl (gitignore)."""
    return _guard(Path(os.environ.get("LLM_APP_USAGE_LEDGER") or DEFAULT_APP_LEDGER))


def budget_usd() -> float:
    return float(os.environ.get("LLM_BUDGET_USD") or DEFAULT_BUDGET_USD)


def app_budget_usd() -> float:
    """앱 원장의 누적 비용 상한(달러). 연구 예산(LLM_BUDGET_USD)과 따로 센다."""
    return float(os.environ.get("LLM_APP_BUDGET_USD") or DEFAULT_APP_BUDGET_USD)


def read_ledger(path: Optional[Path] = None) -> list:
    path = Path(path) if path is not None else ledger_path()
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def ledger_total(path: Optional[Path] = None) -> float:
    return round(sum(float(r.get("cost_usd") or 0.0) for r in read_ledger(path)), 6)


_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def ledger_summary(path: Optional[Path] = None) -> dict:
    """목적(앞 마디)별 호출 수·비용·토큰. 토큰은 두 가지로 센다 — 최종 시도(최상위 usage)와 모든 시도(서버측 폴백의
    usage.iterations 가 있으면 시도별 합, 없으면 최상위 usage). 비용은 원장 기준 보수적 추정(모듈 설명 참고)."""
    rows = read_ledger(path)
    by_purpose: Dict[str, dict] = {}
    for r in rows:
        key = str(r.get("purpose", "?")).split(":", 1)[0]
        agg = by_purpose.setdefault(key, {"calls": 0, "cost_usd": 0.0, **{k: 0 for k in _TOKEN_KEYS},
                                          "all_attempts": {k: 0 for k in _TOKEN_KEYS}, "rows_with_iterations": 0,
                                          "rows_cost_estimated": 0})
        agg["calls"] += 1
        agg["cost_usd"] = round(agg["cost_usd"] + float(r.get("cost_usd") or 0.0), 6)
        for k in _TOKEN_KEYS:
            agg[k] += int(r.get(k) or 0)
        its = r.get("iterations") or []
        if its:
            agg["rows_with_iterations"] += 1
        for k in _TOKEN_KEYS:
            agg["all_attempts"][k] += sum(int(it.get(k) or 0) for it in its) if its else int(r.get(k) or 0)
        agg["rows_cost_estimated"] += bool(r.get("cost_estimated"))
    return {"calls": len(rows), "total_cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 6),
            "basis": "원장 기준 보수적 추정 — 캐시 읽기 0.1배(팀 규칙)·폴백은 시도별 단가 합. 토큰: 최상위 필드 = 최종 시도, "
                     "all_attempts = 모든 시도(iterations 기준)",
            "by_purpose": by_purpose}


def _append(row: dict, ledger: Optional[Path] = None) -> None:
    path = ledger_path(ledger)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        try:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        f.write(line)


def record_usage(purpose: str, model: str, usage: Any, *, served_model: Optional[str] = None, batch: bool = False,
                 stop_reason: Optional[str] = None, request_id: Optional[str] = None, error: Optional[str] = None,
                 elapsed_s: Optional[float] = None, estimated_cost: Optional[float] = None,
                 ledger: Optional[Path] = None) -> dict:
    """원장에 한 줄 추가. 배치 API 결과처럼 call() 밖에서 받은 usage 도 이걸로 남긴다.
    estimated_cost 를 주면(청구 여부를 알 수 없는 실패) 그 값을 비용으로 적고 cost_estimated=true 를 붙인다."""
    served = served_model or model
    cost = cost_usd(served, usage, batch=batch)
    if estimated_cost is not None:
        cost = max(cost, float(estimated_cost))
    row = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "purpose": purpose,
        "model": model,
        "served_model": served,
        **_tokens(usage),
        "cost_usd": round(cost, 6),
        "batch": bool(batch),
        "stop_reason": stop_reason,
        "request_id": request_id,
        "run": os.environ.get("LLM_RUN_TAG") or None,
    }
    iterations = _get(usage, "iterations", None)
    if iterations:  # 서버측 폴백 — 어느 모델이 몇 토큰을 썼는지(거절된 부분 포함)
        row["iterations"] = [{"type": _get(it, "type", None), "model": _get(it, "model", None), **_tokens(it)}
                             for it in iterations]
    if elapsed_s is not None:
        row["elapsed_s"] = round(elapsed_s, 1)
    if estimated_cost is not None:
        row["cost_estimated"] = True
    if error:
        row["error"] = redact(error)[:200]
    with _lock:
        _append(row, ledger)
    return row


# ── 예산 예약 ─────────────────────────────────────────


def _reserve(amount: float, purpose: str, ledger: Optional[Path] = None, limit: Optional[float] = None) -> str:
    """원장(경로)별로 예약한다. 돌려주는 값은 _release 에 넘길 원장 키."""
    path = ledger_path(ledger)
    key = str(path.resolve())
    limit = budget_usd() if limit is None else float(limit)
    with _lock:
        while True:
            spent = ledger_total(path)
            if spent + _reserved.get(key, 0.0) + amount <= limit:
                _reserved[key] = _reserved.get(key, 0.0) + amount
                _inflight[key] = _inflight.get(key, 0) + 1
                return key
            if _inflight.get(key, 0) == 0:  # 진행 중인 호출이 없는데도 넘는다 → 멈춘다
                raise BudgetExceeded(
                    f"예산 상한 ${limit:.2f}: 원장 누적 ${spent:.4f} + 이번 호출 최대 ${amount:.4f} 가 넘습니다 ({purpose})")
            _lock.wait(timeout=5.0)  # 진행 중 호출이 끝나 실제 비용이 확정되면 다시 본다


def _release(amount: float, key: str) -> None:
    with _lock:
        _reserved[key] = max(0.0, _reserved.get(key, 0.0) - amount)
        _inflight[key] = max(0, _inflight.get(key, 0) - 1)
        _lock.notify_all()


def _billing_unknown(exc: BaseException, stream: bool) -> bool:
    """실패한 호출이 이미 청구됐을 수 있는가. 4xx 거부는 생성 전이라 아니다. 연결 끊김·시간 초과는 알 수 없다.
    스트리밍 도중의 오류(그 밖의 예외)는 이미 나온 토큰이 청구됐을 수 있다."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover
        return stream
    if isinstance(exc, anthropic.APIStatusError):
        code = int(getattr(exc, "status_code", 0) or 0)
        if 400 <= code < 500:
            return False
        return stream
    if isinstance(exc, anthropic.APIConnectionError):  # APITimeoutError 포함
        return True
    return stream


# ── 호출 ──────────────────────────────────────────────


def call(purpose: str, *, client: Any = None, stream: bool = False, allow_legacy_key: bool = False,
         client_options: Optional[dict] = None, ledger: Optional[Path] = None, budget_usd: Optional[float] = None,
         **kwargs: Any) -> Any:
    """Messages API 한 번. 예산 확인 → 호출 → 원장 기록. 돌려주는 것은 SDK 의 Message(또는 Parsed…Message).

    - betas/fallbacks 가 있으면 client.beta.messages 를 쓴다.
    - stream=True 면 .stream(...) + get_final_message() (긴 출력), output_format 이 있으면 .parse(...), 아니면 .create(...).
    - ledger·budget_usd 를 주면 그 원장·상한으로 센다(기본: 연구 원장 · LLM_BUDGET_USD).
    """
    model = kwargs.get("model")
    if not model or "max_tokens" not in kwargs:
        raise ValueError("model 과 max_tokens 는 꼭 넣어야 합니다")
    reserve = max_call_cost(kwargs)
    key = _reserve(reserve, purpose, ledger, budget_usd)
    started = time.time()
    msg = None
    try:
        c = client if client is not None else get_client(allow_legacy=allow_legacy_key, **(client_options or {}))
        api = c.beta.messages if ("betas" in kwargs or "fallbacks" in kwargs) else c.messages
        if stream:
            with api.stream(**kwargs) as s:
                msg = s.get_final_message()
        elif "output_format" in kwargs:
            msg = api.parse(**kwargs)
        else:
            msg = api.create(**kwargs)
        return msg
    except Exception as exc:
        # 실패한 호출도 남긴다. 예외는 그대로 올린다 — 메시지에는 키가 없다.
        # 청구 여부를 알 수 없는 실패(스트리밍 도중 오류·연결 끊김)는 예약액(최대 비용)을 '추정'으로 남겨 누계에서 빠지지 않게 한다.
        if not isinstance(exc, (LLMBlockedInTests, MissingAPIKey)):
            record_usage(purpose, model, getattr(msg, "usage", None), error=f"{type(exc).__name__}: {exc}",
                         elapsed_s=time.time() - started, ledger=ledger,
                         estimated_cost=reserve if _billing_unknown(exc, stream) else None)
        raise
    finally:
        if msg is not None:
            record_usage(purpose, model, getattr(msg, "usage", None), served_model=getattr(msg, "model", None) or model,
                         stop_reason=getattr(msg, "stop_reason", None),
                         request_id=getattr(msg, "_request_id", None) if isinstance(getattr(msg, "_request_id", None), str) else None,
                         elapsed_s=time.time() - started, ledger=ledger)
        _release(reserve, key)


def text_of(msg: Any) -> str:
    """응답의 text 블록을 이어 붙인다(thinking·fallback 블록은 건너뛴다)."""
    out = []
    for block in getattr(msg, "content", None) or []:
        if _get(block, "type", None) == "text":
            out.append(_get(block, "text", ""))
    return "".join(out)
