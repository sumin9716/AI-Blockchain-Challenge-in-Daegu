"""체인 어댑터 경계: Chain 이 ChainAdapter 를 만족하고, 프로필·연결·대구체인 슬롯·D마일 게이트웨이가 설정대로 동작한다."""
import json
from pathlib import Path

import pytest
from eth_tester import EthereumTester, PyEVMBackend
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

import app.config
from app import dmile
from app.adapters import AdapterNotConfigured, ChainAdapter, DaeguChainAdapter, daeguchain, describe_adapters
from app.chain import NETWORKS, Chain, ChainError, network_profile, profile_for_settings
from app.config import Settings


@pytest.fixture(scope="module")
def local_chain():
    return Chain.connect(Settings(chain_mode="local", program_days=1))


@pytest.fixture
def tester_w3():
    backend = PyEVMBackend()
    w3 = Web3(EthereumTesterProvider(EthereumTester(backend)))
    return w3, backend.account_keys[0].to_hex()


def _write_deployment(path: Path, chain: Chain, *, network: str, chain_id) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "network": network, "chain_id": chain_id, "deploy_block": chain.log[0]["block"],
        "CredentialRegistry": chain.registry.address, "PurposeVoucher": chain.voucher.address,
        "valid_until": chain.valid_until, "issuer_kid": "daegu-seogu", "whitelist_shop_ids": [], "transactions": [],
    }), encoding="utf-8")


# ── 프로필 ─────────────────────────────────────────────


def test_network_profiles():
    amoy = network_profile("amoy")
    assert amoy["chain_id"] == 80002 and amoy["kind"] == "public-evm" and amoy["rpc_url"].startswith("https://")
    dg = network_profile("daeguchain", {})
    assert dg["chain_id"] is None and dg["rpc_url"] == "" and dg["kind"] == "permissioned-evm" and dg["status"] == "API 확보 대기"
    dg = network_profile("daeguchain", {"DAEGUCHAIN_RPC_URL": "https://rpc.daeguchain.example", "DAEGUCHAIN_CHAIN_ID": "4200"})
    assert dg["chain_id"] == 4200 and dg["status"] == "설정됨"
    assert network_profile("nope")["kind"] == "unknown"
    assert set(NETWORKS) == {"amoy", "daeguchain"}


def test_settings_override_profile_urls():
    s = Settings(chain_mode="rpc", network="amoy", rpc_url="https://my-node.example", explorer_url="")
    p = profile_for_settings(s)
    assert p["rpc_url"] == "https://my-node.example" and p["explorer_url"] == "https://amoy.polygonscan.com"


# ── 로컬 EVM ───────────────────────────────────────────


def test_local_chain_satisfies_adapter_protocol(local_chain):
    assert isinstance(local_chain, ChainAdapter)
    assert local_chain.network == "local" and local_chain.deploy_block == 0 and local_chain.valid_until
    assert local_chain.registry.address and local_chain.voucher.address
    assert local_chain.w3.eth.chain_id == local_chain.payment_typed_data(
        local_chain.roles["operator"], local_chain.roles["operator"], 1, 1, b"\0" * 32)["domain"]["chainId"]


def test_bad_chain_mode_is_named():
    with pytest.raises(ChainError) as e:
        Chain.connect(Settings(chain_mode="testnet"))
    assert e.value.code == "BAD_CHAIN_MODE"
    with pytest.raises(ChainError) as e:
        Chain.connect(Settings(chain_mode="rpc", network="mars", operator_private_key="0x" + "11" * 32))
    assert e.value.code == "UNKNOWN_NETWORK"


# ── 대구체인 슬롯 ────────────────────────────────────────


