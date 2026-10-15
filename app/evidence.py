"""온체인 기록 수집 — 컨트랙트 두 개의 이벤트를 훑어 트랜잭션 단위의 증거 표를 만든다.

발표 자료(docs/deck 10번 슬라이드)와 testnet_evidence.md 의 원천이다. 로컬 EVM(eth-tester)과
실제 RPC(Polygon Amoy) 양쪽에서 같은 결과 구조를 낸다.

    collect(w3, registry, voucher, from_block=..., explorer=...)  → {"summary": ..., "rows": [...]}
    from_results(results.json 내용)                              → 캡처된 시연의 chain.log 로 같은 구조
    write_js / write_md                                          → 덱이 읽는 JS · 사람이 읽는 표

행마다 개인정보 검사(privacy_check)를 한다: ABI 기준으로 모든 이벤트 인자가 주소·bytes·정수·불리언이어야
통과한다. 문자열 인자는 발급기관 등록의 기관명(IssuerRegistered.name — 공개된 기관 이름)만 허용한다.
"""
from __future__ import annotations

import json
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

from eth_utils.abi import event_abi_to_log_topic
from hexbytes import HexBytes

from app.chain import load_artifact

KST = timezone(timedelta(hours=9))
DEFAULT_BATCH = 2000          # 공개 Amoy RPC 는 넓은 블록 범위의 get_logs 를 거부한다
MIN_BATCH = 1                 # 한 블록까지 줄여도 실패하면 그대로 올린다
ALLOWED_TYPES = ("address", "bytes", "uint", "int", "bool")
ALLOWED_STRINGS = {("IssuerRegistered", "name")}   # 기관명 — 사람이 아니라 발급기관의 공개 명칭

# 이벤트 조합 → 사람이 읽는 종류(kind). 앞에 있을수록 우선한다.
_KIND_PRIORITY = ["Granted", "Paid", "Expired", "Rebound", "CredentialRevoked", "Settled", "MerchantUpdated",
                  "IssuerRegistered", "IssuerKeyRetired", "IssuerKeyAdded", "IssuerControllerChanged", "IssuerActiveChanged",
                  "Transfer"]
_KIND_NAMES = {
    "Granted": "지원금 지급",
    "Paid": "결제",
    "Expired": "사업 종료 소각",
    "Rebound": "재발급 증명에 잔액 연결",
    "CredentialRevoked": "증명 폐기",
    "Settled": "가맹점 정산",
    "IssuerRegistered": "발급기관 등록",
    "IssuerKeyRetired": "발급기관 키 폐기",
    "IssuerKeyAdded": "발급기관 키 추가",
    "IssuerControllerChanged": "발급기관 관리 계정 교체",
    "Transfer": "토큰 이동",
}


# ── 수집 ────────────────────────────────────────────


def collect(w3, registry_contract, voucher_contract, *, from_block: int = 0, to_block: Optional[int] = None,
            explorer: Optional[str] = None, network: str = "local", include_txs: Iterable[str] = (),
            batch: int = DEFAULT_BATCH, keep_events: bool = False) -> dict:
    """두 컨트랙트의 모든 이벤트(ABI 에서 발견)를 블록 범위로 나눠 읽고 트랜잭션별로 묶는다.

    include_txs: 이벤트가 없는 트랜잭션(컨트랙트 배포)도 표에 넣고 싶을 때 해시 목록.
    keep_events: 행마다 이벤트 인자를 `event_details` 로 남긴다(감사 화면이 인자를 본다). 기본은 지금처럼 버린다.
    """
    contracts = [c for c in (registry_contract, voucher_contract) if c is not None]
    topics = _topic_map(contracts)
    if to_block is None:
        to_block = w3.eth.block_number
    addresses = [c.address for c in contracts]

    raw_logs = []
    for start, end in _ranges(from_block, to_block, batch):
        raw_logs += _get_logs_resilient(w3, addresses, start, end)

    by_tx: "OrderedDict[str, list]" = OrderedDict()
    for log in raw_logs:
        key = (topics.get(_hex(log["topics"][0])) if log["topics"] else None)
        if key is None:
            continue
        contract, name = key
        ev = contract.events[name]().process_log(log)
        by_tx.setdefault(_hex(log["transactionHash"]), []).append({
            "event": name, "contract": name_of(contract, registry_contract),
            "args": {k: _jsonable(v) for k, v in ev["args"].items()},
            "types": {i["name"]: i["type"] for i in _event_abi(contract, name)["inputs"]},
            "log_index": log["logIndex"], "block": log["blockNumber"],
        })
    for h in include_txs:
        by_tx.setdefault(_hex(h), [])

    blocks: dict[int, int] = {}
    rows = []
    for h, events in by_tx.items():
        receipt = w3.eth.get_transaction_receipt(h)
        bn = receipt["blockNumber"]
        if bn not in blocks:
            blocks[bn] = w3.eth.get_block(bn)["timestamp"]
        events.sort(key=lambda e: e["log_index"])
        deployed = _deployed_name(receipt, registry_contract, voucher_contract)
        rows.append({
            "hash": h, "block": bn, "tx_index": receipt.get("transactionIndex", 0),
            "timestamp": int(blocks[bn]), "gas_used": int(receipt["gasUsed"]), "status": int(receipt["status"]),
            "events": [e["event"] for e in events],
            "counts": dict(Counter(e["event"] for e in events)),
            "privacy_check": all(_args_are_opaque(e["event"], e["types"]) for e in events),
            "explorer": f"{explorer.rstrip('/')}/tx/{h}" if explorer else None,
            "_events": events, "_deployed": deployed,
        })
    rows.sort(key=lambda r: (r["block"], r["tx_index"]))
    _label_rows(rows)
    for r in rows:
        events = r.pop("_events", None)
        r.pop("_deployed", None)
        if keep_events:
            r["event_details"] = [{"event": e["event"], "contract": e["contract"], "args": e["args"],
                                   "types": e["types"], "log_index": e["log_index"]} for e in events or []]

    return {
        "summary": _summary(rows, network=network, chain_id=w3.eth.chain_id, registry=registry_contract,
                            voucher=voucher_contract, explorer=explorer, from_block=from_block, to_block=to_block,
                            source="chain"),
        "rows": rows,
    }


