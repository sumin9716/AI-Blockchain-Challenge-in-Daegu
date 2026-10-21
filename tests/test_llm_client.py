"""app/llm_client.py — 원장·예산 차단·주소 고정·키 미노출·테스트 중 실호출 차단. 실제 API 는 부르지 않는다(가짜 클라이언트)."""
import json
import os
import threading
from types import SimpleNamespace

import pytest

from app import llm_client

FAKE_KEY = "sk-ant-test-0000000000000000000000000000-fake"


class FakeMessages:
    def __init__(self, usage=None, text="안녕", model=None):
        self.calls = []
        self.usage = usage or SimpleNamespace(input_tokens=1000, output_tokens=500,
                                              cache_creation_input_tokens=0, cache_read_input_tokens=2000)
        self.text = text
        self.model = model

    def _msg(self, kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(model=self.model or kwargs["model"], stop_reason="end_turn", usage=self.usage,
                               content=[SimpleNamespace(type="thinking", thinking=""),
                                        SimpleNamespace(type="text", text=self.text)])

    def create(self, **kwargs):
        return self._msg(kwargs)

    def parse(self, **kwargs):
        return self._msg(kwargs)

    def stream(self, **kwargs):
        outer = self

        class _S:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return outer._msg(kwargs)

        return _S()


def fake_client(messages):
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    """키·주소 변수를 비우고 .env 를 임시 파일로."""
    for name in ("DAEGU_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "DAEGU_ANTHROPIC_BASE_URL", "LLM_BUDGET_USD", "LLM_RUN_TAG"):
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    monkeypatch.setattr(llm_client, "DOTENV", dotenv)
    return dotenv


def test_cost_table_and_cache_and_batch():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000,
             "cache_creation_input_tokens": 0}
    assert llm_client.cost_usd("claude-opus-5-5", usage) == pytest.approx(4 + 20 + 0.4)
    assert llm_client.cost_usd("claude-sonnet-5-5", usage) == pytest.approx(2 + 10 + 0.2)
    assert llm_client.cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.10 + 0.50 + 0.01)
    assert llm_client.cost_usd("claude-fable-5-1", usage) == pytest.approx(10 + 50 + 1.0)
    assert llm_client.cost_usd("claude-opus-5-5", usage, batch=True) == pytest.approx((4 + 20 + 0.4) / 2)
    # 표에 없는 모델은 가장 비싼 단가로 센다
    assert llm_client.cost_usd("claude-unknown-9", usage) == pytest.approx(10 + 50 + 1.0)


