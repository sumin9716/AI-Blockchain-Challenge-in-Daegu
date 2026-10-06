"""브라우저 지갑 코어(app/web/shared/wallet.js · sdjwt.js)가 만든 서명을 서버 검증기가 그대로 받아들이는가(설계 6.1–6.3 · 8.3).

자체 점검 화면(/static/shared/selftest.html, DB `daegu-wallet-selftest`)을 열고 page.evaluate 로 DaeguWallet 을 부른다.
브라우저가 만든 KB-JWT 는 파이썬 `app.sdjwt.verify` 로, EIP-712 결제 서명은 `app.chain.recover_payment_signer` 와
로컬 EVM 의 `payWithSig` 로 확인한다. Chromium 으로 돌리고, WebKit 이 설치돼 있으면 Safari 의 IndexedDB CryptoKey 보관도 함께 본다.

설계 8.3 의 일곱 가지:
 1. 지갑 만들기 → 새로고침 → 같은 주소·같은 지문
 2. 보유자 개인키 exportKey 실패(non-extractable) — 그리고 어떤 공개 함수도 개인키를 돌려주지 않는다
 3. 파이썬이 페이지 공개키로 SD-JWT 발급 → 페이지가 4개 항목으로 제시 → sdjwt.verify 통과
 4. 번호 끝이 다른 주소인 요청 번호로는 제시·주소 서명하지 않는다
 5. 페이지가 서명한 결제 의사 → recover_payment_signer = 페이지 주소 → 로컬 EVM payWithSig 통과
 6. signPayment 거부: 기한이 600초 넘음 · Payment 필드 순서 다름 · 가게 주소가 shop_id 규칙과 다름 · EIP712Domain 포함 (그 밖의 확인도)
 7. 지갑 지우기 → 점검용 DB 가 비고, 같은 출처의 daegu-wallet DB 는 그대로
그리고 실제 서버 API 한 바퀴(키 소유 증명 → 서구청 승인 → 받기·수령 확인 → 지원 신청 → 결제·취소), 보안 연결이 아닐 때·저장소를
못 쓸 때의 status() 이유, 자체 점검 화면 버튼.
"""
from __future__ import annotations

import base64
import json
import secrets
import time

import jwt
import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak
from web3 import Web3

pytest.importorskip("playwright.sync_api")

from app import sdjwt  # noqa: E402
from app.chain import Chain, merchant_address, payment_typed_data_json, recover_payment_signer, to_bytes32  # noqa: E402
from app.services.enrollment import address_message  # noqa: E402
from app.services.payments import decline_message  # noqa: E402

