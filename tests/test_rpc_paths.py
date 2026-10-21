"""CHAIN_MODE=rpc 경로를 실제 RPC 없이 검증한다.

eth-tester 체인을 Chain.rpc 에 주입하고, scripts/deploy_amoy.py 의 배포 본체로 임시 폴더에 배포 기록·서명키 파일을 만든 뒤
World 를 rpc 모드로 띄운다. 공개 RPC 의 get_logs 범위 제한, 서명키 파일 갱신, 실데이터 연결이 대상이다.
"""
import json
import sys
from pathlib import Path

import pytest
from eth_account import Account
from eth_tester import EthereumTester, PyEVMBackend
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

import app.config
from app import sdjwt
from app.chain import ISSUER_CONTROLLER_TAG, Chain, derived_account
from app.config import Settings
from app.world import PROGRAM_AUD, REQUIRED, DemoError, MerchantDirectory, World

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import deploy_amoy  # noqa: E402

NEED = list(REQUIRED)


@pytest.fixture(scope="module")
def testnet(tmp_path_factory):
    """임시 폴더에 배포된 '테스트넷' 하나 — 모듈 안의 테스트가 공유한다 (배포 ≈ 3초)."""
    backend = PyEVMBackend()
    w3 = Web3(EthereumTesterProvider(EthereumTester(backend)))
    key = backend.account_keys[0].to_hex()
    acct = Account.from_key(key)
    root = tmp_path_factory.mktemp("root")
    settings = Settings(chain_mode="rpc", network="amoy", operator_private_key=key, program_days=30)
    dep_file, issuer_file = root / "deployments" / "amoy.json", root / "deployments" / "amoy.issuer.json"
    roles = {"governor": acct.address, "issuer": acct.address, "operator": acct.address}
    chain = Chain(w3, roles, None, None, network="amoy", explorer="https://amoy.polygonscan.com", signer=acct)
    dep = deploy_amoy.deploy(chain, settings, network="amoy", dep_file=dep_file, issuer_file=issuer_file, say=lambda _: None)
    return {"w3": w3, "settings": settings, "root": root, "dep": dep, "dep_file": dep_file, "issuer_file": issuer_file}