def test_call_appends_ledger_without_prompt_or_key(isolated_env, monkeypatch):
    isolated_env.write_text(f"DAEGU_ANTHROPIC_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    msgs = FakeMessages()
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    monkeypatch.setenv("LLM_RUN_TAG", "unit")
    secret_prompt = "비밀 프롬프트 원문 — 원장에 남으면 안 됨"
    msg = llm_client.call("taxonomy", model="claude-opus-5-5", max_tokens=1000,
                          messages=[{"role": "user", "content": secret_prompt}])
    assert llm_client.text_of(msg) == "안녕"
    rows = llm_client.read_ledger()
    assert len(rows) == 1
    row = rows[0]
    assert row["purpose"] == "taxonomy" and row["model"] == "claude-opus-5-5" and row["run"] == "unit"
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_input_tokens"]) == (1000, 500, 2000)
    assert row["cost_usd"] == pytest.approx((1000 * 4 + 500 * 20 + 2000 * 0.4) / 1e6)
    raw = llm_client.ledger_path().read_text(encoding="utf-8")
    assert secret_prompt not in raw and FAKE_KEY not in raw and "sk-ant" not in raw
    assert llm_client.ledger_total() == pytest.approx(row["cost_usd"])
    assert llm_client.ledger_summary()["by_purpose"]["taxonomy"]["calls"] == 1


def test_call_routes_beta_stream_and_parse(isolated_env, monkeypatch):
    msgs = FakeMessages()
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    llm_client.call("gen", stream=True, model="claude-opus-5-5", max_tokens=100, messages=[],
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    llm_client.call("gen", model="claude-opus-5-5", max_tokens=100, messages=[], output_format=dict)
    assert msgs.calls[0]["fallbacks"] == "default" and msgs.calls[1]["output_format"] is dict
    assert len(llm_client.read_ledger()) == 2


def test_fallback_served_model_is_priced_by_served_model(isolated_env, monkeypatch):
    msgs = FakeMessages(usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0), model="claude-fable-5-1")
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    llm_client.call("gen", model="claude-opus-5-5", max_tokens=10, messages=[])
    row = llm_client.read_ledger()[0]
    assert row["served_model"] == "claude-fable-5-1" and row["cost_usd"] == pytest.approx(10.0)


def test_budget_blocks_before_call(isolated_env, monkeypatch):
    msgs = FakeMessages()
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    monkeypatch.setenv("LLM_BUDGET_USD", "1.0")
    # 최대 비용 = max_tokens 전부 출력: 100,000 × $20/1M = $2 > $1 → 호출하지 않는다
    with pytest.raises(llm_client.BudgetExceeded):
        llm_client.call("gen", model="claude-opus-5-5", max_tokens=100_000, messages=[{"role": "user", "content": "x"}])
    assert msgs.calls == [] and llm_client.read_ledger() == []
    # 원장 누적이 상한 가까이면 작은 호출도 막는다
    llm_client.record_usage("earlier", "claude-opus-5-5", {"input_tokens": 0, "output_tokens": 49_000})  # $0.98
    with pytest.raises(llm_client.BudgetExceeded):
        llm_client.call("gen", model="claude-opus-5-5", max_tokens=2000, messages=[])
    assert msgs.calls == []
    monkeypatch.setenv("LLM_BUDGET_USD", "2.0")
    llm_client.call("gen", model="claude-opus-5-5", max_tokens=2000, messages=[])
    assert len(msgs.calls) == 1


def test_budget_counts_inflight_reservations(isolated_env, monkeypatch):
    """동시에 여러 호출이 나가도 예약액까지 합쳐 상한을 넘지 않는다."""
    gate = threading.Event()
    entered = threading.Event()

    started = []

    class Slow(FakeMessages):
        def create(self, **kwargs):
            started.append(1)
            entered.set()
            gate.wait(5)
            return self._msg(kwargs)

    msgs = Slow(usage=SimpleNamespace(input_tokens=10, output_tokens=10))
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    monkeypatch.setenv("LLM_BUDGET_USD", "1.0")
    kw = dict(model="claude-opus-5-5", max_tokens=30_000, messages=[])  # 최대 $0.6 — 둘이면 $1.2
    t = threading.Thread(target=lambda: llm_client.call("a", **kw))
    t.start()
    assert entered.wait(5)
    result = {}

    def second():
        result["ok"] = llm_client.call("b", **kw)  # 첫 호출이 끝나 실제 비용이 확정될 때까지 기다린 뒤 나간다

    t2 = threading.Thread(target=second)
    t2.start()
    t2.join(0.3)
    assert t2.is_alive() and len(started) == 1  # 예약 때문에 아직 못 나감
    gate.set()
    t.join(5)
    t2.join(10)
    assert "ok" in result and len(started) == 2 and len(msgs.calls) == 2


def test_failed_call_is_recorded_and_redacted(isolated_env, monkeypatch):
    class Boom(FakeMessages):
        def create(self, **kwargs):
            raise RuntimeError(f"upstream said {FAKE_KEY} is bad")

    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(Boom()))
    with pytest.raises(RuntimeError):
        llm_client.call("gen", model="claude-opus-5-5", max_tokens=10, messages=[])
    raw = llm_client.ledger_path().read_text(encoding="utf-8")
    assert FAKE_KEY not in raw and "sk-ant-***" in raw
    assert json.loads(raw)["cost_usd"] == 0


