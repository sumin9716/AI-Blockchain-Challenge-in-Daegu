"""가맹점 단말 API `/api/pos` (APP_SPLIT 5.4). 가게 검색·로그인 말고는 단말 세션(쿠키 dg_pos)이 필요하다.

단말 응답에는 수급자 주소·잔액·자격 상태가 없다(공개 사유 표 — 서비스가 고른다). 경로의 결제 요청이
자기 가게 것인지도 서비스가 본다(남의 가게 요청이면 404).
"""
from __future__ import annotations

from datetime import date as Date
from typing import Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, Field

from ..config import DEFAULT_POS_PIN
from ..services import codes, payments, sessions
from . import deps

router = APIRouter(prefix="/api/pos")
POS = [Depends(deps.pos_session)]


@router.get("/shops")
def shops(request: Request, q: str = Query("", max_length=50), limit: int = Query(20, ge=1, le=100)):
    # 시민 '쓸 수 있는 곳'과 같은 검색 함수 — 단말은 허용 목록 전체(모의·실데이터 포함)와 출처를 본다
    world = deps.get_world(request)
    out = payments.search_merchants(world, q, None, limit, scope="pos")
    # 로그인 전 PIN 안내용: 기본 PIN(0000) 그대로인가. 공개 시연 서버는 시작 검사가 6자리 이상을 강제하므로 늘 False 다 —
    # 화면은 그때 '0000' 힌트 대신 "발표자에게 받으세요"를 보인다(PIN 값 자체는 내지 않는다)
    out["dev_pin"] = world.settings.pos_pin == DEFAULT_POS_PIN
    return out


class PosSessionBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=80)
    pin: str = Field(max_length=40)


@router.post("/session")
def login(request: Request, response: Response, body: PosSessionBody):
    world = deps.get_world(request)
    out = sessions.create_pos(world, body.shop_id, body.pin, deps.client_key(request))
    old = request.cookies.get(deps.COOKIES["pos"][0])
    if old:
        sessions.delete(world, "pos", old)   # 한 단말(브라우저)에 세션 하나
    deps.set_session_cookie(response, request, "pos", out.pop("token"), sessions.POS_TTL)
    return out


@router.delete("/session", dependencies=POS)
def logout(request: Request, response: Response):
    out = sessions.delete(deps.get_world(request), "pos", deps.pos(request)["token"])
    deps.clear_session_cookie(response, request, "pos")
    return out


@router.get("/me", dependencies=POS)
def me(request: Request):
    return payments.pos_me(deps.get_world(request), deps.pos(request)["shop_id"])


class PaymentRequestBody(BaseModel):
    amount: int = Field(ge=-10**12, le=10**12)   # 0 이하·1회 한도 초과는 서비스가 400 AMOUNT_OVER_LIMIT 로 거절한다


@router.post("/payment-requests", status_code=201, dependencies=POS)
def create_payment_request(request: Request, body: PaymentRequestBody):
    return payments.create_request(deps.get_world(request), deps.pos(request)["shop_id"], body.amount)


@router.get("/payment-requests/{request_id}", dependencies=POS)
def payment_request_status(request: Request, request_id: str = Path(max_length=40)):
    return payments.pos_status(deps.get_world(request), deps.pos(request)["shop_id"], request_id)


@router.post("/payment-requests/{request_id}/cancel", dependencies=POS)
def cancel_payment_request(request: Request, request_id: str = Path(max_length=40)):
    return payments.cancel(deps.get_world(request), deps.pos(request)["shop_id"], request_id)


@router.get("/sales", dependencies=POS)
def sales(request: Request, date: Optional[str] = Query(None, max_length=10)):
    if date is not None:
        try:
            Date.fromisoformat(date)
        except ValueError:
            raise codes.error("BAD_REQUEST", "입력값이 올바르지 않습니다: date (YYYY-MM-DD)", 422) from None
    return payments.sales(deps.get_world(request), deps.pos(request)["shop_id"], date)


@router.get("/settlements", dependencies=POS)
def settlements(request: Request):
    return payments.pos_settlements(deps.get_world(request), deps.pos(request)["shop_id"])
