"""Playwright E2E 공용 픽스처(설계 APP_SPLIT 8.3). 픽스처 이름·모양은 꾸러미 사이의 계약이다.

- server       (모듈마다)  `python -m app` 을 빈 포트에 별도 프로세스로 켠다. `.url` · `.stop()` (+ `.port`, `.passwords`, `.pos_pin`, `.log()`)
                           같은 프로세스의 TestClient 시험과 전역 world 가 섞이지 않게, 그리고 모듈끼리 상태(시각 이동·/demo 초기화)를
                           건드리지 않게 시험 모듈마다 따로 켠다. 끝나면 그 프로세스(PID) 하나만 끈다.
- browser      (세션)      Chromium. PLAYWRIGHT_CHROMIUM → /opt/pw-browsers/chromium → Playwright 기본 경로 순서로 찾는다.
- webkit_browser (세션)    WebKit 이 설치돼 있을 때만(없으면 그 시험만 건너뛴다).
- new_context  (시험마다)  new_context(engine="chromium", **context 옵션) → BrowserContext. page_guard 가 지켜보고 시험 끝에 닫는다.
- citizen_ctx  (시험마다)  citizen_ctx() → 390×844 · ko-KR · Asia/Seoul · 빈 IndexedDB 의 새 context 한 장의 Page(/app 을 연 상태).
                           citizen_ctx(path="/static/shared/selftest.html") 처럼 다른 경로로 열 수 있다.
- admin_ctx    (시험마다)  admin_ctx("issuer") → 그 역할로 로그인을 마친 /admin Page(역할마다 새 context, 1440×900).
- pos_ctx      (시험마다)  pos_ctx(shop_id) → 그 가게로 로그인을 마친 /pos Page(1024×768).
- page_guard   (자동)      열린 모든 페이지의 콘솔 오류 · CSP 위반 · 처리 안 된 예외 · 5xx 응답 · 정적 파일 4xx 를 모아 시험 끝에 0건인지 본다.
                           일부러 내는 오류는 page_guard.allow(정규식) 으로 뺀다. API 의 4xx(업무 거절)는 문제로 세지 않는다.

playwright 모듈이나 브라우저가 없으면 tests/e2e 의 시험을 모두 건너뛴다 — 브라우저가 없는 CI 는 그대로 초록이다.
실행: .venv/bin/python -m pytest tests/e2e -q   (기본 pytest 실행에도 들어간다. 빼려면 -m "not e2e")
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional

import pytest

REPO = Path(__file__).resolve().parents[2]
E2E_DIR = Path(__file__).resolve().parent

try:   # 모듈이 없으면 아래 pytest_collection_modifyitems 가 시험을 건너뛴다
    from playwright.sync_api import sync_playwright
except ImportError:   # pragma: no cover - playwright 가 없는 환경(Python 3.9 CI 등)
    sync_playwright = None

# 시험 서버 설정. 관리자 비밀번호는 기본값과 다르게(개발용 경고가 꺼진 상태), 단말 PIN 은 기본값 그대로.
E2E_PASSWORDS = {"issuer": "e2e-seogu", "operator": "e2e-imbank", "city": "e2e-daegu", "auditor": "e2e-audit"}
E2E_POS_PIN = "0000"
E2E_STAFF = {"issuer": "서구청 시험담당", "operator": "iM뱅크 시험담당", "city": "대구시 시험담당", "auditor": "감사 시험담당"}

CITIZEN_VIEWPORT = {"width": 390, "height": 844}
ADMIN_VIEWPORT = {"width": 1440, "height": 900}
POS_VIEWPORT = {"width": 1024, "height": 768}


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: Playwright 로 실제 브라우저를 띄우는 시험(tests/e2e)")


def pytest_collection_modifyitems(config, items):
    """tests/e2e 아래 시험에 e2e 표시를 붙이고, playwright 가 없으면 건너뛴다."""
    for item in items:
        if not Path(str(item.path)).resolve().is_relative_to(E2E_DIR):
            continue
        item.add_marker(pytest.mark.e2e)
        if sync_playwright is None:
            item.add_marker(pytest.mark.skip(reason="playwright 모듈이 없습니다(requirements-dev.txt, Python 3.10 이상)"))


# ── 서버 ────────────────────────────────────────────────────────────


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_env(port: int, extra: Optional[dict] = None) -> dict:
    """시험 서버의 환경변수. 저장소의 .env 는 값이 비어 있는 변수만 채우므로(app/config.py), 결과에 영향을 주는 값은 여기서 모두 정한다."""
    env = dict(os.environ)
    env.update({
        "CHAIN_MODE": "local",            # .env 가 rpc(Amoy)여도 시험은 로컬 EVM 으로
        "MATCHING_ENGINE": "rule",        # 외부 AI 호출 없이
        "HOST": "127.0.0.1",
        "PORT": str(port),
        "ADMIN_PASSWORD_ISSUER": E2E_PASSWORDS["issuer"],
        "ADMIN_PASSWORD_OPERATOR": E2E_PASSWORDS["operator"],
        "ADMIN_PASSWORD_CITY": E2E_PASSWORDS["city"],
        "ADMIN_PASSWORD_AUDITOR": E2E_PASSWORDS["auditor"],
        "POS_PIN": E2E_POS_PIN,
        "SERVE_SELFTEST": "1",
        "DEMO_API_ENABLED": "1",
        "PUBLIC_HOST": "",
        "PUBLIC_ORIGIN": "",
        "TRUSTED_PROXY": "",
        "SSL_CERTFILE": "",
        "SSL_KEYFILE": "",
        "KB_LEEWAY_SECONDS": "60",
        "PROGRAM_BUDGET": "30000000",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    env.update(extra or {})
    return env


class Server:
    """별도 프로세스로 켠 시연 서버 하나."""

    def __init__(self, port: int, proc: subprocess.Popen, log_path: Path):
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.proc = proc
        self.log_path = log_path
        self.passwords = dict(E2E_PASSWORDS)
        self.pos_pin = E2E_POS_PIN

    def log(self, tail: int = 4000) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-tail:]
        except OSError:
            return ""

    def get_json(self, path: str, timeout: float = 10.0):
        with urllib.request.urlopen(self.url + path, timeout=timeout) as res:   # noqa: S310 - 로컬 시험 서버
            return json.loads(res.read().decode("utf-8"))

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self) -> None:
        """이 서버 프로세스(PID) 하나만 끈다."""
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)


PORT_TAKEN = "이미 사용 중"   # app/__main__.py 가 포트를 잡지 못했을 때 내는 한 줄


def start_server(extra_env: Optional[dict] = None, timeout: float = 120.0, attempts: int = 3) -> Server:
    """빈 포트를 골라 서버를 켠다. 고른 뒤 켜기 전 사이에 다른 작업자가 그 포트를 잡으면(bind→close 의 틈)
    서버가 "이미 사용 중"으로 바로 끝나므로, 그때는 새 포트로 다시 켠다."""
    for attempt in range(attempts):
        try:
            return _start_server_once(extra_env, timeout)
        except PortTaken:
            if attempt == attempts - 1:
                raise RuntimeError(f"빈 포트를 {attempts}번 골랐지만 모두 다른 프로세스가 먼저 잡았습니다.") from None
    raise AssertionError("도달하지 않는다")


class PortTaken(RuntimeError):
    pass


def _start_server_once(extra_env: Optional[dict], timeout: float) -> Server:
    port = free_port()
    log_fd, log_name = tempfile.mkstemp(prefix="daegu-e2e-server-", suffix=".log")
    log_file = os.fdopen(log_fd, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=str(REPO), env=server_env(port, extra_env),
                            stdout=log_file, stderr=subprocess.STDOUT)
    log_file.close()
    srv = Server(port, proc, Path(log_name))
    deadline = time.monotonic() + timeout
    while True:
        if proc.poll() is not None:
            text = srv.log()
            if PORT_TAKEN in text:
                try:
                    srv.log_path.unlink()
                except OSError:
                    pass
                raise PortTaken(text)
            raise RuntimeError(f"시험 서버가 켜지지 않았습니다(종료 코드 {proc.returncode}):\n{text}")
        try:
            srv.get_json("/api/citizen/program", timeout=2)
            return srv
        except (urllib.error.URLError, ConnectionError, OSError, ValueError):
            pass
        if time.monotonic() > deadline:
            srv.stop()
            raise RuntimeError(f"시험 서버가 {timeout:.0f}초 안에 응답하지 않았습니다:\n{srv.log()}")
        time.sleep(0.25)


@pytest.fixture(scope="module")
def server(browser):
    """시험 모듈마다 새 서버 프로세스(로컬 EVM · 규칙 매칭 · SERVE_SELFTEST=1).
    browser 를 먼저 받는다 — 브라우저가 없는 CI 에서는 서버를 켜기 전에 건너뛴다."""
    srv = start_server()
    try:
        yield srv
    finally:
        srv.stop()
        try:
            srv.log_path.unlink()
        except OSError:
            pass


# ── 브라우저 ─────────────────────────────────────────────────────────


def _existing(path) -> Optional[str]:
    return str(path) if path and Path(str(path)).exists() else None


def chromium_executable(pw) -> Optional[str]:
    for cand in (os.environ.get("PLAYWRIGHT_CHROMIUM"), "/opt/pw-browsers/chromium"):
        if _existing(cand):
            return cand
    try:
        return _existing(pw.chromium.executable_path)
    except Exception:   # noqa: BLE001 - 브라우저 정보가 없으면 건너뛴다
        return None


def webkit_executable(pw) -> Optional[str]:
    if _existing(os.environ.get("PLAYWRIGHT_WEBKIT")):
        return os.environ["PLAYWRIGHT_WEBKIT"]
    try:
        return _existing(pw.webkit.executable_path)
    except Exception:   # noqa: BLE001
        return None


@pytest.fixture(scope="session")
def pw():
    if sync_playwright is None:
        pytest.skip("playwright 모듈이 없습니다")
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browser(pw):
    exe = chromium_executable(pw)
    if not exe:
        pytest.skip("Chromium 이 없습니다(PLAYWRIGHT_CHROMIUM 환경변수 또는 `python -m playwright install chromium`)")
    b = pw.chromium.launch(executable_path=exe, headless=True)
    yield b
    b.close()


@pytest.fixture(scope="session")
def webkit_browser(pw):
    exe = webkit_executable(pw)
    if not exe:
        pytest.skip("WebKit 이 설치돼 있지 않습니다(Safari 확인은 건너뜀)")
    b = pw.webkit.launch(executable_path=exe, headless=True)
    yield b
    b.close()


# ── 페이지 감시 ──────────────────────────────────────────────────────

# 페이지마다 CSP 위반을 콘솔 오류로 남긴다(브라우저 자체의 "Refused to …" 문구와 함께 잡힌다). 이 스크립트는 CDP 로 주입돼 CSP 를 받지 않는다.
_CSP_LISTENER = """
document.addEventListener("securitypolicyviolation", (e) => {
  console.error("[CSP 위반] " + e.violatedDirective + " " + (e.blockedURI || "inline") + " @" + (e.sourceFile || "") + ":" + (e.lineNumber || 0));
});
"""
_BENIGN_CONSOLE = (
    # API 의 4xx 는 업무 거절(예: 409 REQUEST_PENDING)이라 화면이 처리한다 — 크롬이 콘솔에 남기는 이 줄은 문제로 세지 않는다.
    # 정적 파일의 4xx 는 아래 응답 감시가 따로 잡는다.
    re.compile(r"^Failed to load resource: the server responded with a status of 4\d\d"),
)


class PageGuard:
    """열린 페이지의 문제를 모은다. 시험이 끝나면 check() 가 0건인지 본다."""

    def __init__(self):
        self.problems: List[str] = []
        self.allowed: List[re.Pattern] = []

    def allow(self, pattern: str) -> None:
        """이 정규식에 맞는 문제는 세지 않는다(시험이 일부러 내는 오류)."""
        self.allowed.append(re.compile(pattern))

    def watch(self, context) -> None:
        context.add_init_script(_CSP_LISTENER)
        context.on("page", self._watch_page)
        context.on("response", self._on_response)
        for page in context.pages:
            self._watch_page(page)

    def _watch_page(self, page) -> None:
        page.on("console", lambda msg: self._on_console(page, msg))
        page.on("pageerror", lambda err: self.problems.append(f"[페이지 예외] {page.url}: {err}"))

    def _on_console(self, page, msg) -> None:
        if msg.type != "error":
            return
        text = msg.text
        if any(p.search(text) for p in _BENIGN_CONSOLE):
            return
        self.problems.append(f"[콘솔 오류] {page.url}: {text}")

    def _on_response(self, response) -> None:
        status = response.status
        path = re.sub(r"^https?://[^/]+", "", response.url).split("?")[0]
        if status >= 500:
            self.problems.append(f"[{status}] {response.request.method} {path}")
        elif status >= 400 and not path.startswith("/api/") and path != "/favicon.ico":
            self.problems.append(f"[{status}] 정적 파일·화면 {path}")

    def check(self) -> None:
        left = [p for p in self.problems if not any(a.search(p) for a in self.allowed)]
        assert not left, "페이지에서 문제가 났습니다:\n" + "\n".join(left)


@pytest.fixture(autouse=True)
def page_guard():
    guard = PageGuard()
    yield guard
    guard.check()


@pytest.fixture
def new_context(request, page_guard):
    """new_context(engine="chromium"|"webkit", **옵션) → page_guard 가 지켜보는 새 BrowserContext. 시험 끝에 닫는다."""
    made = []

    def make(engine: str = "chromium", **options):
        fixture = "browser" if engine == "chromium" else f"{engine}_browser"
        b = request.getfixturevalue(fixture)
        options.setdefault("locale", "ko-KR")
        options.setdefault("timezone_id", "Asia/Seoul")
        ctx = b.new_context(**options)
        ctx.set_default_timeout(15000)
        page_guard.watch(ctx)
        made.append(ctx)
        return ctx

    yield make
    for ctx in made:
        try:
            ctx.close()
        except Exception:   # noqa: BLE001 - 이미 닫힌 context
            pass


@pytest.fixture
def citizen_ctx(server, new_context) -> Callable:
    """citizen_ctx() → 빈 IndexedDB 의 새 context 한 장(390×844, ko-KR, Asia/Seoul)에서 /app 을 연 Page."""

    def make(path: str = "/app", engine: str = "chromium"):
        opts = dict(viewport=CITIZEN_VIEWPORT, base_url=server.url, has_touch=True)
        if engine == "chromium":
            opts["is_mobile"] = True
        ctx = new_context(engine, **opts)
        page = ctx.new_page()
        page.goto(server.url + path)
        return page

    return make


def _login(ctx, server, path: str, body: dict) -> dict:
    """context 의 요청 객체로 로그인 API 를 부른다 — 쿠키가 그 context(브라우저)에 들어간다."""
    res = ctx.request.post(server.url + path, data=body)
    if not res.ok:
        raise AssertionError(f"로그인 실패 {path}: {res.status} {res.text()}")
    return res.json()


@pytest.fixture
def admin_ctx(server, new_context) -> Callable:
    """admin_ctx("issuer") → 그 역할로 로그인을 마친 /admin Page(역할마다 새 context, 1440×900)."""

    def make(role: str, staff_name: Optional[str] = None, path: str = "/admin"):
        ctx = new_context(viewport=ADMIN_VIEWPORT, base_url=server.url)
        _login(ctx, server, "/api/admin/session",
               {"role": role, "password": server.passwords[role], "staff_name": staff_name or E2E_STAFF[role]})
        page = ctx.new_page()
        page.goto(server.url + path)
        return page

    return make


@pytest.fixture
def pos_ctx(server, new_context) -> Callable:
    """pos_ctx(shop_id) → 그 가게로 로그인을 마친 /pos Page(1024×768)."""

    def make(shop_id: str, path: str = "/pos"):
        ctx = new_context(viewport=POS_VIEWPORT, base_url=server.url, has_touch=True)
        _login(ctx, server, "/api/pos/session", {"shop_id": str(shop_id), "pin": server.pos_pin})
        page = ctx.new_page()
        page.goto(server.url + path)
        return page

    return make
