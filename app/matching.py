"""AI 복지 매칭: 보호자의 상황 설명 → 받을 수 있는 대구 복지서비스 + 보여줘야 할 최소한의 사실.

1) 복지로 서비스 목록을 규칙으로 좁힌다(지역·생애주기·가구상황).
2) Claude가 좁혀진 후보 안에서만 고르고, 쉬운 말로 이유를 쓰고, 공개할 항목을 최소로 정한다.
Claude를 쓸 수 없으면(키 없음·네트워크 오류) 1)의 규칙 결과를 그대로 돌려준다 — 시연은 멈추지 않는다.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, Field

from . import llm_client

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
MODEL = "claude-fable-5-1"

# 지갑의 증명에서 공개할 수 있는 사실(클레임). AI는 이 목록 밖의 항목을 요구할 수 없다.
DISCLOSABLE = {
    "child_meal_eligible": "아동급식 지원 대상이다",
    "resident_of": "대구광역시에 산다",
    "district": "사는 구·군",
    "household_income_band": "가구 소득 구간",
    "single_parent_household": "한부모 가구다",
    "child_birth_year": "아이 출생연도",
}
DisclosableClaim = Literal[
    "child_meal_eligible", "resident_of", "district", "household_income_band", "single_parent_household", "child_birth_year"
]


class Situation(BaseModel):
    """보호자가 적은 상황. /api/citizen/match 는 인증 없이 공개돼 있어 항목마다 상한을 둔다(넘으면 422) —
    시민 앱 화면도 같은 상한을 쓴다(설명 1,000자 · 아이 나이 0~25세 10명까지, app/web/app/app.js)."""

    gungu: str = Field(description="거주 구·군", max_length=20)
    child_ages: List[Annotated[int, Field(ge=0, le=25)]] = Field(default_factory=list, max_length=10)
    tags: List[Annotated[str, Field(max_length=20)]] = Field(default_factory=list, max_length=12,
                                                             description="저소득, 한부모·조손, 다자녀, 장애인 등")
    story: str = Field(default="", description="보호자가 직접 쓴 상황 설명", max_length=1000)


class ServiceMatch(BaseModel):
    serv_id: str
    reason: str = Field(description="보호자가 이해할 수 있는 한두 문장")
    required_disclosures: List[DisclosableClaim] = Field(description="신청에 꼭 필요한 최소한의 사실만")
    confidence: Literal["높음", "보통", "확인 필요"]


class MatchResult(BaseModel):
    summary: str = Field(description="보호자에게 건네는 한두 문장 요약")
    matches: List[ServiceMatch]
    follow_up_questions: List[str] = Field(description="판단에 더 필요한 질문, 없으면 빈 목록")


# ── 데이터 ─────────────────────────────────────────────


def load_services() -> tuple[list, dict]:
    real = ROOT / "data" / "snapshots" / "daegu_welfare_services.json"
    sample = ROOT / "data" / "samples" / "daegu_welfare_services.sample.json"
    if real.exists():
        doc = json.loads(real.read_text(encoding="utf-8"))
        if doc.get("records"):
            return doc["records"], {**doc["source"], "sample": False}
        log.warning("복지서비스 스냅샷이 비어 있어 샘플을 씁니다: %s", real)
    doc = json.loads(sample.read_text(encoding="utf-8"))
    return doc["records"], {**doc["source"], "sample": True}


def _split(text: str) -> set:
    return {x.strip() for x in (text or "").replace("·", "·").split(",") if x.strip()}


def _life_stages(ages: List[int]) -> set:
    stages = set()
    for a in ages:
        stages.add("영유아" if a < 6 else "아동" if a < 13 else "청소년" if a < 19 else "청년")
    return stages


def prefilter(services: list, s: Situation, limit: int = 25) -> list:
    stages, tags = _life_stages(s.child_ages), set(s.tags)
    words = [w for w in s.story.replace(",", " ").split() if len(w) >= 2]
    scored = []
    for sv in services:
        if sv.get("sggNm") and sv["sggNm"] != s.gungu:
            continue  # 다른 구·군 사업
        score = 2 * len(stages & _split(sv.get("lifeNmArray", "")))
        score += 3 * len(tags & _split(sv.get("trgterIndvdlNmArray", "")))
        text = f"{sv.get('servNm', '')} {sv.get('servDgst', '')}"
        score += sum(1 for w in words if w in text)
        if score > 0:
            scored.append((score, sv))
    scored.sort(key=lambda x: -x[0])
    return [sv for _, sv in scored[:limit]]


# ── 규칙 기반 대체 ──────────────────────────────────────


def _rule_disclosures(sv: dict) -> list:
    text = f"{sv.get('servNm', '')} {sv.get('servDgst', '')}"
    need = ["resident_of"]
    if "급식" in text:
        need.insert(0, "child_meal_eligible")
    if "한부모" in text:
        need.append("single_parent_household")
    if any(k in text for k in ("생계", "소득", "저소득")) and "급식" not in text:
        need.append("household_income_band")
    if sv.get("sggNm"):
        need.append("district")
    return need


def _rule_reason(sv: dict, s: Optional[Situation]) -> str:
    """시민이 고른 것과 사업 대상이 **겹치는 것만** 적는다 — 사업의 대상 조건을 시민의 가구 상황처럼 적지 않는다."""
    tags = [t for t in (s.tags if s else []) if t in _split(sv.get("trgterIndvdlNmArray", ""))]
    stages = sorted(_life_stages(s.child_ages) & _split(sv.get("lifeNmArray", ""))) if s else []
    picked = []
    if tags:
        picked.append(f"고른 가구 상황({', '.join(tags)})")
    if stages:
        picked.append(f"아이 나이({', '.join(stages)})")
    josa = "가" if stages else "이"   # "아이 나이(…)가" · "가구 상황(…)이"
    head = f"{'과 '.join(picked)}{josa} 이 사업의 대상과 맞습니다." if picked else "적어 주신 설명과 사업 내용이 겹칩니다."
    target = ", ".join(sorted(_split(sv.get("lifeNmArray", ""))))
    return f"{head} 사업 대상: {target}." if target else head


def rule_match(candidates: list, top: int = 4, situation: Optional[Situation] = None) -> MatchResult:
    matches = [
        ServiceMatch(
            serv_id=sv["servId"],
            reason=_rule_reason(sv, situation),
            required_disclosures=_rule_disclosures(sv),
            confidence="확인 필요",
        )
        for sv in candidates[:top]
    ]
    return MatchResult(
        summary=("입력한 가구 상황과 대상이 겹치는 사업을 찾았습니다. 최종 자격은 담당 부서에서 확인합니다."
                 if matches else "입력한 상황과 겹치는 사업을 찾지 못했습니다. 가구 상황을 더 골라 보거나 설명을 적어 주세요."),
        matches=matches,
        follow_up_questions=[],
    )


# ── Claude ─────────────────────────────────────────────

SYSTEM = """당신은 대구광역시 복지 안내를 돕는 도우미입니다. 보호자의 상황을 읽고, 주어진 후보 목록 안에서만 신청해 볼 만한 서비스를 고릅니다.

