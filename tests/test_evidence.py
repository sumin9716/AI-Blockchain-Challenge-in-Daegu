"""온체인 기록 수집(app/evidence.py)과 testnet_evidence.py 의 입력 모드."""
import json
import sys
import time
from pathlib import Path

import pytest
from eth_account import Account

from app import evidence
from app.chain import Chain, merchant_address, sign_payment, to_bytes32

ISSUER = to_bytes32("daegu-seogu")
THUMB = b"\x11" * 32
MEAL = to_bytes32("일반음식점")


@pytest.fixture
def scenario():
    """등록 → 가맹점 3곳 → 지급 → 결제 → 정지 → 해제 → 폐기 → (종료 후) 소각."""
    now = int(time.time())
    chain = Chain.local(program_name="대구 아동급식 지원", max_per_payment=9000, valid_until=now + 3600)
    r, v = chain.registry.functions, chain.voucher.functions
    chain.transact("등록", r.registerIssuer(ISSUER, chain.roles["issuer"], THUMB, "대구 서구청"), "governor")
    shops = [merchant_address(f"S{i}") for i in range(3)]
    chain.transact("화이트리스트", v.setMerchants(shops, [to_bytes32(f"S{i}") for i in range(3)], [MEAL] * 3, True), "operator")
    kid = Account.create()
    chain.transact("지급", v.grant(kid.address, 27_000, ISSUER, 42, to_bytes32("가구|사업|기간"), THUMB), "operator")
    deadline, ref = now + 600, to_bytes32("r1")
    sv, sr, ss = sign_payment(kid.key, chain.payment_typed_data(kid.address, shops[0], 8_000, deadline, ref))
    chain.transact("결제", v.payWithSig(kid.address, shops[0], 8_000, deadline, ref, sv, sr, ss), "operator")
    chain.transact("정지", v.setMerchant(shops[1], to_bytes32("S1"), MEAL, False), "operator")
    chain.transact("해제", v.setMerchant(shops[1], to_bytes32("S1"), MEAL, True), "operator")
    chain.transact("폐기", r.revoke(ISSUER, 42), "issuer")
    chain.w3.provider.ethereum_tester.time_travel(now + 7200)
    chain.w3.provider.ethereum_tester.mine_blocks(1)
    chain.transact("소각", v.burnExpired([kid.address]), "operator")
    return chain


def test_collect_orders_labels_and_checks_privacy(scenario):
    chain = scenario
    ev = evidence.collect(chain.w3, chain.registry, chain.voucher, network="local",
                          include_txs=[t["hash"] for t in chain.log[:2]])
    rows, s = ev["rows"], ev["summary"]

    assert [r["block"] for r in rows] == sorted(r["block"] for r in rows)
    assert [r["kind"] for r in rows] == [
        "컨트랙트 배포", "컨트랙트 배포", "발급기관 등록", "가맹점 화이트리스트 반영", "지원금 지급", "결제",
        "가맹점 이용 정지", "가맹점 정지 해제", "증명 폐기", "사업 종료 소각",
    ]
    assert rows[0]["label"] == "CredentialRegistry 배포" and rows[1]["label"] == "PurposeVoucher 배포"
    assert rows[3]["label"] == "가맹점 화이트리스트 반영 (3곳)" and rows[3]["counts"] == {"MerchantUpdated": 3}
    assert rows[5]["label"] == "결제 8,000원" and set(rows[5]["events"]) == {"Paid", "Transfer"}
    assert rows[9]["label"] == "사업 종료 소각 (1명 잔액)" and "Expired" in rows[9]["events"]
    assert all(r["status"] == 1 for r in rows)
    assert all(r["privacy_check"] for r in rows)
    assert all(r["explorer"] is None for r in rows)

    # 해시·블록·가스는 Chain 이 기록한 값과 정확히 같다
    by_hash = {t["hash"]: t for t in chain.log}
    assert set(by_hash) == {r["hash"] for r in rows}
    for r in rows:
        assert r["gas_used"] == by_hash[r["hash"]]["gas_used"] and r["block"] == by_hash[r["hash"]]["block"]
    assert s["total_gas"] == sum(t["gas_used"] for t in chain.log)
    assert sum(g["gas"] for g in s["gas_by_kind"]) == s["total_gas"]
    assert s["tx_count"] == len(chain.log) == 10 and s["privacy_passed"] == 10
    assert s["chain_id"] == chain.w3.eth.chain_id
    assert s["registry"] == chain.registry.address and s["voucher"] == chain.voucher.address
    assert s["first_timestamp"] <= s["last_timestamp"] and isinstance(s["first_timestamp"], int)
    assert s["event_counts"]["MerchantUpdated"] == 5 and s["event_counts"]["Expired"] == 1


