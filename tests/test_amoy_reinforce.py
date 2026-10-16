"""scripts/amoy_reinforce.py 드라이런 — 네트워크 없이 로컬 EVM(eth-tester)에서 Amoy 와 같은 순서로 돌린다.

배포는 scripts/deploy_amoy.py 의 본체로 하고(운영 계정 하나가 대구시·서구청·iM뱅크 겸), 기존 시험망 기록처럼
가맹점 하나를 정지하고 첫 가게에 결제를 하나 남긴 뒤 보강을 돌린다. 실제 Amoy 실행 전에 이 시험이 통과해야 한다.
"""
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from eth_account import Account
from eth_tester import EthereumTester, PyEVMBackend
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

from app import evidence
from app.chain import ISSUER_CONTROLLER_TAG, Chain, derived_account, load_artifact, sign_payment, to_bytes32
from app.config import Settings
from app.world import MerchantDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import amoy_reinforce  # noqa: E402
import deploy_amoy  # noqa: E402
import testnet_evidence  # noqa: E402

EXPLORER = "https://amoy.polygonscan.com"


@pytest.fixture(scope="module")
def net(tmp_path_factory):
    """기존 Amoy 상태를 흉내 낸 로컬 체인: 배포 + 가맹점 1곳 정지 + 첫 가게 결제 1건. 시험마다 base 스냅숏으로 되돌린다."""
    backend = PyEVMBackend()
    w3 = Web3(EthereumTesterProvider(EthereumTester(backend)))
    key = backend.account_keys[0].to_hex()
    op = Account.from_key(key)
    root = tmp_path_factory.mktemp("reinforce")
    settings = Settings(chain_mode="rpc", network="amoy", operator_private_key=key, program_days=30)
    dep_file = root / "deployments" / "amoy.json"
    roles = {"governor": op.address, "issuer": op.address, "operator": op.address}
    chain = Chain(w3, roles, None, None, network="amoy", explorer=EXPLORER, signer=op)
    dep = deploy_amoy.deploy(chain, settings, network="amoy", dep_file=dep_file,
                             issuer_file=root / "deployments" / "amoy.issuer.json", say=lambda _: None)
    v, r = chain.voucher.functions, chain.registry.functions
    shops = dep["whitelist_shop_ids"]
    # 기존 기록의 '가맹점 이용 정지'(3번째 가게) · 첫 가게 결제(정산 대기액이 남은 가게 — 보강은 이 가게를 고르지 않아야 한다)
    stopped = MerchantDirectory.address(shops[2])
    suspend = chain.transact("가맹점 이용 정지", v.setMerchant(stopped, to_bytes32(f"mealcard:{shops[2]}"), to_bytes32("일반음식점"), False), "operator")
    kid = Account.create()
    thumb = r.issuers(to_bytes32(dep["issuer_kid"])).call()[1]
    chain.transact("지급", v.grant(kid.address, 20_000, to_bytes32(dep["issuer_kid"]), 7, to_bytes32("기존 가구"), thumb), "operator")
    first = MerchantDirectory.address(shops[0])
    deadline = w3.eth.get_block("latest")["timestamp"] + 600
    typed = chain.payment_typed_data(kid.address, first, 8_000, deadline, to_bytes32("기존 결제"))
    chain.transact("결제", v.payWithSig(kid.address, first, 8_000, deadline, to_bytes32("기존 결제"), *sign_payment(kid.key, typed)), "operator")
    base_block = w3.eth.block_number
    tester = w3.provider.ethereum_tester
    return {"w3": w3, "key": key, "op": op, "dep": dep, "dep_file": dep_file, "root": root, "tester": tester,
            "snap": tester.take_snapshot(), "suspend_tx": suspend.hash, "stopped": stopped, "first": first,
            "shops": shops, "base_block": base_block}


def make_job(net, out, **kw):
    kw.setdefault("say", lambda _: None)
    return amoy_reinforce.Reinforce(net["w3"], net["op"], net["dep"], out=out, explorer=EXPLORER,
                                    suspended_txs=[net["suspend_tx"]],
                                    base_evidence={"to_block": net["base_block"], "tx_count": 9, "registry": net["dep"]["CredentialRegistry"]},
                                    wait_timeout=10, **kw)


@pytest.fixture
def fresh(net):
    net["tester"].revert_to_snapshot(net["snap"])
    return net


@pytest.fixture(scope="module")
def done(net, tmp_path_factory):
    """보강을 한 번 끝까지 돌린 결과(모듈 공유). 이 상태의 체인이 필요한 시험은 after 스냅숏으로 되돌린다."""
    net["tester"].revert_to_snapshot(net["snap"])
    out = tmp_path_factory.mktemp("rein_out") / "testnet_reinforce.json"
    rec = make_job(net, out).run()
    return {"rec": rec, "out": out, "after": net["tester"].take_snapshot()}


