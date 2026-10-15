"""`python -m app` — 시작 검사(APP_SPLIT 4.6) 뒤 uvicorn 으로 켠다.

HOST 가 이 컴퓨터(127.0.0.1 · localhost · ::1)가 아니면 — 같은 와이파이의 폰으로 시연할 때 — 다음을 확인한다:
기본 관리자 비밀번호·기본 단말 PIN 이면 시작하지 않고, 폰에서 여는 주소(PUBLIC_HOST 또는 PUBLIC_ORIGIN)가
없으면 Host 허용 목록을 만들 수 없어 시작하지 않는다. 기존 통합 시연 화면(/demo)의 API 는 그래도 이 컴퓨터에서만 받는다.

공개 시연(PUBLIC_DEMO — Render 에서는 기본, 인터넷 누구나 접속)이면 더 엄격하다: 관리자 비밀번호는 역할마다 12자 이상이고
서로 달라야 하며, 단말 PIN 은 6자리 이상이어야 한다. 실패 잠금은 (클라이언트, 역할)마다 60초 5회라 짧은 비밀번호는 원격에서
맞혀질 수 있다. 공개 주소는 PUBLIC_ORIGIN → RENDER_EXTERNAL_URL(Render 가 정함) 순서로 찾는다(app/config.py).

uvicorn 의 X-Forwarded-For 처리는 TRUSTED_PROXY 를 적었을 때만 켠다 — 기본값(127.0.0.1 의 전달 헤더를 믿음)이면
같은 컴퓨터에서 보낸 헤더 한 줄로 클라이언트 주소(루프백 판정·속도 제한 키)가 바뀐다. Render 에서는 TRUSTED_PROXY=render
(Render 내부망 + Cloudflare 대역, app/config.RENDER_PROXIES)로 둔다.
"""
import logging
import os
import socket
import sys
import warnings
from urllib.parse import urlsplit

import uvicorn

warnings.filterwarnings("ignore", module="urllib3")
logging.basicConfig(level=logging.INFO, format="%(message)s")


def _port_free(host: str, port: int) -> bool:
    """켜기 전에 포트를 한 번 잡아 본다 — 이미 쓰는 중이면 긴 추적 대신 한 줄로 알린다."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):   # 윈도우는 SO_REUSEADDR 이면 쓰는 중인 포트도 bind 가 성공해 검사가 무의미하다
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


PUBLIC_PASSWORD_MIN = 12
PUBLIC_PIN_MIN = 6


def startup_check(settings) -> tuple:
    """(시작을 막는 문제 목록, 알림 목록). 문제마다 한 줄이다."""
    from app.config import ADMIN_ROLES, DEFAULT_ADMIN_PASSWORDS, DEFAULT_POS_PIN

    problems, notes = [], []
    if bool(settings.ssl_certfile) != bool(settings.ssl_keyfile):
        problems.append("SSL_CERTFILE 과 SSL_KEYFILE 을 함께 적어 주세요.")
    for path in (settings.ssl_certfile, settings.ssl_keyfile):
        if path and not os.path.isfile(path):
            problems.append(f"인증서 파일을 찾을 수 없습니다: {path}")
    if not settings.local_only:
        if any(settings.admin_password(r) == DEFAULT_ADMIN_PASSWORDS[r] for r in ADMIN_ROLES):
            problems.append("외부에 열 때는 ADMIN_PASSWORD_* 를 바꿔 주세요.")
        if settings.pos_pin == DEFAULT_POS_PIN:
            problems.append("외부에 열 때는 POS_PIN 을 바꿔 주세요.")
        if not (settings.public_host or settings.public_origin):
            problems.append("폰에서 여는 주소를 PUBLIC_HOST 에 적어 주세요.")
        if settings.demo_api_enabled:
            notes.append("기존 통합 시연 화면(/demo)의 API 는 이 컴퓨터에서만 받습니다.")
    if settings.public_demo and not settings.local_only:
        passwords = [settings.admin_password(r) for r in ADMIN_ROLES]
        short = [r for r in ADMIN_ROLES if len(settings.admin_password(r)) < PUBLIC_PASSWORD_MIN]
        if short:
            problems.append(f"공개 시연 서버의 관리자 비밀번호는 {PUBLIC_PASSWORD_MIN}자 이상이어야 합니다: "
                            + ", ".join(f"ADMIN_PASSWORD_{r.upper()}" for r in short))
        if len(set(passwords)) != len(passwords):
            problems.append("공개 시연 서버의 ADMIN_PASSWORD_* 네 개는 서로 달라야 합니다.")
        if len(settings.pos_pin) < PUBLIC_PIN_MIN:
            problems.append(f"공개 시연 서버의 POS_PIN 은 {PUBLIC_PIN_MIN}자리 이상이어야 합니다.")
    if settings.public_origin and urlsplit(settings.public_origin).scheme not in ("http", "https"):
        problems.append("PUBLIC_ORIGIN 은 https://주소 모양이어야 합니다.")
    if settings.public_origin and settings.demo_api_enabled:
        notes.append("리버스 프록시를 거친 요청은 기존 통합 시연 화면(/demo)의 API 를 쓸 수 없습니다.")
    if settings.public_origin and not settings.trusted_proxy:
        notes.append("리버스 프록시 뒤라면 TRUSTED_PROXY 에 프록시 주소를 적어 주세요 — 없으면 속도 제한이 모든 손님을 한 클라이언트로 셉니다.")
    return problems, notes


def main() -> int:
    from app.config import load_settings

    settings = load_settings()   # .env 도 여기서 읽는다
    problems, notes = startup_check(settings)
    if problems:
        for line in problems:
            print(line)
        return 1
    for line in notes:
        print(line)
    if settings.public_demo:
        print("공개 시연 모드: 데모 주민 가구 배정 · 대기 신청 자동 반려 · 모두에게 영향을 주는 조치의 확인과 자동 복구 · 자동 초기화를 켭니다.")
    host, port = settings.host, settings.port
    if not _port_free(host, port):
        print(f"포트 {port} 이 이미 사용 중입니다. PORT={port + 1} 로 다시 켜 주세요.")
        return 1
    tls = {}
    if settings.ssl_certfile:
        tls = {"ssl_certfile": settings.ssl_certfile, "ssl_keyfile": settings.ssl_keyfile}
    scheme = "https" if tls else "http"
    shown = settings.public_origin or f"{scheme}://{settings.public_host or host}:{port}"   # 프록시 뒤면 손님이 여는 주소
    print(f"\n  대구 증명지갑 시연 서버 → {shown}\n")
    proxy = {"proxy_headers": False}   # 클라이언트 주소는 실제 TCP 상대 — 전달 헤더로 바꿀 수 없다
    if settings.trusted_proxy:
        proxy = {"proxy_headers": True, "forwarded_allow_ips": settings.trusted_proxy}
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning", **tls, **proxy)
    return 0


if __name__ == "__main__":
    sys.exit(main())
