"""기존 통합 시연 화면(/demo)이 부르는 /api/* 17개 — app/main.py 에서 옮겼다. 경로·요청 모델·응답은 그대로다
(tests/test_api.py 전체가 이것의 회귀 시험이다).

이 경로들에는 인증이 없고 새 앱과 같은 World 를 쓴다. 그래서(APP_SPLIT 5.8):
- 서버를 켠 컴퓨터(루프백)에서 온 요청만 받는다 — app/api/guards.py 가 본문을 읽기 전에 막는다(403 DEMO_LOCAL_ONLY).
- Host 허용 목록 · Origin 검사도 그대로 걸린다(같은 미들웨어). DEMO_API_ENABLED=0 이면 404.
- 상태를 바꾸는 경로는 관리 조치 기록에 `role="demo"`, 담당자 "통합 시연 화면 · 인증 없음" 으로 남긴다.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .. import matching
from ..adapters import describe_adapters
from ..world import CLAIM_LABELS, DemoError
from .deps import get_world
from .stubs import DEMO_STAFF, service

router = APIRouter()


def _record(world, name: str, target=None, note=None, tx: Optional[dict] = None) -> None:
    """`demo.<경로 이름>` 조치 기록. 실패한 조치(예외)는 상태를 바꾸지 않았으므로 남기지 않는다."""
    with world.lock:
        service("oversight", "record_action")(world, "demo", DEMO_STAFF, f"demo.{name}",
                                              None if target is None else str(target), note,
                                              (tx or {}).get("hash") if isinstance(tx, dict) else tx)


class EnrollBody(BaseModel):
    disclose: List[str] = Field(min_length=0)


class PayBody(BaseModel):
    shop_id: str
    amount: int = Field(gt=0, le=10_000_000)


@router.get("/api/state")
def state(request: Request):
    return get_world(request).state()


@router.post("/api/demo/reset")
def reset(request: Request):
    world = get_world(request)
    with world.lock:
        world.reset()
        _record(world, "reset", note="처음부터 다시 — 새 앱의 세션·신청·기록도 함께 지웠습니다")   # 새 저장소의 첫 기록
    return {"ok": True}


@router.post("/api/match")
def match(body: matching.Situation):
    return matching.match(body)


@router.post("/api/issuer/issue")
def issue(request: Request):
    world = get_world(request)
    out = world.issue()
    cred = out.get("credential") or {}
    _record(world, "issue", target=f"증명 #{cred.get('status_idx')}",
            note="재발급 — 이전 증명 자동 폐기" if out.get("revoked_previous") else None,
            tx=(out.get("revoked_previous") or {}).get("tx"))
    return out


@router.post("/api/program/enroll")
def enroll(request: Request, body: EnrollBody):
    unknown = [c for c in body.disclose if c not in CLAIM_LABELS]
    if unknown:
        raise DemoError("BAD_REQUEST", f"알 수 없는 항목: {', '.join(unknown)}")
    world = get_world(request)
    out = world.enroll(body.disclose)
    grant = out.get("grant") or {}
    if grant.get("tx"):
        _record(world, "enroll", note="재연결(추가 지급 없음)" if grant.get("rebound") else f"지급 {grant.get('amount', 0):,}원",
                tx=grant["tx"])
    return out


@router.post("/api/program/reverify")
def reverify(request: Request):
    return get_world(request).reverify()


@router.post("/api/wallet/pay")
def pay(request: Request, body: PayBody):
    world = get_world(request)
    out = world.pay(body.shop_id, body.amount)
    if out.get("ok"):
        _record(world, "pay", target=body.shop_id, note=f"결제 {body.amount:,}원", tx=out.get("tx"))
    return out


@router.post("/api/issuer/revoke")
def revoke(request: Request):
    world = get_world(request)
    out = world.revoke()
    _record(world, "revoke", note="가구 상황 변경(시연)", tx=out.get("tx"))
    return out


@router.post("/api/program/end")
def program_end(request: Request):
    """사업 기간 종료 시연(로컬 EVM 전용): 체인 시각을 종료일 뒤로 옮기고 미사용 잔액을 소각(반납)한다."""
    world = get_world(request)
    out = world.end_program()
    _record(world, "end_program", note=f"소각 {out.get('burned', 0):,}원", tx=out.get("tx"))
    return out


class RotateBody(BaseModel):
    compromised: bool = False


class RetireBody(BaseModel):
    thumbprint: str = Field(pattern=r"^0x[0-9a-fA-F]{64}$")


@router.post("/api/issuer/rotate-key")
def rotate_key(request: Request, body: RotateBody):
    world = get_world(request)
    out = world.rotate_issuer_key(body.compromised)
    _record(world, "rotate_key", target=out.get("new"), note="유출 대응 교체" if body.compromised else "정기 교체", tx=out.get("tx"))
    return out


@router.post("/api/issuer/retire-key")
def retire_key(request: Request, body: RetireBody):
    world = get_world(request)
    out = world.retire_issuer_key(body.thumbprint)
    _record(world, "retire_key", target=out.get("retired"), tx=out.get("tx"))
    return out


class SimulateBody(BaseModel):
    seed: int = Field(default=7, ge=0, le=1_000_000)


class MerchantBody(BaseModel):
    shop_id: str
    note: str = ""


@router.post("/api/monitor/simulate")
def monitor_simulate(request: Request, body: SimulateBody):
    world = get_world(request)
    out = world.monitor_simulate(body.seed)
    _record(world, "simulate", note="모의 가맹점·모의 거래 준비")
    return out


@router.post("/api/monitor/scan")
def monitor_scan(request: Request):
    world = get_world(request)
    report = world.monitor_scan()
    _record(world, "scan", note="지난 30일 결제 분석")
    return {k: v for k, v in report.items() if k != "rows"} | {"flagged": [r for r in report["rows"] if r["level"] != "정상"]}


@router.post("/api/monitor/suspend")
def monitor_suspend(request: Request, body: MerchantBody):
    world = get_world(request)
    out = world.set_merchant_suspended(body.shop_id, True, body.note)
    _record(world, "suspend", target=body.shop_id, note=body.note or None, tx=out.get("tx"))
    return out


@router.post("/api/monitor/restore")
def monitor_restore(request: Request, body: MerchantBody):
    world = get_world(request)
    out = world.set_merchant_suspended(body.shop_id, False, body.note)
    _record(world, "restore", target=body.shop_id, note=body.note or None, tx=out.get("tx"))
    return out


@router.get("/api/merchants")
def merchants(request: Request, q: str = "", limit: int = 20):
    world = get_world(request)
    q = q.strip()
    with world.lock:   # reset · 화이트리스트 등록과 겹치면 dict 가 바뀌는 중일 수 있다
        rows = [m for m in world.merchants.whitelist.values() if not q or q in m["name"] or q in m.get("road_address", "")]
    return {"count": len(rows), "items": rows[: max(1, min(limit, 100))]}


@router.get("/api/adapters")
def adapters(request: Request):
    """체인 어댑터(로컬 EVM · Amoy · 대구체인)와 D마일 게이트웨이의 설정 상태. 비밀값은 없다."""
    return describe_adapters(get_world(request).settings)
