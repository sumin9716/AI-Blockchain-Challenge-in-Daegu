import time

import pytest
from eth_account import Account

from app.chain import Chain, ChainError, merchant_address, sign_payment, to_bytes32

ISSUER = to_bytes32("daegu-seogu")
THUMB = b"\x11" * 32
MEAL = to_bytes32("일반음식점")
NULL1 = to_bytes32("가구A|아동급식|2026-09")
NULL2 = to_bytes32("가구B|아동급식|2026-09")


@pytest.fixture
def env():
    chain = Chain.local(program_name="대구 아동급식 지원", max_per_payment=9000, valid_until=int(time.time()) + 86400 * 90)
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("발급기관 등록", r.registerIssuer(ISSUER, chain.roles["issuer"], THUMB, "대구 서구청"), "governor")
    shop = merchant_address("SHOP-1")
    chain.transact("가맹점 등록", v.setMerchant(shop, to_bytes32("SHOP-1"), MEAL, True), "operator")
    kid = Account.create()
    return chain, shop, kid


def pay(chain, kid, merchant, amount, deadline=None, signer=None):
    deadline = deadline or int(time.time()) + 600
    ref = to_bytes32(f"r{time.time_ns()}")
    typed = chain.payment_typed_data(kid.address, merchant, amount, deadline, ref)
    v, r, s = sign_payment((signer or kid).key, typed)
    fn = chain.voucher.functions.payWithSig(kid.address, merchant, amount, deadline, ref, v, r, s)
    return chain.transact("결제", fn, "operator"), (v, r, s, deadline, ref)


def expect(code, fn):
    with pytest.raises(ChainError) as e:
        fn()
    assert e.value.code == code, e.value.message


def test_registry_trust_and_one_way_revocation(env):
    chain, _, _ = env
    r = chain.registry.functions
    assert r.isTrustedKey(ISSUER, THUMB).call()
    assert not r.isTrustedKey(ISSUER, b"\x22" * 32).call()

    idx = 3_141_592
    assert not r.isRevoked(ISSUER, idx).call()
    res = chain.transact("폐기", r.revoke(ISSUER, idx), "issuer")
    assert r.isRevoked(ISSUER, idx).call()
    assert not r.isRevoked(ISSUER, idx + 1).call()  # 옆 비트는 영향 없음
    assert res.events[0]["event"] == "CredentialRevoked"

    expect("AlreadyRevoked", lambda: chain.transact("재폐기", r.revoke(ISSUER, idx), "issuer"))
    expect("NotIssuerController", lambda: chain.transact("남의 폐기", r.revoke(ISSUER, 1), "operator"))
    expect("NotGovernor", lambda: chain.transact("권한 없음", r.setIssuerActive(ISSUER, False), "issuer"))


def test_grant_pay_settle_happy_path(env):
    chain, shop, kid = env
    v = chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    assert v.balanceOf(kid.address).call() == 50_000

    res, _ = pay(chain, kid, shop, 8_500)
    assert v.balanceOf(kid.address).call() == 41_500
    assert v.receivable(shop).call() == 8_500
    names = [e["event"] for e in res.events]
    assert "Paid" in names and "Transfer" in names
    paid = next(e for e in res.events if e["event"] == "Paid")
    assert kid.address not in str(paid["args"])  # 가맹점이 받는 결제 이벤트에 수급자 주소가 없다

    chain.transact("정산", v.settle(shop), "operator")
    assert v.receivable(shop).call() == 0


def test_contract_refuses_grant_for_revoked_credential(env):
    chain, _, kid = env
    chain.transact("폐기", chain.registry.functions.revoke(ISSUER, 42), "issuer")
    expect("CredentialRevoked", lambda: chain.transact("지급", chain.voucher.functions.grant(kid.address, 1, ISSUER, 42, NULL1, THUMB), "operator"))


