"""sdjwt.verify 의 보강(설계 4.3): KB 블록의 형식 오류는 500 이 아니라 BAD_KB, kb_leeway 는 KB-JWT 에만 걸린다."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app import sdjwt
from app.sdjwt import VerificationError

AUD = "urn:daegu:program:daegu-child-meal"


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _issue(holder_jwk, *, lifetime=3600, now=None):
    issuer = sdjwt.generate_key()
    token = sdjwt.issue(issuer_key=issuer, issuer_kid="daegu-seogu", iss="https://seo.daegu.example/issuer",
                        vct="urn:test", selective_claims={"child_meal_eligible": True, "resident_of": "대구광역시"},
                        fixed_claims={}, holder_jwk=holder_jwk, lifetime_seconds=lifetime, now=now)
    jwk = sdjwt.public_jwk(issuer)
    return token, (lambda kid: jwk)


def _kb(holder, sd_part: str, **payload) -> str:
    """PyJWT 를 거치지 않고 KB-JWT 를 조립한다 — iat 에 목록 같은 이상한 값을 넣을 수 있게."""
    head = _b64u(json.dumps({"alg": "ES256", "typ": "kb+jwt"}, separators=(",", ":")).encode())
    body = _b64u(json.dumps({"aud": AUD, "nonce": "n1", "sd_hash": sdjwt._sha256_b64u(sd_part), **payload},
                            separators=(",", ":")).encode())
    r, s = decode_dss_signature(holder.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{body}.{_b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _sd_part(token: str) -> str:
    return token.split("~")[0] + "~" + "".join(d + "~" for d in token.split("~")[1:] if d)


def test_kb_parse_errors_are_bad_kb():
    holder = sdjwt.generate_key()
    good_jwk = sdjwt.public_jwk(holder)

    # 1) 증명에 묶인 보유자 키(cnf.jwk)가 곡선 밖의 점 — 예전에는 ValueError 가 새어 나가 500 이 났다
    off_curve = dict(good_jwk, y=_b64u((int.from_bytes(sdjwt.b64u_decode(good_jwk["y"]), "big") ^ 1).to_bytes(32, "big")))
    token, resolve = _issue(off_curve)
    pres = _sd_part(token) + _kb(holder, _sd_part(token), iat=int(time.time()))
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")
    assert e.value.code == "BAD_KB"

    # 2) cnf.jwk 의 멤버가 빠짐(KeyError) · P-256 이 아님(BAD_KEY → 보유자 단계의 BAD_KB)
    for broken in ({"kty": "EC", "crv": "P-256", "x": good_jwk["x"]}, {"kty": "RSA", "n": "AQAB", "e": "AQAB"}):
        token, resolve = _issue(broken)
        pres = _sd_part(token) + _kb(holder, _sd_part(token), iat=int(time.time()))
        with pytest.raises(VerificationError) as e:
            sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")
        assert e.value.code == "BAD_KB"

    # 3) iat 가 목록 · 문자열 — PyJWT 가 TypeError 를 그대로 올리던 경우
    token, resolve = _issue(good_jwk)
    for iat in ([int(time.time())], "어제"):
        pres = _sd_part(token) + _kb(holder, _sd_part(token), iat=iat)
        with pytest.raises(VerificationError) as e:
            sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")
        assert e.value.code == "BAD_KB", iat

    # 정상 KB 는 그대로 통과한다(기본값은 예전과 같다)
    pres = _sd_part(token) + _kb(holder, _sd_part(token), iat=int(time.time()))
    assert sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1").disclosed["resident_of"] == "대구광역시"


def test_kb_leeway_only_affects_kb():
    holder = sdjwt.generate_key()
    now = int(time.time())
    token, resolve = _issue(sdjwt.public_jwk(holder))

    # KB 의 iat 가 30초 앞섬: leeway 0 이면 BAD_KB(PyJWT 의 미래 검사), 60 이면 통과. 90초 앞서면 60 으로도 거절
    ahead = _sd_part(token) + _kb(holder, _sd_part(token), iat=now + 30)
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(ahead, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")
    assert e.value.code == "BAD_KB"
    assert sdjwt.verify(ahead, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1", kb_leeway=60)
    far = _sd_part(token) + _kb(holder, _sd_part(token), iat=now + 90)
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(far, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1", kb_leeway=60)
    assert e.value.code == "BAD_KB"

    # 발급자 JWT 의 exp 는 kb_leeway 와 상관없이 0초 허용 — 1초 전에 끝난 증명은 leeway 60 이어도 EXPIRED
    expired, resolve2 = _issue(sdjwt.public_jwk(holder), lifetime=10, now=now - 11)
    pres = _sd_part(expired) + _kb(holder, _sd_part(expired), iat=now)
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve2, aud=AUD, nonce="n1", kb_leeway=60)
    assert e.value.code == "EXPIRED"


def test_non_ascii_presentation_is_malformed():
    """SD-JWT 는 base64url · '~' · '.' 뿐이다 — 다른 글자가 섞이면 해시 단계의 인코딩 오류(500) 대신 MALFORMED."""
    holder = ec.generate_private_key(ec.SECP256R1())
    token, resolve = _issue(sdjwt.public_jwk(holder))
    issuer_jwt, *disclosures = [p for p in token.split("~") if p]
    for bad in (issuer_jwt + "~é~" + "~".join(disclosures) + "~kb", token + "ü.kb"):
        with pytest.raises(VerificationError) as e:
            sdjwt.verify(bad, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")
        assert e.value.code == "MALFORMED"