def test_dry_run_records_two_reverts_and_controller_split(net, done):
    rec = done["rec"]
    assert rec["status"] == "complete", rec.get("stopped")
    steps = {s["key"]: s for s in rec["steps"]}
    assert [s["key"] for s in rec["steps"]] == amoy_reinforce.STEP_ORDER
    assert all(s["outcome"] == "as_expected" for s in rec["steps"])
    # 실패 거래 2건이 블록에 status 0 으로 남고, 사유는 재실행으로 읽은 이름 있는 오류다
    assert steps["pay_revoked"]["status"] == 0 and steps["pay_revoked"]["revert"]["error"] == "CredentialRevoked"
    assert steps["pay_suspended"]["status"] == 0 and steps["pay_suspended"]["revert"]["error"] == "MerchantNotAllowed"
    assert steps["pay_revoked"]["simulated_before"]["error"] == "CredentialRevoked"
    assert all(steps[k]["status"] == 1 for k in amoy_reinforce.STEP_ORDER if k not in amoy_reinforce.EXPECTED_REVERTS)
    assert steps["pay_revoked"]["gas_limit"] == amoy_reinforce.FAIL_GAS_LIMIT > steps["pay_revoked"]["gas_used"]
    # 관리 계정 분리: 운영 키에서 유도한 주소로 바뀌고, 폐기는 그 주소가 보냈다
    ctl = derived_account(net["key"], ISSUER_CONTROLLER_TAG).address
    assert ctl != net["op"].address
    assert [e["event"] for e in steps["set_controller"]["events"]] == ["IssuerControllerChanged"]
    assert steps["set_controller"]["events"][0]["args"]["newController"] == ctl
    assert steps["revoke_a"]["from"] == ctl and [e["event"] for e in steps["revoke_a"]["events"]] == ["CredentialRevoked"]
    assert all(steps[k]["from"] == net["op"].address for k in amoy_reinforce.STEP_ORDER if k != "revoke_a")
    assert rec["checks"][0]["key"] == "operator_cannot_revoke" and rec["checks"][0]["result"] == "NotIssuerController"
    # 정산 대기액이 남은 첫 가게·정지된 가게를 피해 정상 가게를 골랐다
    assert rec["merchants"]["suspended"]["address"] == net["stopped"]
    assert rec["merchants"]["active"]["address"] not in (net["first"], net["stopped"])
    assert steps["settle"]["events"][0]["event"] == "Settled" and steps["settle"]["events"][0]["args"]["amount"] == amoy_reinforce.PAY_AMOUNT
    fin = rec["final_state"]
    assert fin["issuer_controller"] == ctl and fin["a_revoked"] and not fin["b_revoked"]
    assert (fin["a_balance"], fin["a_nonce"]) == (amoy_reinforce.GRANT_AMOUNT, 0)          # 남은 잔액은 쓸 수 없다
    assert (fin["b_balance"], fin["b_nonce"]) == (amoy_reinforce.GRANT_AMOUNT - amoy_reinforce.PAY_AMOUNT, 1)
    assert fin["merchant_ok_receivable"] == 0 and fin["merchant_suspended_active"] is False
    assert rec["totals"]["tx_count"] == 9 and rec["totals"]["reverted"] == 2 and rec["totals"]["succeeded"] == 7


def test_gas_plan_covers_dry_run_and_fits_budget(done):
    """예산 계산의 단계별 가스 한도가 드라이런 실측보다 크고, 30 gwei 기준 예상 비용이 0.06 POL 이내다."""
    for s in done["rec"]["steps"]:
        assert s["gas_used"] <= s["gas_limit"] <= amoy_reinforce.GAS_PLAN[s["key"]], s["key"]
    plan_cost = sum(amoy_reinforce.GAS_PLAN.values()) * Web3.to_wei(30, "gwei") + amoy_reinforce.wei(amoy_reinforce.FUND_POL)
    assert Decimal(plan_cost) / Decimal(10**18) <= amoy_reinforce.BUDGET_POL


def test_record_has_no_key_or_signature_material(net, done):
    text = done["out"].read_text(encoding="utf-8").lower()
    accts = amoy_reinforce.reinforce_accounts(net["key"])
    secrets_hex = [net["key"].lower().removeprefix("0x")] + [bytes(a.key).hex() for a in accts.values()]
    assert not any(h in text for h in secrets_hex)
    assert "raw_transaction" not in text and '"v"' not in text and '"r"' not in text and '"s"' not in text
    assert done["rec"]["accounts"]["issuer_controller"]["address"] == accts["controller"].address


