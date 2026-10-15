"""관리자 API `/api/admin` (APP_SPLIT 5.5). 모든 경로(로그인 제외)에 역할 검사를 경로 데코레이터로 단다(5.6).

| 경로 | issuer | operator | city | auditor |
|---|---|---|---|---|
| GET /me, DELETE /session | ✓ | ✓ | ✓ | ✓ |
| /issuer/* | ✓ | | | |
| /operator/* | | ✓ | | |
| /city/* | | | ✓ | |
| GET /budget | | ✓ | ✓ | ✓ |
| GET /audit/* | | | | ✓ |

감사 역할은 로그인·로그아웃 말고 어떤 POST 도 할 수 없다(감사 경로는 모두 GET). 조치를 부르는 경로는 세션의
담당자 이름을 서비스에 넘기고, 서비스가 사유·확인 항목과 함께 관리 조치 기록을 남긴다.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, Field

from ..services import codes, enrollment, issuance, oversight, payments, public_demo, sessions
from . import deps

router = APIRouter(prefix="/api/admin")

ALL = [Depends(deps.ANY_ADMIN)]
ISSUER = [Depends(deps.admin_role("issuer"))]
OPERATOR = [Depends(deps.admin_role("operator"))]
CITY = [Depends(deps.admin_role("city"))]
AUDITOR = [Depends(deps.admin_role("auditor"))]
BUDGET = [Depends(deps.admin_role("operator", "city", "auditor"))]

# 경로·쿼리·본문 칸의 검사 규칙. FastAPI 는 기본값 객체에 별칭을 적어 두므로 칸마다 새로 만든다(한 객체를 나눠 쓰면
# 두 번째 칸이 첫 번째 칸의 이름으로 읽힌다).


def _thumbprint():
    return Path(pattern=r"^0x[0-9a-fA-F]{64}$")


def _shop_id():
    return Path(min_length=1, max_length=80)


def _kid():
    return Path(min_length=1, max_length=80)


def _block():
    return Query(None, ge=0)


def _note():
    return Field(default="", max_length=500)


def _staff(request: Request) -> str:
    return deps.admin(request)["staff_name"]


# 세션 --------------------------------------------------------------


class AdminSessionBody(BaseModel):
    role: str = Field(max_length=20)
    password: str = Field(max_length=200)
    staff_name: str = Field(max_length=100)   # 2–20자 검사는 sessions.clean_staff_name(422)


@router.post("/session")
def login(request: Request, response: Response, body: AdminSessionBody):
    world = deps.get_world(request)
    out = sessions.create_admin(world, body.role, body.password, body.staff_name, deps.client_key(request))
    old = request.cookies.get(deps.COOKIES["admin"][0])
    if old:
        sessions.delete(world, "admin", old)   # 한 브라우저에 관리자 세션 하나(역할을 바꾸려면 다시 로그인 — 결정 기록 D22)
    deps.set_session_cookie(response, request, "admin", out.pop("token"), sessions.ADMIN_TTL)
    return out


@router.delete("/session", dependencies=ALL)
def logout(request: Request, response: Response):
    out = sessions.delete(deps.get_world(request), "admin", deps.admin(request)["token"])
    deps.clear_session_cookie(response, request, "admin")
    return out


@router.get("/me", dependencies=ALL)
def me(request: Request):
    world = deps.get_world(request)
    sess = deps.admin(request)
    out = sessions.admin_view(world, sess)
    out.update({"program": {"name": world.settings.program_name, "ended": world.now() > world.valid_until},
                "world_id": world.store.world_id, "todo": oversight.todo(world, sess["role"]),
                "public_demo": bool(world.settings.public_demo)})   # 공개 시연 서버 — 대구시 첫 화면의 [시연 초기화]
    if world.settings.public_demo:   # 모두에게 영향을 주는 조치의 확인창이 자동 복구 시간을 알린다
        with world.lock:
            out["public_demo_status"] = public_demo.status(world)
    return out


# 서구청 (issuer) -----------------------------------------------------


class IdentityCheck(BaseModel):
    method: str = Field(min_length=1, max_length=20)     # 전화 / 방문 / 기타(직접 입력)
    detail: str = Field(default="", max_length=200)


class ApproveBody(BaseModel):
    identity_check: Optional[IdentityCheck] = None
    override_note: Optional[str] = Field(default=None, max_length=500)


class StopPreviousBody(BaseModel):
    identity_check: Optional[IdentityCheck] = None       # 없으면 서비스가 422 IDENTITY_CHECK_REQUIRED
    public_reason: Optional[str] = Field(default=None, max_length=200)
    internal_note: Optional[str] = Field(default=None, max_length=500)   # 불리한 결정이라 내부 메모를 따로 받는다(3.3)


class RejectBody(BaseModel):
    public_reason: str = Field(default="", max_length=200)   # 5자 미만이면 서비스가 422 NOTE_REQUIRED
    internal_note: Optional[str] = Field(default=None, max_length=500)


class RevokeBody(BaseModel):
    category: Literal["eligibility", "technical"]
    public_reason: str = Field(default="", max_length=200)
    internal_note: Optional[str] = Field(default=None, max_length=500)
    unlisted: bool = False


class RotateBody(BaseModel):
    compromised: bool = False
    note: str = _note()
    confirm_public: bool = False   # 공개 시연 서버의 유출 대응 교체 — 모든 방문자의 증명이 멈춘다


class NoteBody(BaseModel):
    note: str = _note()
    confirm_public: bool = False   # 공개 시연 서버의 과거 키 폐기 · 발급기관 정지 — 모든 방문자에게 영향


def _identity(check: Optional[IdentityCheck]) -> Optional[dict]:
    return check.model_dump() if check is not None else None


@router.get("/issuer/requests", dependencies=ISSUER)
def issuer_requests(request: Request, status: Optional[str] = Query(None, max_length=20)):
    return issuance.list_requests(deps.get_world(request), status)


@router.get("/issuer/requests/{request_id}", dependencies=ISSUER)
def issuer_request_detail(request: Request, request_id: str = Path(max_length=40)):
    return issuance.request_detail(deps.get_world(request), request_id)


@router.post("/issuer/requests/{request_id}/approve", dependencies=ISSUER)
def issuer_approve(request: Request, body: ApproveBody, request_id: str = Path(max_length=40)):
    return issuance.approve(deps.get_world(request), request_id, _staff(request),
                            identity_check=_identity(body.identity_check), override_note=body.override_note)


@router.post("/issuer/requests/{request_id}/stop-previous", dependencies=ISSUER)
def issuer_stop_previous(request: Request, body: StopPreviousBody, request_id: str = Path(max_length=40)):
    return issuance.stop_previous(deps.get_world(request), request_id, _staff(request), _identity(body.identity_check),
                                  public_reason=body.public_reason, internal_note=body.internal_note)


@router.post("/issuer/requests/{request_id}/reject", dependencies=ISSUER)
def issuer_reject(request: Request, body: RejectBody, request_id: str = Path(max_length=40)):
    return issuance.reject(deps.get_world(request), request_id, _staff(request), body.public_reason, body.internal_note)


@router.get("/issuer/ledger", dependencies=ISSUER)
def issuer_ledger(request: Request, status: Optional[str] = Query(None, max_length=20), q: str = Query("", max_length=40)):
    return issuance.ledger(deps.get_world(request), status, q)


@router.post("/issuer/ledger/{idx}/revoke", dependencies=ISSUER)
def issuer_revoke(request: Request, body: RevokeBody, idx: int = Path(ge=0, lt=2**256)):
    return issuance.revoke(deps.get_world(request), idx, _staff(request), body.category, body.public_reason,
                           body.internal_note, body.unlisted)


@router.get("/issuer/keys", dependencies=ISSUER)
def issuer_keys(request: Request):
    return issuance.keys(deps.get_world(request))


@router.post("/issuer/keys/rotate", dependencies=ISSUER)
def issuer_rotate(request: Request, body: RotateBody):
    return issuance.rotate(deps.get_world(request), _staff(request), body.compromised, body.note, body.confirm_public)


@router.post("/issuer/keys/{thumbprint}/retire", dependencies=ISSUER)
def issuer_retire(request: Request, body: NoteBody, thumbprint: str = _thumbprint()):
    return issuance.retire(deps.get_world(request), _staff(request), thumbprint, body.note, body.confirm_public)


# iM뱅크 (operator) ---------------------------------------------------


class SuspendBody(BaseModel):
    public_reason: str = Field(default="", max_length=200)   # 단말에 보일 사유
    note: str = _note()                                         # 내부 메모(필수 — 서비스가 NOTE_REQUIRED)
    checked: List[str] = Field(default_factory=list, max_length=10)
    level_seen: Optional[str] = Field(default=None, max_length=20)
    confirm_public: bool = False   # 공개 시연 서버에서 방문자가 결제하는 가게를 정지할 때


class SettleItem(BaseModel):
    shop_id: str = Field(min_length=1, max_length=80)
    expected_amount: int = Field(ge=0, lt=2**256)


class SettleBody(BaseModel):
    items: List[SettleItem] = Field(min_length=1, max_length=300)


@router.get("/operator/applications", dependencies=OPERATOR)
def operator_applications(request: Request, result: Optional[str] = Query(None, max_length=20)):
    return enrollment.applications(deps.get_world(request), result)


@router.get("/operator/grants", dependencies=OPERATOR)
def operator_grants(request: Request):
    return enrollment.grants(deps.get_world(request))


@router.get("/operator/merchants", dependencies=OPERATOR)
def operator_merchants(request: Request, q: str = Query("", max_length=50), status: Optional[str] = Query(None, max_length=20),
                       limit: int = Query(50, ge=1, le=500)):
    return oversight.merchants(deps.get_world(request), q, status, limit)


@router.post("/operator/fraud/scan", dependencies=OPERATOR)
def operator_scan(request: Request):
    return oversight.scan(deps.get_world(request), _staff(request))


@router.get("/operator/fraud/queue", dependencies=OPERATOR)
def operator_queue(request: Request):
    return oversight.queue(deps.get_world(request))


@router.get("/operator/merchants/{shop_id}/payments", dependencies=OPERATOR)
def operator_merchant_payments(request: Request, shop_id: str = _shop_id(), days: int = Query(30, ge=1, le=90)):
    # 이 조회를 (관리자 세션, 가맹점)마다 기록한다 — 정지의 전제(결정 기록 D19). viewer 는 이 로그인의 세션 토큰
    return oversight.merchant_payments(deps.get_world(request), shop_id, days, deps.admin(request)["token"])


@router.post("/operator/merchants/{shop_id}/suspend", dependencies=OPERATOR)
def operator_suspend(request: Request, body: SuspendBody, shop_id: str = _shop_id()):
    return oversight.suspend(deps.get_world(request), shop_id, _staff(request), deps.admin(request)["token"],
                             body.model_dump())


@router.post("/operator/merchants/{shop_id}/appeal-received", dependencies=OPERATOR)
def operator_appeal_received(request: Request, body: NoteBody, shop_id: str = _shop_id()):
    return oversight.appeal_received(deps.get_world(request), shop_id, _staff(request), body.model_dump())


@router.post("/operator/merchants/{shop_id}/uphold", dependencies=OPERATOR)
def operator_uphold(request: Request, body: NoteBody, shop_id: str = _shop_id()):
    return oversight.uphold(deps.get_world(request), shop_id, _staff(request), body.model_dump())


@router.post("/operator/merchants/{shop_id}/restore", dependencies=OPERATOR)
def operator_restore(request: Request, body: NoteBody, shop_id: str = _shop_id()):
    return oversight.restore(deps.get_world(request), shop_id, _staff(request), body.model_dump())


@router.post("/operator/merchants/{shop_id}/dismiss", dependencies=OPERATOR)
def operator_dismiss(request: Request, body: NoteBody, shop_id: str = _shop_id()):
    return oversight.dismiss(deps.get_world(request), shop_id, _staff(request), body.model_dump())


@router.get("/operator/merchants/{shop_id}/decisions", dependencies=OPERATOR)
def operator_merchant_decisions(request: Request, shop_id: str = _shop_id()):
    # 검토 상세의 "결정 이력" 탭 — 해제해도 정지 근거(이유·확인 항목·열람 시각)가 지워지지 않는다(A7)
    return oversight.decisions(deps.get_world(request), shop_id)


@router.get("/operator/settlements", dependencies=OPERATOR)
def operator_settlements(request: Request):
    return payments.settlements_view(deps.get_world(request))


@router.post("/operator/settlements", dependencies=OPERATOR)
def operator_settle(request: Request, body: SettleBody):
    return payments.settle_batch(deps.get_world(request), [i.model_dump() for i in body.items], _staff(request))


@router.get("/operator/program", dependencies=OPERATOR)
def operator_program(request: Request):
    return oversight.program(deps.get_world(request))


class AdvanceBody(BaseModel):
    confirm_public: bool = False   # 공개 시연 서버에서만 필요 — 모든 방문자의 화면이 사업 종료 상태가 된다


@router.post("/operator/program/advance-to-end", dependencies=OPERATOR)
def operator_advance(request: Request, body: Optional[AdvanceBody] = None):
    return oversight.advance(deps.get_world(request), _staff(request), bool(body and body.confirm_public))


@router.post("/operator/program/burn", dependencies=OPERATOR)
def operator_burn(request: Request):
    return oversight.burn(deps.get_world(request), _staff(request))


# 대구시 (city) --------------------------------------------------------

@router.get("/city/issuers", dependencies=CITY)
def city_issuers(request: Request):
    return oversight.issuers(deps.get_world(request))


@router.post("/city/issuers/{kid}/suspend", dependencies=CITY)
def city_issuer_suspend(request: Request, body: NoteBody, kid: str = _kid()):
    return oversight.set_issuer_active(deps.get_world(request), kid, False, _staff(request), body.note, body.confirm_public)


@router.post("/city/issuers/{kid}/resume", dependencies=CITY)
def city_issuer_resume(request: Request, body: NoteBody, kid: str = _kid()):
    return oversight.set_issuer_active(deps.get_world(request), kid, True, _staff(request), body.note)


class DemoResetBody(BaseModel):
    confirm: bool = False


@router.post("/city/demo-reset", dependencies=CITY)
def city_demo_reset(request: Request, body: DemoResetBody):
    """공개 시연 서버만: 시연 세계를 처음 상태로(모든 방문자의 세션·신청·지급이 지워진다). 누른 담당자의 로그인은 잇는다."""
    world = deps.get_world(request)
    if not world.settings.public_demo:
        raise codes.error("NOT_PUBLIC_DEMO")
    if not body.confirm:
        raise codes.error("PUBLIC_CONFIRM_REQUIRED")
    sess = deps.admin(request)
    return public_demo.reset(world, "대구시 담당자가 시연 초기화", role="city", staff=sess["staff_name"], keep_admin=sess)


# 공용 — 예산 (operator · city · auditor) ------------------------------------


@router.get("/budget", dependencies=BUDGET)
def budget(request: Request):
    return oversight.budget(deps.get_world(request))


# 감사 (auditor) — 읽기 전용 ----------------------------------------------

@router.get("/audit/exceptions", dependencies=AUDITOR)
def audit_exceptions(request: Request):
    return oversight.audit_exceptions(deps.get_world(request))


@router.get("/audit/grants", dependencies=AUDITOR)
def audit_grants(request: Request, kind: Optional[Literal["Granted", "Rebound"]] = None,
                 address: Optional[str] = Query(None, max_length=42), from_block: Optional[int] = _block(),
                 to_block: Optional[int] = _block()):
    filters = {"kind": kind, "address": deps.checksum_address(address, "address") if address else None,
               "from_block": from_block, "to_block": to_block}
    return oversight.audit_grants(deps.get_world(request), filters)


@router.get("/audit/grants/{tx}", dependencies=AUDITOR)
def audit_grant_detail(request: Request, tx: str = Path(pattern=r"^0x[0-9a-fA-F]{64}$")):
    return oversight.audit_grant_detail(deps.get_world(request), tx)


@router.get("/audit/events", dependencies=AUDITOR)
def audit_events(request: Request, event: Optional[str] = Query(None, max_length=40), address: Optional[str] = Query(None, max_length=42),
                 from_block: Optional[int] = _block(), to_block: Optional[int] = _block()):
    filters = {"event": event, "address": deps.checksum_address(address, "address") if address else None,
               "from_block": from_block, "to_block": to_block}
    return oversight.audit_events(deps.get_world(request), filters)


@router.get("/audit/actions", dependencies=AUDITOR)
def audit_actions(request: Request, role: Optional[Literal["issuer", "operator", "city", "demo"]] = None,
                  action: Optional[str] = Query(None, max_length=60)):
    return oversight.audit_actions(deps.get_world(request), {"role": role, "action": action})
