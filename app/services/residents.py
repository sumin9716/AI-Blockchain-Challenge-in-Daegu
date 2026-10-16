"""데모 주민 4명과 모의 판정(설계 2장 표) — 모의 본인확인의 대상이자 서구청 판정의 원천.

실서비스에서는 본인확인 결과(CI 등)와 사회보장정보시스템의 판정이 이 자리에 들어온다. 여기 값은 모두 데모다.
가구 식별자(subject)는 /demo 내장 지갑 가구(app.world.DEMO_SUBJECT)와 겹치지 않게 따로 둔다 — 겹치면 같은 가명 번호가
나와 /demo 와 시민 앱이 서로의 지급을 건드린다.

서구청이 자격 사유로 증명을 폐기하면 그 주민의 판정이 "대상 아님 — 폐기 사유(…)"로 바뀐다(mark_ineligible).
이 표시는 메모리라 서버를 다시 켜거나 World.reset() 하면 처음 값으로 돌아간다(설계 L18).

공개 시연(PUBLIC_DEMO, services/public_demo.py)에서는 방문자 여럿이 같은 데모 주민을 고른다. 한 사람의 대기 신청·지급이
다른 사람을 막지 않게, 주민마다 같은 판정의 가구를 POOL_SIZE 개 더 두고(R-101-001 … R-101-500, 가구 식별자도 따로)
카드를 고른 방문자에게 아직 아무도 쓰지 않은 가구를 배정한다(assign). 번호를 직접 넣으면 그 가구로 이어 간다.
가구가 다 차면 이미 쓴 가구를 겹쳐 주지 않고 409 POOL_EXHAUSTED 로 알린다(대구시 담당자의 [시연 초기화]로 비운다).
"""
from __future__ import annotations

import copy
import re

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

POOL_SIZE = 500                                  # 공개 시연에서 데모 주민 한 명당 더 두는 가구 수(가상 가구라 비용이 거의 없다)
POOL_IDLE_SECONDS = 10 * 60                      # 신청 없이 이만큼 지난 창구 세션의 가구는, 빈 가구가 없을 때 다시 배정한다
_POOL_ID = re.compile(r"^(R-\d{3})-(\d{3})$")    # R-101-007 — 데모 주민 R-101 의 7번 가구


def reset() -> None:
    _INELIGIBLE.clear()


def list_demo() -> dict:
    """GET /api/citizen/residents — 모의 본인확인 대상(시연 전용)."""
    return {"demo": True, "notice": NOTICE,
            "items": [{"resident_id": r["resident_id"], "display_name": r["display_name"], "district": r["district"],
                       "hint": r["hint"]} for r in RESIDENTS.values()]}


def _pooled(base: dict, n: int) -> dict:
    """데모 주민 base 의 n번 가구 — 판정·증명 항목은 같고, 번호·화면 이름·가구 식별자만 다르다."""
    r = copy.deepcopy(base)
    r["persona"] = base["resident_id"]
    r["resident_id"] = pool_id(base["resident_id"], n)
    r["display_name"] = base["display_name"].replace("(데모)", f"(데모 {n:03d})")
    r["subject"] = f"{base['subject']}-{n:03d}"
    return r


def pool_id(persona_id: str, n: int) -> str:
    return f"{persona_id}-{n:03d}"


def get(resident_id: str) -> dict:
    """주민 기록 사본(공개 시연의 번호 붙은 가구 포함). 없으면 404 UNKNOWN_RESIDENT."""
    rid = str(resident_id or "")
    r = RESIDENTS.get(rid)
    if r is not None:
        return copy.deepcopy(r)
    m = _POOL_ID.match(rid)
    if m and m.group(1) in RESIDENTS and 1 <= int(m.group(2)) <= POOL_SIZE:
        return _pooled(RESIDENTS[m.group(1)], int(m.group(2)))
    from . import codes

    raise codes.error("UNKNOWN_RESIDENT", "데모 주민 목록에 없는 번호입니다.")