def test_collect_small_batches_and_explorer_links(scenario):
    chain = scenario
    full = evidence.collect(chain.w3, chain.registry, chain.voucher)
    small = evidence.collect(chain.w3, chain.registry, chain.voucher, batch=2, explorer="https://amoy.polygonscan.com/",
                             network="amoy")
    assert [r["hash"] for r in small["rows"]] == [r["hash"] for r in full["rows"]]
    assert len(full["rows"]) == 8  # 배포 2건은 이벤트가 없어 include_txs 없이는 빠진다
    assert all(r["explorer"] == f"https://amoy.polygonscan.com/tx/{r['hash']}" for r in small["rows"])
    assert small["summary"]["network"] == "amoy"


def test_collect_falls_back_when_provider_rejects_wide_ranges(scenario, monkeypatch):
    chain = scenario
    w3 = chain.w3
    real = w3.eth.get_logs
    calls = []

    def picky(flt):
        span = flt["toBlock"] - flt["fromBlock"] + 1
        calls.append(span)
        if span > 4:
            raise ValueError({"code": -32005, "message": "block range too wide"})
        return real(flt)

    monkeypatch.setattr(w3.eth, "get_logs", picky)
    ev = evidence.collect(w3, chain.registry, chain.voucher, batch=2000)
    assert len(ev["rows"]) == 8                                   # 넓은 범위가 거부돼도 결과는 같다
    assert calls[0] > 4 and len(calls) > 1                        # 첫 호출은 넓게, 거부되면 절반씩 줄인다
    assert sum(c for c in calls if c <= 4) == w3.eth.block_number + 1   # 성공한 작은 범위들이 전체를 빠짐없이 덮는다


def test_privacy_check_flags_string_args_outside_issuer_name():
    assert evidence._args_are_opaque("Paid", {"merchant": "address", "amount": "uint256", "receiptRef": "bytes32"})
    assert evidence._args_are_opaque("IssuerRegistered", {"issuerId": "bytes32", "name": "string"})
    assert not evidence._args_are_opaque("Granted", {"beneficiary": "address", "memo": "string"})


