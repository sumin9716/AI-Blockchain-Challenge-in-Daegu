"""대구 증명지갑 — 시연 서버.

  .venv/bin/python -m app            → http://127.0.0.1:8700   (입구 · 시민 앱 /app · 관리자 콘솔 /admin · 가맹점 단말 /pos,
                                                               기존 통합 시연 화면은 /demo)

앱 생성 · 예외 처리기 · 미들웨어(app/api/guards.py) · 라우터 · 화면 경로만 여기에 둔다. 경로는 app/api/*,
업무 규칙은 app/services/*, 체인·기관 키에 닿는 일은 app/world.py 다(APP_SPLIT 4.2).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import admin, citizen, demo, guards, pos
from .chain import ChainError
from .config import load_settings
from .services import public_demo
from .world import DemoError, World

WEB = Path(__file__).parent / "web"
log = logging.getLogger("daegu-wallet")
world: World   # 기존 시험이 main.world 의 속성을 바꿔 끼운다 — app.state.world 와 같은 객체다


@asynccontextmanager
async def lifespan(app_: FastAPI):
    global world
    started = time.monotonic()
    world = World(load_settings())
    app_.state.world = world
    log.info("시연 세계 준비 완료 — 가맹점 %d곳 화이트리스트 (%.1f초)", len(world.merchants.whitelist), time.monotonic() - started)
    # 공개 시연이면 자동 초기화(매일 · 사업 종료 시연 뒤)를 지켜본다 — app/services/public_demo.py
    watcher = asyncio.create_task(public_demo.run(lambda: app_.state.world)) if world.settings.public_demo else None
    try:
        yield
    finally:
        if watcher is not None:
            watcher.cancel()


# 기본 문서 화면(/docs · /redoc · /openapi.json)은 끈다 — CDN 스크립트를 버전 고정 없이 CSP 없이 같은 출처에서 실행한다
# (같은 출처에 시민 지갑 IndexedDB 가 있다, 5.1).
app = FastAPI(title="대구 증명지갑", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(guards.GuardMiddleware)


def _error(status: int, code: str, message: str, headers: Optional[dict] = None, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": False, "error": {"code": code, "message": message, **extra}},
                        headers=headers)


@app.exception_handler(DemoError)
async def demo_error(_: Request, exc: DemoError):
    retry = getattr(exc, "retry_after", None)   # 로그인 잠금(429) — 잠금이 풀리기까지 남은 초
    if retry:
        return _error(getattr(exc, "status", 400), exc.code, exc.message, {"Retry-After": str(retry)}, retry_after=retry)
    return _error(getattr(exc, "status", 400), exc.code, exc.message)


@app.exception_handler(ChainError)
async def chain_error(_: Request, exc: ChainError):
    return _error(400, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    # 입력값(제시물·서명·공개키)은 메시지에 넣지 않는다 — 어느 칸이 틀렸는지만 알린다
    fields = sorted({".".join(str(x) for x in e.get("loc", ())[1:]) or "요청" for e in exc.errors()})
    return _error(422, "BAD_REQUEST", f"입력값이 올바르지 않습니다: {', '.join(fields)}")


@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, exc: StarletteHTTPException):
    known = {404: ("NOT_FOUND", "대상을 찾을 수 없습니다."), 405: ("METHOD_NOT_ALLOWED", "허용하지 않는 요청 방식입니다.")}
    code, message = known.get(exc.status_code, (f"HTTP_{exc.status_code}", str(exc.detail)))
    return _error(exc.status_code, code, message, getattr(exc, "headers", None))


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    # 이 컴퓨터에서만 연 시연(HOST 루프백, 리버스 프록시 없음)이면 원인을 알 수 있게 오류 종류를 보여 준다. 폰·외부에
    # 연 서버는 종류를 숨긴다(내부 구현 정보). 자세한 내용은 어느 쪽이든 서버 로그에만 남긴다.
    # 이 처리기는 가장 바깥(미들웨어 밖)에서 돌아 guards 가 헤더를 붙이지 못하므로 여기서 같은 헤더를 붙인다.
    log.exception("처리하지 못한 오류: %s %s", request.method, request.url.path)
    settings = guards.settings_of(request.scope)
    kind = f" ({type(exc).__name__})" if settings.local_only and not settings.public_origin else ""
    return _error(500, "INTERNAL",
                  f"서버에서 예상하지 못한 오류가 났습니다{kind}. 서버를 켠 터미널의 로그를 확인하거나 '처음부터 다시'를 눌러 주세요.",
                  dict(guards.headers_for(request.url.path)))


# 화면 ------------------------------------------------------------------


_DEMO_FOOT = re.compile(r'\s*<p class="entrance-foot">.*?</p>', re.S)
PUBLIC_NOTE = ('\n  <p class="entrance-foot" data-testid="public-demo-note"><span class="muted">공개 시연 서버입니다 — 방문자 모두가 '
               '같은 시연 세계를 함께 씁니다. 시민 앱은 고른 데모 주민의 빈 가구를 배정하고, 매일 새벽 처음 상태로 돌아갑니다.'
               '</span></p>')


def entrance_html(settings) -> str:
    """입구 화면. /demo 를 닫은 서버(DEMO_API_ENABLED=0)에는 /demo 링크를 빼고, 공개 시연이면 한 줄 안내를 넣는다."""
    text = (WEB / "index.html").read_text(encoding="utf-8")
    if not settings.demo_api_enabled:
        text = _DEMO_FOOT.sub("", text, count=1)
    if settings.public_demo:
        text = text.replace("\n</main>", PUBLIC_NOTE + "\n</main>", 1)
    return text


@app.get("/")
def entrance(request: Request):
    # 녹화 모드 쿼리(?present=…)는 기존 통합 화면으로 보낸다 — 발표 대본·덱에 적힌 옛 주소(/?present=1)가 계속 맞게.
    # 입구 화면(app/web/index.html)이 생기기 전까지는 쿼리가 없어도 /demo 로 보낸다(구현 순서 단계 0).
    settings = guards.settings_of(request.scope)
    if "present" in request.query_params or not (WEB / "index.html").is_file():
        query = request.url.query
        return RedirectResponse("/demo" + ("?" + query if query else ""), status_code=307)
    if settings.demo_api_enabled and not settings.public_demo:
        return FileResponse(WEB / "index.html")
    return HTMLResponse(entrance_html(settings))


async def healthz(_: Request):
    """배포 플랫폼의 상태 확인(render.yaml healthCheckPath). 세계·체인·잠금을 건드리지 않고 스레드풀도 쓰지 않는다 —
    느린 요청(결제 분석·초기화)이 도는 중에도 5초 안에 답하게. Host 검사도 하지 않는다(guards)."""
    return JSONResponse({"ok": True})


app.add_route(guards.HEALTH_PATH, healthz, methods=["GET", "HEAD"])


@app.get("/demo")
def demo_page():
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


# API -------------------------------------------------------------------

app.include_router(demo.router)      # 기존 /api/* 17개 — 서버를 켠 컴퓨터에서만(guards)
app.include_router(citizen.router)   # /api/citizen/*
app.include_router(admin.router)     # /api/admin/*
app.include_router(pos.router)       # /api/pos/*

# 정적 파일은 맨 끝에 붙인다. /static/shared/selftest.html 은 SERVE_SELFTEST=1 일 때만 나간다(guards).
app.mount("/static", StaticFiles(directory=WEB), name="static")
