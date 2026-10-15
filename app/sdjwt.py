"""SD-JWT(IETF Selective Disclosure for JWTs) 최소 구현.

발급: 선택 공개 클레임을 disclosure로 떼어내고, 그 해시만 서명된 JWT의 `_sd`에 넣는다.
제시: 보유자가 공개할 disclosure만 골라 붙이고, 보유자 키로 Key Binding JWT를 서명한다.
검증: 발급자 서명 → disclosure 해시 대조 → KB-JWT(aud·nonce·sd_hash) 순으로 확인한다.

서명 알고리즘은 ES256(P-256). 발급자 공개키는 RFC 7638 지문으로 온체인 신뢰 목록과 대조한다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

SD_JWT_TYP = "dc+sd-jwt"
KB_JWT_TYP = "kb+jwt"
_RESERVED = {"iss", "iat", "exp", "nbf", "vct", "cnf", "status", "_sd", "_sd_alg"}


class VerificationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class VerifiedPresentation:
    issuer_kid: str
    iss: str
    vct: str
    exp: int
    disclosed: dict
    status: Optional[dict]
    holder_jwk: dict
    undisclosed_count: int = field(default=0)


# ── 인코딩 ─────────────────────────────────────────────


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sha256_b64u(text: str) -> str:
    return b64u(hashlib.sha256(text.encode("ascii")).digest())


# ── 키 ─────────────────────────────────────────────────


def generate_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def public_jwk(key) -> dict:
    pub = key.public_key() if isinstance(key, ec.EllipticCurvePrivateKey) else key
    n = pub.public_numbers()
    return {"kty": "EC", "crv": "P-256", "x": b64u(n.x.to_bytes(32, "big")), "y": b64u(n.y.to_bytes(32, "big"))}


def private_jwk(key: ec.EllipticCurvePrivateKey) -> dict:
    d = key.private_numbers().private_value
    return {**public_jwk(key), "d": b64u(d.to_bytes(32, "big"))}


def key_from_private_jwk(jwk: dict) -> ec.EllipticCurvePrivateKey:
    d = int.from_bytes(b64u_decode(jwk["d"]), "big")
    return ec.derive_private_key(d, ec.SECP256R1())


def jwk_to_public_key(jwk: dict) -> ec.EllipticCurvePublicKey:
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise VerificationError("BAD_KEY", "P-256 공개키가 아닙니다.")
    x = int.from_bytes(b64u_decode(jwk["x"]), "big")
    y = int.from_bytes(b64u_decode(jwk["y"]), "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


def jwk_thumbprint(jwk: dict) -> bytes:
    """RFC 7638: 필수 멤버만, 사전순, 공백 없이 직렬화한 SHA-256."""
    canonical = json.dumps({k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).digest()


# ── disclosure ─────────────────────────────────────────


def make_disclosure(name: str, value) -> str:
    salt = b64u(secrets.token_bytes(16))
    raw = json.dumps([salt, name, value], ensure_ascii=False, separators=(",", ":"))
    return b64u(raw.encode("utf-8"))


def decode_disclosure(disclosure: str) -> tuple[str, str, object]:
    try:
        salt, name, value = json.loads(b64u_decode(disclosure))
    except (ValueError, TypeError) as exc:
        raise VerificationError("BAD_DISCLOSURE", "형식이 잘못된 disclosure가 있습니다.") from exc
    if not isinstance(name, str):
        raise VerificationError("BAD_DISCLOSURE", "형식이 잘못된 disclosure가 있습니다.")
    return salt, name, value


def disclosure_digest(disclosure: str) -> str:
    return _sha256_b64u(disclosure)


# ── 발급 ───────────────────────────────────────────────


def issue(
    *,
    issuer_key: ec.EllipticCurvePrivateKey,
    issuer_kid: str,
    iss: str,
    vct: str,
    selective_claims: dict,
    fixed_claims: dict,
    holder_jwk: dict,
    lifetime_seconds: int,
    decoys: int = 3,
    now: Optional[int] = None,
) -> str:
    """`<발급자 JWT>~<disclosure>~...~` 형태의 SD-JWT를 돌려준다."""
    now = int(time.time()) if now is None else now
    disclosures = [make_disclosure(k, v) for k, v in selective_claims.items()]
    digests = [disclosure_digest(d) for d in disclosures]
    # 가짜 해시를 섞어 클레임 개수를 숨기고, 정렬해 클레임 순서도 숨긴다.
    digests += [b64u(hashlib.sha256(secrets.token_bytes(32)).digest()) for _ in range(decoys)]
    digests.sort()

    payload = {
        "iss": iss,
        "iat": now,
        "exp": now + lifetime_seconds,
        "vct": vct,
        "cnf": {"jwk": holder_jwk},
        "_sd": digests,
        "_sd_alg": "sha-256",
        **fixed_claims,
    }
    token = jwt.encode(payload, issuer_key, algorithm="ES256", headers={"kid": issuer_kid, "typ": SD_JWT_TYP})
    return token + "~" + "".join(d + "~" for d in disclosures)


def list_claims(sd_jwt: str) -> dict:
    """보유자 지갑용: 자기가 가진 SD-JWT의 모든 클레임 이름과 값을 펼친다."""
    return {name: value for _, name, value in (decode_disclosure(d) for d in sd_jwt.split("~")[1:] if d)}


# ── 제시 ───────────────────────────────────────────────


def present(sd_jwt: str, *, disclose: set[str], holder_key, aud: str, nonce: str, now: Optional[int] = None) -> str:
    now = int(time.time()) if now is None else now
    issuer_jwt, *rest = sd_jwt.split("~")
    chosen = [d for d in rest if d and decode_disclosure(d)[1] in disclose]
    missing = disclose - {decode_disclosure(d)[1] for d in chosen}
    if missing:
        raise ValueError(f"증명에 없는 항목입니다: {', '.join(sorted(missing))}")

    sd_part = issuer_jwt + "~" + "".join(d + "~" for d in chosen)
    kb = jwt.encode(
        {"iat": now, "aud": aud, "nonce": nonce, "sd_hash": _sha256_b64u(sd_part)},
        holder_key,
        algorithm="ES256",
        headers={"typ": KB_JWT_TYP},
    )
    return sd_part + kb


# ── 검증 ───────────────────────────────────────────────


def verify(
    presentation: str,
    *,
    resolve_issuer_jwk: Callable[[str], dict],
    aud: str,
    nonce: str,
    max_kb_age: int = 300,
    now: Optional[int] = None,
    kb_leeway: int = 0,
) -> VerifiedPresentation:
    """`resolve_issuer_jwk(kid)`는 신뢰할 수 있는 발급자 공개키를 돌려주거나 VerificationError를 던진다.

    kb_leeway: KB-JWT 의 `iat` 가 이 서버 시계보다 앞서도 받아 주는 폭(초). 폰 시계가 조금 빨라도 거절하지 않으려는 것이다.
    발급자 JWT 의 `exp` 판단에는 쓰지 않는다(그쪽은 늘 0초).
    """
    now = int(time.time()) if now is None else now
    if not isinstance(presentation, str) or not presentation.isascii():
        # SD-JWT 는 base64url · '~' · '.' 뿐이다. 다른 글자가 섞이면 해시(ASCII 인코딩) 단계에서 500 이 나지 않게 먼저 거른다
        raise VerificationError("MALFORMED", "증명 형식이 잘못됐습니다.")
    parts = presentation.split("~")
    if len(parts) < 2 or not parts[-1]:
        raise VerificationError("KB_MISSING", "보유자 서명(Key Binding)이 없습니다. 탈취된 증명일 수 있습니다.")
    issuer_jwt, *disclosures, kb_jwt = parts

    try:
        header = jwt.get_unverified_header(issuer_jwt)
    except jwt.PyJWTError as exc:
        raise VerificationError("MALFORMED", "증명 형식이 잘못됐습니다.") from exc
    if header.get("typ") != SD_JWT_TYP or header.get("alg") != "ES256":
        raise VerificationError("MALFORMED", "지원하지 않는 증명 형식입니다.")

    kid = header.get("kid", "")
    issuer_jwk = resolve_issuer_jwk(kid)
    try:
        payload = jwt.decode(
            issuer_jwt,
            jwk_to_public_key(issuer_jwk),
            algorithms=["ES256"],
            options={"require": ["iss", "iat", "exp"], "verify_aud": False},
            leeway=0,
        )
    except jwt.ExpiredSignatureError as exc:
        raise VerificationError("EXPIRED", "유효기간이 지난 증명입니다.") from exc
    except jwt.PyJWTError as exc:
        raise VerificationError("BAD_ISSUER_SIGNATURE", "발급기관 서명이 맞지 않습니다. 위·변조된 증명입니다.") from exc

    signed = set(payload.get("_sd", []))
    claims: dict = {}
    for d in disclosures:
        if disclosure_digest(d) not in signed:
            raise VerificationError("DISCLOSURE_NOT_SIGNED", "발급기관이 서명하지 않은 항목이 끼어 있습니다.")
        _, name, value = decode_disclosure(d)
        if name in claims or name in _RESERVED:
            raise VerificationError("BAD_DISCLOSURE", f"허용되지 않는 항목입니다: {name}")
        claims[name] = value

    holder_jwk = (payload.get("cnf") or {}).get("jwk")
    if not holder_jwk:
        raise VerificationError("KB_MISSING", "보유자 키가 증명에 묶여 있지 않습니다.")
    try:
        if jwt.get_unverified_header(kb_jwt).get("typ") != KB_JWT_TYP:
            raise VerificationError("BAD_KB", "보유자 서명 형식이 잘못됐습니다.")
        try:
            holder_key = jwk_to_public_key(holder_jwk)
        except VerificationError as exc:   # 증명에 묶인 보유자 키가 P-256 이 아니다 — 발급기관 키 문제(trust)가 아니라 보유자 단계
            raise VerificationError("BAD_KB", "증명에 묶인 보유자 키 형식이 잘못됐습니다.") from exc
        kb = jwt.decode(
            kb_jwt,
            holder_key,
            algorithms=["ES256"],
            audience=aud,
            options={"require": ["iat", "aud", "nonce", "sd_hash"]},
            leeway=kb_leeway,
        )
        kb_iat = int(kb["iat"])   # 목록·문자열 같은 이상한 값은 아래에서 BAD_KB 로 잡힌다
    except jwt.InvalidAudienceError as exc:
        raise VerificationError("WRONG_AUDIENCE", "다른 기관 앞으로 제시된 증명입니다.") from exc
    except jwt.PyJWTError as exc:
        raise VerificationError("BAD_KB", "보유자 서명이 맞지 않습니다. 증명 소유자가 아닙니다.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        # cnf.jwk 가 곡선 밖의 점이거나 멤버가 빠짐, iat 가 정수가 아님 — 예전에는 요청 번호를 소비한 뒤 500 이 났다
        raise VerificationError("BAD_KB", "보유자 서명 형식이 잘못됐습니다.") from exc

    if kb["nonce"] != nonce:
        raise VerificationError("REPLAY", "이미 사용된 제시입니다(nonce 불일치).")
    if abs(now - kb_iat) > max_kb_age:
        raise VerificationError("STALE", "제시 시각이 너무 오래됐습니다.")
    sd_part = issuer_jwt + "~" + "".join(d + "~" for d in disclosures)
    if kb["sd_hash"] != _sha256_b64u(sd_part):
        raise VerificationError("TAMPERED", "제시 후 항목이 바뀌었습니다.")

    return VerifiedPresentation(
        issuer_kid=kid,
        iss=payload["iss"],
        vct=payload.get("vct", ""),
        exp=int(payload["exp"]),
        disclosed=claims,
        status=payload.get("status"),
        holder_jwk=holder_jwk,
        undisclosed_count=len(signed) - len(disclosures),
    )
