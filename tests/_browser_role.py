"""pytest 의 "브라우저 역할" — 시민 지갑을 흉내 낸다(설계 8.1).

PyJWT 로 KB-JWT 를 만들지 않는다. WebCrypto 와 같은 방식으로 서명 입력을 직접 조립하고(`JSON.stringify` 처럼 공백 없는 JSON),
cryptography 로 서명한 DER 을 r‖s 64바이트로 바꿔 붙인다 — 서버가 "브라우저가 만든 것"을 받아들이는지 보는 시험이다.
보유자 키(P-256)와 결제 키(secp256k1)는 이 객체 안에만 있고 서버로 보내지 않는다(서버에는 공개키·서명만 간다).

시민 앱 지갑(app/web/shared/wallet.js)과 같은 규칙을 지킨다: 요청 번호 끝이 자기 주소가 아니면 제시하지 않고,
주소 서명·취소 서명의 문장은 서버가 준 문장이 아니라 스스로 같은 틀로 만든다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Iterable, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from eth_account import Account
from eth_account.messages import encode_defunct

PROGRAM_AUD = "urn:daegu:program:daegu-child-meal"
NEED = ("child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children")


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _json(obj) -> bytes:
    """브라우저의 JSON.stringify 와 같은 모양(공백 없음, UTF-8)."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def now() -> int:
    return int(time.time())


def address_message(address: str, nonce: str, aud: str = PROGRAM_AUD) -> str:
    """지갑이 스스로 만드는 주소 주인 서명 문장(설계 6.3)."""
    return f"대구 증명지갑 지원 신청\n받는 주소: {address}\n요청 번호: {nonce}\n받는 곳: {aud}"


def decline_message(code: str, request_id: str, address: str) -> str:
    """지갑이 스스로 만드는 결제 취소 문장(설계 5.3)."""
    return f"대구 증명지갑 결제 취소\n결제 번호: {code}\n요청: {request_id}\n지갑 주소: {address}"


