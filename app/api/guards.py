"""요청 출처 검사와 보안 헤더(APP_SPLIT 5.1 · 5.8 · 6.5). 모든 경로에 걸리는 ASGI 미들웨어 하나다.

순서:
1. **Host 허용 목록** — Host 의 호스트 부분이 127.0.0.1 · localhost · PUBLIC_HOST(· PUBLIC_ORIGIN 의 호스트) ·
   testserver(TestClient 기본값) 중 하나가 아니면 400 BAD_HOST. DNS rebinding(evil.example 을 127.0.0.1 로 풀어
   같은 출처인 척하기)을 막는다. Starlette TrustedHostMiddleware 는 `[::1]:8700` 을 `[` 로 잘라 IPv6 를 다루지
   못해 직접 만들었다. `[::1]` 로 여는 것은 지원하지 않는다(127.0.0.1 로 연다). 막은 Host 는 서로 다른 값 5개까지
   서버 로그에 남긴다(리버스 프록시가 공개 주소와 다른 Host 를 넘길 때 원인을 찾게). 상태 확인 경로(/healthz)는
   Host 를 보지 않는다 — 아무것도 바꾸지 않고 "ok" 만 돌려주므로, 배포 플랫폼의 상태 확인이 어떤 Host 로 와도 맞게.
2. **DEMO_API_ENABLED=0** 이면 /demo · /static/demo/* · 기존 /api/* 17개를 404 로 닫는다.
   `SERVE_SELFTEST=1` 이 아니면 /static/shared/selftest.html 도 404 다(같은 출처의 지갑 DB 를 건드리는 시험 화면).
3. **기존 /api/* 17개는 루프백 클라이언트만**(127.0.0.1 · ::1 · testclient) — 아니면 403 DEMO_LOCAL_ONLY.
   인증 없는 기존 경로가 새 관리자 API 의 역할 검사를 건너뛰는 통로가 되지 않게 한다(결정 기록 D1).
   판정은 실제 TCP 상대(uvicorn 은 TRUSTED_PROXY 가 없으면 X-Forwarded-For 를 읽지 않는다 — app/__main__.py)로 하고,
   같은 컴퓨터의 리버스 프록시가 넘긴 요청(Forwarded · X-Forwarded-* · X-Real-IP 헤더가 있거나, PUBLIC_ORIGIN 을
   쓰는데 Host 가 이 컴퓨터 이름이 아님)은 상대가 127.0.0.1 이어도 루프백으로 보지 않는다.
4. **Origin 검사**(POST·PUT·PATCH·DELETE) — Origin 이 있으면 기대 Origin 중 하나여야 하고(`null` 거절),
   Sec-Fetch-Site 가 있으면 same-origin · none 이어야 한다. 둘 다 없으면 받는다(TestClient · curl · 녹화 스크립트).
   기대 Origin 은 요청이 아니라 설정에서 만든다(Host 로 만들면 rebinding 에 뚫린다 — D2). 어기면 403 BAD_ORIGIN.
5. **응답 헤더** — 모든 응답에 nosniff. 새 화면·정적 파일·새 API 에 CSP · Referrer-Policy · COOP ·
   Permissions-Policy, /demo · /static/demo/* 에는 frame-ancestors 'none' 과 X-Frame-Options 만(지금 화면이
   Google Fonts·style 속성을 써서 전체 CSP 는 걸지 않는다). 구청 창구 · 관리자 · 단말 API 는 Cache-Control: no-store.

리버스 프록시(TRUSTED_PROXY) 뒤에서는 첫 요청 한 번만 프록시 진단 한 줄을 서버 로그에 남긴다 — 프록시 주소를 믿었는지,
X-Forwarded-For 가 몇 단계였는지, 손님 주소로 무엇을 골랐는지(공인/사설만). 손님마다 속도 제한 키가 따로 잡히는지 확인용이다.

CORS 미들웨어는 두지 않는다 — 다른 출처의 스크립트는 응답을 읽지 못하고, 프리플라이트가 필요한 요청은 실패한다.
경로는 비교하기 전에 정규화한다(`//` 줄이기 · `.`·`..` 풀기 · 소문자) — 정적 파일은 `/static//shared/selftest.html`
처럼 겹친 빗금도 같은 파일로 내주므로, 문자열 그대로 비교하면 닫아 둔 화면이 열린다.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import posixpath
import re
from typing import Optional
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders

# 기존 통합 시연 화면(/demo)이 부르는 인증 없는 경로 17개(5.8). app/api/demo.py 의 라우터와 같아야 한다(시험이 확인).
LEGACY_PATHS = frozenset({
    "/api/state", "/api/demo/reset", "/api/match", "/api/issuer/issue", "/api/program/enroll",
    "/api/program/reverify", "/api/wallet/pay", "/api/issuer/revoke", "/api/program/end",
    "/api/issuer/rotate-key", "/api/issuer/retire-key", "/api/monitor/simulate", "/api/monitor/scan",
    "/api/monitor/suspend", "/api/monitor/restore", "/api/merchants", "/api/adapters",
})
SELFTEST_PATH = "/static/shared/selftest.html"
MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
NO_STORE_PREFIXES = ("/api/citizen/office", "/api/admin", "/api/pos")

CSP_APP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
           "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
APP_HEADERS = (
    ("content-security-policy", CSP_APP),
    ("referrer-policy", "no-referrer"),
    ("cross-origin-opener-policy", "same-origin"),
    ("permissions-policy", "camera=(), microphone=(), geolocation=()"),
)
DEMO_HEADERS = (
    ("content-security-policy", "frame-ancestors 'none'"),
    ("x-frame-options", "DENY"),
)
HEALTH_PATH = "/healthz"   # 배포 플랫폼의 상태 확인(render.yaml healthCheckPath) — Host 검사를 하지 않는다

# 리버스 프록시가 붙이는 헤더 — 하나라도 있으면 실제 클라이언트는 이 컴퓨터가 아니다
FORWARD_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")
LOCAL_HOST_NAMES = frozenset({"127.0.0.1", "localhost", "testserver"})

_fallback_settings = None
log = logging.getLogger("daegu-wallet")
BAD_HOST_LOG_LIMIT = 5
_bad_hosts_logged: set = set()
_proxy_noted = False   # 프록시 진단을 남겼는가(서버마다 한 번)


def note_bad_host(value: Optional[str]) -> None:
    """막은 Host 를 서버 로그에 남긴다(서로 다른 값 BAD_HOST_LOG_LIMIT 개까지). 리버스 프록시(Render 등)가
    공개 주소와 다른 Host 를 넘기면 손님 화면에는 400 만 보이므로, 서버를 켠 사람이 여기서 원인을 찾는다."""
    shown = (value or "")[:100]
    if shown in _bad_hosts_logged or len(_bad_hosts_logged) >= BAD_HOST_LOG_LIMIT:
        return
    _bad_hosts_logged.add(shown)
    log.warning("허용하지 않는 Host 로 온 요청을 400 으로 막았습니다: %r — 손님이 여는 주소라면 PUBLIC_HOST 나 PUBLIC_ORIGIN 에 "
                "적어 주세요.", shown)


def _ip_kind(value) -> str:
    try:
        ip = ipaddress.ip_address(str(value or ""))
    except ValueError:
        return "주소 아님"
    return "공인" if ip.is_global else "사설"


def note_proxy(scope, settings) -> None:
    """TRUSTED_PROXY 를 켠 서버에서 전달 헤더가 붙은 첫 요청 한 번만 진단 한 줄을 남긴다(주소 값은 남기지 않는다).

    uvicorn 이 프록시를 믿었으면 scope 의 client 가 손님(공인 주소)으로, scheme 이 https 로 바뀌어 있다. 손님 자리에
    사설 주소가 남아 있으면 프록시 주소가 TRUSTED_PROXY 밖이다 — 모든 손님이 한 클라이언트로 세어진다.
    """
    global _proxy_noted
    if _proxy_noted or not settings.trusted_proxy:
        return
    headers = Headers(scope=scope)
    xff = headers.get("x-forwarded-for")
    if xff is None:
        return
    _proxy_noted = True
    client = (scope.get("client") or (None,))[0]
    kind = _ip_kind(client)
    log.warning("프록시 진단(첫 요청 한 번): X-Forwarded-For %d단계 · 손님 주소로 고른 값은 %s 주소 · scheme=%s · "
                "X-Forwarded-Proto=%s%s", len([x for x in xff.split(",") if x.strip()]), kind, scope.get("scheme"),
                headers.get("x-forwarded-proto") or "없음",
                "" if kind == "공인" else " — 프록시 주소가 TRUSTED_PROXY 밖이면 모든 손님이 한 클라이언트로 세어집니다")


def canonical(path: str) -> str:
    """정책 비교용 경로 — 겹친 빗금을 줄이고 `.`·`..` 를 풀고 소문자로(대소문자를 가리지 않는 파일 시스템에서도 같은 파일)."""
    path = re.sub(r"/{2,}", "/", path or "/")
    return posixpath.normpath(path).lower() if path != "/" else "/"


def is_demo_path(path: str) -> bool:
    path = canonical(path)
    return path == "/demo" or path.startswith("/static/demo/")


def headers_for(path: str) -> list:
    """이 경로의 응답에 붙일 보안 헤더(이름은 소문자)."""
    path = canonical(path)
    out = [("x-content-type-options", "nosniff")]
    if is_demo_path(path):
        out += DEMO_HEADERS
    elif path not in LEGACY_PATHS:
        out += APP_HEADERS
    if path.startswith(NO_STORE_PREFIXES):
        out.append(("cache-control", "no-store"))
    return out


def host_of(value: Optional[str]) -> Optional[str]:
    """Host 헤더의 호스트 부분(소문자). 형식이 이상하거나 IPv6 표기면 None."""
    v = (value or "").strip().lower()
    if not v or v.startswith("["):
        return None
    if ":" in v:
        v, _, port = v.rpartition(":")
        if not port.isdigit() or ":" in v:
            return None
    return v or None


def allowed_hosts(settings) -> set:
    hosts = {"127.0.0.1", "localhost", "testserver"}
    if settings.public_host:
        hosts.add(settings.public_host.strip().lower())
    if settings.public_origin:
        name = urlsplit(settings.public_origin).hostname
        if name:
            hosts.add(name.lower())
    return hosts


def expected_origins(settings) -> set:
    """기대 Origin — `{http|https}://{127.0.0.1|localhost|PUBLIC_HOST}:{PORT}`(기본 포트면 생략), PUBLIC_ORIGIN, http://testserver."""
    scheme = "https" if settings.ssl_certfile else "http"
    default_port = 443 if scheme == "https" else 80
    port = "" if int(settings.port) == default_port else f":{int(settings.port)}"
    out = {"http://testserver"}
    for host in ("127.0.0.1", "localhost", settings.public_host.strip().lower()):
        if host:
            out.add(f"{scheme}://{host}{port}")
    if settings.public_origin:
        out.add(settings.public_origin.strip().lower().rstrip("/"))
    return out