def test_revocation_blocks_spending_immediately(env):
    chain, shop, kid = env
    chain.transact("지급", chain.voucher.functions.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    pay(chain, kid, shop, 5_000)
    chain.transact("폐기", chain.registry.functions.revoke(ISSUER, 42), "issuer")
    expect("CredentialRevoked", lambda: pay(chain, kid, shop, 5_000))


def test_payment_restrictions(env):
    chain, shop, kid = env
    v = chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")

    expect("MerchantNotAllowed", lambda: pay(chain, kid, merchant_address("PC-BANG"), 1_000))
    expect("ExceedsPerPaymentLimit", lambda: pay(chain, kid, shop, 9_001))
    pay(chain, kid, shop, 9_000)
    expect("InsufficientBalance", lambda: pay(chain, kid, shop, 1_001))
    expect("SignatureExpired", lambda: pay(chain, kid, shop, 100, deadline=int(time.time()) - 60))

    chain.transact("가맹점 정지", v.setMerchant(shop, to_bytes32("SHOP-1"), MEAL, False), "operator")
    expect("MerchantNotAllowed", lambda: pay(chain, kid, shop, 100))


def test_malleable_high_s_signature_is_rejected(env):
    """같은 결제 의사의 (v', N-s) 변형 서명 — ecrecover 는 받아 주지만 컨트랙트는 high-s 를 거부해야 한다."""
    chain, shop, kid = env
    v = chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
    deadline = int(time.time()) + 600
    ref = to_bytes32("malleable")
    typed = chain.payment_typed_data(kid.address, shop, 1_000, deadline, ref)
    sv, sr, ss = sign_payment(kid.key, typed)
    s2 = (N - int.from_bytes(ss, "big")).to_bytes(32, "big")
    v2 = 27 if sv == 28 else 28
    expect("BadSignature", lambda: chain.transact("변형 서명", v.payWithSig(kid.address, shop, 1_000, deadline, ref, v2, sr, s2), "operator"))
    expect("BadSignature", lambda: chain.transact("잘못된 v", v.payWithSig(kid.address, shop, 1_000, deadline, ref, 29, sr, ss), "operator"))
    chain.transact("원본 서명", v.payWithSig(kid.address, shop, 1_000, deadline, ref, sv, sr, ss), "operator")
    assert v.balanceOf(kid.address).call() == 9_000


def test_nobody_else_can_spend_or_replay(env):
    chain, shop, kid = env
    v = chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")

    thief = Account.create()
    expect("BadSignature", lambda: pay(chain, kid, shop, 1_000, signer=thief))

    _, (sv, sr, ss, deadline, ref) = pay(chain, kid, shop, 1_000)
    replay = v.payWithSig(kid.address, shop, 1_000, deadline, ref, sv, sr, ss)
    expect("BadSignature", lambda: chain.transact("재전송", replay, "operator"))  # nonce가 올라가 서명이 무효
    assert v.balanceOf(kid.address).call() == 9_000


def test_batch_whitelist_from_public_data(env):
    chain, _, kid = env
    v = chain.voucher.functions
    refs = [f"MEAL-{i}" for i in range(60)]
    addrs = [merchant_address(r) for r in refs]
    res = chain.transact("일괄 등록", v.setMerchants(addrs, [to_bytes32(r) for r in refs], [MEAL] * 60, True), "operator")
    assert sum(e["event"] == "MerchantUpdated" for e in res.events) == 60
    assert v.merchants(addrs[59]).call()[0] is True
    expect("LengthMismatch", lambda: chain.transact("불일치", v.setMerchants(addrs[:2], [MEAL], [MEAL, MEAL], True), "operator"))

    chain.transact("지급", v.grant(kid.address, 5_000, ISSUER, 42, NULL1, THUMB), "operator")
    pay(chain, kid, addrs[30], 5_000)


def test_only_operator_manages_program(env):
    chain, shop, kid = env
    v = chain.voucher.functions
    expect("NotOperator", lambda: chain.transact("지급", v.grant(kid.address, 1, ISSUER, 1, NULL1, THUMB), "governor"))
    expect("NotOperator", lambda: chain.transact("가맹점", v.setMerchant(shop, b"\0" * 32, MEAL, True), "issuer"))


def test_same_household_cannot_receive_twice(env):
    chain, _, kid = env
    v = chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    # 재발급된 새 증명(상태 인덱스 43)이어도 가명 번호가 같으면 거부
    expect("AlreadyGranted", lambda: chain.transact("재지급", v.grant(kid.address, 50_000, ISSUER, 43, NULL1, THUMB), "operator"))
    other = Account.create()
    expect("AlreadyGranted", lambda: chain.transact("새 지갑으로 재지급", v.grant(other.address, 50_000, ISSUER, 43, NULL1, THUMB), "operator"))
    assert v.balanceOf(kid.address).call() == 50_000 and v.totalSupply().call() == 50_000
    chain.transact("다른 가구", v.grant(other.address, 50_000, ISSUER, 44, NULL2, THUMB), "operator")


def test_rebind_after_reissue_keeps_balance_without_new_money(env):
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    pay(chain, kid, shop, 5_000)

    chain.transact("구 증명 폐기", r.revoke(ISSUER, 42), "issuer")
    expect("CredentialRevoked", lambda: pay(chain, kid, shop, 1_000))

    res = chain.transact("재발급 연결", v.rebind(NULL1, kid.address, 43, THUMB), "operator")
    assert [e["event"] for e in res.events] == ["Rebound"]
    assert v.totalSupply().call() == 45_000  # 새로 발행된 돈 없음
    pay(chain, kid, shop, 5_000)
    assert v.balanceOf(kid.address).call() == 40_000


def test_rebind_to_new_wallet_after_phone_loss(env):
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    chain.transact("구 증명 폐기", r.revoke(ISSUER, 42), "issuer")

    new_phone = Account.create()
    chain.transact("새 지갑으로 연결", v.rebind(NULL1, new_phone.address, 43, THUMB), "operator")
    assert v.balanceOf(kid.address).call() == 0 and v.balanceOf(new_phone.address).call() == 50_000
    assert v.nullifierOwner(NULL1).call() == new_phone.address
    expect("InsufficientBalance", lambda: pay(chain, kid, shop, 1_000))  # 잃어버린 지갑으로는 못 쓴다
    pay(chain, new_phone, shop, 1_000)


def test_rebind_guards(env):
    chain, _, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    expect("UnknownGrant", lambda: chain.transact("없는 지급", v.rebind(NULL1, kid.address, 43, THUMB), "operator"))
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    chain.transact("폐기", r.revoke(ISSUER, 43), "issuer")
    expect("CredentialRevoked", lambda: chain.transact("폐기된 새 증명", v.rebind(NULL1, kid.address, 43, THUMB), "operator"))
    other = Account.create()
    chain.transact("다른 가구 지급", v.grant(other.address, 10_000, ISSUER, 50, NULL2, THUMB), "operator")
    expect("BeneficiaryInUse", lambda: chain.transact("남의 주소로", v.rebind(NULL1, other.address, 44, THUMB), "operator"))
    expect("NotOperator", lambda: chain.transact("권한 없음", v.rebind(NULL1, kid.address, 44, THUMB), "issuer"))


def test_routine_key_rotation_keeps_old_credentials_but_leak_retires_them(env):
    chain, _, _ = env
    r = chain.registry.functions
    K2, K3 = b"\x22" * 32, b"\x33" * 32
    chain.transact("정기 교체", r.rotateKey(ISSUER, K2, False), "issuer")
    assert r.isTrustedKey(ISSUER, THUMB).call() and r.isTrustedKey(ISSUER, K2).call()
    assert r.issuers(ISSUER).call()[1] == K2  # 새 발급은 K2로

    chain.transact("유출 대응 교체", r.rotateKey(ISSUER, K3, True), "issuer")
    assert not r.isTrustedKey(ISSUER, K2).call()  # 유출된 K2로 서명된 증명은 무효
    assert r.isTrustedKey(ISSUER, THUMB).call() and r.isTrustedKey(ISSUER, K3).call()

    chain.transact("과거 키 폐기", r.retireKey(ISSUER, THUMB), "issuer")
    assert not r.isTrustedKey(ISSUER, THUMB).call()
    expect("NotIssuerController", lambda: chain.transact("남이 교체", r.rotateKey(ISSUER, K2, False), "operator"))


def test_deactivated_issuer_blocks_trust_grant_and_revocation(env):
    chain, _, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("정지", r.setIssuerActive(ISSUER, False), "governor")
    assert not r.isTrustedKey(ISSUER, THUMB).call()
    expect("IssuerInactive", lambda: chain.transact("지급", v.grant(kid.address, 1, ISSUER, 1, NULL1, THUMB), "operator"))
    expect("IssuerInactive", lambda: chain.transact("폐기", r.revoke(ISSUER, 1), "issuer"))


def test_program_end_blocks_grant_and_payment():
    now = int(time.time())
    chain = Chain.local(program_name="짧은 사업", max_per_payment=9000, valid_until=now + 3600)
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("등록", r.registerIssuer(ISSUER, chain.roles["issuer"], THUMB, "서구청"), "governor")
    shop = merchant_address("SHOP-1")
    chain.transact("가맹점", v.setMerchant(shop, to_bytes32("SHOP-1"), MEAL, True), "operator")
    kid = Account.create()
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")

    chain.w3.provider.ethereum_tester.time_travel(now + 7200)  # 사업 종료 후로 이동
    chain.w3.provider.ethereum_tester.mine_blocks(1)
    expect("ProgramEnded", lambda: chain.transact("종료 후 지급", v.grant(Account.create().address, 1, ISSUER, 43, NULL2, THUMB), "operator"))
    expect("ProgramEnded", lambda: pay(chain, kid, shop, 1_000, deadline=now + 99_999))


def test_revocation_bitmap_isolates_every_index(env):
    import random

    chain, _, _ = env
    r = chain.registry.functions
    rng = random.Random(20260920)
    edges = [0, 1, 255, 256, 257, 2**32 - 1, 2**64 + 5, 2**256 - 1]
    picked = edges + [rng.randrange(2**32) for _ in range(24)]
    for idx in picked:
        chain.transact("폐기", r.revoke(ISSUER, idx), "issuer")
    for idx in picked:
        assert r.isRevoked(ISSUER, idx).call()
    neighbours = {i + d for i in picked for d in (-1, 1) if 0 <= i + d < 2**256} - set(picked)
    probes = sorted(neighbours) + [rng.randrange(2**32) for _ in range(40)]
    for idx in probes:
        if idx not in picked:
            assert not r.isRevoked(ISSUER, idx).call(), idx
    assert not r.isRevoked(to_bytes32("다른-구청"), picked[0]).call()  # 발급기관끼리 비트맵이 섞이지 않는다


def test_retired_key_freezes_spending_until_rebound_with_new_key(env):
    """유출된 키로 만든 가짜 증명은 발급대장에 없어 개별 폐기할 수 없다 — 키 폐기만으로 잔액 사용이 멈춰야 한다."""
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 50_000, ISSUER, 42, NULL1, THUMB), "operator")
    pay(chain, kid, shop, 5_000)

    chain.transact("유출 키 폐기", r.retireKey(ISSUER, THUMB), "issuer")
    expect("UntrustedIssuerKey", lambda: pay(chain, kid, shop, 1_000))
    other = Account.create()
    expect("UntrustedIssuerKey", lambda: chain.transact("유출 키로 지급", v.grant(other.address, 1, ISSUER, 50, NULL2, THUMB), "operator"))

    K2 = b"\x44" * 32
    expect("UntrustedIssuerKey", lambda: chain.transact("유출 키로 연결", v.rebind(NULL1, kid.address, 43, THUMB), "operator"))
    chain.transact("새 키 등록", r.rotateKey(ISSUER, K2, False), "issuer")
    chain.transact("새 키 증명으로 연결", v.rebind(NULL1, kid.address, 43, K2), "operator")
    pay(chain, kid, shop, 1_000)
    assert v.totalSupply().call() == 44_000  # 새 돈은 발행되지 않았다