SELFTEST = "/static/shared/selftest.html"
PROGRAM_AUD = "urn:daegu:program:daegu-child-meal"
ISSUER_AUD = "https://daegu-seogu.daegu.example/issuer"
NEED = ["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]
CLAIMS = {   # 데모 주민 R-101 과 같은 모양(한국어 값 포함 — disclosure 를 UTF-8 로 읽는지 본다)
    "guardian_name": "박서연 (데모)", "child_name": "박하린 (데모)", "child_birth_year": 2016, "district": "서구",
    "resident_of": "대구광역시", "household_income_band": "소득 하위 구간 (데모 값)", "single_parent_household": True,
    "child_meal_eligible": True, "program_pseudonym": "0x" + "8d" * 32, "eligible_children": 1,
}
WALLET_API = {"dbName", "schema", "open", "status", "create", "reset", "holderPublicJwk", "holderThumbprint", "checkNumber",
              "address", "signProofJwt", "present", "signAddressProof", "signPayment", "signDecline", "credentials", "log", "util"}
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


# ── 페이지 도우미 ──────────────────────────────────────────────────────


def run_js(page, fn: str, arg=None) -> dict:
    """async 함수 fn(arg) 를 페이지에서 돌린다. 던진 오류는 {ok: false, error: {code, check, name, message}} 로 받는다.
    (CSP 가 eval 을 막으므로 감싸기는 파이썬 쪽 문자열로 한다.)"""
    wrapped = (
        "async (arg) => { try { return { ok: true, value: await (" + fn + ")(arg) }; }"
        " catch (e) { return { ok: false, error: { code: e && e.code || null, check: e && e.check || null,"
        " name: e && e.name || null, message: String(e && e.message || e) } }; } }"
    )
    return page.evaluate(wrapped, arg)


def js(page, fn: str, arg=None):
    r = run_js(page, fn, arg)
    assert r["ok"], f"페이지에서 실패: {r['error']}"
    return r["value"]


def js_error(page, fn: str, arg=None) -> dict:
    r = run_js(page, fn, arg)
    assert not r["ok"], f"거부해야 하는데 성공했습니다: {r.get('value')}"
    return r["error"]


def open_selftest(ctx, server):
    page = ctx.new_page()
    page.goto(server.url + SELFTEST)
    page.wait_for_function("() => window.DaeguWallet && window.SelfTest && window.ethers && window.DaeguSdJwt")
    return page


@pytest.fixture(params=["chromium", "webkit"])
def engine(request):
    return request.param


@pytest.fixture
def wallet_page(engine, server, new_context):
    """빈 context 의 자체 점검 화면(지갑 없음)."""
    ctx = new_context(engine, viewport={"width": 390, "height": 844}, base_url=server.url)
    return open_selftest(ctx, server)


def create_wallet(page) -> dict:
    return js(page, "() => DaeguWallet.create()")


def b64u_json(segment: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def issue_for(holder_jwk: dict, issuer_key=None, idx: int = 7, kid: str = "daegu-seogu#selftest"):
    ik = issuer_key or sdjwt.generate_key()
    token = sdjwt.issue(
        issuer_key=ik, issuer_kid=kid, iss=ISSUER_AUD, vct="urn:daegu:credential:child-meal-eligibility:1",
        selective_claims=CLAIMS, holder_jwk=holder_jwk, lifetime_seconds=90 * 86400,
        fixed_claims={"status": {"status_list": {"idx": idx, "uri": f"evm:31337:0x{'5f' * 20}#daegu-seogu"}}},
    )
    return ik, token


# ── 1 · 2 지갑 만들기와 키 보관 ────────────────────────────────────────


def test_wallet_survives_reload_with_same_keys(wallet_page):
    """1. 지갑 만들기 → 새로고침 → 같은 주소·같은 지문. 지문은 서버 sdjwt.jwk_thumbprint 와 같다."""
    page = wallet_page
    before = js(page, "() => DaeguWallet.status()")
    assert before["ok"] and not before["exists"] and before["dbName"] == "daegu-wallet-selftest"

    created = create_wallet(page)
    assert set(created["publicJwk"]) == {"kty", "crv", "x", "y"}    # ext·key_ops 를 버렸다
    assert created["thumbprint"] == sdjwt.jwk_thumbprint(created["publicJwk"]).hex()
    t = created["thumbprint"].upper()
    assert created["checkNumber"] == f"{t[:4]} {t[4:8]}"
    assert Web3.to_checksum_address(created["address"]) == created["address"]      # EIP-55

    page.reload()
    page.wait_for_function("() => window.DaeguWallet && window.SelfTest")
    after = js(page, "() => DaeguWallet.status()")
    assert after["exists"] and after["address"] == created["address"] and after["thumbprint"] == created["thumbprint"]
    assert js(page, "() => DaeguWallet.holderPublicJwk()") == created["publicJwk"]

    # 이미 있는 지갑을 덮어쓰지 않는다
    assert js_error(page, "() => DaeguWallet.create()")["code"] == "WALLET_EXISTS"
    assert js(page, "() => DaeguWallet.address()") == created["address"]


def test_private_keys_never_leave_the_wallet(wallet_page):
    """2. 보유자 개인키·감싸기 키는 꺼낼 수 없고, 결제 키는 암호문으로만 있으며, 어떤 공개 함수도 개인키를 돌려주지 않는다."""
    page = wallet_page
    created = create_wallet(page)
    raw = js(page, """async () => {
      const tryExport = async (fmt, key) => { try { await crypto.subtle.exportKey(fmt, key); return "exported"; } catch (e) { return e.name; } };
      const holder = await SelfTest.rawGet("holderKey");
      const wrap = await SelfTest.rawGet("wrapKey");
      const pay = await SelfTest.rawGet("paymentKey");
      // 같은 출처의 스크립트(=XSS)는 감싸기 키로 복호화할 수 있다(설계 L5) — 그 값을 얻어 공개 함수 결과에 없는지 대조한다
      const plain = new Uint8Array(await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: pay.iv, additionalData: new TextEncoder().encode("daegu-wallet/paymentKey/" + pay.address) }, wrap, pay.ct));
      const pk = ethers.hexlify(plain);
      return {
        holderExtractable: holder.privateKey.extractable, holderUsages: holder.privateKey.usages,
        holderJwk: await tryExport("jwk", holder.privateKey), holderPkcs8: await tryExport("pkcs8", holder.privateKey),
        holderRecord: Object.keys(holder).sort(),
        wrapExtractable: wrap.extractable, wrapRaw: await tryExport("raw", wrap), wrapJwk: await tryExport("jwk", wrap),
        payRecord: Object.keys(pay).sort(), ctLen: pay.ct.byteLength, ivLen: pay.iv.byteLength,
        pkMatches: new ethers.Wallet(pk).address === pay.address, pk,
        api: Object.keys(DaeguWallet).sort(), frozen: Object.isFrozen(DaeguWallet),
      };
    }""")
    assert raw["holderExtractable"] is False and raw["holderUsages"] == ["sign"]
    assert raw["holderJwk"] != "exported" and raw["holderPkcs8"] != "exported"
    assert raw["holderRecord"] == ["createdAt", "privateKey", "publicJwk"]
    assert raw["wrapExtractable"] is False and raw["wrapRaw"] != "exported" and raw["wrapJwk"] != "exported"
    assert raw["payRecord"] == ["address", "createdAt", "ct", "iv"] and raw["ctLen"] == 48 and raw["ivLen"] == 12
    assert raw["pkMatches"]
    assert set(raw["api"]) == WALLET_API and raw["frozen"]

    # 공개 함수가 돌려주는 모든 값에 결제 개인키(16진)가 없다
    pk_hex = raw["pk"][2:].lower()
    now = int(time.time())
    outputs = js(page, """async ([now, voucher]) => {
      const W = DaeguWallet, me = await W.address();
      const typed = { domain: { name: "DaeguPurposeVoucher", version: "1", chainId: 31337, verifyingContract: voucher },
        types: { Payment: [{ name: "beneficiary", type: "address" }, { name: "merchant", type: "address" }, { name: "amount", type: "uint256" },
                           { name: "nonce", type: "uint256" }, { name: "deadline", type: "uint256" }, { name: "receiptRef", type: "bytes32" }] },
        primaryType: "Payment",
        message: { beneficiary: me, merchant: W.util.merchantAddress("S1"), amount: 8000, nonce: 0, deadline: now + 100, receiptRef: "0x" + "cd".repeat(32) } };
      const ch = { nonce: "Abcdefghijklmnop." + me, aud: "urn:daegu:program:daegu-child-meal", server_time: now };
      return [await W.status(), await W.open(), await W.holderPublicJwk(), await W.holderThumbprint(), me,
              await W.signProofJwt({ nonce: "office-nonce-123", aud: "https://x.example/issuer", server_time: now }),
              await W.signAddressProof(ch), await W.signDecline("123456", "PAY-ABC123"),
              await W.signPayment(typed, { lookup: { amount: 8000, chain_now: now, merchant: { shop_id: "S1" } },
                                           program: { chain: { chain_id: 31337, voucher } } }),
              await W.credentials.list(), await W.log.list()];
    }""", [now, "0x" + "22" * 20])
    blob = json.dumps(outputs).lower()
    assert pk_hex not in blob
    assert '"d"' not in blob   # 보유자 키 JWK 의 개인 성분 이름


# ── 3 제시물과 키 소유 증명 ────────────────────────────────────────────


def test_browser_presentation_passes_server_verify(wallet_page):
    """3. 파이썬이 페이지 공개키로 SD-JWT 발급 → 페이지가 4개 항목으로 제시 → app.sdjwt.verify 통과, 공개 항목 = 4개."""
    page = wallet_page
    created = create_wallet(page)
    jwk, addr = created["publicJwk"], created["address"]
    ik, token = issue_for(jwk)

    # 받은 증명 저장: cnf.jwk 가 내 키인지 확인하고 암호화해 둔다
    stored = js(page, """async (cred) => {
      const c = await DaeguWallet.credentials.add(cred, { requestId: "REQ-AB12CD" });
      const raw = await SelfTest.rawGet("credentials");
      const cur = await DaeguWallet.credentials.current();
      return { c, rawKeys: raw.map((x) => Object.keys(x).sort()), sameSd: cur.sdJwt === cred.sd_jwt,
               claims: DaeguSdJwt.listClaims(cur.sdJwt) };
    }""", {"sd_jwt": token, "status_idx": 7, "issuer_name": "대구광역시 서구청", "issuer_kid": "daegu-seogu",
           "vct": "urn:daegu:credential:child-meal-eligibility:1"})
    assert stored["rawKeys"] == [["ct", "id", "iv"]]           # 평문 증명은 저장소에 없다
    assert stored["sameSd"] and stored["claims"] == CLAIMS        # 한국어 값까지 그대로 펼쳐진다
    c = stored["c"]
    assert c["statusIdx"] == 7 and c["issuerKid"] == "daegu-seogu" and c["keyId"] == "daegu-seogu#selftest"
    assert c["requestId"] == "REQ-AB12CD" and c["chain"] == {"chainId": 31337, "registry": "0x" + "5f" * 20}
    assert c["expiresAt"] - c["issuedAt"] == 90 * 86400

    nonce = secrets.token_urlsafe(24) + "." + addr
    presentation = js(page, """async ([names, ch]) => {
      const c = await DaeguWallet.credentials.current();
      return DaeguWallet.present(c.sdJwt, names, ch);
    }""", [NEED, {"nonce": nonce, "aud": PROGRAM_AUD, "server_time": int(time.time())}])

    vp = sdjwt.verify(presentation, resolve_issuer_jwk=lambda kid: sdjwt.public_jwk(ik), aud=PROGRAM_AUD, nonce=nonce, kb_leeway=60)
    assert set(vp.disclosed) == set(NEED)
    assert vp.disclosed["resident_of"] == "대구광역시" and vp.disclosed["eligible_children"] == 1
    assert vp.holder_jwk == jwk
    kb = presentation.split("~")[-1]
    assert b64u_json(kb.split(".")[0]) == {"alg": "ES256", "typ": "kb+jwt"}
    assert len(base64.urlsafe_b64decode(kb.split(".")[2] + "==")) == 64       # WebCrypto r‖s 그대로
    assert "guardian_name" not in presentation and sdjwt.b64u(b"\xeb\xb0\x95") not in presentation   # 이름이 실리지 않는다

    # 키 소유 증명 JWT(받기용 request_id 포함) — PyJWT 로 확인
    office_nonce = secrets.token_urlsafe(24)
    proof = js(page, "(ch) => DaeguWallet.signProofJwt(ch, { requestId: 'REQ-AB12CD' })",
               {"nonce": office_nonce, "aud": ISSUER_AUD, "server_time": int(time.time())})
    head = jwt.get_unverified_header(proof)
    assert head["typ"] == "openid4vci-proof+jwt" and head["alg"] == "ES256" and head["jwk"] == jwk
    body = jwt.decode(proof, sdjwt.jwk_to_public_key(head["jwk"]), algorithms=["ES256"], audience=ISSUER_AUD,
                      options={"require": ["aud", "nonce", "iat"]}, leeway=60)
    assert body["nonce"] == office_nonce and body["request_id"] == "REQ-AB12CD" and abs(body["iat"] - time.time()) < 10

    # 다른 보유자 키에 묶인 증명은 저장도 제시도 하지 않는다
    _, foreign = issue_for(sdjwt.public_jwk(sdjwt.generate_key()), issuer_key=ik, idx=8)
    assert js_error(page, "(cred) => DaeguWallet.credentials.add(cred)", {"sd_jwt": foreign, "status_idx": 8})["code"] == "NOT_MY_CREDENTIAL"
    err = js_error(page, "([sd, names, ch]) => DaeguWallet.present(sd, names, ch)",
                   [foreign, NEED, {"nonce": nonce, "aud": PROGRAM_AUD, "server_time": int(time.time())}])
    assert err["code"] == "NOT_MY_CREDENTIAL"
    # 증명에 없는 항목을 달라고 하면 제시하지 않는다
    err = js_error(page, """async ([names, ch]) => DaeguWallet.present((await DaeguWallet.credentials.current()).sdJwt, names, ch)""",
                   [NEED + ["no_such_claim"], {"nonce": nonce, "aud": PROGRAM_AUD, "server_time": int(time.time())}])
    assert err["code"] == "MISSING_CLAIM"


# ── 4 주소가 다른 요청 번호 ───────────────────────────────────────────


def test_wallet_refuses_nonce_for_another_address(wallet_page):
    """4. 번호 끝이 다른 주소인 요청 번호로는 제시하지 않는다(6.3). 주소 서명·취소 서명은 서버와 같은 문장으로 복원된다."""
    page = wallet_page
    created = create_wallet(page)
    addr = created["address"]
    _, token = issue_for(created["publicJwk"])
    js(page, "(cred) => DaeguWallet.credentials.add(cred)", {"sd_jwt": token, "status_idx": 7})
    now = int(time.time())
    other = Account.create().address
    rand = secrets.token_urlsafe(24)
    for bad in (f"{rand}.{other}", f"{rand}.{addr.lower()}", rand, f"{rand}.{addr}.x"):
        err = js_error(page, """async ([names, ch]) => DaeguWallet.present((await DaeguWallet.credentials.current()).sdJwt, names, ch)""",
                       [NEED, {"nonce": bad, "aud": PROGRAM_AUD, "server_time": now}])
        assert (err["code"], err["check"]) == ("WALLET_REFUSED", "nonce_address"), bad
        err = js_error(page, "(ch) => DaeguWallet.signAddressProof(ch)", {"nonce": bad, "aud": PROGRAM_AUD, "server_time": now})
        assert (err["code"], err["check"]) == ("WALLET_REFUSED", "nonce_address"), bad

    # 주소 주인 서명: 서버가 다른 문장을 보내면 서명하지 않고, 같은 문장이면 서버 문장 틀로 복원된다
    nonce = f"{rand}.{addr}"
    good = {"nonce": nonce, "aud": PROGRAM_AUD, "server_time": now, "address_message": address_message(addr, nonce)}
    err = js_error(page, "(ch) => DaeguWallet.signAddressProof(ch)", dict(good, address_message=address_message(addr, nonce) + "\n추가"))
    assert (err["code"], err["check"]) == ("WALLET_REFUSED", "address_message")
    sig = js(page, "(ch) => DaeguWallet.signAddressProof(ch)", good)
    assert Account.recover_message(encode_defunct(text=address_message(addr, nonce)), signature=sig) == addr

    # 결제 취소 서명
    sig = js(page, "() => DaeguWallet.signDecline({ code: '482913', request_id: 'PAY-5D2E9A' })")
    assert Account.recover_message(encode_defunct(text=decline_message("482913", "PAY-5D2E9A", addr)), signature=sig) == addr
    assert js_error(page, "() => DaeguWallet.signDecline('48291', 'PAY-1')")["code"] == "BAD_INPUT"
    assert js_error(page, "() => DaeguWallet.signDecline('482913', 'PAY-1\\n지갑 주소: 0x0')")["code"] == "BAD_INPUT"


# ── 5 · 6 결제 서명 ───────────────────────────────────────────────────


@pytest.fixture(scope="module")
def local_chain():
    """프로세스 안의 로컬 EVM — 발급기관 등록 · 가맹점 하나 등록(시험 서버와 따로)."""
    c = Chain.local(program_name="지갑 코어 시험", max_per_payment=9000, valid_until=int(time.time()) + 30 * 86400)
    reg, v = c.registry.functions, c.voucher.functions
    ik = sdjwt.generate_key()
    thumb = sdjwt.jwk_thumbprint(sdjwt.public_jwk(ik))
    iid = to_bytes32("daegu-seogu")
    c.transact("발급기관 등록", reg.registerIssuer(iid, c.roles["issuer"], thumb, "서구청"), "governor")
    shop = "22102178"
    maddr = merchant_address(f"mealcard:{shop}")
    c.transact("가맹점 등록", v.setMerchant(maddr, to_bytes32(f"mealcard:{shop}"), to_bytes32("일반음식점"), True), "operator")
    c.e2e = {"iid": iid, "thumb": thumb, "shop": shop, "merchant": maddr}
    return c


def payment_request(c, beneficiary: str, amount: int = 8000):
    """서버가 만드는 것과 같은 결제 의사 데이터(JSON 모양)와 지갑 확인용 expect."""
    rr = keccak(text=f"{c.e2e['shop']}:PAY-{secrets.token_hex(3)}:{secrets.token_hex(8)}")
    chain_now = int(c.w3.eth.get_block("latest").timestamp)
    typed_bytes = c.payment_typed_data(beneficiary, c.e2e["merchant"], amount, chain_now + 180, rr)
    typed = payment_typed_data_json(typed_bytes)
    expect = {"lookup": {"amount": amount, "chain_now": chain_now, "merchant": {"shop_id": c.e2e["shop"]}},
              "program": {"chain": {"chain_id": c.w3.eth.chain_id, "voucher": c.voucher.address}}}
    return typed, typed_bytes, expect, rr


def test_payment_signature_recovers_and_pays_on_chain(wallet_page, local_chain):
    """5. 페이지가 서명한 EIP-712 결제 의사 → recover_payment_signer = 페이지 주소 → 로컬 EVM payWithSig 통과."""
    page, c = wallet_page, local_chain
    addr = create_wallet(page)["address"]
    v = c.voucher.functions
    c.transact("지급", v.grant(addr, 150000, c.e2e["iid"], secrets.randbelow(2**32), keccak(text=addr), c.e2e["thumb"]), "operator")

    typed, typed_bytes, expect, rr = payment_request(c, addr)
    sig = js(page, "([typed, expect]) => DaeguWallet.signPayment(typed, expect)", [typed, expect])
    raw = bytes.fromhex(sig[2:])
    assert len(raw) == 65 and raw[64] in (27, 28)
    assert int.from_bytes(raw[32:64], "big") <= SECP256K1_N // 2           # low-s (컨트랙트의 high-s 거부를 통과)
    assert recover_payment_signer(typed, sig) == addr                       # 브라우저가 받은 JSON 모양
    assert recover_payment_signer(typed_bytes, sig) == addr                 # 서버가 다시 만든 바이트 모양
    tampered = json.loads(json.dumps(typed))
    tampered["message"]["amount"] = 9000
    assert recover_payment_signer(tampered, sig) != addr                    # 금액을 바꾸면 다른 서명자

    res = c.transact("결제", v.payWithSig(addr, c.e2e["merchant"], 8000, typed["message"]["deadline"], rr, raw[64], raw[:32], raw[32:64]),
                     "operator")
    assert res.block > 0
    assert v.balanceOf(addr).call() == 142000 and v.nonces(addr).call() == 1


def test_sign_payment_refuses_mismatched_requests(wallet_page, local_chain):
    """6. 6.2 의 확인 중 하나라도 어긋나면 서명하지 않는다."""
    page, c = wallet_page, local_chain
    addr = create_wallet(page)["address"]
    typed, _, expect, _ = payment_request(c, addr)
    now = expect["lookup"]["chain_now"]
    fields = typed["types"]["Payment"]

    def variant(**change):
        t = json.loads(json.dumps(typed))
        for path, value in change.items():
            *parents, last = path.split("__")
            node = t
            for p in parents:
                node = node[p]
            node[last] = value
        return t

    cases = [
        ("deadline", variant(message__deadline=now + 601), "기한이 지금 + 600초를 넘음"),
        ("deadline", variant(message__deadline=now - 1), "기한이 지남"),
        ("types", variant(types__Payment=[fields[0], fields[2], fields[1]] + fields[3:]), "Payment 필드 순서가 다름"),
        ("types", variant(types__Payment=fields[:5] + [{"name": "receiptRef", "type": "bytes"}]), "필드 타입이 다름"),
        ("types", variant(types={"EIP712Domain": [{"name": "name", "type": "string"}], "Payment": fields}), "EIP712Domain 이 들어 있음"),
        ("types", variant(primaryType="Mail"), "primaryType 이 다름"),
        ("types", variant(message__memo="x"), "결제 의사에 모르는 항목"),
        ("merchant", variant(message__merchant=merchant_address("mealcard:22109999")), "가게 주소가 shop_id 규칙과 다름"),
        ("beneficiary", variant(message__beneficiary=Account.create().address), "받는 사람이 이 지갑이 아님"),
        ("amount", variant(message__amount=9000), "화면 금액과 다름"),
        ("domain", variant(domain__chainId=1), "다른 체인"),
        ("domain", variant(domain__verifyingContract=Account.create().address), "다른 컨트랙트"),
        ("domain", variant(domain__name="Permit"), "다른 서명 도메인"),
        ("domain", variant(domain__salt="0x" + "00" * 32), "도메인에 모르는 항목"),
        ("format", variant(message__receiptRef="0x1234"), "영수증 번호 길이"),
        ("format", variant(message__nonce=-1), "결제 순번이 음수"),
    ]
    for check, t, why in cases:
        err = js_error(page, "([typed, expect]) => DaeguWallet.signPayment(typed, expect)", [t, expect])
        assert (err["code"], err["check"]) == ("WALLET_REFUSED", check), why
    # 그대로면 서명한다(위 거부가 다른 이유로 난 것이 아님)
    assert js(page, "([typed, expect]) => DaeguWallet.signPayment(typed, expect)", [typed, expect]).startswith("0x")


# ── 7 지우기 ─────────────────────────────────────────────────────────


def test_wipe_clears_only_the_selftest_db(wallet_page):
    """7. 지갑 지우기 → 점검용 DB 가 비고, 같은 출처의 daegu-wallet DB 는 건드리지 않는다."""
    page = wallet_page
    created = create_wallet(page)
    js(page, "() => DaeguWallet.log.add({ to: 'iM뱅크', aud: 'urn:x', names: ['resident_of'], value: '대구광역시' })")
    logged = js(page, "() => DaeguWallet.log.list()")
    assert len(logged) == 1 and logged[0]["names"] == ["resident_of"] and "value" not in logged[0]   # 값은 남기지 않는다

    seed = """() => new Promise((resolve, reject) => {     // 시민 앱 지갑 DB 를 흉내 내 표식을 하나 넣는다
      const req = indexedDB.open("daegu-wallet", 1);
      req.onupgradeneeded = () => req.result.createObjectStore("kv");
      req.onerror = () => reject(req.error);
      req.onsuccess = () => { const db = req.result; const t = db.transaction("kv", "readwrite");
        t.objectStore("kv").put({ schema: 1, marker: "시민 앱 지갑" }, "meta");
        t.oncomplete = () => { db.close(); resolve(true); }; t.onerror = () => reject(t.error); };
    })"""
    read_real = """() => new Promise((resolve, reject) => {
      const req = indexedDB.open("daegu-wallet");
      req.onerror = () => reject(req.error);
      req.onsuccess = () => { const db = req.result; const g = db.transaction("kv").objectStore("kv").get("meta");
        g.onsuccess = () => { db.close(); resolve(g.result); }; g.onerror = () => reject(g.error); };
    })"""
    js(page, seed)
    assert set(js(page, "() => SelfTest.rawKeys()")) == {"meta", "holderKey", "wrapKey", "paymentKey", "credentials", "presentationLog"}

    assert js(page, "() => DaeguWallet.reset()") == {"ok": True}
    assert js(page, "() => SelfTest.rawKeys()") == []
    st = js(page, "() => DaeguWallet.status()")
    assert st["ok"] and not st["exists"] and st["address"] is None
    assert js(page, read_real) == {"schema": 1, "marker": "시민 앱 지갑"}
    assert js_error(page, "() => DaeguWallet.address()")["code"] == "NO_WALLET"

    # 지운 뒤 새로 만들면 다른 지갑이다
    again = create_wallet(page)
    assert again["address"] != created["address"] and again["thumbprint"] != created["thumbprint"]


# ── 실제 서버 API 한 바퀴 ─────────────────────────────────────────────


def test_wallet_against_live_server_api(server, new_context):
    """브라우저 지갑의 키 소유 증명·제시·주소 서명·결제 서명·취소 서명을 실제 서버 API(구청 창구·iM뱅크 창구·결제)가 받아들인다."""
    import httpx

    page = open_selftest(new_context(viewport={"width": 390, "height": 844}, base_url=server.url), server)

    # ① 모의 본인확인 → 지갑 만들기 → 키 소유 증명으로 발급 신청
    req = js(page, """async () => {
      const api = DaeguUI.api;
      await api("/api/citizen/office/session", { resident_id: "R-101" });
      await DaeguWallet.create();
      const ch = await api("/api/citizen/office/challenge", { purpose: "request" });
      const proof = await DaeguWallet.signProofJwt(ch);
      const res = await api("/api/citizen/office/credential-requests",
        { kind: "new", holder_jwk: await DaeguWallet.holderPublicJwk(), proof_jwt: proof, reason: null, report_lost: false });
      return res.request;
    }""")
    assert req["status"] == "pending"
    assert req["holder_thumbprint"] == js(page, "() => DaeguWallet.holderThumbprint()")

    with httpx.Client(base_url=server.url, timeout=60) as admin:
        r = admin.post("/api/admin/session", json={"role": "issuer", "password": server.passwords["issuer"], "staff_name": "서구청 시험담당"})
        assert r.status_code == 200, r.text
        r = admin.post(f"/api/admin/issuer/requests/{req['request_id']}/approve", json={})
        assert r.status_code == 200 and r.json()["status"] == "approved", r.text

    # ② 받기(키 소유 증명 + request_id) → cnf.jwk 확인 후 저장 → 수령 확인
    got = js(page, """async (rid) => {
      const api = DaeguUI.api;
      const ch = await api("/api/citizen/office/challenge", { purpose: "pickup", request_id: rid });
      const proof = await DaeguWallet.signProofJwt(ch, { requestId: rid });
      const res = await api("/api/citizen/office/credential-requests/" + encodeURIComponent(rid) + "/pickup", { proof_jwt: proof });
      const program = await api("/api/citizen/program");
      const c = await DaeguWallet.credentials.add(res.credential, { requestId: rid, chain: { chainId: program.chain.chain_id, registry: program.chain.registry } });
      const ack = await api("/api/citizen/office/credential-requests/" + encodeURIComponent(rid) + "/ack", { ack_token: res.ack_token });
      return { c, ack, program };
    }""", req["request_id"])
    assert got["ack"] == {"ok": True, "deleted": True}
    assert got["c"]["chain"] == {"chainId": got["program"]["chain"]["chain_id"], "registry": got["program"]["chain"]["registry"]}

    # ③ 주소가 들어간 요청 번호 → 제시 + 주소 주인 서명 → 지급
    applied = js(page, """async () => {
      const api = DaeguUI.api, W = DaeguWallet;
      const program = await api("/api/citizen/program");
      const ch = await api("/api/citizen/applications/challenge", { program_id: program.program.id, wallet_address: await W.address() });
      const cred = await W.credentials.current();
      const presentation = await W.present(cred.sdJwt, ch.required, ch);
      const address_signature = await W.signAddressProof(ch);
      const res = await api("/api/citizen/applications", { nonce: ch.nonce, wallet_address: await W.address(), address_signature, presentation });
      if (res.ok) await W.log.add({ to: "iM뱅크", aud: ch.aud, names: ch.required, result: res.result });
      return res;
    }""")
    assert applied["ok"] and applied["result"] == "granted" and applied["amount"] == 150000, applied

    # ④ 단말이 결제 요청 → 지갑이 확인 후 서명 → 승인 / 두 번째 요청은 고객 취소(서명)
    with httpx.Client(base_url=server.url, timeout=60) as pos:
        shops = pos.get("/api/pos/shops", params={"limit": 50}).json()["items"]
        shop = next(s for s in shops if s.get("source") == "공공데이터")
        r = pos.post("/api/pos/session", json={"shop_id": shop["shop_id"], "pin": server.pos_pin})
        assert r.status_code == 200, r.text
        first = pos.post("/api/pos/payment-requests", json={"amount": 8000}).json()
        second = pos.post("/api/pos/payment-requests", json={"amount": 5000}).json()

        paid = js(page, """async (code) => {
          const api = DaeguUI.api, W = DaeguWallet, me = await W.address();
          const program = await api("/api/citizen/program");
          const lookup = await api("/api/citizen/pay/" + code + "?address=" + me);
          const signature = await W.signPayment(lookup.typed_data, { lookup, program });
          return api("/api/citizen/pay/" + code + "/approve", { address: me, nonce: lookup.typed_data.message.nonce, signature });
        }""", first["code"])
        assert paid["ok"] and paid["balance"] == 142000 and paid["amount"] == 8000, paid

        declined = js(page, """async (code) => {
          const api = DaeguUI.api, W = DaeguWallet, me = await W.address();
          const lookup = await api("/api/citizen/pay/" + code + "?address=" + me);
          return api("/api/citizen/pay/" + code + "/decline", { address: me, signature: await W.signDecline(lookup) });
        }""", second["code"])
        assert declined == {"ok": True, "status": "declined"}

        assert pos.get(f"/api/pos/payment-requests/{first['request_id']}").json()["status"] == "approved"
        assert pos.get(f"/api/pos/payment-requests/{second['request_id']}").json()["status"] == "declined"

    wallet_view = js(page, "async () => DaeguUI.api('/api/citizen/wallet/' + await DaeguWallet.address())")
    assert wallet_view["balance"] == 142000 and wallet_view["blocked_reason"] is None
    assert [e["names"] for e in js(page, "() => DaeguWallet.log.list()")] == [NEED]


# ── 쓸 수 없는 환경 · 자체 점검 화면 ─────────────────────────────────────


def test_status_reports_insecure_context(server, new_context, page_guard):
    """보안 연결이 아닌 주소(같은 와이파이의 http://192.168.x.x 같은)에서는 status() 가 이유를 돌려주고 지갑을 만들지 않는다."""
    page_guard.allow(r"Cross-Origin-Opener-Policy header has been ignored")   # 보안 연결이 아니라 COOP 를 무시한다는 크롬 안내(예상된 것)
    ctx = new_context(viewport={"width": 390, "height": 844})
    # http://wallet.test 는 보안 컨텍스트가 아니다(localhost·127.0.0.1·https 만 보안 컨텍스트) — 내용은 시험 서버에서 가져온다
    ctx.route("http://wallet.test/**", lambda route: route.fulfill(
        response=route.fetch(url=server.url + route.request.url[len("http://wallet.test"):])))
    page = ctx.new_page()
    page.goto("http://wallet.test" + SELFTEST)
    page.wait_for_function("() => window.DaeguWallet")
    st = js(page, "() => DaeguWallet.status()")
    assert st["secure"] is False and st["reason"] == "insecure" and not st["ok"]
    assert js_error(page, "() => DaeguWallet.create()")["code"] == "INSECURE_CONTEXT"


def test_status_reports_unavailable_storage(server, new_context):
    """IndexedDB 를 못 쓰는 브라우저(사생활 보호 모드 등)에서는 status() 가 이유를 돌려주고 지갑 만들기가 NO_STORAGE 로 멈춘다."""
    ctx = new_context(viewport={"width": 390, "height": 844})
    ctx.add_init_script("""Object.defineProperty(window, "indexedDB", { configurable: true, get() {
      return { open() { throw new DOMException("막힘", "SecurityError"); }, deleteDatabase() { throw new DOMException("막힘", "SecurityError"); } };
    } });""")
    page = open_selftest(ctx, server)
    st = js(page, "() => DaeguWallet.status()")
    assert st["secure"] is True and st["storage"] is False and st["reason"] == "no_storage" and not st["ok"]
    assert js_error(page, "() => DaeguWallet.create()")["code"] == "NO_STORAGE"


def test_selftest_page_checks_pass(server, new_context):
    """자체 점검 화면의 [자체 점검 실행] 이 모두 통과하고, 콘솔 오류·CSP 위반이 없다(page_guard)."""
    page = open_selftest(new_context(viewport={"width": 390, "height": 844}), server)
    page.get_by_test_id("selftest-run").click()
    summary = page.get_by_test_id("selftest-summary")
    summary.wait_for(state="visible")
    items = page.get_by_test_id("selftest-item")
    assert items.count() >= 10
    failed = [items.nth(i).inner_text() for i in range(items.count()) if items.nth(i).get_attribute("data-ok") != "1"]
    assert not failed, failed
    assert "모두 통과" in summary.inner_text()
    assert js(page, "() => DaeguWallet.status()")["exists"]
    page.get_by_test_id("selftest-wipe").click()
    for _ in range(50):
        if not js(page, "() => DaeguWallet.status()")["exists"]:
            break
        time.sleep(0.1)
    assert not js(page, "() => DaeguWallet.status()")["exists"]
