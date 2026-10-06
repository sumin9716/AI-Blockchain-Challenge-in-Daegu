from types import SimpleNamespace

from app import matching
from app.matching import MatchResult, ServiceMatch, Situation

SITUATION = Situation(gungu="서구", child_ages=[9, 12], tags=["저소득", "한부모·조손"], story="아이들이 점심을 거릅니다")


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
            return SimpleNamespace(stop_reason="end_turn", parsed_output=MatchResult(
                summary="요약",
                matches=[
                    ServiceMatch(serv_id="SAMPLE-001", reason="아이 점심", required_disclosures=["child_meal_eligible", "resident_of"], confidence="높음"),
                    ServiceMatch(serv_id="MADE-UP-999", reason="지어낸 서비스", required_disclosures=["resident_of"], confidence="보통"),
                ],
                follow_up_questions=[],
            ))

    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", lambda **_: SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages())))
    monkeypatch.setattr(matching, "claude_available", lambda: True)
    monkeypatch.setenv("MATCHING_ENGINE", "claude")

    r = matching.match(SITUATION)
    assert r["engine"] == "claude"
    assert [m["serv_id"] for m in r["matches"]] == ["SAMPLE-001"]  # 후보 밖 서비스는 버린다
    assert captured["model"] == "claude-opus-5"
    assert captured["output_format"] is MatchResult
    assert captured["fallbacks"] == "default"


def test_claude_failure_falls_back_to_rules(monkeypatch):
    import anthropic

    def boom(**_):
        raise RuntimeError("network down")

    monkeypatch.setattr(anthropic, "Anthropic", boom)
    monkeypatch.setattr(matching, "claude_available", lambda: True)
    monkeypatch.setenv("MATCHING_ENGINE", "claude")
    r = matching.match(SITUATION)
    assert r["engine"] == "rule" and "실패" in r["note"]


def test_rule_reason_names_only_what_the_citizen_picked():
    """규칙 기반 이유는 시민이 고른 가구 상황과 사업 대상이 겹치는 것만 적는다 — 고르지 않은 다자녀·장애인을 내 가구 상황처럼 쓰지 않는다."""
    s = Situation(gungu="서구", child_ages=[9], tags=["저소득", "한부모·조손"])
    sv = {"servId": "X", "trgterIndvdlNmArray": "다자녀,한부모·조손", "lifeNmArray": "아동,청소년"}
    reason = matching.rule_match([sv], situation=s).matches[0].reason
    assert reason == "고른 가구 상황(한부모·조손)과 아이 나이(아동)가 이 사업의 대상과 맞습니다. 사업 대상: 아동, 청소년."
    assert "다자녀" not in reason
    other = matching.rule_match([{"servId": "Y", "trgterIndvdlNmArray": "장애인", "lifeNmArray": ""}], situation=s).matches[0]
    assert other.reason == "적어 주신 설명과 사업 내용이 겹칩니다." and "장애인" not in other.reason


def test_rule_mode_reason_comes_from_the_situation(monkeypatch):
    monkeypatch.setenv("MATCHING_ENGINE", "rule")
    r = matching.match(Situation(gungu="서구", child_ages=[9], tags=["저소득"]))
    for m in r["matches"]:
        picked = m["reason"].split("이 사업의")[0]
        assert "다자녀" not in picked and "장애인" not in picked and "한부모" not in picked, m["reason"]
