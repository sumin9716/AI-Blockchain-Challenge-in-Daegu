"""시험망 재연결(rebind) 추적 — 시연 영상 ③의 잔액이 어디서 왔는지 체인에서 직접 읽어 기록한다.

영상 ③(2026-10-01 영상 회차)은 '재발급된 증명에 기존 지원금 연결(추가 지급 없음)'이다. 덱의 메모는 그 잔액의 내력과
이전 증명이 폐기됐는지를 이 파일에서 읽는다(손으로 적지 않는다). 거래를 보내지 않는다 — 읽기만 한다.

읽는 것 (같은 배포 — deployments/amoy.json)
  - PurposeVoucher 의 Granted · Rebound 이벤트와 그 거래 입력(grant · rebind 인자: 상태 번호 · 가명 번호)
  - CredentialRegistry 의 CredentialRevoked 이벤트
  - 지금 상태: 각 상태 번호의 isRevoked, 마지막 보유 주소의 잔액

남기는 것: 주소·해시·블록·시각·상태 번호·가명 번호·금액뿐(키 없음). RPC 주소는 호스트만 남긴다.

실행
  .venv/bin/python scripts/trace_rebind_chain.py                    # 공개 노드(publicnode)에서 읽어 docs/deck/rebind_trace.json
  .venv/bin/python scripts/trace_rebind_chain.py --rpc https://...  # 다른 노드
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.chain import http_web3, load_artifact, redact_url  # noqa: E402
from app.config import ROOT  # noqa: E402

OUT = ROOT / "docs" / "deck" / "rebind_trace.json"
DEPLOYMENT = ROOT / "deployments" / "amoy.json"
SCHEMA = "daegu-rebind-trace/1"
PUBLIC_RPC = "https://polygon-amoy-bor-rpc.publicnode.com"  # 키 없는 공개 노드
TO_BLOCK = 49007000   # 영상 회차(블록 49006853~49006975 — 영상 프레임 기준)가 끝난 뒤. 보강 회차(49699601~)는 재연결이 없다
CHUNK = 1000          # eth_getLogs 한 번에 읽는 블록 수(공개 노드 제한)


def _logs(event, start: int, end: int) -> list:
    out = []
    b = start
    while b <= end:
        e = min(b + CHUNK - 1, end)
        out.extend(event.get_logs(from_block=b, to_block=e))
        b = e + 1
    return out


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def trace(w3, dep: dict, to_block: int) -> dict:
    vabi = load_artifact("PurposeVoucher")["abi"]
    rabi = load_artifact("CredentialRegistry")["abi"]
    voucher = w3.eth.contract(address=dep["PurposeVoucher"], abi=vabi)
    registry = w3.eth.contract(address=dep["CredentialRegistry"], abi=rabi)
    start = int(dep["deploy_block"])
    ts_cache: Dict[int, int] = {}

    def ts(block: int) -> int:
        if block not in ts_cache:
            ts_cache[block] = int(w3.eth.get_block(block)["timestamp"])
        return ts_cache[block]

    def args_of(tx_hash) -> dict:
        tx = w3.eth.get_transaction(tx_hash)
        _fn, args = voucher.decode_function_input(tx["input"])
        return dict(args)

    grants = []
    for lg in _logs(voucher.events.Granted, start, to_block):
        a = args_of(lg["transactionHash"])
        grants.append({
            "hash": "0x" + lg["transactionHash"].hex().removeprefix("0x"), "block": lg["blockNumber"], "time_utc": _iso(ts(lg["blockNumber"])),
            "beneficiary": lg["args"]["beneficiary"], "amount": int(lg["args"]["amount"]),
            "status_index": int(a["statusIndex"]), "nullifier": "0x" + bytes(a["nullifier"]).hex(),
            "issuer_id": "0x" + bytes(a["issuerId"]).hex(),
        })
    revokes = []
    for lg in _logs(registry.events.CredentialRevoked, start, to_block):
        revokes.append({
            "hash": "0x" + lg["transactionHash"].hex().removeprefix("0x"), "block": lg["blockNumber"], "time_utc": _iso(ts(lg["blockNumber"])),
            "status_index": int(lg["args"]["statusIndex"]), "issuer_id": "0x" + bytes(lg["args"]["issuerId"]).hex(),
        })
    rebinds = []
    for lg in _logs(voucher.events.Rebound, start, to_block):
        a = args_of(lg["transactionHash"])
        rebinds.append({
            "hash": "0x" + lg["transactionHash"].hex().removeprefix("0x"), "block": lg["blockNumber"], "time_utc": _iso(ts(lg["blockNumber"])),
            "from": lg["args"]["from"], "to": lg["args"]["to"], "balance": int(lg["args"]["balance"]),
            "nullifier": "0x" + bytes(a["nullifier"]).hex(), "new_status_index": int(a["newStatusIndex"]),
        })

    chains = []
    for nul in sorted({r["nullifier"] for r in rebinds}):
        g = next((x for x in grants if x["nullifier"] == nul), None)
        if g is None:
            continue
        cur = g["status_index"]
        links: List[dict] = []
        for r in sorted((x for x in rebinds if x["nullifier"] == nul), key=lambda x: x["block"]):
            prev_rev = next((v for v in revokes if v["status_index"] == cur and v["block"] < r["block"]), None)
            links.append({**r, "prev_status_index": cur,
                          "prev_revoked_before": prev_rev is not None,
                          "prev_revoked_by": prev_rev["hash"] if prev_rev else None,
                          "prev_revoked_block": prev_rev["block"] if prev_rev else None})
            cur = r["new_status_index"]
        statuses = [g["status_index"]] + [x["new_status_index"] for x in links]
        holder = links[-1]["to"] if links else g["beneficiary"]
        chains.append({
            "nullifier": nul,
            "grant": g,
            "rebinds": links,
            "revocations": [v for v in revokes if v["status_index"] in statuses],
            "now": {
                "block": int(w3.eth.block_number),
                "is_revoked": {str(si): bool(registry.functions.isRevoked(bytes.fromhex(g["issuer_id"][2:]), si).call()) for si in statuses},
                "holder": holder,
                "holder_balance": int(voucher.functions.balanceOf(holder).call()),
            },
            # 시나리오 이름은 docs/presentation/design_bank_hole.json(A — 구청이 끝낸 자격 되살리기 · C — 이전 증명이 살아 있는 채 옮기기)
            "scenario_A_revoked_then_rebound": [x["hash"] for x in links if x["prev_revoked_before"]],
            "scenario_C_rebound_without_prior_revoke": [x["hash"] for x in links if not x["prev_revoked_before"]],
        })
    return {"grants": len(grants), "rebinds": len(rebinds), "revocations": len(revokes), "chains": chains}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rpc", default=PUBLIC_RPC, help="Amoy RPC URL (기본: 키 없는 공개 노드)")
    ap.add_argument("--to-block", type=int, default=TO_BLOCK)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    dep = json.loads(DEPLOYMENT.read_text(encoding="utf-8"))
    w3 = http_web3(a.rpc)
    if int(w3.eth.chain_id) != int(dep["chain_id"]):
        sys.exit(f"chain id 가 다릅니다: {w3.eth.chain_id} (예상 {dep['chain_id']})")
    body = trace(w3, dep, a.to_block)
    rec = {
        "schema": SCHEMA,
        "network": dep["network"], "chain_id": dep["chain_id"],
        "registry": dep["CredentialRegistry"], "voucher": dep["PurposeVoucher"],
        "rpc_host": redact_url(a.rpc),
        "read_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "from_block": int(dep["deploy_block"]), "to_block": a.to_block,
        "source": "체인에서 직접 읽음 — Granted·Rebound·CredentialRevoked 이벤트와 grant·rebind 거래 입력, 지금 상태는 isRevoked·balanceOf",
        "honesty": "Polygon Amoy 테스트넷 · 합성 데이터 · 세 기관 역할을 한 운영 계정이 보냄 · 읽기만 함(거래 없음)",
        **body,
    }
    a.out.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for c in rec["chains"]:
        print(f"가명 번호 {c['nullifier'][:10]}… 지급 #{c['grant']['status_index']} → 재연결 {len(c['rebinds'])}건 "
              f"(A {len(c['scenario_A_revoked_then_rebound'])} · C {len(c['scenario_C_rebound_without_prior_revoke'])})")
    print(f"→ {a.out.relative_to(ROOT) if a.out.is_relative_to(ROOT) else a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
