"""대구 증명지갑 — 시연 서버.

  .venv/bin/python -m app            → http://127.0.0.1:8700   (기존 통합 시연 화면은 /demo)
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import matching
from .adapters import describe_adapters
from .chain import ChainError
from .config import load_settings
from .world import CLAIM_LABELS, DemoError, World

WEB = Path(__file__).parent / "web"
log = logging.getLogger("daegu-wallet")
world: World


@asynccontextmanager
async def lifespan(_: FastAPI):
    global world
    world = World(load_settings())
    log.info("시연 세계 준비 완료 — 가맹점 %d곳 화이트리스트", len(world.merchants.whitelist))
    yield


app = FastAPI(title="대구 증명지갑", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.exception_handler(DemoError)
async def demo_error(_: Request, exc: DemoError):
    return JSONResponse(status_code=400, content={"ok": False, "error": {"code": exc.code, "message": exc.message}})


@app.exception_handler(ChainError)
async def chain_error(_: Request, exc: ChainError):
    return JSONResponse(status_code=400, content={"ok": False, "error": {"code": exc.code, "message": exc.message}})


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    fields = sorted({".".join(str(x) for x in e.get("loc", ())[1:]) or "요청" for e in exc.errors()})
    return JSONResponse(status_code=422, content={"ok": False, "error": {
        "code": "BAD_REQUEST", "message": f"입력값이 올바르지 않습니다: {', '.join(fields)}"}})


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    # 시연 중 원인을 알 수 있게 화면에 종류를 보여 주고, 자세한 내용은 서버 로그에 남긴다
    log.exception("처리하지 못한 오류: %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"ok": False, "error": {
        "code": "INTERNAL",
        "message": f"서버에서 예상하지 못한 오류가 났습니다 ({type(exc).__name__}). 서버를 켠 터미널의 로그를 확인하거나 '처음부터 다시'를 눌러 주세요."}})


class EnrollBody(BaseModel):
    disclose: List[str] = Field(min_length=0)


class PayBody(BaseModel):
    shop_id: str
    amount: int = Field(gt=0, le=10_000_000)


@app.get("/")
def entrance(request: Request):
    # 녹화 모드 쿼리(?present=…)는 기존 통합 화면으로 보낸다 — 발표 대본·덱에 적힌 옛 주소(/?present=1)가 계속 맞게.
    # 입구 화면(app/web/index.html)이 생기기 전까지는 쿼리가 없어도 /demo 로 보낸다(구현 순서 단계 0).
    if "present" in request.query_params or not (WEB / "index.html").is_file():
        query = request.url.query
        return RedirectResponse("/demo" + ("?" + query if query else ""), status_code=307)
    return FileResponse(WEB / "index.html")


@app.get("/demo")
def demo():
    """기존 통합 시연 화면(8단계 · 녹화 모드). 화면·동작은 그대로이고 파일만 app/web/demo/ 로 옮겼다."""
    return FileResponse(WEB / "demo" / "index.html")


@app.get("/app")
def citizen_app():
    return FileResponse(WEB / "app" / "index.html")


@app.get("/admin")
def admin_console():
    return FileResponse(WEB / "admin" / "index.html")


@app.get("/pos")
def pos_terminal():
    return FileResponse(WEB / "pos" / "index.html")


@app.get("/api/state")
def state():
    return world.state()


@app.post("/api/demo/reset")
def reset():
    world.reset()
    return {"ok": True}


@app.post("/api/match")
def match(body: matching.Situation):
    return matching.match(body)


@app.post("/api/issuer/issue")
def issue():
    return world.issue()


@app.post("/api/program/enroll")
def enroll(body: EnrollBody):
    unknown = [c for c in body.disclose if c not in CLAIM_LABELS]
    if unknown:
        raise DemoError("BAD_REQUEST", f"알 수 없는 항목: {', '.join(unknown)}")
    return world.enroll(body.disclose)


@app.post("/api/program/reverify")
def reverify():
    return world.reverify()


@app.post("/api/wallet/pay")
def pay(body: PayBody):
    return world.pay(body.shop_id, body.amount)


@app.post("/api/issuer/revoke")
def revoke():
    return world.revoke()


@app.post("/api/program/end")
def program_end():
    """사업 기간 종료 시연(로컬 EVM 전용): 체인 시각을 종료일 뒤로 옮기고 미사용 잔액을 소각(반납)한다."""
    return world.end_program()


class RotateBody(BaseModel):
    compromised: bool = False


class RetireBody(BaseModel):
    thumbprint: str = Field(pattern=r"^0x[0-9a-fA-F]{64}$")


@app.post("/api/issuer/rotate-key")
def rotate_key(body: RotateBody):
    return world.rotate_issuer_key(body.compromised)


@app.post("/api/issuer/retire-key")
def retire_key(body: RetireBody):
    return world.retire_issuer_key(body.thumbprint)


class SimulateBody(BaseModel):
    seed: int = Field(default=7, ge=0, le=1_000_000)


class MerchantBody(BaseModel):
    shop_id: str
    note: str = ""


@app.post("/api/monitor/simulate")
def monitor_simulate(body: SimulateBody):
    return world.monitor_simulate(body.seed)


@app.post("/api/monitor/scan")
def monitor_scan():
    report = world.monitor_scan()
    return {k: v for k, v in report.items() if k != "rows"} | {"flagged": [r for r in report["rows"] if r["level"] != "정상"]}


@app.post("/api/monitor/suspend")
def monitor_suspend(body: MerchantBody):
    return world.set_merchant_suspended(body.shop_id, True, body.note)


@app.post("/api/monitor/restore")
def monitor_restore(body: MerchantBody):
    return world.set_merchant_suspended(body.shop_id, False, body.note)


@app.get("/api/merchants")
def merchants(q: str = "", limit: int = 20):
    q = q.strip()
    with world.lock:   # reset · 화이트리스트 등록과 겹치면 dict 가 바뀌는 중일 수 있다
        rows = [m for m in world.merchants.whitelist.values() if not q or q in m["name"] or q in m.get("road_address", "")]
    return {"count": len(rows), "items": rows[: max(1, min(limit, 100))]}


@app.get("/api/adapters")
def adapters():
    """체인 어댑터(로컬 EVM · Amoy · 대구체인)와 D마일 게이트웨이의 설정 상태. 비밀값은 없다."""
    return describe_adapters(world.settings)