def test_from_results_uses_captured_chain_log(tmp_path):
    log = [
        {"label": "CredentialRegistry 배포", "hash": "0x01", "block": 1, "gas_used": 686_915, "events": [], "at": 1_789_652_091, "explorer": None},
        {"label": "서구청을 발급기관 신뢰 목록에 등록", "hash": "0x03", "block": 3, "gas_used": 138_269, "at": 1_789_652_092, "explorer": None,
         "events": [{"event": "IssuerRegistered", "args": {"issuerId": "0xaa", "controller": "0xbb", "keyThumbprint": "0xcc", "name": "대구광역시 서구청"}}]},
        {"label": "결제 8,000원 — 소문난부자돼지국밥", "hash": "0x08", "block": 8, "gas_used": 107_534, "at": 1_789_652_131, "explorer": None,
         "events": [{"event": "Transfer", "args": {"from": "0x1", "to": "0x0", "value": 8000}},
                    {"event": "Paid", "args": {"merchant": "0x2", "amount": 8000, "receiptRef": "0xdd"}}]},
        {"label": "가맹점 이용 정지 — [모의] 편의점 C009", "hash": "0x0c", "block": 12, "gas_used": 27_742, "at": 1_789_652_139, "explorer": None,
         "events": [{"event": "MerchantUpdated", "args": {"merchant": "0x3", "merchantRef": "0xee", "category": "0xff", "active": False}}]},
    ]
    results = {"base_url": "http://127.0.0.1:8700", "steps": [
        {"key": "1_match", "snapshot": {"state": {"chain": {"network": "local", "chain_id": 7, "log": log[:1]}}}},
        {"key": "7c", "snapshot": {"state": {"chain": {"network": "local", "chain_id": 7, "registry": "0xR", "voucher": "0xV",
                                                       "log": list(reversed(log))}}}},
    ]}
    path = tmp_path / "results.json"
    path.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")

    ev = evidence.from_results(json.loads(path.read_text(encoding="utf-8")))
    rows, s = ev["rows"], ev["summary"]
    assert [r["block"] for r in rows] == [1, 3, 8, 12]                       # 마지막 단계의 로그, 블록순
    assert [r["label"] for r in rows] == [t["label"] for t in log]           # 시연이 붙인 설명 유지
    assert [r["kind"] for r in rows] == ["컨트랙트 배포", "발급기관 등록", "결제", "가맹점 이용 정지"]
    assert rows[2]["counts"] == {"Transfer": 1, "Paid": 1} and rows[2]["timestamp"] == 1_789_652_131
    assert all(r["privacy_check"] and r["status"] == 1 for r in rows)
    assert s["network"] == "local" and s["chain_id"] == 7 and s["registry"] == "0xR" and s["voucher"] == "0xV"
    assert s["tx_count"] == 4 and s["total_gas"] == sum(t["gas_used"] for t in log) and s["source"] == "results"


def test_js_writer_embeds_valid_json_and_md_has_table(tmp_path):
    ev = {"summary": {"network": "local", "chain_id": 1, "registry": "0xR", "voucher": "0xV", "tx_count": 1, "total_gas": 5,
                      "privacy_passed": 1, "first_timestamp": 1_789_652_091, "last_timestamp": 1_789_652_091, "source": "chain",
                      "gas_by_kind": [{"kind": "결제", "count": 1, "gas": 5}]},
          "rows": [{"hash": "0x" + "ab" * 32, "block": 1, "timestamp": 1_789_652_091, "gas_used": 5, "status": 1, "kind": "결제",
                    "label": "결제 8,000원", "events": ["Paid"], "counts": {"Paid": 1}, "privacy_check": True,
                    "explorer": "https://amoy.polygonscan.com/tx/0x" + "ab" * 32}]}
    js, md = tmp_path / "e.js", tmp_path / "e.md"
    evidence.write_js(ev, js)
    evidence.write_md(ev, md)

    text = js.read_text(encoding="utf-8")
    assert text.startswith(evidence.JS_PREFIX) and text.rstrip().endswith(";")
    parsed = json.loads(text[len(evidence.JS_PREFIX):].rstrip().rstrip(";"))
    assert parsed == ev and "결제 8,000원" in text                             # ensure_ascii=False

    table = md.read_text(encoding="utf-8")
    assert "| 순서 | 트랜잭션 | 이벤트 | 블록 | 시각(KST) | 가스 | Polygonscan 링크 |" in table
    assert "2026-09-17 22:34:51" in table and "[0xabababab…ababab](https://amoy.polygonscan.com/tx/0x" in table
    assert "로컬 EVM 기록" in table


def test_cli_local_mode_writes_outputs(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import testnet_evidence

    ev = testnet_evidence.main(["--local", "--out", str(tmp_path)])
    assert (tmp_path / "testnet_evidence.js").exists() and (tmp_path / "testnet_evidence.md").exists()
    kinds = [r["kind"] for r in ev["rows"]]
    assert kinds == ["컨트랙트 배포", "컨트랙트 배포", "발급기관 등록", "가맹점 화이트리스트 반영", "지원금 지급", "결제",
                     "증명 폐기", "사업 종료 소각"]
    assert ev["summary"]["network"] == "local" and ev["summary"]["privacy_passed"] == 8
