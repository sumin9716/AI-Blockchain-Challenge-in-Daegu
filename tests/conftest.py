import pytest


@pytest.fixture(autouse=True)
def _llm_ledger_in_tmp(tmp_path, monkeypatch):
    """Claude 사용량 원장을 테스트마다 임시 파일로 — 실제 원장(연구 docs/ai/llm/usage_ledger.jsonl · 앱 var/llm_usage_app.jsonl)에 쓰지 않는다."""
    monkeypatch.setenv("LLM_USAGE_LEDGER", str(tmp_path / "usage_ledger.jsonl"))
    monkeypatch.setenv("LLM_APP_USAGE_LEDGER", str(tmp_path / "usage_ledger_app.jsonl"))