지켜야 할 것:
- 후보 목록에 없는 서비스를 만들어 내지 않습니다. 지원 금액이나 선정 기준을 추측해서 적지 않습니다 — 목록에 적힌 내용만 근거로 씁니다.
- reason은 복지 용어를 모르는 보호자도 이해하도록 짧고 쉬운 말로 씁니다.
- required_disclosures는 그 서비스를 신청할 때 기관이 확인해야 하는 최소한의 사실만 고릅니다. 이 서비스의 핵심은 개인정보를 필요한 만큼만 보여주는 것이므로, 필요 없는 항목을 넣지 않습니다.
- 확실하지 않으면 confidence를 "확인 필요"로 두고, 판단에 필요한 질문을 follow_up_questions에 적습니다.
- 해당하는 서비스가 없으면 matches를 비워 두고 summary에 그렇게 말합니다."""


def claude_match(s: Situation, candidates: list) -> MatchResult:
    listing = [
        {k: sv.get(k, "") for k in ("servId", "servNm", "sggNm", "servDgst", "lifeNmArray", "trgterIndvdlNmArray", "intrsThemaNmArray", "srvPvsnNm", "aplyMtdNm", "bizChrDeptNm")}
        for sv in candidates
    ]
    prompt = (
        "<보호자_상황>\n"
        f"거주: 대구광역시 {s.gungu}\n아이 나이: {', '.join(map(str, s.child_ages)) or '입력 없음'}\n"
        f"가구 상황: {', '.join(s.tags) or '입력 없음'}\n보호자 설명: {s.story or '없음'}\n"
        "</보호자_상황>\n\n"
        f"<공개_가능한_사실>\n{json.dumps(DISCLOSABLE, ensure_ascii=False, indent=1)}\n</공개_가능한_사실>\n\n"
        f"<후보_서비스>\n{json.dumps(listing, ensure_ascii=False, indent=1)}\n</후보_서비스>"
    )
    # 키·주소·원장·예산은 공용 헬퍼가 맡는다(app/llm_client.py). DAEGU_ANTHROPIC_API_KEY 우선, 기존 ANTHROPIC_API_KEY 도 허용.
    # 앱 호출은 연구 원장(docs/ai/llm/usage_ledger.jsonl — 고정 증빙)이 아니라 앱 원장(var/, gitignore)과 앱 예산(LLM_APP_BUDGET_USD)으로 센다.
    response = llm_client.call(
        "matching",
        allow_legacy_key=True,
        client_options={"max_retries": 1, "timeout": 90.0},
        ledger=llm_client.app_ledger_path(),
        budget_usd=llm_client.app_budget_usd(),
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_format=MatchResult,
        output_config={"effort": os.environ.get("CLAUDE_EFFORT", "medium")},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError(f"Claude가 응답하지 않았습니다 (stop_reason={response.stop_reason})")
    result: MatchResult = response.parsed_output
    known = {sv["servId"] for sv in candidates}
    result.matches = [m for m in result.matches if m.serv_id in known]  # 목록 밖 항목은 버린다
    return result


# ── 진입점 ─────────────────────────────────────────────


def claude_available() -> bool:
    """프로젝트 키(DAEGU_ANTHROPIC_API_KEY, 없으면 기존 ANTHROPIC_API_KEY)가 환경 변수나 .env 에 있으면 시도한다."""
    return llm_client.api_key_available(allow_legacy=True)


def match(s: Situation) -> dict:
    services, source = load_services()
    candidates = prefilter(services, s)
    engine, note = "rule", None
    result: Optional[MatchResult] = None

    use_claude = os.environ.get("MATCHING_ENGINE", "claude") == "claude"
    if candidates and use_claude and not claude_available():
        note = "Claude 인증 정보(.env 의 DAEGU_ANTHROPIC_API_KEY)가 없어 규칙 기반으로 찾았습니다."
    elif candidates and use_claude:
        try:
            result = claude_match(s, candidates)
            engine = "claude"
        except Exception as exc:  # 키 없음, 예산 상한, 네트워크, 거부 — 규칙 기반으로 계속 진행
            import anthropic

            if isinstance(exc, llm_client.BudgetExceeded):
                note = "앱 LLM 예산 상한(LLM_APP_BUDGET_USD)에 닿아 규칙 기반으로 찾았습니다."
            elif isinstance(exc, (anthropic.AuthenticationError, llm_client.MissingAPIKey)) or "api_key" in str(exc).lower() or "auth" in str(exc).lower():
                note = "Claude 인증 정보가 없어 규칙 기반으로 찾았습니다."
            else:
                note = f"Claude 호출에 실패해 규칙 기반으로 찾았습니다: {type(exc).__name__}"
            log.warning("claude matching fallback: %s", llm_client.redact(exc))

    if result is None:
        result = rule_match(candidates, situation=s)

    by_id = {sv["servId"]: sv for sv in candidates}
    return {
        "engine": engine,
        "model": MODEL if engine == "claude" else None,
        "note": note,
        "data_source": source,
        "candidates_considered": len(candidates),
        "summary": result.summary,
        "follow_up_questions": result.follow_up_questions,
        "matches": [
            {
                **m.model_dump(),
                "service": by_id[m.serv_id],
                "disclosure_labels": [DISCLOSABLE[c] for c in m.required_disclosures],
            }
            for m in result.matches
        ],
    }