def test_daeguchain_without_config_says_what_to_fill(monkeypatch):
    for k in ("DAEGUCHAIN_RPC_URL", "DAEGUCHAIN_CHAIN_ID", "DAEGUCHAIN_EXPLORER_URL"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(chain_mode="rpc", network="daeguchain")
    with pytest.raises(AdapterNotConfigured) as e:
        Chain.connect(s)
    assert e.value.code == "ADAPTER_NOT_CONFIGURED"
    assert isinstance(e.value, ChainError)
    for name in ("DAEGUCHAIN_RPC_URL", "DAEGUCHAIN_CHAIN_ID", "OPERATOR_PRIVATE_KEY", "deploy_amoy.py --network daeguchain"):
        assert name in e.value.message
    assert DaeguChainAdapter.assumption.startswith("EVM 호환")


def test_daeguchain_connects_when_configured(local_chain, tester_w3, tmp_path, monkeypatch):
    w3, key = tester_w3
    monkeypatch.setattr(app.config, "ROOT", tmp_path)
    s = Settings(chain_mode="rpc", network="daeguchain", operator_private_key=key,
                 daeguchain_rpc_url="https://rpc.daeguchain.example", daeguchain_chain_id=local_chain.w3.eth.chain_id,
                 daeguchain_explorer_url="https://scan.daeguchain.example")
    # 배포 기록이 없으면 배포 명령을 알려 준다
    with pytest.raises(AdapterNotConfigured) as e:
        daeguchain(s, w3=local_chain.w3)
    assert "daeguchain.json" in e.value.message

    _write_deployment(s.deployment_file, local_chain, network="daeguchain", chain_id=local_chain.w3.eth.chain_id)
    chain = Chain.connect(s, w3=local_chain.w3)
    assert isinstance(chain, ChainAdapter) and chain.network == "daeguchain"
    assert chain.explorer == "https://scan.daeguchain.example"
    assert chain.deploy_block == local_chain.log[0]["block"] and chain.valid_until == local_chain.valid_until
    assert chain.registry.functions.governor().call() == local_chain.roles["governor"]  # 같은 배포에 붙었다

    # 배포 기록의 chain id 가 노드와 다르면 거부
    dep = json.loads(s.deployment_file.read_text(encoding="utf-8"))
    dep["chain_id"] = 80002
    s.deployment_file.write_text(json.dumps(dep), encoding="utf-8")
    with pytest.raises(ChainError) as e:
        Chain.connect(s, w3=local_chain.w3)
    assert e.value.code == "WRONG_NETWORK" and "80002" in e.value.message


def test_rpc_unreachable_is_readable(local_chain, tmp_path, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", tmp_path)
    s = Settings(chain_mode="rpc", network="amoy", rpc_url="http://127.0.0.1:9", operator_private_key="0x" + "11" * 32)
    _write_deployment(s.deployment_file, local_chain, network="amoy", chain_id=80002)
    with pytest.raises(ChainError) as e:
        Chain.connect(s)
    assert e.value.code == "RPC_UNREACHABLE" and "http://127.0.0.1:9" in e.value.message


def test_rpc_missing_key_or_deployment(tmp_path, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", tmp_path)
    with pytest.raises(ChainError) as e:
        Chain.connect(Settings(chain_mode="rpc", network="amoy"))
    assert e.value.code == "NO_OPERATOR_KEY"
    with pytest.raises(ChainError) as e:
        Chain.connect(Settings(chain_mode="rpc", network="amoy", operator_private_key="0x" + "11" * 32))
    assert e.value.code == "NO_DEPLOYMENT" and "deploy_amoy.py" in e.value.message


# ── D마일 게이트웨이 ─────────────────────────────────────


def test_mock_dmile_gateway():
    g = dmile.MockDMileGateway()
    assert isinstance(g, dmile.DMileGateway)
    assert g.credit("0xabc", 300, "봉사 3시간")["balance"] == 300
    assert g.balance("0xabc") == 300
    r = g.redeem("0xabc", 120, "mealcard:SHOP-1")
    assert r["ok"] and r["balance"] == 180 and r["mock"] is True
    with pytest.raises(ValueError, match="부족"):
        g.redeem("0xabc", 1000, "mealcard:SHOP-1")
    with pytest.raises(ValueError):
        g.credit("0xabc", -5, "음수")
    with pytest.raises(ValueError):
        g.credit("0xabc", 0, "0점")
    assert [c["op"] for c in g.calls] == ["credit", "balance", "redeem"]
    assert g.balance("0xnobody") == 0


def test_daeguchain_dmile_gateway_requires_config():
    with pytest.raises(AdapterNotConfigured) as e:
        dmile.DaeguChainDMileGateway("", "")
    assert "DAEGUCHAIN_API_URL" in e.value.message and "DAEGUCHAIN_API_KEY" in e.value.message
    with pytest.raises(AdapterNotConfigured):
        dmile.DaeguChainDMileGateway("https://api.daeguchain.example", "")
    g = dmile.DaeguChainDMileGateway("https://api.daeguchain.example/", "k")
    assert isinstance(g, dmile.DMileGateway) and g.base_url == "https://api.daeguchain.example"
    assert set(g._ENDPOINTS) == {"credit", "balance", "redeem"}
    assert g._map_response("balance", {"balance": "42"}) == {"balance": 42}
    assert g._map_response("credit", {"success": True, "balance": 7, "txId": "t1"})["ref"] == "t1"
    assert isinstance(dmile.make_gateway(Settings()), dmile.MockDMileGateway)
    assert isinstance(dmile.make_gateway(Settings(daeguchain_api_url="https://api.daeguchain.example", daeguchain_api_key="k")),
                      dmile.DaeguChainDMileGateway)


def test_dmile_logs_never_pair_pseudonym_with_points(caplog):
    import logging

    g = dmile.DaeguChainDMileGateway("https://api.daeguchain.example", "k", timeout=0.01)
    with caplog.at_level(logging.INFO, logger="daegu-wallet.dmile"):
        with pytest.raises(RuntimeError):
            g.credit("0xSECRETPSEUDONYM", 300, "봉사")
    assert any("300" in r.getMessage() for r in caplog.records)
    assert all("0xSECRETPSEUDONYM" not in r.getMessage() for r in caplog.records)


# ── 상태 요약 ───────────────────────────────────────────


def test_describe_adapters_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(app.config, "ROOT", tmp_path)
    d = describe_adapters(Settings())
    assert set(d) == {"chain", "dmile"}
    assert {"mode", "network", "name", "kind", "status", "configured"} <= set(d["chain"])
    assert d["chain"]["mode"] == "local" and d["chain"]["name"] == "로컬 EVM" and d["chain"]["configured"] is True
    assert d["dmile"]["mode"] == "mock" and d["dmile"]["configured"] is False and d["dmile"]["wired"] is False

    d = describe_adapters(Settings(chain_mode="rpc", network="daeguchain"))
    assert d["chain"]["name"] == "대구체인" and d["chain"]["kind"] == "permissioned-evm"
    assert d["chain"]["configured"] is False and d["chain"]["status"] == "API 확보 대기"
    assert d["chain"]["assumption"].startswith("EVM 호환")

    d = describe_adapters(Settings(chain_mode="rpc", network="amoy", operator_private_key="0x" + "11" * 32))
    assert d["chain"]["name"] == "Polygon Amoy 테스트넷" and d["chain"]["configured"] is False and d["chain"]["status"] == "설정 필요"
    assert json.dumps(d, ensure_ascii=False)  # 화면에 그대로 보내도 되는 값만
    assert "11111111" not in json.dumps(d)     # 비밀값은 없다


def test_redact_url_hides_tokens_and_keys():
    from app.chain import redact_url

    assert redact_url("https://polygon-amoy.g.alchemy.com/v2/SECRETKEY") == "https://polygon-amoy.g.alchemy.com"
    assert redact_url("https://user:pw@rpc.daeguchain.example:8545/?token=abc") == "https://rpc.daeguchain.example:8545"
    assert "SECRET" not in redact_url("http://10.0.0.5:8545/SECRET")


def test_fee_fields_fall_back_to_legacy_gas_price_without_eip1559():
    """baseFeePerGas 가 없는 노드(허가형 체인·옛 노드)는 legacy gasPrice 로 보낸다."""
    import time as _t

    from app.chain import Chain

    chain = Chain.local(program_name="p", max_per_payment=9000, valid_until=int(_t.time()) + 3600)
    fields = chain._fee_fields()
    assert "maxFeePerGas" in fields or "gasPrice" in fields

    class FakeEth:
        gas_price = 7
        max_priority_fee = 1

        @staticmethod
        def get_block(_):
            return {}

    class FakeW3:
        eth = FakeEth()

    chain.w3 = FakeW3()
    assert chain._fee_fields() == {"gasPrice": 7}


def test_fee_fields_pin_amoy_priority_fee_despite_node_suggestion():
    """Amoy 에서는 노드가 95 gwei 를 제안해도 30 gwei 로 고정한다 — 실측에서 제안값이 널뛰어 등록 한 번에 0.5 POL 이 나갔다."""
    import time as _t

    from web3 import Web3

    from app.chain import AMOY_PRIORITY_GWEI, Chain

    chain = Chain.local(program_name="p", max_per_payment=9000, valid_until=int(_t.time()) + 3600)

    class FakeEth:
        gas_price = Web3.to_wei(95, "gwei")
        max_priority_fee = Web3.to_wei(95, "gwei")

        @staticmethod
        def get_block(_):
            return {"baseFeePerGas": 63}

    class FakeW3:
        eth = FakeEth()

    chain.w3 = FakeW3()
    chain.network = "amoy"
    fields = chain._fee_fields()
    assert fields["maxPriorityFeePerGas"] == Web3.to_wei(AMOY_PRIORITY_GWEI, "gwei")
    assert fields["maxFeePerGas"] == 63 * 2 + Web3.to_wei(AMOY_PRIORITY_GWEI, "gwei")
    chain.network = "local"   # 다른 네트워크는 노드 제안값을 그대로 쓴다
    assert chain._fee_fields()["maxPriorityFeePerGas"] == Web3.to_wei(95, "gwei")


def test_http_web3_carries_poa_middleware():
    """Polygon(Amoy·PoS)은 PoA 라 extraData 가 32바이트를 넘는다 — 미들웨어 없이는 get_block 이 죽는다(실제 Amoy 노드에서 확인)."""
    from web3.middleware import ExtraDataToPOAMiddleware
    from web3.providers.base import BaseProvider

    from app.chain import http_web3

    w3 = http_web3("http://127.0.0.1:1")   # 연결하지 않는다 — 미들웨어 구성만 본다
    assert ExtraDataToPOAMiddleware in w3.middleware_onion

    class PoaBlockProvider(BaseProvider):   # extraData 105바이트짜리 블록을 돌려주는 가짜 노드
        def make_request(self, method, params):
            if method == "eth_getBlockByNumber":
                return {"jsonrpc": "2.0", "id": 1, "result": {
                    "number": "0x10", "hash": "0x" + "11" * 32, "parentHash": "0x" + "22" * 32, "nonce": "0x0000000000000000",
                    "sha3Uncles": "0x" + "33" * 32, "logsBloom": "0x" + "00" * 256, "transactionsRoot": "0x" + "44" * 32,
                    "stateRoot": "0x" + "55" * 32, "receiptsRoot": "0x" + "66" * 32, "miner": "0x" + "77" * 20,
                    "difficulty": "0x0", "totalDifficulty": "0x0", "extraData": "0x" + "ab" * 105, "size": "0x100",
                    "gasLimit": "0x1c9c380", "gasUsed": "0x0", "timestamp": "0x5f5e100", "transactions": [], "uncles": [],
                    "baseFeePerGas": "0x3f", "mixHash": "0x" + "88" * 32}}
            return {"jsonrpc": "2.0", "id": 1, "result": "0x13882"}

        def is_connected(self, show_traceback=False):
            return True

    w3.provider = PoaBlockProvider()
    blk = w3.eth.get_block("latest")
    assert blk["number"] == 16 and blk["baseFeePerGas"] == 63
