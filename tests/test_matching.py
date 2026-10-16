from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import llm_client, matching
from app.main import app
from app.matching import MatchResult, ServiceMatch, Situation

SITUATION = Situation(gungu="서구", child_ages=[9, 12], tags=["저소득", "한부모·조손"], story="아이들이 점심을 거릅니다")
BODY = {"gungu": "서구", "child_ages": [9, 12], "tags": ["저소득", "한부모·조손"], "story": "아이들이 점심을 거릅니다"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_prefilter_respects_district_and_life_stage():
    services, _ = matching.load_services()
    ids = [s["servId"] for s in matching.prefilter(services, SITUATION)]
    assert "SAMPLE-001" in ids  # 아동급식
    other_district = Situation(gungu="수성구", child_ages=[9], tags=["다자녀"])
    assert "SAMPLE-004" not in [s["servId"] for s in matching.prefilter(services, other_district)]  # 서구 전용 사업


def test_rule_mode_without_credentials(monkeypatch):
    monkeypatch.setenv("MATCHING_ENGINE", "claude")
    monkeypatch.setattr(matching, "claude_available", lambda: False)
    r = matching.match(SITUATION)
    assert r["engine"] == "rule" and "규칙 기반" in r["note"]
    meal = next(m for m in r["matches"] if m["serv_id"] == "SAMPLE-001")
    assert meal["required_disclosures"][:2] == ["child_meal_eligible", "resident_of"]


def test_claude_mode_drops_services_not_in_candidates(monkeypatch):
    captured = {}

    class FakeMessages:
        def parse(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(stop_reason="end_turn", model=kwargs["model"],
                                   usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
                                   parsed_output=MatchResult(
                summary="요약",
                matches=[
                    ServiceMatch(serv_id="SAMPLE-001", reason="아이 점심", required_disclosures=["child_meal_eligible", "resident_of"], confidence="높음"),
                    ServiceMatch(serv_id="MADE-UP-999", reason="지어낸 서비스", required_disclosures=["resident_of"], confidence="보통"),
                ],
                follow_up_questions=[],
            ))

    # 실제 API 대신 가짜 클라이언트 — 공용 헬퍼(app/llm_client.py)를 거쳐 들어간다
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages())))
    monkeypatch.setattr(matching, "claude_available", lambda: True)
    monkeypatch.setenv("MATCHING_ENGINE", "claude")

    r = matching.match(SITUATION)
    assert r["engine"] == "claude"
    assert [m["serv_id"] for m in r["matches"]] == ["SAMPLE-001"]  # 후보 밖 서비스는 버린다
    assert captured["model"] == "claude-fable-5-1"
    assert captured["output_format"] is MatchResult
    assert captured["fallbacks"] == "default" and captured["betas"] == ["server-side-fallback-2026-07-01"]
    # 호출 한 번이 앱 원장(테스트용 임시 파일)에 목적·토큰·비용으로 남고, 연구 원장(고정 증빙)에는 남지 않는다
    rows = llm_client.read_ledger(llm_client.app_ledger_path())
    assert [r["purpose"] for r in rows] == ["matching"] and rows[0]["input_tokens"] == 1200
    assert rows[0]["cost_usd"] == round((1200 * 10 + 300 * 50) / 1e6, 6)  # Fable 5.1 단가 $10/$50
    assert llm_client.read_ledger() == []


def test_claude_failure_falls_back_to_rules(monkeypatch):
    def boom(**_):
        raise RuntimeError("network down")

    monkeypatch.setattr(llm_client, "_client_factory", boom)
    monkeypatch.setattr(matching, "claude_available", lambda: True)
    monkeypatch.setenv("MATCHING_ENGINE", "claude")
    r = matching.match(SITUATION)
    assert r["engine"] == "rule" and "실패" in r["note"]


def test_budget_exceeded_falls_back_to_rules(monkeypatch):
    called = []
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: called.append(1))
    monkeypatch.setattr(matching, "claude_available", lambda: True)
    monkeypatch.setenv("MATCHING_ENGINE", "claude")
    monkeypatch.setenv("LLM_APP_BUDGET_USD", "0.0001")  # 앱 예산은 연구 예산(LLM_BUDGET_USD)과 따로
    r = matching.match(SITUATION)
    assert r["engine"] == "rule" and "예산" in r["note"] and not called  # 호출 전에 멈춘다


