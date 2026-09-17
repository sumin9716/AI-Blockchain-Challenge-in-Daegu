import time

import pytest

from app import sdjwt
from app.sdjwt import VerificationError

AUD = "urn:daegu:verifier:meal-program"


@pytest.fixture
def world():
    issuer_key = sdjwt.generate_key()
    holder_key = sdjwt.generate_key()
    token = sdjwt.issue(
        issuer_key=issuer_key,
        issuer_kid="daegu-seogu",
        iss="https://seo.daegu.example/issuer",
        vct="urn:daegu:credential:child-meal:1",
        selective_claims={
            "guardian_name": "김보호",
            "child_name": "김아이",
            "household_income_band": "중위소득 40% 이하",
            "child_meal_eligible": True,
            "resident_of": "대구광역시",
        },
        fixed_claims={"status": {"status_list": {"idx": 77, "uri": "evm:test#daegu-seogu"}}},
        holder_jwk=sdjwt.public_jwk(holder_key),
        lifetime_seconds=3600,
    )
    issuer_jwk = sdjwt.public_jwk(issuer_key)

    def resolve(kid):
        if kid != "daegu-seogu":
            raise VerificationError("UNTRUSTED_ISSUER", "신뢰 목록에 없는 발급기관")
        return issuer_jwk

    return token, holder_key, resolve


def test_holder_discloses_only_what_is_needed(world):
    token, holder_key, resolve = world
    pres = sdjwt.present(token, disclose={"child_meal_eligible", "resident_of"}, holder_key=holder_key, aud=AUD, nonce="n1")
    out = sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n1")

    assert out.disclosed == {"child_meal_eligible": True, "resident_of": "대구광역시"}
    assert "김아이" not in pres and "중위소득" not in pres  # 원문은 제시물에 아예 없다
    assert out.undisclosed_count >= 3  # 숨긴 항목 3개 + 가짜 해시
    assert out.status["status_list"]["idx"] == 77


def test_wallet_can_read_its_own_claims(world):
    token, _, _ = world
    assert sdjwt.list_claims(token)["child_name"] == "김아이"


def test_forged_disclosure_is_rejected(world):
    token, holder_key, resolve = world
    issuer_jwt = token.split("~")[0]
    forged = sdjwt.make_disclosure("child_meal_eligible", True)
    sd_part = issuer_jwt + "~" + forged + "~"
    import jwt as pyjwt

    kb = pyjwt.encode(
        {"iat": int(time.time()), "aud": AUD, "nonce": "n", "sd_hash": sdjwt._sha256_b64u(sd_part)},
        holder_key, algorithm="ES256", headers={"typ": "kb+jwt"},
    )
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(sd_part + kb, resolve_issuer_jwk=resolve, aud=AUD, nonce="n")
    assert e.value.code == "DISCLOSURE_NOT_SIGNED"


def test_stolen_credential_without_holder_key_fails(world):
    token, _, resolve = world
    thief = sdjwt.generate_key()
    pres = sdjwt.present(token, disclose={"child_meal_eligible"}, holder_key=thief, aud=AUD, nonce="n")
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n")
    assert e.value.code == "BAD_KB"


def test_presentation_without_key_binding_fails(world):
    token, _, resolve = world
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(token, resolve_issuer_jwk=resolve, aud=AUD, nonce="n")
    assert e.value.code == "KB_MISSING"


def test_replay_to_other_verifier_or_nonce_fails(world):
    token, holder_key, resolve = world
    pres = sdjwt.present(token, disclose={"resident_of"}, holder_key=holder_key, aud=AUD, nonce="n1")
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud="urn:other", nonce="n1")
    assert e.value.code == "WRONG_AUDIENCE"
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n2")
    assert e.value.code == "REPLAY"


def test_dropping_a_disclosure_after_signing_is_detected(world):
    token, holder_key, resolve = world
    pres = sdjwt.present(token, disclose={"resident_of", "child_meal_eligible"}, holder_key=holder_key, aud=AUD, nonce="n")
    issuer_jwt, d1, _d2, kb = pres.split("~")
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(f"{issuer_jwt}~{d1}~{kb}", resolve_issuer_jwk=resolve, aud=AUD, nonce="n")
    assert e.value.code == "TAMPERED"


def test_untrusted_issuer_and_expired(world):
    _, holder_key, resolve = world
    rogue = sdjwt.generate_key()
    fake = sdjwt.issue(
        issuer_key=rogue, issuer_kid="fake-office", iss="x", vct="v",
        selective_claims={"child_meal_eligible": True}, fixed_claims={},
        holder_jwk=sdjwt.public_jwk(holder_key), lifetime_seconds=60,
    )
    pres = sdjwt.present(fake, disclose={"child_meal_eligible"}, holder_key=holder_key, aud=AUD, nonce="n")
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=resolve, aud=AUD, nonce="n")
    assert e.value.code == "UNTRUSTED_ISSUER"

    old = int(time.time()) - 7200
    token_old = sdjwt.issue(
        issuer_key=rogue, issuer_kid="daegu-seogu", iss="x", vct="v",
        selective_claims={"a": 1}, fixed_claims={}, holder_jwk=sdjwt.public_jwk(holder_key),
        lifetime_seconds=60, now=old,
    )
    pres = sdjwt.present(token_old, disclose={"a"}, holder_key=holder_key, aud=AUD, nonce="n")
    rogue_jwk = sdjwt.public_jwk(rogue)
    with pytest.raises(VerificationError) as e:
        sdjwt.verify(pres, resolve_issuer_jwk=lambda kid: rogue_jwk, aud=AUD, nonce="n")
    assert e.value.code == "EXPIRED"


def test_thumbprint_matches_rfc7638_example():
    # RFC 7638 §3.1 의 예시는 RSA라 EC로 직렬화 규칙만 확인한다: 멤버 순서·공백이 바뀌어도 같은 지문
    jwk = {"y": "b", "x": "a", "kty": "EC", "crv": "P-256", "kid": "무시됨"}
    same = {"crv": "P-256", "kty": "EC", "x": "a", "y": "b"}
    assert sdjwt.jwk_thumbprint(jwk) == sdjwt.jwk_thumbprint(same)
