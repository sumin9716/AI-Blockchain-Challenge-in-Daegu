"""시민 API `/api/citizen` (APP_SPLIT 5.3).

- 공개(세션 없음): 사업 정보 · 지원 찾기 · 데모 주민 목록 · 쓸 수 있는 곳 · 증명 상태 · 지갑 조회.
- 구청 창구 `/office/*`: 모의 본인확인 세션(쿠키 dg_citizen, Path=/api/citizen/office)이 필요하다.
  세션만으로는 증명을 받지 못한다 — 신청·받기에는 보유자 키로 서명한 키 소유 증명이 따라간다(서비스가 확인).
- iM뱅크 창구(지원 신청)·결제: 세션이 없다. 주소가 든 요청 번호 + 보유자 서명 + 결제 키 서명으로 증명한다.
  시민 세션 쿠키는 경로가 달라 이 요청에 실리지 않고, 서비스 함수 서명에도 세션이 없다.

이 층은 HTTP 모양(경로·입력 검사·상태 코드·쿠키)만 맡고 업무는 app/services 의 4.7 함수가 한다.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, Field

from .. import matching
from ..services import sessions
from . import deps
from .stubs import service

router = APIRouter(prefix="/api/citizen")
OFFICE = [Depends(deps.citizen_session)]


# 공개 --------------------------------------------------------------


@router.get("/program")
def program(request: Request):
    return service("enrollment", "program_view")(deps.get_world(request))


@router.post("/match")
def match(body: matching.Situation):
    return matching.match(body)


RESIDENTS_NOTICE = "시연용 모의 본인확인입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증으로 확인합니다."


@router.get("/residents")
def residents():
    out = service("residents", "list_demo")()
    if isinstance(out, list):   # 주민 목록만 돌려주는 구현이면 5.3 의 모양으로 감싼다
        out = {"demo": True, "notice": RESIDENTS_NOTICE, "items": out}
    return out


@router.get("/merchants")
def merchants(request: Request, q: str = Query("", max_length=50), type: Optional[str] = Query(None, max_length=30),
              limit: int = Query(20, ge=1, le=100)):
    return service("payments", "search_merchants")(deps.get_world(request), q, type, limit)


@router.get("/credential-status")
def credential_status(request: Request, kid: str = Query(..., min_length=1, max_length=120), idx: int = Query(..., ge=0, lt=2**256)):
    return service("issuance", "credential_status")(deps.get_world(request), kid, idx)


@router.get("/wallet/{address}")
def wallet(request: Request, address: str):
    return service("enrollment", "wallet_view")(deps.get_world(request), deps.checksum_address(address))


# 구청 창구 — 모의 본인확인 세션 --------------------------------------------


class OfficeSessionBody(BaseModel):
    resident_id: str = Field(min_length=1, max_length=20)


@router.post("/office/session")
def office_login(request: Request, response: Response, body: OfficeSessionBody):
    world = deps.get_world(request)
    resident = service("residents", "get")(body.resident_id)
    out = sessions.create_citizen(world, body.resident_id, resident=resident)
    old = request.cookies.get(deps.COOKIES["citizen"][0])
    if old:
        sessions.delete(world, "citizen", old)   # 다른 데모 주민을 고르면 예전 창구 세션은 끝낸다
    deps.set_session_cookie(response, request, "citizen", out.pop("token"), sessions.CITIZEN_TTL)
    return out


@router.delete("/office/session", dependencies=OFFICE)
def office_logout(request: Request, response: Response):
    out = sessions.delete(deps.get_world(request), "citizen", deps.citizen(request)["token"])
    deps.clear_session_cookie(response, request, "citizen")
    return out


@router.get("/office/me", dependencies=OFFICE)
def office_me(request: Request):
    return service("issuance", "office_me")(deps.get_world(request), deps.citizen(request)["resident_id"])


class OfficeChallengeBody(BaseModel):
    purpose: Literal["request", "pickup"]
    request_id: Optional[str] = Field(default=None, max_length=40)


@router.post("/office/challenge", dependencies=OFFICE)
def office_challenge(request: Request, body: OfficeChallengeBody):
    return service("issuance", "office_challenge")(deps.get_world(request), deps.citizen(request)["resident_id"],
                                                  body.purpose, body.request_id)


class CredentialRequestBody(BaseModel):
    kind: Literal["new", "reissue"]
    holder_jwk: dict                  # 엄격한 검사(멤버·길이·정규 인코딩·곡선)는 서비스가 한다(6.1) — 개인키가 들어 있으면 BAD_KEY
    proof_jwt: str = Field(min_length=1, max_length=4096)
    reason: Optional[Literal["phone_lost", "phone_changed", "browser_reset", "expired", "key_rotated"]] = None
    report_lost: bool = False


@router.post("/office/credential-requests", status_code=201, dependencies=OFFICE)
def credential_request(request: Request, body: CredentialRequestBody):
    return service("issuance", "create_request")(deps.get_world(request), deps.citizen(request)["resident_id"], body.model_dump())


@router.get("/office/credential-requests/{request_id}", dependencies=OFFICE)
def credential_request_status(request: Request, request_id: str = Path(max_length=40)):
    return service("issuance", "request_status")(deps.get_world(request), deps.citizen(request)["resident_id"], request_id)


class PickupBody(BaseModel):
    proof_jwt: str = Field(min_length=1, max_length=4096)


@router.post("/office/credential-requests/{request_id}/pickup", dependencies=OFFICE)
def pickup(request: Request, body: PickupBody, request_id: str = Path(max_length=40)):
    return service("issuance", "pickup")(deps.get_world(request), deps.citizen(request)["resident_id"], request_id, body.proof_jwt)


class AckBody(BaseModel):
    ack_token: str = Field(default="", max_length=200)


@router.post("/office/credential-requests/{request_id}/ack", dependencies=OFFICE)
def ack(request: Request, body: AckBody, request_id: str = Path(max_length=40)):
    return service("issuance", "ack")(deps.get_world(request), deps.citizen(request)["resident_id"], request_id, body.ack_token)


# iM뱅크 창구 — 지원 신청(세션 없음) ------------------------------------------


class ChallengeBody(BaseModel):
    program_id: str = Field(min_length=1, max_length=60)
    wallet_address: str = Field(max_length=42)


@router.post("/applications/challenge")
def application_challenge(request: Request, body: ChallengeBody):
    address = deps.checksum_address(body.wallet_address, "wallet_address")
    return service("enrollment", "new_challenge")(deps.get_world(request), body.program_id, address, deps.client_key(request))


class ApplicationBody(BaseModel):
    nonce: str = Field(min_length=1, max_length=200)
    wallet_address: str = Field(min_length=1, max_length=42)
    address_signature: str = Field(min_length=1, max_length=200)
    presentation: str = Field(min_length=1, max_length=16384)


@router.post("/applications")
def application(request: Request, body: ApplicationBody):
    # 주소·번호·서명의 일치 판단(ADDRESS_MISMATCH · BAD_ADDRESS_PROOF)과 요청 번호 소비 규칙은 서비스의 몫이다(5.3) — 여기서는 모양만 본다
    return service("enrollment", "apply")(deps.get_world(request), body.model_dump())


# 결제(세션 없음) ---------------------------------------------------------



def _code():
    """6자리 결제 번호. 칸마다 새로 만든다(FastAPI 가 기본값 객체에 별칭을 적어 둔다)."""
    return Path(pattern=r"^\d{6}$")


@router.get("/pay/{code}")
def pay_lookup(request: Request, code: str = _code(), address: str = Query(..., max_length=42)):
    return service("payments", "lookup")(deps.get_world(request), code, deps.checksum_address(address, "address"),
                                         deps.client_key(request))


class ApproveBody(BaseModel):
    address: str = Field(max_length=42)
    nonce: int = Field(ge=0, lt=2**256)
    signature: str = Field(min_length=1, max_length=200)


@router.post("/pay/{code}/approve")
def pay_approve(request: Request, body: ApproveBody, code: str = _code()):
    return service("payments", "approve")(deps.get_world(request), code, deps.checksum_address(body.address, "address"),
                                          body.nonce, body.signature)


class DeclineBody(BaseModel):
    address: str = Field(max_length=42)
    signature: str = Field(default="", max_length=200)


@router.post("/pay/{code}/decline")
def pay_decline(request: Request, body: DeclineBody, code: str = _code()):
    return service("payments", "decline")(deps.get_world(request), code, deps.checksum_address(body.address, "address"),
                                          body.signature)