@pytest.fixture
def rpc_world(testnet, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", testnet["root"])
    original = Chain.rpc.__func__

    def inject(cls, **kw):
        kw["w3"] = testnet["w3"]
        return original(cls, **kw)

    monkeypatch.setattr(Chain, "rpc", classmethod(inject))
    return World(testnet["settings"])


def test_deploy_record_has_block_metadata_and_new_issuer_format(testnet):
    dep = testnet["dep"]
    assert dep["chain_id"] == testnet["w3"].eth.chain_id and dep["deploy_block"] >= 1
    assert dep["total_gas"] > 0 and len(dep["whitelist_shop_ids"]) > 0
    assert all({"label", "hash", "block", "gas_used", "at", "explorer"} <= set(t) for t in dep["transactions"])
    assert all(t["block"] >= dep["deploy_block"] and t["gas_used"] > 0 for t in dep["transactions"])
    doc = json.loads(testnet["issuer_file"].read_text(encoding="utf-8"))
    assert set(doc) == {"kid", "private_jwk", "keys", "pseudonym_secret"} and len(doc["keys"]) == 1

    # 유도 계정(derived_account): 같은 키·태그면 항상 같은 계정, 태그가 다르면 다른 계정, str(0x…)·bytes 키는 같은 결과
    key = testnet["settings"].operator_private_key
    d1 = derived_account(key, ISSUER_CONTROLLER_TAG)
    assert d1.address == derived_account(key, ISSUER_CONTROLLER_TAG).address
    assert d1.address == derived_account(bytes.fromhex(key.removeprefix("0x")), ISSUER_CONTROLLER_TAG).address
    assert d1.address != derived_account(key, b"other-tag").address
    assert d1.address != Account.from_key(key).address and Web3.is_checksum_address(d1.address)


def test_startup_attaches_with_deploy_block_and_tx_metadata(rpc_world, testnet):
    w = rpc_world
    dep = testnet["dep"]
    assert w.settings.chain_mode == "rpc" and w.chain.network == "amoy"
    assert w.deploy_block == dep["deploy_block"] and w.chain.deploy_block == dep["deploy_block"]
    assert w.valid_until == dep["valid_until"]
    assert len(w.merchants.whitelist) == len(dep["whitelist_shop_ids"])
    first = w.chain.log[0]
    assert first["block"] == dep["deploy_block"] and first["gas_used"] > 0 and first["at"] > 0
    st = w.state()
    assert st["chain"]["network_name"] == "Polygon Amoy 테스트넷" and st["chain"]["deploy_block"] == dep["deploy_block"]
    assert st["chain"]["mode"] == "rpc" and st["adapters"]["chain"]["configured"] is True
    assert st["issuer"]["trusted"] is True
    assert "ledger_balance" in st["wallet"]


def test_issuer_controller_lookup_failure_is_logged_not_swallowed(rpc_world, testnet, monkeypatch, caplog):
    """관리 계정 조회가 실패하면(옛 ABI·RPC 오류) 운영 계정으로 계속하되 경고를 남긴다 — 폐기가 거부될 때 원인을 찾을 수 있게."""
    from types import SimpleNamespace

    w = rpc_world
    key = testnet["settings"].operator_private_key
    before = dict(w.chain.roles)

    def boom(*_a, **_k):   # web3 전송 오류처럼 본문에 RPC 경로(키)가 들어 있다
        raise ValueError("HTTPSConnectionPool(host='rpc.example', port=443): Max retries exceeded with url: /v2/SECRETKEY123456")

    monkeypatch.setattr(w.chain, "registry", SimpleNamespace(functions=SimpleNamespace(issuers=boom), address=w.chain.registry.address))
    monkeypatch.setattr(w.chain, "w3", SimpleNamespace(provider=SimpleNamespace(endpoint_uri="https://rpc.example/v2/SECRETKEY123456")))
    with caplog.at_level("WARNING", logger="daegu-wallet"):
        w.chain._attach_issuer_controller(key, "daegu-seogu")
    lines = [r.getMessage() for r in caplog.records if "발급기관 관리 계정을 확인하지 못했습니다" in r.getMessage()]
    assert len(lines) == 1 and "ValueError" in lines[0] and "daegu-seogu" in lines[0] and "https://rpc.example" in lines[0]
    assert "SECRETKEY123456" not in lines[0]                                    # RPC 경로의 키는 예외 본문·주소 어느 쪽으로도 남지 않는다
    assert key.removeprefix("0x") not in lines[0]                               # 운영 키는 로그에 남지 않는다
    assert w.chain.roles == before                                              # 아무것도 바꾸지 않았다


def test_onchain_payments_are_read_in_batches_from_deploy_block(rpc_world, testnet, monkeypatch):
    w = rpc_world
    w3 = testnet["w3"]
    w.issue()
    r = w.enroll(NEED)
    assert r["verification"]["ok"] and r["grant"]["tx"]["explorer"].startswith("https://amoy.polygonscan.com/tx/0x")
    shop = next(iter(w.merchants.whitelist))
    assert w.pay(shop, 7000)["ok"]

    # 공개 RPC 처럼: 3블록보다 넓은 범위는 거부한다
    real_get_logs = w3.eth.get_logs
    seen = {"rejected": 0, "min_from": None, "ranges": []}

    def picky(params):
        a, b = int(params["fromBlock"]), int(params["toBlock"])
        seen["min_from"] = a if seen["min_from"] is None else min(seen["min_from"], a)
        if b - a + 1 > 3:
            seen["rejected"] += 1
            raise ValueError("query exceeds max block range 3")
        seen["ranges"].append((a, b))
        return real_get_logs(params)

    monkeypatch.setattr(w3.eth, "get_logs", picky)
    payments = w._onchain_payments()
    assert seen["rejected"] > 0 and all(b - a + 1 <= 3 for a, b in seen["ranges"])
    assert seen["min_from"] == w.deploy_block   # 0 이 아니라 배포 블록부터
    assert len(payments) == 1
    p = payments[0]
    assert p.shop_id == shop and p.amount == 7000 and p.beneficiary == w.wallet.address and p.source == "onchain"

    # 범위와 무관한 오류는 그대로 올린다
    def broken(params):
        raise ValueError("unauthorized")

    monkeypatch.setattr(w3.eth, "get_logs", broken)
    with pytest.raises(ValueError, match="unauthorized"):
        w._onchain_payments()


def test_key_rotation_rewrites_issuer_file_and_survives_restart(rpc_world, testnet, monkeypatch):
    w = rpc_world
    w.issue()
    cred = w.wallet.current()
    holder_key = w.wallet.holder_key
    assert w.enroll(NEED)["verification"]["ok"]
    key1 = w.issuer.thumbprint.hex()
    routine = w.rotate_issuer_key(compromised=False)
    assert routine["old"] == "0x" + key1

    doc = json.loads(testnet["issuer_file"].read_text(encoding="utf-8"))
    assert len(doc["keys"]) == 2
    thumbs = {sdjwt.jwk_thumbprint(sdjwt.public_jwk(sdjwt.key_from_private_jwk(j))).hex() for j in doc["keys"]}
    assert thumbs == set(w.issuer.keys)
    assert sdjwt.jwk_thumbprint(sdjwt.public_jwk(sdjwt.key_from_private_jwk(doc["private_jwk"]))).hex() == w.issuer.thumbprint.hex()

    # 서버를 다시 켠 것처럼 같은 파일로 새 World — 키1로 서명한 증명이 여전히 검증된다
    fresh = World(testnet["settings"])
    assert fresh.issuer.thumbprint.hex() == w.issuer.thumbprint.hex() and set(fresh.issuer.keys) == thumbs
    assert fresh.issuer.secret == w.issuer.secret   # 가명 번호도 이어진다
    nonce = fresh.operator.new_nonce()
    presentation = sdjwt.present(cred["sd_jwt"], disclose=set(NEED), holder_key=holder_key, aud=PROGRAM_AUD, nonce=nonce)
    result = fresh._verify(presentation, nonce)
    assert result["ok"] is True and result["issuer_key_thumbprint"] == "0x" + key1

    # 유출 대응: 키1 폐기 → 파일은 그대로 두 키를 기억하지만 체인이 키1을 거부한다
    w.retire_issuer_key("0x" + key1)
    assert len(json.loads(testnet["issuer_file"].read_text(encoding="utf-8"))["keys"]) == 2
    nonce = fresh.operator.new_nonce()
    presentation = sdjwt.present(cred["sd_jwt"], disclose=set(NEED), holder_key=holder_key, aud=PROGRAM_AUD, nonce=nonce)
    assert fresh._verify(presentation, nonce)["error"]["code"] == "UNTRUSTED_ISSUER"


def test_old_issuer_file_format_still_loads(rpc_world, testnet):
    w = rpc_world
    old = {"kid": "daegu-seogu", "private_jwk": sdjwt.private_jwk(w.issuer.key)}
    path = testnet["root"] / "old.issuer.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    office = World._load_issuer(path, "daegu-seogu")
    assert office.thumbprint == w.issuer.thumbprint and list(office.keys) == [w.issuer.thumbprint.hex()]


def test_end_program_is_local_only(rpc_world):
    with pytest.raises(DemoError) as e:
        rpc_world.end_program()
    assert e.value.code == "NOT_LOCAL"


def test_real_payments_replace_simulation(testnet, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", testnet["root"])
    original = Chain.rpc.__func__
    monkeypatch.setattr(Chain, "rpc", classmethod(lambda cls, **kw: original(cls, **{**kw, "w3": testnet["w3"]})))
    s = Settings(**{**testnet["settings"].__dict__, "real_payments_csv": "data/samples/real_payments.sample.csv",
                    "real_payments_map": "data/samples/real_payments.map.json", "real_pseudonym_key": "test-key"})
    w = World(s)
    summary = w.monitor_simulate(seed=99)   # seed 는 무시되고 실데이터가 적재된다
    assert summary["real"] is True and summary["payments"] > 0 and summary["rows_in"] >= summary["rows_out"] > 0
    assert summary["date_range"][0] and summary["merchants"] > 0
    assert w.monitor_simulate(seed=1)["payments"] == summary["payments"]   # 두 번째 호출은 다시 읽지 않는다
    assert all(m.get("real") for m in w.merchants.extra.values())
    real_id = next(iter(w.merchants.extra))
    assert w.chain.voucher.functions.merchants(MerchantDirectory.address(real_id)).call()[0] is True   # 온체인 화이트리스트에 올랐다

    report = w.monitor_scan()
    assert report["source"] == "real" and "answer_key" not in report and "evaluation" not in report
    assert "counts" in report and report["payments_by_source"].get("real") == summary["payments"]
    assert report["real"]["rows_out"] == summary["rows_out"]
    st = w.state()
    assert st["monitor"]["real"] is True and st["monitor"]["simulation"]["real"] is True
    assert st["monitor"]["report"]["source"] == "real" and "answer_key" not in st["monitor"]["report"]
    assert "SAMPLE-M" not in json.dumps(st, ensure_ascii=False)   # 원본 회원 식별키는 어디에도 없다

    # 실데이터 가맹점도 정지·해제할 수 있다
    out = w.set_merchant_suspended(real_id, True, "확인")
    assert out["active_onchain"] is False
    assert w.set_merchant_suspended(real_id, False)["active_onchain"] is True


def test_bad_real_data_path_is_a_demo_error(testnet, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", testnet["root"])
    original = Chain.rpc.__func__
    monkeypatch.setattr(Chain, "rpc", classmethod(lambda cls, **kw: original(cls, **{**kw, "w3": testnet["w3"]})))
    s = Settings(**{**testnet["settings"].__dict__, "real_payments_csv": "data/samples/does_not_exist.csv"})
    w = World(s)
    with pytest.raises(DemoError) as e:
        w.monitor_scan()
    assert e.value.code == "REAL_DATA" and "does_not_exist.csv" in e.value.message
    assert w.sim is None