def test_routine_rotation_keeps_existing_grants_spendable(env):
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    chain.transact("정기 교체", r.rotateKey(ISSUER, b"\x55" * 32, False), "issuer")
    pay(chain, kid, shop, 1_000)


def test_deactivated_issuer_freezes_its_grants(env):
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    chain.transact("발급기관 정지", r.setIssuerActive(ISSUER, False), "governor")
    expect("UntrustedIssuerKey", lambda: pay(chain, kid, shop, 1_000))


# ── 사업 종료 · 잔액 소각 ─────────────────────────────────


def short_program(hours=1):
    """종료가 가까운 사업을 띄우고 지급까지 끝낸 상태를 만든다."""
    now = int(time.time())
    chain = Chain.local(program_name="짧은 사업", max_per_payment=9000, valid_until=now + 3600 * hours)
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("등록", r.registerIssuer(ISSUER, chain.roles["issuer"], THUMB, "서구청"), "governor")
    shop = merchant_address("SHOP-1")
    chain.transact("가맹점", v.setMerchant(shop, to_bytes32("SHOP-1"), MEAL, True), "operator")
    kid = Account.create()
    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    return chain, shop, kid, now


def end(chain, now, hours=2):
    chain.w3.provider.ethereum_tester.time_travel(now + 3600 * hours)
    chain.w3.provider.ethereum_tester.mine_blocks(1)