def is_local_client(host: Optional[str]) -> bool:
    """서버를 켠 컴퓨터에서 온 요청인가(127.0.0.0/8 · ::1 · IPv4 에 대응된 IPv6 · TestClient 기본값)."""
    if host == "testclient":
        return True
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def is_local_request(scope, headers, settings) -> bool:
    """기존 /api/* 를 받아도 되는 요청인가 — TCP 상대가 루프백이고, 리버스 프록시를 거친 흔적이 없다."""
    if not is_local_client((scope.get("client") or (None,))[0]):
        return False
    if any(name in headers for name in FORWARD_HEADERS):
        return False   # 같은 컴퓨터의 프록시가 넘긴 요청 — 상대는 127.0.0.1 이지만 실제 클라이언트는 밖에 있다
    if settings.public_origin and host_of(headers.get("host")) not in LOCAL_HOST_NAMES:
        return False   # PUBLIC_ORIGIN(프록시 뒤 공개 주소)으로 들어온 요청 — 프록시가 전달 헤더를 붙이지 않아도 막는다
    return True


def settings_of(scope):
    """World 가 쓰는 설정 — 오류 처리기도 쓴다."""
    return _settings(scope)


def _settings(scope):
    """World 가 쓰는 설정(시험이 바꿔 끼운 값 포함). 서버 시작 절차 전이면 환경변수에서 한 번 읽는다."""
    global _fallback_settings
    app = scope.get("app")
    world = getattr(getattr(app, "state", None), "world", None)
    if world is not None:
        return world.settings
    if _fallback_settings is None:
        from ..config import load_settings
        _fallback_settings = load_settings()
    return _fallback_settings


