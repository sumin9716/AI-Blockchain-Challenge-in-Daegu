"""결제 — 단말의 결제 요청 · 6자리 결제 번호 · 결제 의사 데이터 · 서명 확인 · 대납 제출 · 단말 공개 사유 · 매출 · 정산(일괄).

결제 키는 시민 브라우저에 있다. 서버는 단말이 요청을 만든 순간 정한 값(가맹점 주소·금액·deadline·receiptRef)으로 결제 의사
데이터를 **다시 만들고**, 시민이 보낸 서명의 서명자가 그 주소인지 가스 없이 먼저 확인한 뒤 집행기관 계정으로 payWithSig 를 대납한다
(설계 6.2). 시민이 보낸 데이터를 믿지 않으므로 금액을 바꿔 서명하면 서명자 복원이 어긋난다.

고객 쪽 실패(잔액 부족·폐기·서명 문제 등)는 결제 요청을 닫지 않는다 — 잔액 0 인 주소로 남의 결제 번호를 승인해 그 결제를
끝내 버리는 방해가 통하지 않게. 단말에는 가맹점 쪽 사유만 구체적으로 보이고, 수급자 쪽 사유는 "고객 쪽 사유"로만 보인다(낙인 방지, 2.6).
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak
from web3 import Web3

from ..chain import ERROR_MESSAGES, payment_typed_data_json, recover_payment_signer
from ..config import DEFAULT_POS_PIN
from ..world import DemoError, MerchantDirectory
from . import clock, codes, ratelimit

KST = timezone(timedelta(hours=9))
PAYMENT_TTL = 180              # 결제 요청 유효시간(초, 체인 시계) — deadline = world.now() + 180
CLOSED_KEEP = 3600             # 끝난 요청은 한 시간 뒤 정리
CUSTOMER_NOTE = "고객 쪽에서 결제가 되지 않았습니다 — 고객 화면을 확인해 주세요."
# 단말에 보이는 말(설계 5.4 공개 사유 표). 여기 없는 체인 코드는 모두 고객 쪽 사유로 본다.
POS_REASONS = {
    "MerchantNotAllowed": ("이 단말은 지금 결제를 받을 수 없습니다. iM뱅크에 문의해 주세요.", "failed"),
    "ExceedsPerPaymentLimit": ("1회 한도를 넘었습니다.", "failed"),   # 금액은 설정값으로 채운다(_pos_reason)
    "ProgramEnded": ("지원 사업 기간이 끝났습니다.", "failed"),
    "SignatureExpired": ("시간이 지나 결제 요청을 닫았습니다.", "expired"),
    "PAYMENT_EXPIRED": ("시간이 지나 결제 요청을 닫았습니다.", "expired"),
    "InsufficientBalance": ("잔액 부족 — 고객 화면을 확인해 주세요.", "waiting"),
}
STATUS_REASONS = {"expired": "시간이 지나 결제 요청을 닫았습니다.", "declined": "고객이 결제를 취소했습니다.",
                  "cancelled": "단말에서 결제 요청을 취소했습니다."}
SOURCE_TEXT = "공공데이터 2022-11-01 기준 — 실제 가맹 여부는 가게에 확인해 주세요."


def _pos_reason(world, code: str) -> tuple:
    """체인 코드 → (단말 공개 사유, 요청 상태). 1회 한도 문구는 설정값(PROGRAM_MAX_PER_PAYMENT)으로 만든다."""
    if code == "ExceedsPerPaymentLimit":
        return f"1회 한도 {world.settings.max_per_payment:,}원을 넘었습니다.", "failed"
    return POS_REASONS.get(code, (CUSTOMER_NOTE, "waiting"))


def _signature_bytes(signature) -> bytes:
    """0x(또는 0X) 16진 서명을 바이트로. 형식이 틀리면 빈 바이트(→ BAD_SIGNATURE)."""
    text = str(signature or "").strip()
    if text[:2] in ("0x", "0X"):
        text = text[2:]
    try:
        return bytes.fromhex(text)
    except ValueError:
        return b""


def decline_message(code: str, request_id: str, address: str) -> str:
    """고객 취소 서명(EIP-191)의 문장 — 지갑이 스스로 같은 틀로 만든다(설계 5.3)."""
    return f"대구 증명지갑 결제 취소\n결제 번호: {code}\n요청: {request_id}\n지갑 주소: {address}"


def _tx_view(tx: Optional[dict]) -> Optional[dict]:
    return None if not tx else {"hash": tx["hash"], "block": tx["block"], "explorer": tx.get("explorer")}


def _checksum(address) -> str:
    if not isinstance(address, str) or not Web3.is_address(address):
        raise codes.error("BAD_REQUEST", "지갑 주소 형식이 올바르지 않습니다.")
    return Web3.to_checksum_address(address)


def _shop(world, shop_id: str) -> dict:
    """허용 목록(서구 화이트리스트 + 시연 중 등록한 모의·실데이터 가맹점)의 가게. 없으면 404 UNKNOWN_SHOP."""
    m = world.merchants.whitelist.get(shop_id) or world.merchants.extra.get(shop_id)
    if m is None:
        raise codes.error("UNKNOWN_SHOP", "허용 목록에 없는 가맹점입니다.")
    return m


def source_label(m: dict) -> str:
    return "실데이터" if m.get("real") else "모의" if m.get("simulated") else "공공데이터"


def shop_view(m: dict) -> dict:
    return {"shop_id": m["shop_id"], "name": m["name"], "type": m["type"], "gungu": m.get("gungu"),
            "road_address": m.get("road_address") or "", "source": source_label(m)}


def merchant_active(world, shop_id: str) -> bool:
    return bool(world.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0])


def _kst_date(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), KST).strftime("%Y-%m-%d")


def _sweep(world) -> None:
    """체인 시계로 만료를 정한다 — 대기 중인데 deadline 이 지난 요청은 expired, 끝난 지 한 시간 넘은 요청은 지운다."""
    st = world.store
    st.sweep()
    now = world.now()
    for rid, p in list(st.payment_requests.items()):
        if p["status"] == "waiting" and now > p["deadline"]:
            _close(world, p, "expired", STATUS_REASONS["expired"], "PAYMENT_EXPIRED")
        if p["status"] != "waiting" and (p.get("closed_at") or 0) + CLOSED_KEEP < clock.wall():
            del st.payment_requests[rid]


def _close(world, p: dict, status: str, public_reason: Optional[str], code: Optional[str] = None) -> None:
    p.update(status=status, public_reason=public_reason, error_code=code, closed_at=clock.wall())
    world.store.codes.pop(p["code"], None)


# 단말 ----------------------------------------------------------


def create_request(world, shop_id: str, amount) -> dict:
    """POST /api/pos/payment-requests — 단말이 금액으로 결제 요청과 6자리 번호를 만든다(3분)."""
    with world.lock:
        _sweep(world)
        st = world.store
        m = _shop(world, shop_id)
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0 or amount > world.settings.max_per_payment:
            raise codes.error("AMOUNT_OVER_LIMIT", f"1회 {world.settings.max_per_payment:,}원까지 결제할 수 있습니다.")
        if world.now() > world.valid_until:
            raise codes.error("PROGRAM_ENDED")
        if not merchant_active(world, shop_id):
            raise codes.error("SHOP_SUSPENDED")
        request_id = "PAY-" + secrets.token_hex(3).upper()
        while request_id in st.payment_requests:
            request_id = "PAY-" + secrets.token_hex(3).upper()
        code = f"{secrets.randbelow(10**6):06d}"
        while code in st.codes:
            code = f"{secrets.randbelow(10**6):06d}"
        deadline = world.now() + PAYMENT_TTL
        st.payment_requests[request_id] = {
            "request_id": request_id, "code": code, "shop_id": shop_id, "merchant_address": MerchantDirectory.address(shop_id),
            "merchant_name": m["name"], "amount": int(amount),
            "receipt_ref": keccak(text=f"{shop_id}:{request_id}:{secrets.token_hex(8)}"),
            "deadline": deadline, "created_at": clock.wall(), "status": "waiting", "approval_no": None,
            "beneficiary": None, "last_attempt": None, "public_reason": None, "error_code": None, "tx": None,
            "approved_at": None, "closed_at": None,
        }
        st.codes[code] = request_id
        return {"request_id": request_id, "code": code, "amount": int(amount), "expires_at": deadline, "status": "waiting"}


def _own(world, shop_id: str, request_id: str) -> dict:
    p = world.store.payment_requests.get(str(request_id or ""))
    if p is None or p["shop_id"] != shop_id:   # 남의 가게 요청은 있는지조차 알려 주지 않는다
        raise codes.error("NOT_FOUND", "결제 요청을 찾을 수 없습니다.")
    return p


def pos_view(p: dict, chain_now: Optional[int] = None) -> dict:
    """단말 응답 — 수급자 주소·잔액·자격 상태는 넣지 않는다. 대기 중이면 남은 시간을 체인 시계로 셀 수 있게 chain_now 도 준다."""
    if p["status"] == "approved":
        return {"request_id": p["request_id"], "status": "approved", "amount": p["amount"], "approval_no": p["approval_no"],
                "at": p["approved_at"]}
    if p["status"] == "waiting":
        la = p["last_attempt"]
        return {"request_id": p["request_id"], "status": "waiting", "amount": p["amount"], "code": p["code"],
                "expires_at": p["deadline"], "chain_now": chain_now,
                "last_attempt": None if not la else {"at": la["at"], "reason": la["public_reason"]}}
    return {"request_id": p["request_id"], "status": p["status"], "amount": p["amount"],
            "reason": p["public_reason"] or STATUS_REASONS.get(p["status"])}


def pos_status(world, shop_id: str, request_id: str) -> dict:
    with world.lock:
        _sweep(world)
        return pos_view(_own(world, shop_id, request_id), world.now())


def cancel(world, shop_id: str, request_id: str) -> dict:
    with world.lock:
        _sweep(world)
        p = _own(world, shop_id, request_id)
        if p["status"] != "waiting":
            raise codes.error("PAYMENT_CLOSED")
        _close(world, p, "cancelled", STATUS_REASONS["cancelled"])
        return {"status": "cancelled"}


# 시민 ----------------------------------------------------------


def _by_code(world, code, client: Optional[str] = None) -> dict:
    """결제 번호 → 요청. 없으면 404(속도 제한 실패 계수), 만료 410, 끝남 409.

    조회·승인·취소가 모두 같은 번호를 풀므로 셋 다 `client` 를 넘겨 같은 한도(4.5)를 쓴다 — 승인·취소로 번호를
    맞혀 보는 길(없는 번호 404 와 있는 번호 400·409 가 갈린다)이 조회 한도를 건너뛰지 못하게.
    """
    st = world.store
    if client is not None:
        ratelimit.check_payment_lookup(st, client)
    rid = st.codes.get(str(code or ""))
    p = st.payment_requests.get(rid) if rid else None
    if p is None:
        closed = next((x for x in st.payment_requests.values() if x["code"] == str(code or "")), None)
        if closed is not None:
            if closed["status"] == "expired":
                raise codes.error("PAYMENT_EXPIRED")
            raise codes.error("PAYMENT_CLOSED")
        if client is not None:
            ratelimit.note_payment_lookup_failure(st, client)
        raise codes.error("PAYMENT_CODE_UNKNOWN")
    if world.now() > p["deadline"]:
        _close(world, p, "expired", STATUS_REASONS["expired"], "PAYMENT_EXPIRED")
        raise codes.error("PAYMENT_EXPIRED")
    if p["status"] != "waiting":
        raise codes.error("PAYMENT_CLOSED")
    return p


def _typed(world, p: dict, address: str) -> dict:
    """저장해 둔 요청과 주소로 결제 의사 데이터를 서버가 다시 만든다(nonce 는 체인의 지금 값)."""
    return world.chain.payment_typed_data(address, p["merchant_address"], p["amount"], p["deadline"], p["receipt_ref"])


def lookup(world, code: str, address: str, client: str) -> dict:
    """GET /api/citizen/pay/{code}?address= — 확인 화면과 서명할 결제 의사(EIP-712, ethers 가 받는 모양)."""
    with world.lock:
        _sweep(world)
        address = _checksum(address)
        p = _by_code(world, code, client)
        m = _shop(world, p["shop_id"])
        return {"request_id": p["request_id"], "code": p["code"], "status": p["status"], "expires_at": p["deadline"],
                "server_time": clock.wall(), "chain_now": world.now(),
                "merchant": {"shop_id": m["shop_id"], "name": m["name"], "type": m["type"], "gungu": m.get("gungu")},
                "amount": p["amount"], "balance": world.balance_of(address),
                "typed_data": payment_typed_data_json(_typed(world, p, address))}


def _attempt(p: dict, public_reason: str) -> None:
    p["last_attempt"] = {"at": clock.wall(), "public_reason": public_reason}


def approve(world, code: str, address: str, nonce, signature: str, client: Optional[str] = None) -> dict:
    """POST /api/citizen/pay/{code}/approve — 서명 확인(가스 없음) → 대납 제출. 고객 쪽 실패는 요청을 열어 둔다."""
    with world.lock:
        _sweep(world)
        address = _checksum(address)
        p = _by_code(world, code, client)
        chain_nonce = int(world.chain.voucher.functions.nonces(address).call())
        if isinstance(nonce, bool) or not isinstance(nonce, int) or nonce != chain_nonce:
            _attempt(p, CUSTOMER_NOTE)
            raise codes.error("STALE_NONCE")
        typed = _typed(world, p, address)
        try:
            signer = recover_payment_signer(typed, signature)
        except ValueError:
            signer = None
        sig = _signature_bytes(signature) if signer == address else b""
        if signer != address or len(sig) != 65:   # 65바이트 r‖s‖v 만 받는다(컨트랙트가 v·s 를 다시 검사한다)
            _attempt(p, CUSTOMER_NOTE)
            raise codes.error("BAD_SIGNATURE")
        r, s, v = sig[:32], sig[32:64], sig[64]
        if v < 27:
            v += 27
        try:
            tx = world.submit_payment(beneficiary=address, shop_id=p["shop_id"], amount=p["amount"], deadline=p["deadline"],
                                      receipt_ref=p["receipt_ref"], v=v, r=r, s=s)
        except DemoError as exc:
            reason, status = _pos_reason(world, exc.code)
            if status == "waiting":
                _attempt(p, reason)
            else:
                _close(world, p, status, reason, exc.code)
            message = ERROR_MESSAGES.get(exc.code, exc.message)
            return {"ok": False, "error": {"code": exc.code, "message": message}, "balance": world.balance_of(address),
                    "request_open": status == "waiting"}
        p.update(status="approved", approval_no="A" + p["receipt_ref"].hex()[:8].upper(), beneficiary=address,
                 tx=tx["hash"], approved_at=clock.wall(), closed_at=clock.wall())
        world.store.codes.pop(p["code"], None)
        return {"ok": True, "approval_no": p["approval_no"], "amount": p["amount"], "merchant_name": p["merchant_name"],
                "balance": world.balance_of(address), "tx": _tx_view(tx)}


def decline(world, code: str, address: str, signature: str, client: Optional[str] = None) -> dict:
    """POST /api/citizen/pay/{code}/decline — 고객 취소. 결제 키 서명 + 지원금이 연결된 수급자 주소여야 한다."""
    with world.lock:
        _sweep(world)
        address = _checksum(address)
        p = _by_code(world, code, client)
        try:
            signer = Account.recover_message(encode_defunct(text=decline_message(p["code"], p["request_id"], address)),
                                             signature=signature)
        except Exception:   # 서명 없음·형식 오류
            signer = None
        if signer != address:
            raise codes.error("BAD_SIGNATURE", "취소 서명이 이 지갑 것이 아닙니다.")
        if not world.chain.voucher.functions.grantRef(address).call()[3]:
            raise codes.error("NOT_BENEFICIARY")
        _close(world, p, "declined", STATUS_REASONS["declined"])
        return {"ok": True, "status": "declined"}


# 단말 매출 · 정산 --------------------------------------------------


def _suspension(world, shop_id: str) -> Optional[dict]:
    if merchant_active(world, shop_id):
        return None
    case = world.store.cases.get(shop_id) or {}
    hist = world.index.merchant_history(MerchantDirectory.address(shop_id))
    since = next((e["at"] for e in reversed(hist) if not e["args"]["active"]), None)
    return {"since": case.get("suspended_at") or since, "case_no": case.get("case_no"),
            "public_reason": case.get("public_reason") or "이용 정지 중", "appeal_received_at": case.get("appeal_at"),
            "contact": "iM뱅크 가맹점 지원(시연)"}


def _today(world) -> str:
    return _kst_date(world.now())


def _shop_payments(world, shop_id: str) -> list:
    addr = MerchantDirectory.address(shop_id)
    return [p for p in world.index.payments() if p["merchant"] == addr]


def _shop_settlements(world, shop_id: str) -> list:
    addr = MerchantDirectory.address(shop_id)
    return [s for s in world.index.settlements() if s["merchant"] == addr]


def _krw_ref(world, tx: str) -> Optional[str]:
    return next((s["krw_ref"] for s in world.store.settlements if s["tx"] == tx), None)


def pos_me(world, shop_id: str) -> dict:
    """GET /api/pos/me — 가게 · 정지 안내 · 오늘 매출 · 정산 대기 · 정산 합계(체인 기준).

    단말이 시민 API 를 부르지 않아도 되게 1회 한도 · 사업 종료 여부 · 체인 시각 · 개발용 PIN 여부 · 탐색기 주소도 함께 준다.
    """
    with world.lock:
        m = _shop(world, shop_id)
        today = _today(world)
        sales_today = [p for p in _shop_payments(world, shop_id) if _kst_date(p["at"]) == today]
        settled = _shop_settlements(world, shop_id)
        last = settled[-1] if settled else None
        receivable = int(world.chain.voucher.functions.receivable(MerchantDirectory.address(shop_id)).call())
        return {"shop": shop_view(m), "suspension": _suspension(world, shop_id),
                "today": {"date": today, "count": len(sales_today), "total": sum(p["amount"] for p in sales_today)},
                "receivable": receivable, "settled_total": sum(s["amount"] for s in settled),
                "max_per_payment": world.settings.max_per_payment, "program_ended": world.now() > world.valid_until,
                "chain_now": world.now(), "dev_pin": world.settings.pos_pin == DEFAULT_POS_PIN,
                "explorer": world.chain.explorer,
                "last_settlement": None if not last else {"at": last["at"], "amount": last["amount"],
                                                          "krw_ref": _krw_ref(world, last["tx"]), "tx": last["tx"]}}


def sales(world, shop_id: str, date: Optional[str] = None) -> dict:
    """GET /api/pos/sales?date=YYYY-MM-DD — 그날 승인 목록(승인번호·금액·시각). 손님 정보는 없다."""
    with world.lock:
        _shop(world, shop_id)
        date = date or _today(world)
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except (TypeError, ValueError):
            raise codes.error("BAD_REQUEST", "날짜는 YYYY-MM-DD 로 적어 주세요.") from None
        items = [{"approval_no": p["approval_no"], "amount": p["amount"], "at": p["at"]}
                 for p in _shop_payments(world, shop_id) if _kst_date(p["at"]) == date]
        items.sort(key=lambda x: x["at"], reverse=True)
        return {"date": date, "items": items, "total": sum(x["amount"] for x in items)}


def pos_settlements(world, shop_id: str) -> dict:
    """GET /api/pos/settlements — 체인 Settled 기준. 모의 이체 번호는 메모리라 재시작 전 건은 null."""
    with world.lock:
        _shop(world, shop_id)
        rows = [{"at": s["at"], "amount": s["amount"], "krw_ref": _krw_ref(world, s["tx"]), "tx": s["tx"]}
                for s in _shop_settlements(world, shop_id)]
        rows.reverse()
        return {"items": rows, "settled_total": sum(r["amount"] for r in rows),
                "receivable": int(world.chain.voucher.functions.receivable(MerchantDirectory.address(shop_id)).call())}


# 은행 — 정산 ------------------------------------------------------


def _directory(world) -> dict:
    return {**world.merchants.whitelist, **world.merchants.extra}


def settlements_view(world) -> dict:
    """GET /api/admin/operator/settlements — 정산 대기 가맹점(정지 가맹점은 보류)과 정산 내역."""
    with world.lock:
        v = world.chain.voucher.functions
        state = world.index.merchant_state()
        pending = []
        for addr, t in world.index.merchant_totals().items():
            receivable = int(v.receivable(addr).call())
            if receivable <= 0:
                continue
            sid = world.index.shop_of(addr)
            m = _directory(world).get(sid) or {}
            suspended = not state.get(addr, {}).get("active", True)
            pending.append({"shop_id": sid, "name": m.get("name") or sid or addr, "receivable": receivable,
                            "payments": len(t["unsettled"]),
                            "oldest_unsettled_at": min((p["at"] for p in t["unsettled"]), default=None),
                            "suspended": suspended, "held": suspended})
        pending.sort(key=lambda r: (r["oldest_unsettled_at"] or 0))
        mem = {s["tx"]: s for s in world.store.settlements}
        history = []
        for s in reversed(world.index.settlements()):
            rec = mem.get(s["tx"], {})
            m = _directory(world).get(s["shop_id"]) or {}
            history.append({"shop_id": s["shop_id"], "name": m.get("name") or s["shop_id"], "amount": s["amount"], "at": s["at"],
                            "tx": s["tx"], "staff": rec.get("staff"), "krw_ref": rec.get("krw_ref"), "batch_id": rec.get("batch_id")})
        return {"pending": pending, "history": history,
                "totals": {"pending": sum(r["receivable"] for r in pending), "settled": sum(h["amount"] for h in history)}}


def _krw_ref_new(world) -> str:
    today = datetime.fromtimestamp(clock.wall(), KST).strftime("%Y%m%d")
    n = 1 + sum(1 for s in world.store.settlements if (s.get("krw_ref") or "").startswith(f"모의이체-{today}-"))
    return f"모의이체-{today}-{n:04d}"


def settle_batch(world, items: list, staff: str) -> dict:
    """POST /api/admin/operator/settlements — 가맹점마다 settle 을 따로 보낸다. 실패는 그 행만(AMOUNT_CHANGED · SETTLE_HELD …)."""
    from . import oversight

    with world.lock:
        if not isinstance(items, list) or not items:
            raise codes.error("BAD_REQUEST", "정산할 가맹점을 하나 이상 골라 주세요.")
        st = world.store
        batch_id = f"BAT-{1 + len({s['batch_id'] for s in st.settlements}):04d}"
        v = world.chain.voucher.functions
        results = []
        for it in items:
            sid = str((it or {}).get("shop_id") or "")
            expected = (it or {}).get("expected_amount")
            row = {"shop_id": sid, "ok": False}
            try:
                if sid not in _directory(world):
                    raise codes.error("NO_MERCHANT", "허용 목록에 없는 가맹점입니다.")
                if not merchant_active(world, sid):
                    raise codes.error("SETTLE_HELD", "정지된 가맹점은 정산을 보류합니다. 검토를 마치고 정지를 해제한 뒤 정산하세요.")
                receivable = int(v.receivable(MerchantDirectory.address(sid)).call())
                if isinstance(expected, bool) or not isinstance(expected, int) or (receivable and expected != receivable):
                    raise codes.error("AMOUNT_CHANGED", "그사이 결제가 더 들어와 금액이 바뀌었습니다. 새 금액을 확인해 주세요.")
                done = world.settle(sid)   # 대기액 0 이면 체인이 NothingToSettle 로 거절한다
                krw = _krw_ref_new(world)
                st.settlements.append({"shop_id": sid, "amount": done["amount"], "at": clock.wall(), "tx": done["tx"]["hash"],
                                       "staff": staff, "krw_ref": krw, "batch_id": batch_id})
                oversight.record_action(world, "operator", staff, "operator.settle", sid, f"{done['amount']:,}원 · {krw}", done["tx"])
                row.update(ok=True, amount=done["amount"], krw_ref=krw, tx=_tx_view(done["tx"]))
            except DemoError as exc:
                row["error"] = {"code": exc.code, "message": exc.message}
            results.append(row)
        return {"batch_id": batch_id, "results": results,
                "totals": {"settled": sum(r.get("amount", 0) for r in results if r["ok"]),
                           "failed": sum(1 for r in results if not r["ok"])}}


# 가게 검색 -------------------------------------------------------


def search_merchants(world, q: Optional[str] = None, type: Optional[str] = None, limit: int = 20,
                     scope: str = "citizen") -> dict:
    """가게 검색 — 시민 '쓸 수 있는 곳'(scope="citizen")과 단말 로그인 가게 검색(scope="pos")이 같이 쓴다.

    citizen: 서구 화이트리스트만(모의·실데이터 가맹점은 빼고, 결정 기록 D29), 업종이 없으면 일반음식점을 먼저. available=False 는 체인에서 정지.
    pos: 허용 목록 전체(모의·실데이터 포함), 행마다 출처.
    """
    with world.lock:
        text = (q or "").strip()
        rows = list(world.merchants.whitelist.values())
        if scope == "pos":
            rows += list(world.merchants.extra.values())
        if text:
            rows = [m for m in rows if text in m["name"] or text in (m.get("road_address") or "") or text == m["shop_id"]]
        if type:
            rows = [m for m in rows if m["type"] == type]
        elif scope == "citizen":
            rows.sort(key=lambda m: m["type"] != "일반음식점")
        state = world.index.merchant_state()
        limit = max(1, min(int(limit or 20), 100))
        items = []
        for m in rows[:limit]:
            active = state.get(MerchantDirectory.address(m["shop_id"]), {}).get("active", True)
            item = {"shop_id": m["shop_id"], "name": m["name"], "type": m["type"], "road_address": m.get("road_address") or "",
                    "available": bool(active)}
            if scope == "pos":
                item["source"] = source_label(m)
            items.append(item)
        out = {"count": len(rows), "items": items}
        if scope == "citizen":
            out["source"] = SOURCE_TEXT
        return out
