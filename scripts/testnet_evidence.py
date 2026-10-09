"""온체인 기록을 읽어 발표 덱 10번 슬라이드(docs/deck)와 마크다운 표를 만든다.

세 가지 입력 중 하나를 쓴다.
  (기본)          deployments/<NETWORK>.json 이 있으면 RPC_URL 에 붙어 배포 블록부터 이벤트를 읽는다.
                  → 테스트넷의 실제 트랜잭션 해시가 슬라이드에 들어가고 Polygonscan 링크가 붙는다.
  --from-results  capture_demo.py 가 남긴 results.json 의 체인 기록을 쓴다(체인 연결 불필요).
  --local         프로세스 안의 EVM 에서 짧은 시나리오(등록·화이트리스트·지급·결제·폐기·소각)를 돌려 만든다.
배포 파일이 없으면 docs/screens/results.json 이 있을 때 --from-results, 없으면 --local 로 자동 전환한다.

출력: docs/deck/testnet_evidence.js (덱이 읽음), docs/deck/testnet_evidence.md (사람이 읽는 표).

보강 회차: scripts/amoy_reinforce.py 가 남긴 docs/deck/testnet_reinforce.json(서구청 관리 계정 분리 · 폐기 · 거절 거래 2건 · 정산)이
같은 배포의 것이면 `reinforce` 로 함께 담는다. 기본 기록(rows · summary)은 그대로 둔다 — RPC 에서 다시 읽을 때도 끝 블록을
보강 직전(기록의 base_evidence.to_block)으로 잡아, 보강 거래가 기본 기록에 섞이지 않는다.
  --reinforce-only  지금 testnet_evidence.js 의 기본 기록은 손대지 않고 보강 회차만 붙이거나 바꾼다(RPC 불필요).

테스트넷 기록을 넣는 순서
  1) .venv/bin/python scripts/deploy_amoy.py                # OPERATOR_PRIVATE_KEY · 테스트 POL 필요
  2) CHAIN_MODE=rpc 로 서버를 켜고 시연을 한 번 돌린다        # 또는 scripts/capture_demo.py
  3) .venv/bin/python scripts/testnet_evidence.py           # 이 스크립트 — 슬라이드 10 교체
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import evidence  # noqa: E402
from app.config import ROOT, load_settings  # noqa: E402

DECK = ROOT / "docs" / "deck"
RESULTS = ROOT / "docs" / "screens" / "results.json"
REINFORCE = DECK / "testnet_reinforce.json"

# 보강 단계 키 → 덱이 읽는 종류(kind). 거절 거래는 '결제 거절' 로 묶는다.
REINFORCE_KINDS = {
    "fund_controller": "가스비 송금", "set_controller": "발급기관 관리 계정 교체", "grant_a": "지원금 지급", "grant_b": "지원금 지급",
    "revoke_a": "증명 폐기", "pay_revoked": "결제 거절", "pay_suspended": "결제 거절", "pay_ok": "결제", "settle": "가맹점 정산",
}


def deploy_block(w3, deployment: dict) -> int:
    """배포 기록의 첫 트랜잭션(CredentialRegistry 배포) 영수증에서 시작 블록을 찾는다."""
    txs = deployment.get("transactions") or []
    if not txs:
        return 0
    return int(w3.eth.get_transaction_receipt(txs[0]["hash"])["blockNumber"])


AMOY_BLOCK_SECONDS = 2   # Polygon Amoy 블록 간격(대략) — 훑을 범위를 시간으로 감 잡는 데만 쓴다


def from_rpc(dep_file: Path, rpc_url: str, explorer: str | None, *, to_block: int | None = None, w3=None) -> dict:
    """배포 블록부터 to_block(기본 최신)까지 읽는다. w3 는 테스트에서 로컬 EVM 을 끼우기 위한 자리."""
    from app.chain import http_web3, load_artifact

    dep = json.loads(dep_file.read_text(encoding="utf-8"))
    if w3 is None:
        w3 = http_web3(rpc_url)   # PoA 미들웨어 포함 — Polygon 블록은 extraData 가 길다
    if not w3.is_connected():
        sys.exit(f"RPC에 연결할 수 없습니다: {rpc_url}")
    registry = w3.eth.contract(address=dep["CredentialRegistry"], abi=load_artifact("CredentialRegistry")["abi"])
    voucher = w3.eth.contract(address=dep["PurposeVoucher"], abi=load_artifact("PurposeVoucher")["abi"])
    start = deploy_block(w3, dep)
    latest = w3.eth.block_number
    end = latest if to_block is None else min(int(to_block), latest)
    span = max(0, end - start + 1)
    print(f"{dep.get('network')} chain {w3.eth.chain_id} · 블록 {start} → {end} ({span:,}블록) 에서 이벤트를 읽습니다")
    if span > evidence.DEFAULT_BATCH:
        hours = span * AMOY_BLOCK_SECONDS / 3600
        print(f"  힌트: 배포 뒤 약 {hours:.1f}시간치 블록입니다(Amoy ≈ {AMOY_BLOCK_SECONDS}초/블록). "
              "시연 직후에 실행하거나 --to-block 으로 끝 블록을 잡으면 훑는 범위가 작아집니다.")
    return evidence.collect(
        w3, registry, voucher, from_block=start, to_block=end, explorer=explorer, network=dep.get("network", "rpc"),
        include_txs=[t["hash"] for t in dep.get("transactions", []) if "배포" in t.get("label", "")],
    )


def load_reinforce(path: Path = REINFORCE) -> dict | None:
    if not Path(path).exists():
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def same_deployment(rec: dict, registry: str | None) -> bool:
    return bool(rec and registry and str(rec.get("registry", "")).lower() == str(registry).lower())


def reinforce_section(rec: dict) -> dict:
    """testnet_reinforce.json → 덱이 읽는 보강 회차. 키·서명 원문은 원래 기록에도 없다 — 주소·해시·블록·사유만."""
    types = evidence._abi_types()
    rows = []
    for st in rec.get("steps", []):
        if not st.get("hash") or st.get("block") is None:
            continue
        evs = st.get("events") or []
        rev = st.get("revert") or {}
        rows.append({
            "n": len(rows) + 1, "key": st["key"], "kind": REINFORCE_KINDS.get(st["key"], st["key"]), "label": st["label"],
            "actor": st.get("actor"), "from": st.get("from"), "hash": st["hash"], "block": st["block"],
            "timestamp": st.get("timestamp"), "status": st.get("status"), "outcome": st.get("outcome"),
            "error": rev.get("error"), "error_message": rev.get("message"),
            "gas_used": st.get("gas_used"), "gas_limit": st.get("gas_limit"), "fee_pol": st.get("fee_pol"),
            "events": [e["event"] for e in evs],
            "counts": {k: sum(1 for e in evs if e["event"] == k) for k in dict.fromkeys(e["event"] for e in evs)},
            "privacy_check": all(evidence._args_are_opaque(e["event"], types.get(e["event"], {})) for e in evs),
            "explorer": st.get("explorer"),
        })
    acc = rec.get("accounts") or {}
    t = rec.get("totals") or {}
    pre = rec.get("preflight") or {}
    fin = rec.get("final_state") or {}
    return {
        "summary": {
            "status": rec.get("status"), "network": rec.get("network"), "chain_id": rec.get("chain_id"),
            "registry": rec.get("registry"), "voucher": rec.get("voucher"), "explorer": rec.get("explorer"),
            "issuer_controller_before": pre.get("issuer_controller_before"),
            "issuer_controller_after": fin.get("issuer_controller"),
            "tx_count": len(rows), "succeeded": sum(1 for r in rows if r["status"] == 1),
            "reverted": sum(1 for r in rows if r["status"] == 0),
            "total_gas": sum(int(r["gas_used"] or 0) for r in rows), "fee_pol": t.get("fee_pol"),
            "from_block": t.get("first_block"), "to_block": t.get("last_block"),
            "first_timestamp": t.get("first_timestamp"), "last_timestamp": t.get("last_timestamp"),
            "privacy_passed": sum(1 for r in rows if r["privacy_check"]),
            "stopped": rec.get("stopped"), "source": "testnet_reinforce.json",
            "generated_at": int(time.time()),
        },
        "rows": rows,
        "checks": rec.get("checks") or [],
        "accounts": {k: {"address": v.get("address"), "role": v.get("role")} for k, v in acc.items()},
        "merchants": rec.get("merchants"),
        "final_state": fin or None,
        "limits": rec.get("limits") or [],
    }


def attach_reinforce(ev: dict, path: Path = REINFORCE) -> bool:
    """같은 배포(레지스트리 주소)의 보강 기록이 있으면 ev['reinforce'] 로 붙인다. 기본 기록은 건드리지 않는다."""
    rec = load_reinforce(path)
    if not same_deployment(rec, (ev.get("summary") or {}).get("registry")):
        return False
    ev["reinforce"] = reinforce_section(rec)
    return True


def _pol4(v) -> str:
    return "—" if v in (None, "") else f"{float(v):.4f}"


def reinforce_md(sec: dict) -> list:
    s = sec["summary"]
    day = evidence.kst(s["first_timestamp"])[:10] if s.get("first_timestamp") else "—"
    lines = [
        "", f"## 보강 회차 — 구청 폐기를 장부가 직접 거절 ({day})", "",
        f"- 상태: {s['status']} · 거래 {s['tx_count']}건(성공 {s['succeeded']} · 거절 {s['reverted']}) · 총 가스 {s['total_gas']:,}"
        f" · 수수료 {_pol4(s.get('fee_pol'))} POL · 개인정보 검사 {s['privacy_passed']}/{s['tx_count']} 통과",
        f"- 서구청 관리 계정: `{s.get('issuer_controller_before') or '—'}` → `{s.get('issuer_controller_after') or '—'}`",
        f"- 기간: {evidence.kst(s.get('first_timestamp'))} → {evidence.kst(s.get('last_timestamp'))} (블록 {s.get('from_block')} → {s.get('to_block')})",
        "- 출처: scripts/amoy_reinforce.py 기록(docs/deck/testnet_reinforce.json). 위 기본 기록 표는 그대로다.",
    ]
    if s.get("stopped"):
        lines.append(f"- 멈춤: {s['stopped'].get('step')} — {s['stopped'].get('reason')}")
    for c in sec.get("checks", []):
        lines.append(f"- 확인 — {c.get('how')}: {c.get('label')} → {c.get('result') or '통과'}")
    lines += ["", "| 순서 | 단계 | 보낸 계정 | 결과 | 블록 | 시각(KST) | 가스 | Polygonscan 링크 |", "|---|---|---|---|---|---|---|---|"]
    for r in sec["rows"]:
        result = f"거절 — {r['error']}" if r["status"] == 0 else "성공"
        ev = ", ".join(f"{k}×{v}" if v > 1 else k for k, v in r["counts"].items())
        if ev:
            result += f" ({ev})"
        link = f"[{evidence.short_hash(r['hash'])}]({r['explorer']})" if r.get("explorer") else "—"
        lines.append(f"| {r['n']} | {r['label']}<br>`{r['hash']}` | `{r['from']}`<br>{r.get('actor') or ''} | {result} | {r['block']} | "
                     f"{evidence.kst(r['timestamp'])} | {int(r['gas_used'] or 0):,} | {link} |")
    if sec.get("limits"):
        lines += ["", "한계"] + [f"- {x}" for x in sec["limits"]]
    return lines


def write_outputs(ev: dict, out: Path) -> None:
    evidence.write_js(ev, out / "testnet_evidence.js")
    md = out / "testnet_evidence.md"
    evidence.write_md(ev, md)
    if ev.get("reinforce"):
        with md.open("a", encoding="utf-8") as f:
            f.write("\n".join(reinforce_md(ev["reinforce"])) + "\n")


def from_results(path: Path) -> dict:
    return evidence.from_results(json.loads(path.read_text(encoding="utf-8")))


def from_local(explorer: str | None = None) -> dict:
    """서버 없이 로컬 EVM 에서 시나리오 한 바퀴. 슬라이드를 먼저 그려 보거나 테스트넷 배포 전 검토용."""
    from eth_account import Account

    from app.chain import Chain, merchant_address, sign_payment, to_bytes32

    s = load_settings()
    now = int(time.time())
    chain = Chain.local(program_name=s.program_name, max_per_payment=s.max_per_payment, valid_until=now + 3600)
    r, v = chain.registry.functions, chain.voucher.functions
    issuer_id, thumb = to_bytes32("daegu-seogu"), to_bytes32("demo-key")
    chain.transact("서구청을 발급기관 신뢰 목록에 등록", r.registerIssuer(issuer_id, chain.roles["issuer"], thumb, "대구광역시 서구청"), "governor")
    shops = ["SHOP-A", "SHOP-B", "SHOP-C"]
    chain.transact("가맹점 화이트리스트 반영", v.setMerchants(
        [merchant_address(x) for x in shops], [to_bytes32(f"mealcard:{x}") for x in shops],
        [to_bytes32("일반음식점")] * 3, True), "operator")
    kid = Account.create()
    chain.transact("지원금 지급", v.grant(kid.address, s.max_per_payment * 3, issuer_id, 42, to_bytes32("가구|사업|기간"), thumb), "operator")
    deadline, ref = now + 600, to_bytes32("receipt-1")
    typed = chain.payment_typed_data(kid.address, merchant_address("SHOP-A"), 8_000, deadline, ref)
    sv, sr, ss = sign_payment(kid.key, typed)
    chain.transact("결제", v.payWithSig(kid.address, merchant_address("SHOP-A"), 8_000, deadline, ref, sv, sr, ss), "operator")
    chain.transact("증명 폐기", r.revoke(issuer_id, 42), "issuer")
    tester = chain.w3.provider.ethereum_tester
    tester.time_travel(now + 7200)          # 사업 종료 후로 이동
    tester.mine_blocks(1)
    chain.transact("사업 종료 소각", v.burnExpired([kid.address]), "operator")
    return evidence.collect(chain.w3, chain.registry, chain.voucher, explorer=explorer, network="local",
                            include_txs=[t["hash"] for t in chain.log[:2]])


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--from-results", metavar="RESULTS_JSON", nargs="?", const=str(RESULTS),
                     help="capture_demo.py 의 results.json 에서 만든다 (기본 docs/screens/results.json)")
    src.add_argument("--local", action="store_true", help="프로세스 안의 EVM 에서 시나리오를 돌려 만든다")
    src.add_argument("--deployment", metavar="JSON", help="배포 기록 파일 (기본 deployments/<NETWORK>.json)")
    src.add_argument("--reinforce-only", action="store_true",
                     help="기존 testnet_evidence.js 의 기본 기록은 그대로 두고 보강 회차(testnet_reinforce.json)만 붙인다")
    ap.add_argument("--reinforce", default=str(REINFORCE), help="보강 기록 파일 (기본 docs/deck/testnet_reinforce.json)")
    ap.add_argument("--out", default=str(DECK), help="출력 폴더 (기본 docs/deck)")
    ap.add_argument("--rpc", help="RPC URL (기본 .env 의 RPC_URL)")
    ap.add_argument("--explorer", help="탐색기 URL (기본 .env 의 EXPLORER_URL; 로컬은 없음)")
    ap.add_argument("--to-block", type=int, metavar="N", help="RPC 모드에서 읽을 마지막 블록 (기본 최신 블록)")
    a = ap.parse_args(argv)

    s = load_settings()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    rein_path = Path(a.reinforce)
    if a.reinforce_only:
        js = out / "testnet_evidence.js"
        if not js.exists():
            sys.exit(f"{js} 가 없습니다 — 먼저 기본 기록을 만드세요.")
        ev = evidence.read_js(js)
        ev.pop("reinforce", None)
        if not attach_reinforce(ev, rein_path):
            sys.exit(f"보강 기록({rein_path})이 없거나 이 기록({ev['summary'].get('registry')})과 다른 배포의 것입니다.")
        how = f"기존 {js.name} 의 기본 기록(그대로) + 보강 회차({rein_path.name})"
    elif a.from_results:
        ev, how = from_results(Path(a.from_results)), f"results.json({a.from_results}) 의 체인 기록"
    elif a.local:
        ev, how = from_local(a.explorer), "로컬 EVM 시나리오"
    else:
        dep_file = Path(a.deployment) if a.deployment else s.deployment_file
        if dep_file.exists():
            to_block = a.to_block
            rein = load_reinforce(rein_path)
            registry = json.loads(dep_file.read_text(encoding="utf-8")).get("CredentialRegistry")
            if to_block is None and same_deployment(rein, registry):
                to_block = (rein.get("base_evidence") or {}).get("to_block") or ((rein.get("totals") or {}).get("first_block") or 1) - 1
                print(f"보강 기록이 있어 기본 기록은 보강 직전 블록 {to_block} 까지 읽습니다(보강 거래는 reinforce 로 따로 담음).")
            ev, how = (from_rpc(dep_file, a.rpc or s.rpc_url, a.explorer or s.explorer_url, to_block=to_block),
                       f"{dep_file.name} 의 배포 주소로 RPC 에서 읽은 기록")
        elif RESULTS.exists():
            ev, how = from_results(RESULTS), f"배포 파일({dep_file.relative_to(ROOT)})이 없어 results.json 의 체인 기록"
        else:
            ev, how = from_local(None), f"배포 파일({dep_file.relative_to(ROOT)})도 results.json 도 없어 로컬 EVM 시나리오"

    if not a.reinforce_only:
        attach_reinforce(ev, rein_path)
    write_outputs(ev, out)
    sm = ev["summary"]
    print(f"출처: {how}")
    print(f"네트워크 {sm['network']} · 트랜잭션 {sm['tx_count']}건 · 총 가스 {sm['total_gas']:,} · 개인정보 검사 {sm['privacy_passed']}/{sm['tx_count']}")
    for i, row in enumerate(ev["rows"], 1):
        print(f"  {i:>2}. {row['label']:<34} 블록 {row['block']:<8} 가스 {row['gas_used']:>9,}  {row['explorer'] or row['hash']}")
    if ev.get("reinforce"):
        rs = ev["reinforce"]["summary"]
        print(f"보강 회차: {rs['status']} · 거래 {rs['tx_count']}건(성공 {rs['succeeded']} · 거절 {rs['reverted']}) · 가스 {rs['total_gas']:,}")
        for r in ev["reinforce"]["rows"]:
            mark = f"거절 {r['error']}" if r["status"] == 0 else "성공"
            print(f"  R{r['n']}. {r['label']:<28} {mark:<24} 블록 {r['block']:<8} 가스 {int(r['gas_used'] or 0):>8,}  {r['explorer'] or r['hash']}")
    print(f"→ {out / 'testnet_evidence.js'}\n→ {out / 'testnet_evidence.md'}")
    if sm["network"] != "amoy":
        print("테스트넷 기록이 아닙니다. deploy_amoy.py → CHAIN_MODE=rpc 시연 → 이 스크립트 순서로 다시 만들면 교체됩니다.")
    return ev


if __name__ == "__main__":
    main()