def test_real_client_blocked_under_pytest(isolated_env, monkeypatch):
    isolated_env.write_text(f"DAEGU_ANTHROPIC_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    monkeypatch.setattr(llm_client, "_client_factory", None)
    assert llm_client.under_pytest()
    with pytest.raises(llm_client.LLMBlockedInTests):
        llm_client.get_client()
    with pytest.raises(llm_client.LLMBlockedInTests):
        llm_client.call("gen", model="claude-opus-5-5", max_tokens=10, messages=[])
    # 실제 원장 파일에도 쓰지 않는다
    monkeypatch.delenv("LLM_USAGE_LEDGER")
    with pytest.raises(llm_client.LLMBlockedInTests):
        llm_client.ledger_path()


def test_base_url_forced_and_proxy_env_ignored(isolated_env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://claude-code-proxy.invalid:9999")
    assert llm_client.base_url() == "https://api.anthropic.com"
    client = llm_client._make_client(FAKE_KEY, max_retries=0, timeout=1.0)  # 만들기만 한다 — 네트워크 없음
    assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"
    monkeypatch.setenv("DAEGU_ANTHROPIC_BASE_URL", "https://example-gateway.invalid")
    assert llm_client.base_url() == "https://example-gateway.invalid"
    monkeypatch.setenv("DAEGU_ANTHROPIC_BASE_URL", "http://plain-http.invalid")
    with pytest.raises(ValueError):
        llm_client.base_url()


def test_key_loading_order_and_no_env_export(isolated_env, monkeypatch):
    assert llm_client.load_api_key() is None and llm_client.key_source() == "none"
    isolated_env.write_text("ANTHROPIC_API_KEY=sk-ant-test-legacy\n", encoding="utf-8")
    assert llm_client.load_api_key() is None  # 기본은 프로젝트 키만
    assert llm_client.load_api_key(allow_legacy=True) == "sk-ant-test-legacy"
    isolated_env.write_text(f"ANTHROPIC_API_KEY=sk-ant-test-legacy\nDAEGU_ANTHROPIC_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    assert llm_client.load_api_key(allow_legacy=True) == FAKE_KEY  # 프로젝트 키 우선
    assert llm_client.key_source() == ".env:DAEGU_ANTHROPIC_API_KEY"
    assert FAKE_KEY not in llm_client.key_source()
    # .env 에서 읽어도 환경 변수로 내보내지 않는다
    assert "ANTHROPIC_API_KEY" not in os.environ and "DAEGU_ANTHROPIC_API_KEY" not in os.environ
    with pytest.raises(llm_client.MissingAPIKey) as ei:
        isolated_env.write_text("", encoding="utf-8")
        monkeypatch.setattr(llm_client, "_client_factory", None)
        monkeypatch.setattr(llm_client, "under_pytest", lambda: False)  # 키 없음 경로만 확인(가짜 키도 없음)
        llm_client.get_client()
    assert "sk-ant" not in str(ei.value)


def test_redact():
    assert llm_client.redact(f"x {FAKE_KEY} y") == "x sk-ant-*** y"


def test_fallback_reservation_covers_refused_and_fallback_attempts():
    """폴백이 켜져 있으면 예약액 = (요청·폴백 후보 중 가장 비싼 단가) × 시도 2번."""
    kw = dict(model="claude-opus-5-5", max_tokens=32_000, messages=[])
    plain = llm_client.max_call_cost(kw)
    fb = llm_client.max_call_cost({**kw, "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"})
    n_in = llm_client.estimate_input_tokens(kw)
    assert plain == pytest.approx((n_in * 4 + 32_000 * 20) / 1e6)
    assert fb == pytest.approx((n_in * 5 + 32_000 * 25) / 1e6 * 2)  # 폴백 후보(claude-opus-5·4-8) 5/25
    # 원장에서 실제로 본 최악(거절된 시도 + 폴백 시도)도 예약액 안이다
    worst = llm_client.cost_usd("claude-opus-5-5", {"iterations": [
        {"type": "message", "model": "claude-opus-5-5", "input_tokens": n_in, "output_tokens": 32_000},
        {"type": "fallback_message", "model": "claude-opus-4-8", "input_tokens": n_in, "output_tokens": 32_000}]})
    assert worst <= fb


def test_failed_stream_records_reservation_as_estimated(isolated_env, monkeypatch):
    """스트리밍 도중 실패(청구 여부를 알 수 없음)는 예약액을 '추정' 비용으로 남겨 누계에서 빠지지 않게 한다."""
    class Broken(FakeMessages):
        def stream(self, **kwargs):
            raise RuntimeError("stream cut")

    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(Broken()))
    kw = dict(model="claude-opus-5-5", max_tokens=1000, messages=[])
    with pytest.raises(RuntimeError):
        llm_client.call("gen", stream=True, **kw)
    row = llm_client.read_ledger()[0]
    assert row["cost_estimated"] is True and row["cost_usd"] == pytest.approx(llm_client.max_call_cost(kw), abs=1e-6)
    assert llm_client.ledger_summary()["by_purpose"]["gen"]["rows_cost_estimated"] == 1


def test_client_error_before_generation_is_not_billed(isolated_env, monkeypatch):
    import anthropic
    import httpx

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    class Rejected(FakeMessages):
        def stream(self, **kwargs):
            raise anthropic.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)

    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(Rejected()))
    with pytest.raises(anthropic.BadRequestError):
        llm_client.call("gen", stream=True, model="claude-opus-5-5", max_tokens=1000, messages=[])
    row = llm_client.read_ledger()[0]
    assert row["cost_usd"] == 0 and "cost_estimated" not in row