def from_results(results: dict, *, explorer: Optional[str] = None) -> dict:
    """capture_demo.py 가 남긴 results.json 의 마지막 snapshot.state.chain.log 로 같은 구조를 만든다."""
    state = _last_state(results)
    chain = state.get("chain") or {}
    types = _abi_types()
    rows = []
    for i, t in enumerate(chain.get("log", [])):
        events = [{"event": e["event"], "types": types.get(e["event"], {}), "args": e.get("args", {})}
                  for e in t.get("events", [])]
        rows.append({
            "hash": t["hash"], "block": int(t["block"]), "tx_index": i,
            "timestamp": int(t.get("at", 0)), "gas_used": int(t["gas_used"]), "status": 1,
            "events": [e["event"] for e in events],
            "counts": dict(Counter(e["event"] for e in events)),
            "privacy_check": all(_args_are_opaque(e["event"], e["types"]) for e in events),
            "explorer": t.get("explorer") or (f"{explorer.rstrip('/')}/tx/{t['hash']}" if explorer else None),
            "_events": events, "_deployed": _deploy_label(t.get("label", "")), "_label": t.get("label"),
        })
    rows.sort(key=lambda r: (r["block"], r["tx_index"]))
    _label_rows(rows)
    for r in rows:
        r["label"] = r.pop("_label") or r["label"]   # 시연이 붙인 원래 설명을 우선한다
        r.pop("_events", None), r.pop("_deployed", None)
    return {
        "summary": _summary(rows, network=chain.get("network", "local"), chain_id=chain.get("chain_id"),
                            registry=chain.get("registry"), voucher=chain.get("voucher"), explorer=explorer,
                            from_block=rows[0]["block"] if rows else 0, to_block=rows[-1]["block"] if rows else 0,
                            source="results"),
        "rows": rows,
    }


# ── 출력 ────────────────────────────────────────────

JS_PREFIX = "window.TESTNET_EVIDENCE = "


