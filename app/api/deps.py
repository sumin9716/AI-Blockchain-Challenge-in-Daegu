"""라우터 공용 의존성: World 꺼내기 · 세션(시민 구청 창구 · 관리자 역할 · 단말) · 클라이언트 키 · 쿠키 · 주소 형식.

세션 의존성은 **경로 데코레이터에** 단다(`dependencies=[Depends(admin_role("issuer"))]`). 시험
(tests/test_permissions.py)이 `app.routes` 를 훑어 모든 관리자·단말·구청 창구 경로에 검사가 달렸는지 본다.
의존성이 찾은 세션은 `request.state.{citizen,admin,pos}` 에 넣고, 경로 함수는 `deps.admin(request)` 처럼 꺼낸다.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from fastapi import Request

from ..config import ADMIN_ROLES
from ..services import codes, sessions

# 쿠키 이름 · Path(5.1). 시민 세션은 구청 창구에만 실려 은행 창구·결제·지갑 조회로는 가지 않는다.
COOKIES = {
    "citizen": ("dg_citizen", "/api/citizen/office"),
    "admin": ("dg_admin", "/api/admin"),
    "pos": ("dg_pos", "/api/pos"),
}
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def get_world(request: Request):
    return request.app.state.world


def client_key(request: Request) -> str:
    """속도 제한·로그인 잠금의 클라이언트 키. IPv6 는 /64 대역으로 묶는다 — 가정·휴대폰 하나가 /64 를 통째로 받으므로,
    주소 끝을 바꿔 가며 잠금(단말 PIN 등)을 피하지 못하게. IPv4 에 실린 IPv6(::ffff:a.b.c.d)는 IPv4 로 본다."""
    host = request.client.host if request.client else "unknown"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        if not ip.is_loopback:
            return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return host


def _session(request: Request, kind: str) -> dict:
    name, _ = COOKIES[kind]
    sess = sessions.get(get_world(request), kind, request.cookies.get(name))
    setattr(request.state, kind, sess)
    return sess


def citizen_session(request: Request) -> dict:
    """구청 창구 세션(모의 본인확인)."""
    return _session(request, "citizen")


def pos_session(request: Request) -> dict:
    """가맹점 단말 세션."""
    return _session(request, "pos")


_ROLE_DEPS: dict = {}


def admin_role(*roles: str):
    """관리자 세션 + 역할 검사 의존성. 같은 역할 묶음이면 같은 함수를 돌려준다(시험이 `.roles` 를 읽는다)."""
    roles = tuple(roles) or ADMIN_ROLES
    unknown = [r for r in roles if r not in ADMIN_ROLES]
    if unknown:
        raise ValueError(f"모르는 역할: {unknown}")
    key = frozenset(roles)
    if key in _ROLE_DEPS:
        return _ROLE_DEPS[key]
    needed = "·".join(sessions.ROLE_SHORT[r] for r in ADMIN_ROLES if r in key)

    def require(request: Request) -> dict:
        sess = _session(request, "admin")
        if sess["role"] not in key:
            raise codes.error("FORBIDDEN_ROLE", f"이 기능은 {needed} 권한이 필요합니다.")
        return sess

    require.roles = key
    require.__name__ = "admin_role_" + "_".join(r for r in ADMIN_ROLES if r in key)
    _ROLE_DEPS[key] = require
    return require


ANY_ADMIN = admin_role(*ADMIN_ROLES)


def citizen(request: Request) -> dict:
    return request.state.citizen


def admin(request: Request) -> dict:
    return request.state.admin


def pos(request: Request) -> dict:
    return request.state.pos


# 쿠키 ----------------------------------------------------------


def is_https(request: Request) -> bool:
    """브라우저가 https 로 연 요청인가 — 세션 쿠키의 Secure 기준.

    uvicorn 이 본 scheme 이 https 이면(직접 TLS, 또는 TRUSTED_PROXY 가 넘긴 X-Forwarded-Proto) 그렇다. 리버스 프록시
    (Render 등)가 그 헤더를 넘기지 않거나 프록시 주소를 TRUSTED_PROXY 로 믿지 않아 앱에는 http 로 보여도,
    공개 주소(PUBLIC_ORIGIN — 없으면 RENDER_EXTERNAL_URL)가 https 이고 요청의 Host 가 그 호스트면 브라우저는 https 로 연 것이다.
    """
    if request.url.scheme == "https":
        return True
    origin = get_world(request).settings.public_origin
    if not origin.lower().startswith("https://"):
        return False
    from .guards import host_of

    return host_of(request.headers.get("host")) == (urlsplit(origin).hostname or "").lower()


def set_session_cookie(response, request: Request, kind: str, token: str, max_age: int) -> None:
    """`HttpOnly; SameSite=Strict; Path=<경로>`, https 로 연 요청일 때만 Secure(로컬 http 와 TestClient 에서도 실리게)."""
    name, path = COOKIES[kind]
    response.set_cookie(name, token, max_age=max_age, path=path, httponly=True, samesite="strict",
                        secure=is_https(request))


def clear_session_cookie(response, request: Request, kind: str) -> None:
    name, path = COOKIES[kind]
    response.delete_cookie(name, path=path, httponly=True, samesite="strict", secure=is_https(request))


# 입력 형식 -------------------------------------------------------


def checksum_address(value, field: str = "주소") -> str:
    """0x + 40자리 16진 주소를 EIP-55 로 바꾼다. 형식이 틀리거나 대소문자 섞인 주소의 체크섬이 틀리면 422."""
    from eth_utils import is_address, to_checksum_address

    if not isinstance(value, str) or not ADDRESS_RE.match(value) or not is_address(value):
        raise codes.error("BAD_REQUEST", f"입력값이 올바르지 않습니다: {field}", 422)
    return to_checksum_address(value)
