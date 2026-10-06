"""데모 주민 4명과 모의 판정(설계 2장 표) — 모의 본인확인의 대상이자 서구청 판정의 원천.

실서비스에서는 본인확인 결과(CI 등)와 사회보장정보시스템의 판정이 이 자리에 들어온다. 여기 값은 모두 데모다.
가구 식별자(subject)는 /demo 내장 지갑 가구(app.world.DEMO_SUBJECT)와 겹치지 않게 따로 둔다 — 겹치면 같은 가명 번호가
나와 /demo 와 시민 앱이 서로의 지급을 건드린다.

서구청이 자격 사유로 증명을 폐기하면 그 주민의 판정이 "대상 아님 — 폐기 사유(…)"로 바뀐다(mark_ineligible).
이 표시는 메모리라 서버를 다시 켜거나 World.reset() 하면 처음 값으로 돌아간다(설계 L18).
"""
from __future__ import annotations

import copy
from typing import Optional

NOTICE = "시연용 모의 본인확인입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증으로 확인합니다."
SOURCE = "모의 판정 (실서비스: 사회보장정보시스템)"

# 증명 항목은 화면에 보이는 순서 그대로 둔다. program_pseudonym 은 발급 때 사업 회차로 채운다(World.issue_credential).
RESIDENTS = {
    "R-101": {
        "resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구", "subject": "household-app-0101",
        "hint": "아이 1명 · 한부모 가구", "household": "한부모 · 아동 1명", "income_band": "소득 하위 구간 (데모 값)",
        "eligible": True, "children": 1, "reasons": [],
        "claims": {"guardian_name": "박서연 (데모)", "child_name": "박하린 (데모)", "child_birth_year": 2016,
                   "district": "서구", "resident_of": "대구광역시", "household_income_band": "소득 하위 구간 (데모 값)",
                   "single_parent_household": True, "child_meal_eligible": True, "program_pseudonym": None,
                   "eligible_children": 1},
    },
    "R-102": {
        "resident_id": "R-102", "display_name": "이도윤 (데모)", "district": "서구", "subject": "household-app-0102",
        "hint": "아이 3명 · 다자녀 가구", "household": "다자녀 · 아동 3명", "income_band": "소득 하위 구간 (데모 값)",
        "eligible": True, "children": 3, "reasons": [],
        "claims": {"guardian_name": "이도윤 (데모)", "child_name": "이서준 외 2명 (데모)", "child_birth_year": 2015,
                   "district": "서구", "resident_of": "대구광역시", "household_income_band": "소득 하위 구간 (데모 값)",
                   "single_parent_household": False, "child_meal_eligible": True, "program_pseudonym": None,
                   "eligible_children": 3},
    },
    "R-103": {
        "resident_id": "R-103", "display_name": "정민준 (데모)", "district": "서구", "subject": "household-app-0103",
        "hint": "아이 1명 · 소득 기준 초과", "household": "아동 1명", "income_band": "소득 기준 초과 (데모 값)",
        "eligible": False, "children": 1, "reasons": ["소득 기준 초과"],
        "claims": {"guardian_name": "정민준 (데모)", "child_name": "정지우 (데모)", "child_birth_year": 2017,
                   "district": "서구", "resident_of": "대구광역시", "household_income_band": "소득 기준 초과 (데모 값)",
                   "single_parent_household": False, "child_meal_eligible": False, "program_pseudonym": None,
                   "eligible_children": 1},
    },
    "R-104": {
        "resident_id": "R-104", "display_name": "최지아 (데모)", "district": "수성구", "subject": "household-app-0104",
        "hint": "아이 2명 · 저소득 가구", "household": "아동 2명", "income_band": "소득 하위 구간 (데모 값)",
        "eligible": False, "children": 2, "reasons": ["서구청 관할 아님"],
        "claims": {"guardian_name": "최지아 (데모)", "child_name": "최유나 외 1명 (데모)", "child_birth_year": 2014,
                   "district": "수성구", "resident_of": "대구광역시", "household_income_band": "소득 하위 구간 (데모 값)",
                   "single_parent_household": False, "child_meal_eligible": True, "program_pseudonym": None,
                   "eligible_children": 2},
    },
}

_INELIGIBLE: dict = {}   # resident_id → 대상자에게 알린 폐기 사유 (자격 사유 폐기 뒤 판정)


def reset() -> None:
    _INELIGIBLE.clear()


def list_demo() -> dict:
    """GET /api/citizen/residents — 모의 본인확인 대상(시연 전용)."""
    return {"demo": True, "notice": NOTICE,
            "items": [{"resident_id": r["resident_id"], "display_name": r["display_name"], "district": r["district"],
                       "hint": r["hint"]} for r in RESIDENTS.values()]}


def get(resident_id: str) -> dict:
    """주민 기록 사본. 없으면 404 UNKNOWN_RESIDENT."""
    r = RESIDENTS.get(str(resident_id or ""))
    if r is None:
        from . import codes

        raise codes.error("UNKNOWN_RESIDENT", "데모 주민 목록에 없는 번호입니다.")
    return copy.deepcopy(r)


def public(resident_id: str) -> dict:
    """시민 화면용 짧은 모양 {resident_id, display_name, district}."""
    r = get(resident_id)
    return {"resident_id": r["resident_id"], "display_name": r["display_name"], "district": r["district"]}


def claims(resident_id: str) -> dict:
    """증명에 담을 항목(10가지). 가명 번호 자리는 비어 있고 발급 때 채운다."""
    return get(resident_id)["claims"]


def for_subject(subject: str) -> Optional[str]:
    """가구 식별자 → 주민 번호(/demo 가구면 None)."""
    return next((r["resident_id"] for r in RESIDENTS.values() if r["subject"] == subject), None)


def assessment(resident_id: str) -> dict:
    """모의 판정 {eligible, children, reasons, source, after_revoke}.

    after_revoke=True 는 "대상 아님 — 폐기 사유" — 처음 판정은 대상이었지만 서구청이 자격 사유로 폐기했다.
    이때만 담당자가 소명 자료를 보고 판정과 다르게 승인할 수 있다(issuer.approve_after_revoke).
    """
    r = get(resident_id)
    if resident_id in _INELIGIBLE:
        return {"eligible": False, "children": r["children"], "reasons": [f"폐기 사유: {_INELIGIBLE[resident_id]}"],
                "source": SOURCE, "after_revoke": True}
    return {"eligible": bool(r["eligible"]), "children": r["children"], "reasons": list(r["reasons"]),
            "source": SOURCE, "after_revoke": False}


def mark_ineligible(resident_id: str, reason: str) -> None:
    """자격 사유 폐기 뒤 판정을 "대상 아님 — 폐기 사유"로 바꾼다. 알 수 없는 주민은 조용히 넘어간다(대장 밖 번호)."""
    if resident_id in RESIDENTS:
        _INELIGIBLE[resident_id] = str(reason or "자격 상실")
