"""체인 이벤트 증분 색인 — 재시작 뒤에도 맞아야 하는 화면의 근거(설계 4.4).

배포 블록(World.deploy_block)부터 최신 블록까지 두 컨트랙트의 이벤트를 읽어 두고, 다음 호출에는 마지막으로 읽은 블록 뒤만
더 읽는다. 지급 내역·예산 숫자·소각 대상 주소·정산 대기 가맹점·단말 오늘 매출·시민 이용 내역·감사 지급 건 추적이
모두 이것을 본다 — 그래서 rpc 모드에서 서버를 다시 켜도(메모리 기록이 비어도) 이 화면들은 맞다.

- 결제의 수급자는 같은 트랜잭션의 `Transfer(수급자→0)` 로 잇는다(World._onchain_payments 와 같은 방식).
- `Granted`·`Rebound` 는 이벤트에 상태 인덱스·가명 번호가 없어, 그 트랜잭션의 grant/rebind 호출 인자를 해석해 둔다
  (해석하지 못하면 "호출 내용 해석 불가"). 감사 예외 X1·X3 의 근거다.
- rpc 모드에서는 5초에 한 번만 새로 읽는다. 이 서버가 트랜잭션을 보내면(World._tx) 바로 다시 읽게 표시한다.

색인은 공개 체인에 이미 있는 값만 담는다(가명 주소·금액·해시). 이 모듈은 app.world 를 맨 위에서 가져오지 않는다.
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Optional

from web3 import Web3

from .. import evidence

EVENTS = ("Granted", "Rebound", "Transfer", "Paid", "Settled", "Expired", "MerchantUpdated",
          "CredentialRevoked", "IssuerActiveChanged", "IssuerRegistered")
RPC_REFRESH_SECONDS = 5
UNDECODED = "호출 내용 해석 불가"
ZERO = "0x" + "00" * 20


def _plain(v):
    """이벤트 인자를 JSON 으로 내보낼 수 있는 값으로(바이트 → 0x 문자열, 주소 → EIP-55)."""
    if isinstance(v, (bytes, bytearray)):
        return "0x" + bytes(v).hex()
    if isinstance(v, str) and v.startswith("0x") and len(v) == 42:
        return Web3.to_checksum_address(v)
    return v


def approval_no(receipt_ref: str) -> str:
    """승인번호 규칙 — "A" + receiptRef 앞 8자리(World.pay 와 같다)."""
    return "A" + str(receipt_ref).removeprefix("0x")[:8].upper()


class ChainIndex:
    def __init__(self, world):
        self.world = world
        self.next_block = int(world.deploy_block)
        self.events: list = []                       # 모든 이벤트(블록·로그 순)
        self.by_name: dict = defaultdict(list)
        self.calls: dict = {}                        # 트랜잭션 해시 → grant/rebind 호출 인자
        self._ts: dict = {}                          # 블록 번호 → 블록 시각
        self._refreshed_at = 0.0
        self._stale = True
        self._shops: dict = {}                       # 가맹점 주소 → shop_id
        self._shops_size = -1

    # 읽기 ------------------------------------------------------

    def invalidate(self) -> None:
        """이 서버가 트랜잭션을 보냈다 — 다음 조회 때 rpc 간격과 상관없이 새로 읽는다."""
        self._stale = True

    def refresh(self, force: bool = False) -> "ChainIndex":
        w = self.world
        rpc = w.settings.chain_mode != "local"
        if rpc and not (force or self._stale) and time.monotonic() - self._refreshed_at < RPC_REFRESH_SECONDS:
            return self
        with w.lock:
            w3 = w.chain.w3
            latest = int(w3.eth.block_number)
            if latest >= self.next_block:
                contracts = [c for c in (w.chain.registry, w.chain.voucher) if c is not None]
                topics = evidence._topic_map(contracts)
                raw = []
                for a, b in evidence._ranges(self.next_block, latest, evidence.DEFAULT_BATCH):
                    raw += evidence._get_logs_resilient(w3, [c.address for c in contracts], a, b)
                raw.sort(key=lambda log: (int(log["blockNumber"]), int(log["logIndex"])))
                for log in raw:
                    key = topics.get(evidence._hex(log["topics"][0])) if log["topics"] else None
                    if key is None or key[1] not in EVENTS:
                        continue
                    contract, name = key
                    ev = contract.events[name]().process_log(log)
                    bn = int(log["blockNumber"])
                    rec = {"event": name, "block": bn, "tx": evidence._hex(log["transactionHash"]),
                           "log_index": int(log["logIndex"]), "at": self._block_time(bn),
                           "args": {k: _plain(v) for k, v in ev["args"].items()}}
                    if name in ("Granted", "Rebound") and rec["tx"] not in self.calls:
                        self.calls[rec["tx"]] = self._decode_call(rec["tx"])
                    self.events.append(rec)
                    self.by_name[name].append(rec)
                self.next_block = latest + 1
            self._refreshed_at = time.monotonic()
            self._stale = False
        return self

    def _block_time(self, bn: int) -> int:
        if bn not in self._ts:
            self._ts[bn] = int(self.world.chain.w3.eth.get_block(bn)["timestamp"])
        return self._ts[bn]

    def _decode_call(self, tx_hash: str) -> dict:
        """grant/rebind 호출 인자(nullifier · statusIndex · keyThumbprint). 다른 경로로 불렸으면 해석 불가."""
        w = self.world
        try:
            t = w.chain.w3.eth.get_transaction(tx_hash)
            fn, params = w.chain.voucher.decode_function_input(t["input"])
        except Exception:   # 다른 컨트랙트를 거친 호출·노드가 입력을 주지 않음 — 종류가 많아 한 가지로 다룬다
            return {"decoded": False, "label": UNDECODED}
        name = fn.fn_name
        if name == "grant":
            return {"decoded": True, "fn": "grant", "beneficiary": _plain(params["beneficiary"]),
                    "amount": int(params["amount"]), "issuer_id": _plain(params["issuerId"]),
                    "status_idx": int(params["statusIndex"]), "nullifier": _plain(params["nullifier"]),
                    "key_thumbprint": _plain(params["keyThumbprint"]), "from": _plain(t.get("from"))}
        if name == "rebind":
            return {"decoded": True, "fn": "rebind", "beneficiary": _plain(params["newBeneficiary"]),
                    "status_idx": int(params["newStatusIndex"]), "nullifier": _plain(params["nullifier"]),
                    "key_thumbprint": _plain(params["newKeyThumbprint"]), "from": _plain(t.get("from"))}
        return {"decoded": False, "label": UNDECODED}

    def _get(self, name: str) -> list:
        self.refresh()
        return list(self.by_name.get(name, []))

    # 가맹점 ------------------------------------------------------

    def shop_of(self, merchant: str) -> Optional[str]:
        """가맹점 주소 → shop_id. 공공데이터 records 와 시연 중 등록한 extra 로 만든다(업종별 비중·단말 매출의 근거)."""
        from ..world import OUTSIDE_MERCHANT, MerchantDirectory

        d = self.world.merchants
        size = len(d.records) + len(d.extra)
        if size != self._shops_size:
            self._shops = {MerchantDirectory.address(sid): sid
                           for sid in [*(r["shop_id"] for r in d.records), *d.extra, OUTSIDE_MERCHANT["shop_id"]]}
            self._shops_size = size
        return self._shops.get(Web3.to_checksum_address(merchant)) if merchant else None

    def merchant_state(self) -> dict:
        """가맹점 주소 → 마지막 MerchantUpdated {active, block, at, tx}. 체인이 지금 보는 결제 가능 여부와 같다."""
        out: dict = {}
        for e in self._get("MerchantUpdated"):
            out[e["args"]["merchant"]] = {"active": bool(e["args"]["active"]), "block": e["block"], "at": e["at"], "tx": e["tx"]}
        return out

    def merchant_history(self, merchant: str) -> list:
        merchant = Web3.to_checksum_address(merchant)
        return [e for e in self._get("MerchantUpdated") if e["args"]["merchant"] == merchant]

    # 지급 · 결제 · 정산 · 소각 -------------------------------------

    def grant_events(self) -> list:
        """Granted·Rebound 를 블록 순으로. 행마다 호출 인자(call)를 붙인다."""
        self.refresh()
        rows = []
        for e in self.events:
            if e["event"] == "Granted":
                rows.append({"event": "Granted", "block": e["block"], "at": e["at"], "tx": e["tx"],
                             "address": e["args"]["beneficiary"], "amount": int(e["args"]["amount"]),
                             "from": None, "call": self.calls.get(e["tx"]) or {"decoded": False, "label": UNDECODED}})
            elif e["event"] == "Rebound":
                rows.append({"event": "Rebound", "block": e["block"], "at": e["at"], "tx": e["tx"],
                             "address": e["args"]["to"], "amount": int(e["args"]["balance"]),
                             "from": e["args"]["from"], "call": self.calls.get(e["tx"]) or {"decoded": False, "label": UNDECODED}})
        return rows

    def beneficiaries(self) -> list:
        """한 번이라도 지원금을 받은 주소(Granted 수급자 · Rebound 새 주소), 처음 나온 순서."""
        seen: dict = {}
        for g in self.grant_events():
            seen.setdefault(g["address"], None)
            if g["from"]:
                seen.setdefault(g["from"], None)
        return list(seen)

    def moved_away(self, address: str) -> bool:
        """이 주소에서 다른 주소로 나간 Rebound 가 있는가(재발급으로 새 지갑에 옮겨짐)."""
        address = Web3.to_checksum_address(address)
        return any(g["event"] == "Rebound" and g["from"] == address and g["address"] != address for g in self.grant_events())

    def payments(self) -> list:
        """Paid 를 블록 순으로. 수급자는 같은 트랜잭션의 Transfer(수급자→0)에서 얻는다."""
        self.refresh()
        burns_by_tx: dict = defaultdict(list)
        for e in self.by_name.get("Transfer", []):
            if e["args"]["to"] == ZERO or int(e["args"]["to"], 16) == 0:
                burns_by_tx[e["tx"]].append(e)
        used: dict = defaultdict(int)
        rows = []
        for e in self.by_name.get("Paid", []):
            pair = burns_by_tx.get(e["tx"], [])
            i = used[e["tx"]]
            used[e["tx"]] += 1
            payer = pair[i]["args"]["from"] if i < len(pair) else None
            merchant = e["args"]["merchant"]
            rows.append({"block": e["block"], "at": e["at"], "tx": e["tx"], "merchant": merchant,
                         "shop_id": self.shop_of(merchant), "amount": int(e["args"]["amount"]),
                         "receipt_ref": e["args"]["receiptRef"], "approval_no": approval_no(e["args"]["receiptRef"]),
                         "beneficiary": payer})
        return rows

    def settlements(self) -> list:
        return [{"block": e["block"], "at": e["at"], "tx": e["tx"], "merchant": e["args"]["merchant"],
                 "shop_id": self.shop_of(e["args"]["merchant"]), "amount": int(e["args"]["amount"])}
                for e in self._get("Settled")]

    def burns(self) -> list:
        return [{"block": e["block"], "at": e["at"], "tx": e["tx"], "address": e["args"]["beneficiary"],
                 "amount": int(e["args"]["amount"])} for e in self._get("Expired")]

    def revocations(self) -> list:
        return [{"block": e["block"], "at": e["at"], "tx": e["tx"], "issuer_id": e["args"]["issuerId"],
                 "status_idx": int(e["args"]["statusIndex"])} for e in self._get("CredentialRevoked")]

    def issuer_changes(self) -> list:
        return [{"block": e["block"], "at": e["at"], "tx": e["tx"], "issuer_id": e["args"]["issuerId"],
                 "active": bool(e["args"]["active"])} for e in self._get("IssuerActiveChanged")]

    def issuer_registrations(self) -> list:
        return [{"block": e["block"], "at": e["at"], "tx": e["tx"], "issuer_id": e["args"]["issuerId"],
                 "controller": e["args"]["controller"], "name": e["args"]["name"]} for e in self._get("IssuerRegistered")]

    def merchant_totals(self) -> dict:
        """가맹점 주소 → {paid, settled, payments, unsettled: [이후 결제…]} — 정산은 전액만 하므로 마지막 정산 뒤 결제가 미정산분이다."""
        out: dict = {}
        timeline = sorted([("pay", p["block"], p) for p in self.payments()] +
                          [("settle", s["block"], s) for s in self.settlements()], key=lambda x: x[1])
        for kind, _, row in timeline:
            t = out.setdefault(row["merchant"], {"paid": 0, "settled": 0, "payments": 0, "unsettled": []})
            if kind == "pay":
                t["paid"] += row["amount"]
                t["payments"] += 1
                t["unsettled"].append(row)
            else:
                t["settled"] += row["amount"]
                t["unsettled"] = []
        return out

    # 시민 이용 내역 ------------------------------------------------

    def history(self, address: str) -> list:
        """이 주소의 돈 흐름(최신이 먼저): grant · rebind_in · rebind_out · pay · burn."""
        address = Web3.to_checksum_address(address)
        rows = []
        for g in self.grant_events():
            if g["event"] == "Granted" and g["address"] == address:
                rows.append({"kind": "grant", "amount": g["amount"], "at": g["at"], "tx": g["tx"], "block": g["block"]})
            elif g["event"] == "Rebound" and g["from"] != g["address"]:
                if g["address"] == address:
                    rows.append({"kind": "rebind_in", "amount": g["amount"], "at": g["at"], "tx": g["tx"], "block": g["block"]})
                elif g["from"] == address:
                    rows.append({"kind": "rebind_out", "amount": -g["amount"], "at": g["at"], "tx": g["tx"], "block": g["block"]})
        for p in self.payments():
            if p["beneficiary"] == address:
                rows.append({"kind": "pay", "amount": -p["amount"], "at": p["at"], "tx": p["tx"], "block": p["block"],
                             "shop_id": p["shop_id"], "approval_no": p["approval_no"]})
        for b in self.burns():
            if b["address"] == address:
                rows.append({"kind": "burn", "amount": -b["amount"], "at": b["at"], "tx": b["tx"], "block": b["block"]})
        rows.sort(key=lambda r: (r["block"], r["at"]), reverse=True)
        return rows