def test_burn_expired_after_program_end_is_permissionless_and_idempotent():
    chain, shop, kid, now = short_program()
    v = chain.voucher.functions
    pay(chain, kid, shop, 3_000)

    # 종료 전에는 누구도 소각할 수 없다
    expect("ProgramNotEnded", lambda: chain.transact("이른 소각", v.burnExpired([kid.address]), "operator"))
    assert v.balanceOf(kid.address).call() == 7_000

    end(chain, now)
    # 소각 전이라도 쓸 수 있는 돈은 0, 장부 잔액은 아직 그대로
    assert v.spendableBalanceOf(kid.address).call() == 0
    assert v.balanceOf(kid.address).call() == 7_000

    # 집행기관이 아닌 계정(keeper 역할)이 호출해도 된다 — 그래서 "자동" 소각
    res = chain.transact("종료 후 소각", v.burnExpired([kid.address, Account.create().address]), "governor")
    assert v.balanceOf(kid.address).call() == 0
    assert v.totalSupply().call() == 0
    assert v.expiredTotal().call() == 7_000
    events = [(e["event"], e["args"]) for e in res.events]
    assert ("Expired", {"beneficiary": kid.address, "amount": 7_000}) in events
    assert any(name == "Transfer" and args["from"] == kid.address and int(args["to"], 16) == 0 and args["value"] == 7_000
               for name, args in events)
    assert sum(name == "Expired" for name, _ in events) == 1  # 잔액 0인 주소는 조용히 건너뛴다

    # 다시 호출해도 아무 일도 없다(멱등) — 이벤트 없음, 합계 그대로
    again = chain.transact("재소각", v.burnExpired([kid.address]), "issuer")
    assert again.events == []
    assert v.expiredTotal().call() == 7_000 and v.totalSupply().call() == 0