def persona_of(resident_id: str) -> str:
    """번호 붙은 가구(R-101-007)면 데모 주민 번호(R-101), 아니면 그대로."""
    m = _POOL_ID.match(str(resident_id or ""))
    return m.group(1) if m else str(resident_id or "")


def assign(world, persona_id: str, keep: str = "") -> str:
    """공개 시연: 데모 주민 카드를 고른 방문자에게 줄 가구 번호(world.lock 안에서 부른다).

    keep(이 방문자의 지금 창구 세션 가구)이 같은 주민의 가구면 그대로 둔다 — 같은 카드를 다시 눌러도 하던 일을 잇는다.
    아니면 아무도 쓰지 않은 가구(창구 세션·신청·발급 기록·폐기 판정이 없음) 중 가장 앞 번호. 그런 가구가 없으면
    신청 없이 POOL_IDLE_SECONDS 넘게 세션만 잡혀 있는 가구를 다시 쓴다(그 오래된 세션은 끊는다 — 주인은 본인 확인을 다시
    하면 새 가구를 받는다). 그것도 없으면 이미 쓴 가구를 겹쳐 주지 않고 409 POOL_EXHAUSTED.
    """
    from . import clock, codes

    get(persona_id)   # 모르는 주민이면 404
    if keep and persona_of(keep) == persona_id and keep != persona_id:
        return keep
    with world.lock:
        st = world.store
        st.sweep()
        now = clock.wall()
        sessions_of: dict = {}
        for token, v in st.citizen_sessions.items():
            sessions_of.setdefault(v["resident_id"], []).append(token)
        requested = {q["resident_id"] for q in st.requests.values()}
        issued = {e.get("subject") for e in world.issuer.ledger.values()}
        base_subject = RESIDENTS[persona_id]["subject"]

        def touched(n: int, rid: str) -> bool:   # 신청·발급·폐기 판정이 남은 가구는 다시 주지 않는다
            return rid in requested or rid in _INELIGIBLE or f"{base_subject}-{n:03d}" in issued

        idle = None
        for n in range(1, POOL_SIZE + 1):
            rid = pool_id(persona_id, n)
            if touched(n, rid):
                continue
            tokens = sessions_of.get(rid)
            if not tokens:
                return rid
            if idle is None and all(now - int(st.citizen_sessions[t]["created_at"]) >= POOL_IDLE_SECONDS for t in tokens):
                idle = (rid, tokens)
        if idle is not None:
            rid, tokens = idle
            for t in tokens:
                st.citizen_sessions.pop(t, None)
            return rid
        raise codes.error("POOL_EXHAUSTED")


def public(resident_id: str) -> dict:
    """시민 화면용 짧은 모양 {resident_id, display_name, district, persona}. persona 는 고른 데모 주민 카드의 번호다."""
    r = get(resident_id)
    return {"resident_id": r["resident_id"], "display_name": r["display_name"], "district": r["district"],
            "persona": r.get("persona", r["resident_id"])}


def claims(resident_id: str) -> dict:
    """증명에 담을 항목(10가지). 가명 번호 자리는 비어 있고 발급 때 채운다."""
    return get(resident_id)["claims"]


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


def mark_ineligible(resident_id: str, reason: str) -> bool:
    """자격 사유 폐기 뒤 판정을 "대상 아님 — 폐기 사유"로 바꾼다. 바꿨으면 True.

    키는 대장에 적힌 가구 번호 그대로다 — 공개 시연의 번호 붙은 가구(R-101-007)면 그 가구만 뒤집히고, 같은 데모 주민의
    다른 가구(R-101-008)와 카드 자체(R-101)는 그대로다(assessment 가 같은 키로 찾고, assign 이 이 가구를 다시 주지 않는다).
    비공개 모드에서는 persona_of(x) == x 라 예전과 같다. 알 수 없는 주민(대장 밖 번호)은 조용히 넘어가고 False.
    """
    rid = str(resident_id or "")
    if persona_of(rid) in RESIDENTS:
        _INELIGIBLE[rid] = str(reason or "자격 상실")
        return True
    return False