class BrowserWallet:
    def __init__(self):
        self.holder = ec.generate_private_key(ec.SECP256R1())   # 보유자 키 — 서버로 보내지 않는다
        self.pay = Account.create()                             # 결제 키 — 서버로 보내지 않는다

    # 공개 정보 -------------------------------------------------

    @property
    def address(self) -> str:
        return self.pay.address

    def public_jwk(self) -> dict:
        n = self.holder.public_key().public_numbers()
        return {"kty": "EC", "crv": "P-256", "x": b64u(n.x.to_bytes(32, "big")), "y": b64u(n.y.to_bytes(32, "big"))}

    def thumbprint(self) -> str:
        jwk = self.public_jwk()
        canonical = json.dumps({k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def secrets(self) -> list:
        """서버 어디에도 나타나면 안 되는 값들(시험용): 보유자 키 d(정수·base64url·16진), 결제 개인키(16진)."""
        d = self.holder.private_numbers().private_value
        return [str(d), b64u(d.to_bytes(32, "big")), d.to_bytes(32, "big").hex(),
                self.pay.key.hex().removeprefix("0x")]

    # 서명 ----------------------------------------------------

    def _es256(self, signing_input: bytes) -> str:
        der = self.holder.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        return b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))   # WebCrypto 와 같은 IEEE P1363 r‖s

    def _jws(self, header: dict, payload: dict) -> str:
        head, body = b64u(_json(header)), b64u(_json(payload))
        return f"{head}.{body}.{self._es256(f'{head}.{body}'.encode('ascii'))}"

    def proof_jwt(self, aud: str, nonce: str, iat: Optional[int] = None, request_id: Optional[str] = None,
                  jwk: Optional[dict] = None) -> str:
        """키 소유 증명(openid4vci-proof+jwt) — 발급 신청·증명 받기 공용. jwk 는 시험에서 헤더를 바꿔 끼울 때만."""
        payload = {"aud": aud, "nonce": nonce, "iat": now() if iat is None else iat}
        if request_id is not None:
            payload["request_id"] = request_id
        return self._jws({"alg": "ES256", "typ": "openid4vci-proof+jwt", "jwk": jwk or self.public_jwk()}, payload)

    def present(self, sd_jwt: str, names: Iterable[str], aud: str, nonce: str, iat: Optional[int] = None,
                check_address: bool = True) -> str:
        """수동 조립한 KB-JWT 를 붙인 제시물. 번호 끝이 내 주소가 아니면 지갑처럼 거부한다(ValueError)."""
        if check_address and nonce.rpartition(".")[2] != self.address:
            raise ValueError("요청 번호 끝이 이 지갑 주소가 아닙니다 — 제시하지 않습니다.")
        names = set(names)
        issuer_jwt, *rest = sd_jwt.split("~")
        chosen = [d for d in rest if d and json.loads(b64u_decode(d))[1] in names]
        sd_part = issuer_jwt + "~" + "".join(d + "~" for d in chosen)
        sd_hash = b64u(hashlib.sha256(sd_part.encode("ascii")).digest())
        kb = self._jws({"alg": "ES256", "typ": "kb+jwt"},
                       {"iat": now() if iat is None else iat, "aud": aud, "nonce": nonce, "sd_hash": sd_hash})
        return sd_part + kb

    def address_proof(self, nonce: str, aud: str = PROGRAM_AUD) -> str:
        msg = address_message(self.address, nonce, aud)
        return "0x" + Account.sign_message(encode_defunct(text=msg), self.pay.key).signature.hex().removeprefix("0x")

    def sign_payment(self, typed_data: dict) -> str:
        """API 가 준 typed_data JSON 을 그대로 서명한다(ethers 가 받는 것과 같은 모양)."""
        signed = Account.sign_typed_data(self.pay.key, typed_data["domain"], typed_data["types"], typed_data["message"])
        return "0x" + signed.signature.hex().removeprefix("0x")

    def decline_proof(self, code: str, request_id: str) -> str:
        msg = decline_message(code, request_id, self.address)
        return "0x" + Account.sign_message(encode_defunct(text=msg), self.pay.key).signature.hex().removeprefix("0x")

    # 받은 증명 확인 ---------------------------------------------

    def credential_is_mine(self, sd_jwt: str) -> bool:
        """저장 전에 발급자 JWT 의 cnf.jwk 지문이 내 보유자 키 지문과 같은지 본다(설계 6.1)."""
        payload = json.loads(b64u_decode(sd_jwt.split("~")[0].split(".")[1]))
        jwk = payload["cnf"]["jwk"]
        canonical = json.dumps({k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest() == self.thumbprint()


# ── 행위자(브라우저 한 장씩) ─────────────────────────────────────
# 여러 행위자는 TestClient 를 따로 연다 — 쿠키가 섞이지 않게(설계 8.1). `with` 없이 만들어 서버 시작 절차(새 World)를
# 다시 돌리지 않고, 모듈의 `with TestClient(app)` 가 띄운 같은 World 를 쓴다.


def _client(app, client=None):
    from fastapi.testclient import TestClient

    return TestClient(app, client=client) if client else TestClient(app)


class Citizen:
    """시민 한 명의 브라우저: 쿠키 저장소 + 지갑(BrowserWallet). 서버에는 공개키와 서명만 보낸다."""

    def __init__(self, app, wallet: Optional[BrowserWallet] = None, client=None):
        self.http = _client(app, client)
        self.wallet = wallet or BrowserWallet()
        self.sd_jwt: Optional[str] = None

    @property
    def address(self) -> str:
        return self.wallet.address

    def login(self, resident_id: str) -> dict:
        r = self.http.post("/api/citizen/office/session", json={"resident_id": resident_id})
        assert r.status_code == 200, r.text
        return r.json()

    def office_nonce(self, purpose: str = "request", request_id: Optional[str] = None) -> dict:
        body = {"purpose": purpose} if request_id is None else {"purpose": purpose, "request_id": request_id}
        r = self.http.post("/api/citizen/office/challenge", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def request_credential(self, kind: str = "new", reason: Optional[str] = None, report_lost: bool = False,
                           holder_jwk: Optional[dict] = None, proof: Optional[str] = None):
        """① 서구청 자격 확인 신청 — 응답(Response) 그대로."""
        if proof is None:
            ch = self.office_nonce("request")
            proof = self.wallet.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"])
        return self.http.post("/api/citizen/office/credential-requests", json={
            "kind": kind, "holder_jwk": holder_jwk or self.wallet.public_jwk(), "proof_jwt": proof,
            "reason": reason, "report_lost": report_lost})

    def pickup(self, request_id: str):
        ch = self.office_nonce("pickup", request_id)
        proof = self.wallet.proof_jwt(ch["aud"], ch["nonce"], ch["server_time"], request_id=request_id)
        return self.http.post(f"/api/citizen/office/credential-requests/{request_id}/pickup", json={"proof_jwt": proof})

    def pickup_and_ack(self, request_id: str) -> dict:
        """자동 저장: 받기(키 증명) → cnf.jwk 가 내 키인지 확인 → 수령 확인(서버 사본 삭제)."""
        r = self.pickup(request_id)
        assert r.status_code == 200, r.text
        out = r.json()
        assert self.wallet.credential_is_mine(out["credential"]["sd_jwt"])
        a = self.http.post(f"/api/citizen/office/credential-requests/{request_id}/ack", json={"ack_token": out["ack_token"]})
        assert a.status_code == 200 and a.json() == {"ok": True, "deleted": True}, a.text
        self.sd_jwt = out["credential"]["sd_jwt"]
        return out["credential"]

    def challenge(self, address: Optional[str] = None):
        return self.http.post("/api/citizen/applications/challenge",
                              json={"program_id": "daegu-child-meal", "wallet_address": address or self.address})

    def apply(self, sd_jwt: Optional[str] = None, names=NEED, ch: Optional[dict] = None, iat: Optional[int] = None):
        """③ 지원금 받기: 주소 포함 요청 번호 → 제시(KB-JWT) + 주소 주인 서명. 응답(Response) 그대로."""
        if ch is None:
            r = self.challenge()
            assert r.status_code == 200, r.text
            ch = r.json()
        pres = self.wallet.present(sd_jwt or self.sd_jwt, names, ch["aud"], ch["nonce"], ch["server_time"] if iat is None else iat)
        return self.http.post("/api/citizen/applications", json={
            "nonce": ch["nonce"], "wallet_address": self.address, "address_signature": self.wallet.address_proof(ch["nonce"]),
            "presentation": pres})

    def lookup(self, code: str):
        return self.http.get(f"/api/citizen/pay/{code}", params={"address": self.address})

    def pay(self, code: str):
        """결제 번호 조회 → 확인 → 서명(EIP-712) → 승인. 응답(Response) 그대로."""
        r = self.lookup(code)
        assert r.status_code == 200, r.text
        typed = r.json()["typed_data"]
        return self.http.post(f"/api/citizen/pay/{code}/approve", json={
            "address": self.address, "nonce": typed["message"]["nonce"], "signature": self.wallet.sign_payment(typed)})

    def wallet_view(self) -> dict:
        r = self.http.get(f"/api/citizen/wallet/{self.address}")
        assert r.status_code == 200, r.text
        return r.json()

    def me(self) -> dict:
        r = self.http.get("/api/citizen/office/me")
        assert r.status_code == 200, r.text
        return r.json()


class Staff:
    """관리자 콘솔 한 장(역할 하나)."""

    def __init__(self, app, role: str, staff_name: Optional[str] = None, client=None):
        import app.main as main

        self.http = _client(app, client)
        self.role = role
        self.name = staff_name or {"issuer": "서구청 김담당", "operator": "iM뱅크 이담당", "city": "대구시 박담당",
                                   "auditor": "감사 최담당"}[role]
        r = self.http.post("/api/admin/session", json={"role": role, "password": main.world.settings.admin_password(role),
                                                       "staff_name": self.name})
        assert r.status_code == 200, r.text

    def get(self, path: str, **params):
        return self.http.get("/api/admin" + path, params=params or None)

    def post(self, path: str, body: Optional[dict] = None):
        return self.http.post("/api/admin" + path, json=body if body is not None else {})


class Pos:
    """가맹점 단말 한 대."""

    def __init__(self, app, shop_id: str, client=None):
        import app.main as main

        self.http = _client(app, client)
        self.shop_id = shop_id
        r = self.http.post("/api/pos/session", json={"shop_id": shop_id, "pin": main.world.settings.pos_pin})
        assert r.status_code == 200, r.text

    def request(self, amount: int):
        return self.http.post("/api/pos/payment-requests", json={"amount": amount})

    def new_code(self, amount: int) -> dict:
        r = self.request(amount)
        assert r.status_code == 201, r.text
        return r.json()

    def status(self, request_id: str) -> dict:
        r = self.http.get(f"/api/pos/payment-requests/{request_id}")
        assert r.status_code == 200, r.text
        return r.json()


def restaurants(app_world, n: int = 2) -> list:
    """서로 다른 서구 일반음식점 shop_id n 개(시험 가게)."""
    return [m["shop_id"] for m in app_world.merchants.whitelist.values() if m["type"] == "일반음식점"][:n]


def enroll(app, resident_id: str, issuer: Optional[Staff] = None, citizen: Optional[Citizen] = None):
    """본인확인 → 신청 → 서구청 승인 → 자동 저장 → 지원 신청까지. (citizen, 지원 신청 응답 JSON)."""
    citizen = citizen or Citizen(app)
    issuer = issuer or Staff(app, "issuer")
    citizen.login(resident_id)
    r = citizen.request_credential()
    assert r.status_code == 201, r.text
    rid = r.json()["request"]["request_id"]
    a = issuer.post(f"/issuer/requests/{rid}/approve")
    assert a.status_code == 200, a.text
    citizen.pickup_and_ack(rid)
    out = citizen.apply()
    assert out.status_code == 200, out.text
    return citizen, out.json()