def test_program_end_blocks_rebind_but_settlement_still_works():
    chain, shop, kid, now = short_program()
    r, v = chain.registry.functions, chain.voucher.functions
    pay(chain, kid, shop, 4_000)
    chain.transact("구 증명 폐기", r.revoke(ISSUER, 42), "issuer")

    end(chain, now)
    expect("ProgramEnded", lambda: chain.transact("종료 후 연결", v.rebind(NULL1, kid.address, 43, THUMB), "operator"))
    expect("ProgramEnded", lambda: chain.transact("종료 후 연결(새 지갑)", v.rebind(NULL1, Account.create().address, 43, THUMB), "operator"))
    # 사업 종료 + 서명 유효시간 경과가 겹치면 사업 종료가 사유로 뜬다
    expect("ProgramEnded", lambda: pay(chain, kid, shop, 1_000, deadline=now - 60))

    # 가맹점이 이미 제공한 급식 대금은 종료 뒤에도 정산된다
    assert v.receivable(shop).call() == 4_000
    chain.transact("종료 후 소각", v.burnExpired([kid.address]), "operator")
    assert v.receivable(shop).call() == 4_000  # 소각은 정산 대기액을 건드리지 않는다
    res = chain.transact("종료 후 정산", v.settle(shop), "operator")
    assert res.events[0] == {"event": "Settled", "args": {"merchant": shop, "amount": 4_000}}
    assert v.receivable(shop).call() == 0


def test_explicit_revert_reasons_for_zero_inputs(env):
    chain, shop, kid = env
    r, v = chain.registry.functions, chain.voucher.functions
    zero = "0x" + "00" * 20
    expect("ZeroAddress", lambda: chain.transact("빈 주소 지급", v.grant(zero, 1_000, ISSUER, 42, NULL1, THUMB), "operator"))
    expect("ZeroAmount", lambda: chain.transact("0원 지급", v.grant(kid.address, 0, ISSUER, 42, NULL1, THUMB), "operator"))
    expect("ZeroAddress", lambda: chain.transact("빈 가맹점", v.setMerchant(zero, to_bytes32("x"), MEAL, True), "operator"))
    expect("ZeroAddress", lambda: chain.transact("빈 가맹점 일괄", v.setMerchants([shop, zero], [MEAL, MEAL], [MEAL, MEAL], True), "operator"))
    assert v.balanceOf(kid.address).call() == 0 and v.totalSupply().call() == 0

    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    expect("ZeroAmount", lambda: pay(chain, kid, shop, 0))
    expect("ZeroAddress", lambda: chain.transact("빈 주소로 연결", v.rebind(NULL1, zero, 43, THUMB), "operator"))

    expect("ZeroAddress", lambda: chain.transact("관리 계정 없는 등록", r.registerIssuer(to_bytes32("x"), zero, THUMB, "x"), "governor"))
    expect("UnknownIssuer", lambda: chain.transact("없는 발급기관 정지", r.setIssuerActive(to_bytes32("없는-구청"), False), "governor"))
    chain.transact("정지", r.setIssuerActive(ISSUER, False), "governor")  # 등록된 발급기관은 정지된다
    assert not r.isActiveIssuer(ISSUER).call()


