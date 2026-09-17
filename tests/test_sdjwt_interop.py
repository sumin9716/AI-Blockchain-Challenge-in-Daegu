"""독립 구현체와의 상호운용성: OpenWallet Foundation Labs `sd-jwt`(IETF SD-JWT 표준 공저자 구현).

우리 발급·제시물을 그쪽 검증기가 받아들이는지, 그쪽 발급·제시물을 우리 검증기가 받아들이는지 양방향으로 확인한다.
개발용 테스트다: `pip install sd-jwt` 가 없으면 건너뛴다.
"""
import time

import pytest

pytest.importorskip("sd_jwt")
from jwcrypto.jwk import JWK  # noqa: E402
from sd_jwt.common import SDObj  # noqa: E402
from sd_jwt.holder import SDJWTHolder  # noqa: E402
from sd_jwt.issuer import SDJWTIssuer  # noqa: E402
from sd_jwt.verifier import SDJWTVerifier  # noqa: E402

from app import sdjwt  # noqa: E402

AUD = "urn:daegu:program:daegu-child-meal"
CLAIMS = {"guardian_name": "김보호", "household_income_band": "소득 하위 구간", "child_meal_eligible": True, "resident_of": "대구광역시"}


def to_jwcrypto(key) -> JWK:
    return JWK(**sdjwt.private_jwk(key))


def test_their_verifier_accepts_our_presentation():
    issuer, holder = sdjwt.generate_key(), sdjwt.generate_key()
    token = sdjwt.issue(issuer_key=issuer, issuer_kid="daegu-seogu#k1", iss="https://seo.daegu.example",
                        vct="urn:daegu:credential:child-meal:1", selective_claims=CLAIMS,
                        fixed_claims={"status": {"status_list": {"idx": 7, "uri": "evm:x#daegu-seogu"}}},
                        holder_jwk=sdjwt.public_jwk(holder), lifetime_seconds=3600)
    pres = sdjwt.present(token, disclose={"child_meal_eligible", "resident_of"}, holder_key=holder, aud=AUD, nonce="n-1")

    issuer_pub = JWK(**sdjwt.public_jwk(issuer))
    seen = {}

    def get_key(iss, header):
        seen.update(iss=iss, kid=header.get("kid"), typ=header.get("typ"))
        return issuer_pub

    payload = SDJWTVerifier(pres, get_key, expected_aud=AUD, expected_nonce="n-1").get_verified_payload()
    assert payload["child_meal_eligible"] is True and payload["resident_of"] == "대구광역시"
    assert "guardian_name" not in payload and "household_income_band" not in payload
    assert payload["status"]["status_list"]["idx"] == 7
    assert seen == {"iss": "https://seo.daegu.example", "kid": "daegu-seogu#k1", "typ": "dc+sd-jwt"}


def test_their_verifier_rejects_our_tampered_presentation():
    issuer, holder = sdjwt.generate_key(), sdjwt.generate_key()
    token = sdjwt.issue(issuer_key=issuer, issuer_kid="k", iss="i", vct="v", selective_claims=CLAIMS, fixed_claims={},
                        holder_jwk=sdjwt.public_jwk(holder), lifetime_seconds=3600)
    pres = sdjwt.present(token, disclose={"child_meal_eligible", "resident_of"}, holder_key=holder, aud=AUD, nonce="n")
    jwt_part, d1, _d2, kb = pres.split("~")
    with pytest.raises(ValueError, match="digest"):
        SDJWTVerifier(f"{jwt_part}~{d1}~{kb}", lambda *_: JWK(**sdjwt.public_jwk(issuer)), expected_aud=AUD, expected_nonce="n")
    with pytest.raises(ValueError, match="nonce"):
        SDJWTVerifier(pres, lambda *_: JWK(**sdjwt.public_jwk(issuer)), expected_aud=AUD, expected_nonce="other")


def test_our_verifier_accepts_their_issuance_and_presentation():
    issuer, holder = sdjwt.generate_key(), sdjwt.generate_key()
    now = int(time.time())
    user_claims = {"iss": "https://seo.daegu.example", "iat": now, "exp": now + 3600, "vct": "urn:daegu:credential:child-meal:1",
                   **{SDObj(k): v for k, v in CLAIMS.items()}}
    their_issuer = SDJWTIssuer(user_claims, to_jwcrypto(issuer), holder_key=JWK(**sdjwt.public_jwk(holder)), sign_alg="ES256",
                               add_decoy_claims=True, extra_header_parameters={"typ": "dc+sd-jwt", "kid": "daegu-seogu"})
    their_holder = SDJWTHolder(their_issuer.sd_jwt_issuance)
    their_holder.create_presentation({"child_meal_eligible": True, "resident_of": True}, nonce="n-2", aud=AUD,
                                     holder_key=to_jwcrypto(holder), sign_alg="ES256")

    out = sdjwt.verify(their_holder.sd_jwt_presentation, resolve_issuer_jwk=lambda kid: sdjwt.public_jwk(issuer),
                       aud=AUD, nonce="n-2")
    assert out.disclosed == {"child_meal_eligible": True, "resident_of": "대구광역시"}
    assert out.undisclosed_count >= 2

    # 우리 지갑도 그쪽이 발급한 증명을 읽고 다시 제시할 수 있다
    assert sdjwt.list_claims(their_issuer.sd_jwt_issuance)["guardian_name"] == "김보호"
    ours = sdjwt.present(their_issuer.sd_jwt_issuance, disclose={"resident_of"}, holder_key=holder, aud=AUD, nonce="n-3")
    assert sdjwt.verify(ours, resolve_issuer_jwk=lambda kid: sdjwt.public_jwk(issuer), aud=AUD, nonce="n-3").disclosed == {"resident_of": "대구광역시"}