def problem(scope, settings) -> Optional[tuple]:
    """막아야 하면 (HTTP 상태, 코드, 메시지)."""
    path, method = canonical(scope["path"]), scope["method"]
    headers = Headers(scope=scope)
    if path == HEALTH_PATH and method in ("GET", "HEAD"):
        return None
    if host_of(headers.get("host")) not in allowed_hosts(settings):
        return 400, "BAD_HOST", "허용하지 않는 주소로 들어온 요청입니다."
    if not settings.demo_api_enabled and (path in LEGACY_PATHS or is_demo_path(path)):
        return 404, "NOT_FOUND", "통합 시연 화면은 이 서버에서 닫혀 있습니다(DEMO_API_ENABLED=0)."
    if path == SELFTEST_PATH and not settings.serve_selftest:
        return 404, "NOT_FOUND", "대상을 찾을 수 없습니다."
    if path in LEGACY_PATHS and not is_local_request(scope, headers, settings):
        return 403, "DEMO_LOCAL_ONLY", "통합 시연 화면의 기능은 서버를 켠 컴퓨터에서만 쓸 수 있습니다."
    if method in MUTATING:
        origin = headers.get("origin")
        if origin is not None and origin.strip().lower().rstrip("/") not in expected_origins(settings):
            return 403, "BAD_ORIGIN", "다른 사이트에서 보낸 요청은 받지 않습니다."
        site = headers.get("sec-fetch-site")
        if site is not None and site.strip().lower() not in ("same-origin", "none"):
            return 403, "BAD_ORIGIN", "다른 사이트에서 보낸 요청은 받지 않습니다."
    return None


class GuardMiddleware:
    """순수 ASGI 미들웨어 — 본문을 읽기 전에 막고, 모든 응답(오류 포함)에 헤더를 붙인다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = _settings(scope)
        extra = headers_for(scope["path"])
        note_proxy(scope, settings)
        blocked = problem(scope, settings)
        if blocked:
            status, code, message = blocked
            if code == "BAD_HOST":
                note_bad_host(Headers(scope=scope).get("host"))
            body = json.dumps({"ok": False, "error": {"code": code, "message": message}}, ensure_ascii=False).encode("utf-8")
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
                        + [(k.encode(), v.encode()) for k, v in extra]})
            await send({"type": "http.response.body", "body": body})
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                h = MutableHeaders(scope=message)
                for k, v in extra:
                    if k not in h:
                        h.append(k, v)
            await send(message)

        await self.app(scope, receive, send_with_headers)