# ── 감사 반영 2차: 관리 계정 교체 · 키 관리 no-op 거부 · 배포 인자 검사 · 빈 정산 거부 · EIP-5267 ──


def deploy_error(chain, name, args, sender):
    """배포 트랜잭션은 transact() 를 거치지 않아 사유가 원시 revert 로 온다 — chain._errors 로 이름을 푼다."""
    from web3.exceptions import ContractCustomError, ContractLogicError

    from app.chain import _revert_selector

    try:
        from eth_tester.exceptions import TransactionFailed
    except ImportError:
        TransactionFailed = ContractLogicError
    with pytest.raises((ChainError, ContractCustomError, ContractLogicError, TransactionFailed)) as e:
        chain._deploy(name, args, sender)
    if isinstance(e.value, ChainError):
        return e.value.code
    return chain._errors.get(_revert_selector(e.value) or "", "REVERTED")


def test_governor_can_replace_lost_issuer_controller(env):
    chain, _, _ = env
    r = chain.registry.functions
    zero = "0x" + "00" * 20
    new_ctl = chain.roles["operator"]  # 시연 계정 중 발급기관 관리 계정이 아닌 것

    expect("NotGovernor", lambda: chain.transact("권한 없음", r.setIssuerController(ISSUER, new_ctl), "issuer"))
    expect("UnknownIssuer", lambda: chain.transact("없는 발급기관", r.setIssuerController(to_bytes32("없는-구청"), new_ctl), "governor"))
    expect("ZeroAddress", lambda: chain.transact("빈 관리 계정", r.setIssuerController(ISSUER, zero), "governor"))

    res = chain.transact("관리 계정 교체", r.setIssuerController(ISSUER, new_ctl), "governor")
    assert res.events == [{"event": "IssuerControllerChanged",
                           "args": {"issuerId": "0x" + ISSUER.hex(), "oldController": chain.roles["issuer"], "newController": new_ctl}}]
    assert r.issuers(ISSUER).call()[0] == new_ctl
    # 신뢰 목록·활성 상태는 그대로 — 정지 후 재등록과 달리 기존 지급이 멈추지 않는다
    assert r.isTrustedKey(ISSUER, THUMB).call() and r.isActiveIssuer(ISSUER).call()

    expect("NotIssuerController", lambda: chain.transact("옛 관리 계정 폐기", r.revoke(ISSUER, 7), "issuer"))
    chain.transact("새 관리 계정 폐기", r.revoke(ISSUER, 7), "operator")
    assert r.isRevoked(ISSUER, 7).call()
    expect("NotIssuerController", lambda: chain.transact("옛 관리 계정 키 교체", r.rotateKey(ISSUER, b"\x66" * 32, False), "issuer"))
    chain.transact("새 관리 계정 키 교체", r.rotateKey(ISSUER, b"\x66" * 32, False), "operator")