def test_rerun_after_complete_refuses_and_keeps_record(net, done):
    net["tester"].revert_to_snapshot(done["after"])
    before = done["out"].read_text(encoding="utf-8")
    nonce = net["w3"].eth.get_transaction_count(net["op"].address)
    rec = make_job(net, done["out"]).run()
    assert rec["status"] == "aborted" and "이미 완료" in rec["stopped"]["reason"]
    assert done["out"].read_text(encoding="utf-8") == before
    assert net["w3"].eth.get_transaction_count(net["op"].address) == nonce


def test_server_rpc_mode_uses_derived_controller_for_revoke(net, done):
    """보강 뒤 CHAIN_MODE=rpc 로 붙으면 서버의 폐기·키 교체(역할 issuer)가 유도한 관리 계정으로 나간다."""
    net["tester"].revert_to_snapshot(done["after"])
    chain = Chain.rpc(rpc_url="http://unused", private_key=net["key"], deployment_file=net["dep_file"], explorer=None, w3=net["w3"])
    ctl = derived_account(net["key"], ISSUER_CONTROLLER_TAG).address
    assert chain.roles["issuer"] == ctl and chain.roles["operator"] == net["op"].address
    # 로컬 EVM 은 eth_call 에도 '블록 가스 한도 × 가스값' 잔액을 요구한다(실제 노드는 아니다) — 시험에서만 채워 준다
    net["w3"].eth.send_transaction({"from": net["op"].address, "to": ctl, "value": Web3.to_wei(1, "ether")})
    res = chain.transact("폐기", chain.registry.functions.revoke(to_bytes32(net["dep"]["issuer_kid"]), 123), "issuer")
    assert net["w3"].eth.get_transaction(res.hash)["from"] == ctl


def test_server_rpc_mode_unchanged_without_split(fresh):
    chain = Chain.rpc(rpc_url="http://unused", private_key=fresh["key"], deployment_file=fresh["dep_file"], explorer=None, w3=fresh["w3"])
    assert chain.roles["issuer"] == fresh["op"].address


def test_budget_or_balance_shortfall_aborts_before_any_tx(fresh, tmp_path, monkeypatch):
    w3, op = fresh["w3"], fresh["op"]
    nonce = w3.eth.get_transaction_count(op.address)
    out = tmp_path / "r.json"
    rec = make_job(fresh, out, budget_pol=Decimal("0.001")).run()
    assert rec["status"] == "aborted" and rec["stopped"]["step"] == "preflight" and "예산" in rec["stopped"]["reason"]
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "aborted" and rec["totals"]["tx_count"] == 0

    real = w3.eth.get_balance
    monkeypatch.setattr(w3.eth, "get_balance", lambda a, *x: 10**15 if a == op.address else real(a, *x))
    out.unlink()
    rec = make_job(fresh, out).run()
    assert rec["status"] == "aborted" and "잔액" in rec["stopped"]["reason"]
    assert w3.eth.get_transaction_count(op.address) == nonce


def test_check_mode_writes_nothing(fresh, tmp_path):
    out = tmp_path / "r.json"
    rec = make_job(fresh, out).run(check_only=True)
    assert rec["status"] == "checked" and not out.exists()
    assert rec["preflight"]["remaining_steps"] == amoy_reinforce.STEP_ORDER


def test_unexpected_state_stops(fresh, tmp_path):
    """정지됐던 가게가 다시 열려 있으면 '정지된 가게로 결제' 장면이 성립하지 않는다 — 거래 없이 멈춘다."""
    voucher = fresh["w3"].eth.contract(address=fresh["dep"]["PurposeVoucher"], abi=load_artifact("PurposeVoucher")["abi"])
    voucher.functions.setMerchant(fresh["stopped"], b"\0" * 32, b"\0" * 32, True).transact({"from": fresh["op"].address})
    rec = make_job(fresh, tmp_path / "r.json").run()
    assert rec["status"] == "aborted" and "이용 가능" in rec["stopped"]["reason"]