def write_js(evidence: dict, path: Path) -> None:
    """덱이 <script> 태그로 읽는다. file:// 에서 fetch 가 막히므로 JSON 을 전역 변수로 심는다."""
    path.write_text(JS_PREFIX + json.dumps(evidence, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


def read_js(path: Path) -> dict:
    """write_js 가 쓴 파일을 다시 읽는다(덱 빌더 build_deck.js 의 loadEvidence 와 같은 규칙)."""
    src = Path(path).read_text(encoding="utf-8")
    start = src.index(JS_PREFIX) + len(JS_PREFIX)
    return json.loads(src[start:src.rindex(";")])


def write_md(evidence: dict, path: Path) -> None:
    s = evidence["summary"]
    lines = [
        f"# 온체인 기록 — {s['network']}",
        "",
        f"- 네트워크: {s['network']} (chain id {s['chain_id']})",
        f"- CredentialRegistry: `{s['registry']}`",
        f"- PurposeVoucher: `{s['voucher']}`",
        f"- 트랜잭션 {s['tx_count']}건 · 총 가스 {s['total_gas']:,} · 개인정보 검사 {s['privacy_passed']}/{s['tx_count']} 통과",
        f"- 기간: {kst(s['first_timestamp'])} → {kst(s['last_timestamp'])}",
        f"- 출처: {'체인에서 직접 읽음' if s['source'] == 'chain' else 'capture_demo.py 결과(results.json)'}",
        "",
        "| 순서 | 트랜잭션 | 이벤트 | 블록 | 시각(KST) | 가스 | Polygonscan 링크 |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(evidence["rows"], 1):
        ev = ", ".join(f"{k}×{v}" if v > 1 else k for k, v in r["counts"].items()) or "—"
        link = f"[{short_hash(r['hash'])}]({r['explorer']})" if r.get("explorer") else "—"
        lines.append(f"| {i} | {r['label']}<br>`{r['hash']}` | {ev} | {r['block']} | {kst(r['timestamp'])} | {r['gas_used']:,} | {link} |")
    lines += ["", "## 종류별 가스", "", "| 종류 | 건수 | 가스 합계 |", "|---|---|---|"]
    for g in s["gas_by_kind"]:
        lines.append(f"| {g['kind']} | {g['count']} | {g['gas']:,} |")
    if s["network"] != "amoy":
        lines += ["", "> 로컬 EVM 기록입니다. `scripts/deploy_amoy.py` 로 배포하고 `CHAIN_MODE=rpc` 로 시연한 뒤 "
                      "`scripts/testnet_evidence.py` 를 다시 실행하면 테스트넷 기록으로 바뀝니다."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def kst(ts: Optional[int]) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts), KST).strftime("%Y-%m-%d %H:%M:%S")


def short_hash(h: str) -> str:
    return f"{h[:10]}…{h[-6:]}" if len(h) > 20 else h


# ── 내부 ────────────────────────────────────────────


def _label_rows(rows: list) -> None:
    """이벤트 조합으로 종류(kind)와 설명(label)을 붙인다. 가맹점 정지 해제는 앞선 정지 기록을 봐야 알 수 있다."""
    suspended: set[str] = set()
    for r in rows:
        events = r["_events"]
        if not events:
            r["kind"] = "컨트랙트 배포"
            r["label"] = r["_deployed"] or "컨트랙트 배포"
            continue
        names = {e["event"] for e in events}
        head = next((n for n in _KIND_PRIORITY if n in names), None)
        c = r["counts"]
        if head == "MerchantUpdated":
            ups = [e for e in events if e["event"] == "MerchantUpdated"]
            actives = {bool(e["args"].get("active")) for e in ups}
            addrs = [str(e["args"].get("merchant", "")).lower() for e in ups]
            if actives == {False}:
                kind = "가맹점 이용 정지"
                suspended.update(addrs)
            elif any(a in suspended for a in addrs):
                kind = "가맹점 정지 해제"
                suspended.difference_update(addrs)
            else:
                kind = "가맹점 화이트리스트 반영"
            n = len(ups)
            r["kind"], r["label"] = kind, (f"{kind} ({n:,}곳)" if n > 1 or kind == "가맹점 화이트리스트 반영" else kind)
        elif head == "IssuerActiveChanged":
            active = any(bool(e["args"].get("active")) for e in events if e["event"] == "IssuerActiveChanged")
            r["kind"] = r["label"] = "발급기관 정지 해제" if active else "발급기관 정지"
        elif head == "Paid":
            amount = sum(int(e["args"].get("amount", 0)) for e in events if e["event"] == "Paid")
            r["kind"], r["label"] = "결제", (f"결제 {amount:,}원" if c.get("Paid", 0) == 1 else f"결제 {c['Paid']}건 {amount:,}원")
        elif head == "Expired":
            r["kind"], r["label"] = "사업 종료 소각", f"사업 종료 소각 ({c['Expired']}명 잔액)"
        elif head == "CredentialRevoked" and c["CredentialRevoked"] > 1:
            r["kind"], r["label"] = "증명 폐기", f"증명 폐기 ({c['CredentialRevoked']}건)"
        else:
            r["kind"] = r["label"] = _KIND_NAMES.get(head, head or "기타")


def _summary(rows, *, network, chain_id, registry, voucher, explorer, from_block, to_block, source) -> dict:
    gas = OrderedDict()
    for r in rows:
        g = gas.setdefault(r["kind"], {"kind": r["kind"], "count": 0, "gas": 0})
        g["count"] += 1
        g["gas"] += r["gas_used"]
    return {
        "network": network,
        "chain_id": chain_id,
        "registry": getattr(registry, "address", registry),
        "voucher": getattr(voucher, "address", voucher),
        "explorer": explorer,
        "from_block": from_block, "to_block": to_block,
        "tx_count": len(rows),
        "total_gas": sum(r["gas_used"] for r in rows),
        "first_timestamp": rows[0]["timestamp"] if rows else None,
        "last_timestamp": rows[-1]["timestamp"] if rows else None,
        "privacy_passed": sum(1 for r in rows if r["privacy_check"]),
        "event_counts": dict(sum((Counter(r["counts"]) for r in rows), Counter())),
        "gas_by_kind": list(gas.values()),
        "source": source,
        "generated_at": int(datetime.now(timezone.utc).timestamp()),
    }


def _topic_map(contracts) -> dict:
    out = {}
    for c in contracts:
        for item in c.abi:
            if item.get("type") == "event" and not item.get("anonymous"):
                out[_hex(event_abi_to_log_topic(item))] = (c, item["name"])
    return out


def _event_abi(contract, name: str) -> dict:
    return next(i for i in contract.abi if i.get("type") == "event" and i["name"] == name)


def _abi_types() -> dict:
    """빌드된 ABI 에서 이벤트 인자 타입을 읽는다(results.json 에는 값만 있고 타입이 없다)."""
    out = {}
    for name in ("CredentialRegistry", "PurposeVoucher"):
        for item in load_artifact(name)["abi"]:
            if item.get("type") == "event":
                out[item["name"]] = {i["name"]: i["type"] for i in item["inputs"]}
    return out


def _args_are_opaque(event: str, types: dict) -> bool:
    for arg, typ in types.items():
        if typ.startswith(ALLOWED_TYPES):
            continue
        if (event, arg) in ALLOWED_STRINGS:
            continue
        return False
    return True


def _ranges(start: int, end: int, batch: int):
    batch = max(1, int(batch))
    a = start
    while a <= end:
        b = min(a + batch - 1, end)
        yield a, b
        a = b + 1


RANGE_ERROR_WORDS = ("range", "limit", "too many", "exceed")   # 공개 RPC 가 넓은 범위를 거부할 때 쓰는 말
RANGE_ERROR_CODES = (-32005, -32602)                             # limit exceeded · invalid params(범위 초과)


NOT_RANGE_WORDS = ("rate limit", "rate-limit", "ratelimit", "429", "compute unit", "quota")   # 속도 제한 — 범위와 무관


def is_range_error(exc: BaseException) -> bool:
    """제공자가 '범위가 넓다'고 거부한 것인지 — 그럴 때만 범위를 줄인다. 네트워크 장애·인증 오류·속도 제한은 줄여 봐야 소용없다."""
    if any(w in str(exc).lower() for w in NOT_RANGE_WORDS):
        return False
    for a in getattr(exc, "args", ()):
        if isinstance(a, dict):
            if a.get("code") in RANGE_ERROR_CODES:
                return True
            text = str(a.get("message", "")).lower()
        else:
            text = str(a).lower()
        if any(w in text for w in RANGE_ERROR_WORDS):
            return True
    code = getattr(exc, "code", None)
    if code in RANGE_ERROR_CODES:
        return True
    return any(w in str(exc).lower() for w in RANGE_ERROR_WORDS)


def _get_logs_resilient(w3, addresses, start: int, end: int) -> list:
    """범위가 넓다고 거부하면 절반씩 줄여 다시 읽는다. 최소 범위에서도 실패하면 그대로 올린다.

    범위와 무관한 오류(연결 끊김, 인증, 잘못된 주소)는 바로 올린다 — 그런 오류에 범위를 줄이면
    한 블록짜리 호출 수천 번을 더 하고 나서야 같은 오류로 끝난다.
    """
    try:
        return list(w3.eth.get_logs({"address": addresses, "fromBlock": start, "toBlock": end}))
    except Exception as exc:
        if not is_range_error(exc) or end - start + 1 <= MIN_BATCH:
            raise
        mid = (start + end) // 2
        return _get_logs_resilient(w3, addresses, start, mid) + _get_logs_resilient(w3, addresses, mid + 1, end)


def name_of(contract, registry_contract) -> str:
    return "CredentialRegistry" if contract is registry_contract else "PurposeVoucher"


def _deployed_name(receipt, registry_contract, voucher_contract) -> Optional[str]:
    created = receipt.get("contractAddress")
    if not created:
        return None
    for c in (registry_contract, voucher_contract):
        if c is not None and c.address.lower() == str(created).lower():
            return f"{name_of(c, registry_contract)} 배포"
    return "컨트랙트 배포"


def _deploy_label(label: str) -> Optional[str]:
    return label if "배포" in label else None


def _last_state(results: dict) -> dict:
    """results.json 의 마지막 단계 snapshot.state (없으면 최상위 state)."""
    steps = results.get("steps") or []
    for step in reversed(steps):
        state = (step.get("snapshot") or {}).get("state")
        if state and state.get("chain"):
            return state
    return results.get("state") or {}


def _hex(v) -> str:
    if isinstance(v, (bytes, bytearray, HexBytes)):
        return "0x" + bytes(v).hex()
    s = str(v)
    return s if s.startswith("0x") else "0x" + s


def _jsonable(v):
    if isinstance(v, (bytes, bytearray, HexBytes)):
        return "0x" + bytes(v).hex()
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v
