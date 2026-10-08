"""프로젝트용 Claude API 공용 헬퍼 — 모든 Claude 호출은 이 모듈을 거친다.

하는 일
- 키 읽기: DAEGU_ANTHROPIC_API_KEY (환경 변수 → 저장소 .env 순). allow_legacy=True 일 때만 기존 ANTHROPIC_API_KEY 도 받는다
  (app/matching.py 하위 호환). 읽은 키는 os.environ 에 넣지 않고, 출력·로그·원장·예외 메시지에 쓰지 않는다.
- 주소 고정: base_url 은 DAEGU_ANTHROPIC_BASE_URL(https 만) 또는 https://api.anthropic.com.
  ANTHROPIC_BASE_URL(이 컨테이너에서는 Claude Code 자체용 프록시)은 읽지 않는다 — 키를 다른 주소로 보내지 않기 위해서다.
- 단가표·비용: 모델별 입력/출력 $/1M, 캐시 읽기 0.1배·캐시 쓰기 1.25배, 배치 0.5배.
- 사용량 원장: 호출마다 docs/ai/llm/usage_ledger.jsonl 에 한 줄(시각·목적·모델·토큰·비용). 키·프롬프트 원문은 넣지 않는다.
  LLM_USAGE_LEDGER 로 경로를 바꿀 수 있다(테스트는 임시 파일).
- 예산 상한: 원장 누적 + 진행 중 호출의 예약액 + 이번 호출의 최대 비용(입력 추정 + max_tokens 전부 출력)이
  LLM_BUDGET_USD(기본 30)를 넘으면 **호출 전에** BudgetExceeded.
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
DEFAULT_LEDGER = ROOT / "docs" / "ai" / "llm" / "usage_ledger.jsonl"
DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_BUDGET_USD = 30.0

KEY_ENV = "DAEGU_ANTHROPIC_API_KEY"
LEGACY_KEY_ENV = "ANTHROPIC_API_KEY"
BASE_URL_ENV = "DAEGU_ANTHROPIC_BASE_URL"

# 모델별 (입력, 출력) 달러 / 1M 토큰. 앞의 넷은 이번 작업의 기준 단가표, 뒤는 서버측 폴백이 응답할 수 있는 모델의 공개 단가.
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


def max_call_cost(kwargs: Dict[str, Any], batch: bool = False) -> float:
    p_in, p_out = price(kwargs.get("model", ""))
    est = (estimate_input_tokens(kwargs) * p_in + int(kwargs.get("max_tokens", 0)) * p_out) / 1_000_000
    return est * (BATCH_MULT if batch else 1.0)


# ── 원장 ──────────────────────────────────────────────

_lock = threading.Condition()
_reserved = 0.0
_inflight = 0


def ledger_path() -> Path:
    path = Path(os.environ.get("LLM_USAGE_LEDGER") or DEFAULT_LEDGER)
    if under_pytest() and path.resolve() == DEFAULT_LEDGER.resolve():
        raise LLMBlockedInTests("pytest 실행 중에는 실제 사용량 원장에 쓰지 않습니다 — LLM_USAGE_LEDGER 를 임시 파일로")
    return path


def budget_usd() -> float:
    return float(os.environ.get("LLM_BUDGET_USD") or DEFAULT_BUDGET_USD)


def read_ledger(path: Optional[Path] = None) -> list:
    path = path or ledger_path()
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


def ledger_summary(path: Optional[Path] = None) -> dict:
    rows = read_ledger(path)
    by_purpose: Dict[str, dict] = {}
    for r in rows:
        key = str(r.get("purpose", "?")).split(":", 1)[0]
        agg = by_purpose.setdefault(key, {"calls": 0, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                                          "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})
        agg["calls"] += 1
        agg["cost_usd"] = round(agg["cost_usd"] + float(r.get("cost_usd") or 0.0), 6)
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            agg[k] += int(r.get(k) or 0)
    return {"calls": len(rows), "total_cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 6),
            "by_purpose": by_purpose}


def _append(row: dict) -> None:
    path = ledger_path()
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
                 elapsed_s: Optional[float] = None) -> dict:
    """원장에 한 줄 추가. 배치 API 결과처럼 call() 밖에서 받은 usage 도 이걸로 남긴다."""
    served = served_model or model
    row = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "purpose": purpose,
        "model": model,
        "served_model": served,
        **_tokens(usage),
        "cost_usd": round(cost_usd(served, usage, batch=batch), 6),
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
    if error:
        row["error"] = redact(error)[:200]
    with _lock:
        _append(row)
    return row


# ── 예산 예약 ─────────────────────────────────────────


def _reserve(amount: float, purpose: str) -> None:
    global _reserved, _inflight
    limit = budget_usd()
    with _lock:
        while True:
            spent = ledger_total()
            if spent + _reserved + amount <= limit:
                _reserved += amount
                _inflight += 1
                return
            if _inflight == 0:  # 진행 중인 호출이 없는데도 넘는다 → 멈춘다
                raise BudgetExceeded(
                    f"예산 상한 ${limit:.2f}: 원장 누적 ${spent:.4f} + 이번 호출 최대 ${amount:.4f} 가 넘습니다 ({purpose})")
            _lock.wait(timeout=5.0)  # 진행 중 호출이 끝나 실제 비용이 확정되면 다시 본다


def _release(amount: float) -> None:
    global _reserved, _inflight
    with _lock:
        _reserved = max(0.0, _reserved - amount)
        _inflight = max(0, _inflight - 1)
        _lock.notify_all()


# ── 호출 ──────────────────────────────────────────────


def call(purpose: str, *, client: Any = None, stream: bool = False, allow_legacy_key: bool = False,
         client_options: Optional[dict] = None, **kwargs: Any) -> Any:
    """Messages API 한 번. 예산 확인 → 호출 → 원장 기록. 돌려주는 것은 SDK 의 Message(또는 Parsed…Message).

    - betas/fallbacks 가 있으면 client.beta.messages 를 쓴다.
    - stream=True 면 .stream(...) + get_final_message() (긴 출력), output_format 이 있으면 .parse(...), 아니면 .create(...).
    """
    model = kwargs.get("model")
    if not model or "max_tokens" not in kwargs:
        raise ValueError("model 과 max_tokens 는 꼭 넣어야 합니다")
    reserve = max_call_cost(kwargs)
    _reserve(reserve, purpose)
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
        # 실패한 호출도 남긴다(토큰을 알 수 없으면 0). 예외는 그대로 올린다 — 메시지에는 키가 없다.
        if not isinstance(exc, (LLMBlockedInTests, MissingAPIKey)):
            record_usage(purpose, model, getattr(msg, "usage", None), error=f"{type(exc).__name__}: {exc}",
                         elapsed_s=time.time() - started)
        raise
    finally:
        if msg is not None:
            record_usage(purpose, model, getattr(msg, "usage", None), served_model=getattr(msg, "model", None) or model,
                         stop_reason=getattr(msg, "stop_reason", None),
                         request_id=getattr(msg, "_request_id", None) if isinstance(getattr(msg, "_request_id", None), str) else None,
                         elapsed_s=time.time() - started)
        _release(reserve)


def text_of(msg: Any) -> str:
    """응답의 text 블록을 이어 붙인다(thinking·fallback 블록은 건너뛴다)."""
    out = []
    for block in getattr(msg, "content", None) or []:
        if _get(block, "type", None) == "text":
            out.append(_get(block, "text", ""))
    return "".join(out)
