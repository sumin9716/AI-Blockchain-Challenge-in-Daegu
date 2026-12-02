"""실제 브라우저로 로컬 서버를 누르는 스크립트(capture_app_screens.py · record_live_clip.py · build_qa_card.py)의 공통 도구.

서버는 공개 시연 서버(render.yaml)와 같은 설정으로 켜고, 관리자 비밀번호·단말 PIN 은 실행마다 새로 만들어 어디에도 남기지 않는다.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import string
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional

REPO = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_free(port: int) -> bool:
    """포트를 한 번 잡아 본다(app/__main__.py 와 같은 검사 — SO_REUSEADDR 로 TIME_WAIT 소켓은 '사용 중'으로 세지 않는다)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def strong_secrets() -> Dict[str, str]:
    """관리자 비밀번호 4개(20자 · 서로 다름)와 단말 PIN(8자리) — 공개 시연 시작 검사(12자 · 6자리)보다 세다."""
    alphabet = string.ascii_letters + string.digits
    while True:
        out = {role: "".join(secrets.choice(alphabet) for _ in range(20)) for role in ("issuer", "operator", "city", "auditor")}
        if len(set(out.values())) == 4:
            break
    out["pin"] = "".join(secrets.choice(string.digits) for _ in range(8))
    return out


def server_env(port: int, sec: Dict[str, str]) -> dict:
    env = dict(os.environ)
    env.update({
        "CHAIN_MODE": "local",              # 로컬 장부(서버 안 EVM)
        "MATCHING_ENGINE": "rule",          # 외부 AI 호출 없이
        "PUBLIC_DEMO": "1",                 # 공개 시연 서버(render.yaml)와 같은 보호 장치
        "DEMO_API_ENABLED": "0",
        "SERVE_SELFTEST": "0",
        "HOST": "127.0.0.1",
        "PORT": str(port),
        "PUBLIC_HOST": "", "PUBLIC_ORIGIN": "", "RENDER_EXTERNAL_URL": "", "TRUSTED_PROXY": "",
        "SSL_CERTFILE": "", "SSL_KEYFILE": "",
        # app/config.py 의 .env 읽기는 이미 있는 변수를 건드리지 않으므로, 빈 값으로 덮어 시험망 키·주소를 넘기지 않는다.
        # AI 키도 환경으로는 넘기지 않지만 app/llm_client.py 는 .env 를 직접 읽는다 — 외부 AI 호출은 MATCHING_ENGINE=rule 이 막는다
        "OPERATOR_PRIVATE_KEY": "", "RPC_URL": "", "EXPLORER_URL": "",
        "DAEGU_ANTHROPIC_API_KEY": "", "ANTHROPIC_API_KEY": "",
        "ADMIN_PASSWORD_ISSUER": sec["issuer"], "ADMIN_PASSWORD_OPERATOR": sec["operator"],
        "ADMIN_PASSWORD_CITY": sec["city"], "ADMIN_PASSWORD_AUDITOR": sec["auditor"],
        "POS_PIN": sec["pin"],
        "PROGRAM_BUDGET": "30000000",
        "KB_LEEWAY_SECONDS": "60",
        "TZ": "Asia/Seoul",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    return env


class LocalServer:
    """`python -m app` 을 별도 프로세스로 켜고 응답할 때까지 기다린다(tests/e2e/conftest.py 와 같은 방식).

    port 를 주지 않으면 빈 포트를 고른다.
    """

    def __init__(self, sec: Dict[str, str], log_path: Path, port: Optional[int] = None, timeout: float = 120.0):
        if port is None:
            port = free_port()
        elif not port_free(port):
            raise SystemExit(f"포트 {port} 이 이미 사용 중입니다(--port 로 다른 포트).")
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.log_path = log_path
        with open(log_path, "w", encoding="utf-8") as fh:
            self.proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=str(REPO), env=server_env(port, sec),
                                         stdout=fh, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + timeout
        while True:
            if self.proc.poll() is not None:
                raise SystemExit(f"서버가 켜지지 않았습니다(종료 코드 {self.proc.returncode}):\n{self.tail()}")
            try:
                self.get_json("/api/citizen/program", timeout=2)
                return
            except (urllib.error.URLError, ConnectionError, OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                self.stop()
                raise SystemExit(f"서버가 {timeout:.0f}초 안에 응답하지 않았습니다:\n{self.tail()}")
            time.sleep(0.25)

    def tail(self, n: int = 3000) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-n:]
        except OSError:
            return ""

    def get_json(self, path: str, timeout: float = 10.0):
        with urllib.request.urlopen(self.url + path, timeout=timeout) as res:   # noqa: S310 - 로컬 서버
            return json.loads(res.read().decode("utf-8"))

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)


def chromium_path() -> Optional[str]:
    """PLAYWRIGHT_CHROMIUM 이 가리키는 실행 파일. 없으면 None — launch(executable_path=None) 는 Playwright 가 설치한 Chromium 을 쓴다."""
    cand = os.environ.get("PLAYWRIGHT_CHROMIUM")
    return cand if cand and Path(cand).exists() else None