def test_ledger_summary_counts_all_attempt_tokens(isolated_env):
    llm_client.record_usage("redteam_gen:code:x", "claude-opus-5-5", {
        "input_tokens": 100, "output_tokens": 50,
        "iterations": [{"type": "message", "model": "claude-opus-5-5", "input_tokens": 100, "output_tokens": 400},
                       {"type": "fallback_message", "model": "claude-opus-4-8", "input_tokens": 100, "output_tokens": 50}]},
        served_model="claude-opus-4-8")
    agg = llm_client.ledger_summary()["by_purpose"]["redteam_gen"]
    assert agg["output_tokens"] == 50 and agg["all_attempts"]["output_tokens"] == 450 and agg["rows_with_iterations"] == 1


def test_separate_ledgers_have_separate_budgets(isolated_env, tmp_path, monkeypatch):
    msgs = FakeMessages(usage=SimpleNamespace(input_tokens=10, output_tokens=10))
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: fake_client(msgs))
    other = tmp_path / "other.jsonl"
    llm_client.record_usage("big", "claude-opus-5-5",
                            {"input_tokens": 0, "output_tokens": int(llm_client.budget_usd() / 20 * 1_000_000)})  # 기본 원장을 기본 상한까지
    with pytest.raises(llm_client.BudgetExceeded):
        llm_client.call("x", model="claude-opus-5-5", max_tokens=100, messages=[])
    llm_client.call("x", model="claude-opus-5-5", max_tokens=100, messages=[], ledger=other, budget_usd=1.0)
    assert len(llm_client.read_ledger(other)) == 1 and len(llm_client.read_ledger()) == 1


def test_app_ledger_default_blocked_under_pytest(monkeypatch):
    monkeypatch.delenv("LLM_APP_USAGE_LEDGER", raising=False)
    with pytest.raises(llm_client.LLMBlockedInTests):
        llm_client.app_ledger_path()


def test_config_dotenv_does_not_export_anthropic_keys(monkeypatch, tmp_path):
    from app import config

    env = tmp_path / ".env"
    env.write_text(f"DAEGU_ANTHROPIC_API_KEY={FAKE_KEY}\nANTHROPIC_API_KEY=sk-ant-test-legacy\nDAEGU_ANTHROPIC_BASE_URL=https://x.invalid\n"
                   "SOME_OTHER_SETTING=ok\n", encoding="utf-8")
    for name in ("DAEGU_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "DAEGU_ANTHROPIC_BASE_URL", "SOME_OTHER_SETTING"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config._load_dotenv()
    assert os.environ.get("SOME_OTHER_SETTING") == "ok"
    for name in ("DAEGU_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "DAEGU_ANTHROPIC_BASE_URL"):
        assert name not in os.environ
    monkeypatch.delenv("SOME_OTHER_SETTING", raising=False)