def test_partial_run_is_recorded_and_resumes(fresh, tmp_path, monkeypatch):
    out = tmp_path / "r.json"
    real = amoy_reinforce.Reinforce._payment

    # 공개 RPC 처럼 키가 경로에 든 주소 — web3 오류 문장은 경로만 싣기도 한다. 기록에는 호스트만 남아야 한다.
    monkeypatch.setattr(fresh["w3"].provider, "endpoint_uri", "https://rpc.example/v2/SECRETKEY123456?token=QUERYSECRET9", raising=False)

    def flaky(self, who, merchant, key):
        if key == "pay_suspended":
            raise ConnectionError("RPC 연결 끊김 https://rpc.example/v2/SECRETKEY123456?token=QUERYSECRET9 · url: /v2/SECRETKEY123456 "
                                  "· token=QUERYSECRET9 " + "x" * 400)
        return real(self, who, merchant, key)

    monkeypatch.setattr(amoy_reinforce.Reinforce, "_payment", flaky)
    rec = make_job(fresh, out).run()
    assert rec["status"] == "partial"
    assert rec["stopped"]["step"] == "pay_revoked" and rec["stopped"]["after_last_recorded"] is True
    reason = rec["stopped"]["reason"]
    assert reason.startswith("ConnectionError: RPC 연결 끊김 https://rpc.example · url: /v2/*** · token=***") and len(reason) <= 320
    dumped = json.dumps(rec, ensure_ascii=False) + out.read_text(encoding="utf-8")
    assert "SECRETKEY123456" not in dumped and "QUERYSECRET9" not in dumped
    assert amoy_reinforce._scrub("plain", None) == "plain" and amoy_reinforce._scrub("x", "https://h/short") == "x"
    assert [s["key"] for s in rec["steps"]] == amoy_reinforce.STEP_ORDER[:6]
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "partial"

    monkeypatch.setattr(amoy_reinforce.Reinforce, "_payment", real)
    nonce = fresh["w3"].eth.get_transaction_count(fresh["op"].address)
    rec2 = make_job(fresh, out).run()
    assert rec2["status"] == "complete", rec2.get("stopped")
    assert [s["key"] for s in rec2["steps"]] == amoy_reinforce.STEP_ORDER
    assert [s["hash"] for s in rec2["steps"][:6]] == [s["hash"] for s in rec["steps"]]   # 앞 단계는 다시 보내지 않았다
    assert fresh["w3"].eth.get_transaction_count(fresh["op"].address) == nonce + 3
    assert rec2["earlier_stops"][0]["step"] == "pay_revoked" and rec2["totals"]["tx_count"] == 9


def test_testnet_evidence_attaches_reinforce_and_keeps_base_rows(net, done, tmp_path, capsys):
    net["tester"].revert_to_snapshot(done["after"])
    base = testnet_evidence.from_rpc(net["dep_file"], "http://unused", EXPLORER, to_block=net["base_block"], w3=net["w3"])
    evidence.write_js(base, tmp_path / "testnet_evidence.js")
    before = evidence.read_js(tmp_path / "testnet_evidence.js")

    ev = testnet_evidence.main(["--reinforce-only", "--out", str(tmp_path), "--reinforce", str(done["out"])])
    after = evidence.read_js(tmp_path / "testnet_evidence.js")
    assert after["rows"] == before["rows"] and after["summary"] == before["summary"]   # 기본 기록 그대로
    rein = after["reinforce"]
    assert rein == json.loads(json.dumps(ev["reinforce"]))
    assert rein["summary"]["tx_count"] == 9 and rein["summary"]["reverted"] == 2 and rein["summary"]["status"] == "complete"
    assert rein["summary"]["privacy_passed"] == 9
    fails = [r for r in rein["rows"] if r["status"] == 0]
    assert [(r["kind"], r["error"]) for r in fails] == [("결제 거절", "CredentialRevoked"), ("결제 거절", "MerchantNotAllowed")]
    assert rein["summary"]["issuer_controller_after"] == derived_account(net["key"], ISSUER_CONTROLLER_TAG).address
    md = (tmp_path / "testnet_evidence.md").read_text(encoding="utf-8")
    assert "## 보강 회차" in md and "거절 — CredentialRevoked" in md and "거절 — MerchantNotAllowed" in md

    # RPC 에서 다시 읽어도(끝 블록 미지정) 기본 기록은 보강 직전에서 끊기고 보강은 따로 붙는다
    dep_copy = tmp_path / "amoy.json"
    dep_copy.write_text(net["dep_file"].read_text(encoding="utf-8"), encoding="utf-8")
    real = testnet_evidence.from_rpc
    seen = {}

    def via_tester(dep_path, rpc, explorer, *, to_block=None, w3=None):
        seen["to_block"] = to_block
        return real(dep_path, rpc, explorer, to_block=to_block, w3=net["w3"])

    testnet_evidence.from_rpc = via_tester
    try:
        ev2 = testnet_evidence.main(["--deployment", str(dep_copy), "--out", str(tmp_path / "rpc"), "--reinforce", str(done["out"])])
    finally:
        testnet_evidence.from_rpc = real
    assert seen["to_block"] == net["base_block"]
    assert [r["hash"] for r in ev2["rows"]] == [r["hash"] for r in before["rows"]] and ev2["reinforce"]["summary"]["tx_count"] == 9


def test_reinforce_not_attached_to_other_deployment(tmp_path):
    ev = testnet_evidence.main(["--local", "--out", str(tmp_path)])
    assert "reinforce" not in ev