def test_app_budget_is_separate_from_research_budget(monkeypatch):
    """연구 원장이 연구 예산 상한에 닿아 있어도 앱 매칭은 앱 원장·앱 예산으로 센다."""
    cap = llm_client.budget_usd()
    llm_client.record_usage("redteam_gen:code", "claude-opus-5-5", {"input_tokens": 0, "output_tokens": int(cap / 20 * 1_000_000)})  # 연구 원장을 연구 예산 상한까지(Opus 5.5 출력 $20/1M)
    assert llm_client.ledger_total() >= cap
    monkeypatch.setattr(llm_client, "_client_factory", lambda **_: None)
    key = llm_client._reserve(0.5, "matching", llm_client.app_ledger_path(), llm_client.app_budget_usd())
    llm_client._release(0.5, key)
    with pytest.raises(llm_client.BudgetExceeded):
        llm_client._reserve(0.5, "redteam_gen", None, None)


def test_claude_available_reads_project_key(monkeypatch, tmp_path):
    for name in ("DAEGU_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm_client, "DOTENV", tmp_path / ".env")
    assert matching.claude_available() is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-legacy")  # 기존 이름도 받는다
    assert matching.claude_available() is True


def test_rule_reason_names_only_what_the_citizen_picked():
    """규칙 기반 이유는 시민이 고른 가구 상황과 사업 대상이 겹치는 것만 적는다 — 고르지 않은 다자녀·장애인을 내 가구 상황처럼 쓰지 않는다."""
    s = Situation(gungu="서구", child_ages=[9], tags=["저소득", "한부모·조손"])
    sv = {"servId": "X", "trgterIndvdlNmArray": "다자녀,한부모·조손", "lifeNmArray": "아동,청소년"}
    reason = matching.rule_match([sv], situation=s).matches[0].reason
    assert reason == "고른 가구 상황(한부모·조손)과 아이 나이(아동)가 이 사업의 대상과 맞습니다. 사업 대상: 아동, 청소년."
    assert "다자녀" not in reason
    other = matching.rule_match([{"servId": "Y", "trgterIndvdlNmArray": "장애인", "lifeNmArray": ""}], situation=s).matches[0]
    assert other.reason == "적어 주신 설명과 사업 내용이 겹칩니다." and "장애인" not in other.reason


def test_match_api_rejects_oversized_input(client, monkeypatch):
    """/api/citizen/match 는 인증 없이 공개돼 있다 — 항목마다 상한(설명 1,000자·아이 10명·태그 12개×20자·구군 20자)을 넘으면 422."""
    monkeypatch.setenv("MATCHING_ENGINE", "rule")
    calls = []
    monkeypatch.setattr(matching, "claude_available", lambda: calls.append(1) or False)   # LLM 경로는 밟지 않는다

    def post(**changes):
        return client.post("/api/citizen/match", json={**BODY, **changes})

    r = post(story="가" * 1001)
    assert r.status_code == 422 and "story" in r.text, r.text
    assert post(child_ages=list(range(11))).status_code == 422
    assert post(child_ages=[26]).status_code == 422 and post(child_ages=[-1]).status_code == 422
    assert post(tags=["저소득"] * 13).status_code == 422 and post(tags=["가" * 21]).status_code == 422
    assert post(gungu="구" * 21).status_code == 422
    assert not calls                                                           # 422 는 매칭 전에 끝난다


def test_match_api_accepts_the_ui_maximum(client, monkeypatch):
    monkeypatch.setenv("MATCHING_ENGINE", "rule")
    r = client.post("/api/citizen/match", json={**BODY, "story": "가" * 1000, "child_ages": list(range(10)),
                                                "tags": ["가" * 20] * 12, "gungu": "구" * 20})
    assert r.status_code == 200 and r.json()["engine"] == "rule", r.text
    r = client.post("/api/citizen/match", json=BODY)
    assert r.status_code == 200 and any(m["serv_id"] == "SAMPLE-001" for m in r.json()["matches"])


def test_rule_mode_reason_comes_from_the_situation(monkeypatch):
    monkeypatch.setenv("MATCHING_ENGINE", "rule")
    r = matching.match(Situation(gungu="서구", child_ages=[9], tags=["저소득"]))
    for m in r["matches"]:
        picked = m["reason"].split("이 사업의")[0]
        assert "다자녀" not in picked and "장애인" not in picked and "한부모" not in picked, m["reason"]