def test_key_management_refuses_no_op_actions(env):
    chain, _, _ = env
    r = chain.registry.functions
    K2 = b"\x22" * 32
    expect("SameKey", lambda: chain.transact("같은 키로 교체", r.rotateKey(ISSUER, THUMB, False), "issuer"))
    expect("SameKey", lambda: chain.transact("같은 키로 유출 대응", r.rotateKey(ISSUER, THUMB, True), "issuer"))
    assert r.isTrustedKey(ISSUER, THUMB).call()  # 거부됐으니 현재 키는 그대로 신뢰된다

    expect("KeyNotTrusted", lambda: chain.transact("등록된 적 없는 키 폐기", r.retireKey(ISSUER, K2), "issuer"))
    chain.transact("정기 교체", r.rotateKey(ISSUER, K2, False), "issuer")
    chain.transact("과거 키 폐기", r.retireKey(ISSUER, THUMB), "issuer")
    expect("KeyNotTrusted", lambda: chain.transact("이미 폐기된 키 재폐기", r.retireKey(ISSUER, THUMB), "issuer"))
    # 정기 교체로 다시 신뢰 목록에 올리면 폐기할 수 있다
    chain.transact("이전 키 복귀", r.rotateKey(ISSUER, THUMB, False), "issuer")
    assert r.isTrustedKey(ISSUER, THUMB).call()
    chain.transact("다시 폐기", r.retireKey(ISSUER, THUMB), "issuer")
    assert not r.isTrustedKey(ISSUER, THUMB).call()


def test_constructor_refuses_arguments_that_would_freeze_the_program(env):
    chain, _, _ = env
    op = chain.roles["operator"]
    zero = "0x" + "00" * 20
    future = int(time.time()) + 86400
    good = ["사업", chain.registry.address, op, 9000, future]
    assert deploy_error(chain, "PurposeVoucher", ["사업", chain.registry.address, zero, 9000, future], op) == "ZeroAddress"
    assert deploy_error(chain, "PurposeVoucher", ["사업", zero, op, 9000, future], op) == "ZeroAddress"
    assert deploy_error(chain, "PurposeVoucher", ["사업", chain.registry.address, op, 0, future], op) == "ZeroAmount"
    chain_now = chain.w3.eth.get_block("latest")["timestamp"]
    assert deploy_error(chain, "PurposeVoucher", ["사업", chain.registry.address, op, 9000, chain_now], op) == "ProgramEnded"
    assert deploy_error(chain, "PurposeVoucher", ["사업", chain.registry.address, op, 9000, chain_now - 3600], op) == "ProgramEnded"
    fresh = chain._deploy("PurposeVoucher", good, op)  # 같은 인자에서 하나만 고치면 배포된다
    assert fresh.functions.operator().call() == op and fresh.functions.validUntil().call() == future


def test_settle_refuses_when_nothing_is_owed(env):
    chain, shop, kid = env
    v = chain.voucher.functions
    expect("NothingToSettle", lambda: chain.transact("빈 정산", v.settle(shop), "operator"))
    expect("NothingToSettle", lambda: chain.transact("모르는 가맹점 정산", v.settle(merchant_address("NOBODY")), "operator"))

    chain.transact("지급", v.grant(kid.address, 10_000, ISSUER, 42, NULL1, THUMB), "operator")
    pay(chain, kid, shop, 4_000)
    res = chain.transact("정산", v.settle(shop), "operator")
    assert res.events == [{"event": "Settled", "args": {"merchant": shop, "amount": 4_000}}]
    expect("NothingToSettle", lambda: chain.transact("재정산", v.settle(shop), "operator"))  # 빈 Settled 는 남지 않는다


def test_eip712_domain_matches_domain_separator(env):
    from eth_abi import encode
    from eth_utils import keccak

    chain, _, _ = env
    v = chain.voucher.functions
    fields, name, version, chain_id, verifying, salt, extensions = v.eip712Domain().call()
    assert fields == b"\x0f" and salt == b"\x00" * 32 and extensions == []
    assert (name, version) == ("DaeguPurposeVoucher", "1")
    assert chain_id == chain.w3.eth.chain_id and verifying == chain.voucher.address

    # 외부 지갑이 이 네 필드로 계산하는 도메인 해시가 컨트랙트가 서명 검증에 쓰는 값과 같다
    type_hash = keccak(text="EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)")
    expected = keccak(encode(["bytes32", "bytes32", "bytes32", "uint256", "address"],
                             [type_hash, keccak(text=name), keccak(text=version), chain_id, verifying]))
    assert v.domainSeparator().call() == expected
    # app.chain 이 서명에 쓰는 도메인도 같은 값이다
    typed = chain.payment_typed_data(Account.create().address, merchant_address("x"), 1, int(time.time()) + 60, b"\0" * 32)
    assert (typed["domain"]["name"], typed["domain"]["version"], typed["domain"]["chainId"], typed["domain"]["verifyingContract"]) \
        == (name, version, chain_id, verifying)
