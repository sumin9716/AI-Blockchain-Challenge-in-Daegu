"""iM뱅크 창구 — 지원 신청 요청 번호(주소 포함) · 주소 증명 확인 · 검증 → 지급/재연결 · 지원 신청 기록 · 지급 내역 · 지갑 조회.

이 창구는 본인확인 세션을 받지 않는다(구청 창구 쿠키는 경로가 달라 실려 오지도 않는다). 서명으로 증명한다(설계 6.3):
1. 요청 번호 안에 지급 주소를 넣는다 — `<무작위>.<EIP-55 주소>`. 보유자 키의 KB-JWT 가 이 번호에 서명하므로
   증명 주인이 지급 주소에 직접 서명한 셈이 된다(가로챈 제시물을 다른 주소로 내는 공격 T2 를 막는다).
2. 결제 키로 EIP-191 서명한 "주소 주인 서명"을 함께 받는다(address_message 의 문장 틀).
3. 번호가 없음·만료·주소 불일치·주소 서명 불일치는 번호를 소비하지 않는다 — 가로챈 사람이 진짜 신청자의 번호를 태우지 못하게.
   검증 단계에 들어가면 성공·실패와 관계없이 소비한다.

검증은 World._verify(..., record_last=False) — 결과는 가린 지원 신청 기록(Application)에만 남고 /api/state 로 나가지 않는다.
지원 신청 기록에는 제시물 원문을 남기지 않고, 감사가 다시 검증할 수 있는 조각(nonce · KB-JWT · 보유자 공개키 · 주소 서명)만 둔다.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from typing import Optional

import jwt
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from .. import sdjwt
from ..world import CLAIM_LABELS, PROGRAM_AUD, PROGRAM_ID, REQUIRED, DemoError
from . import clock, codes, ratelimit

APPLICATION_TTL = 300
APPLICATIONS_KEPT = 1000
CLAIM_WHY = {
    "child_meal_eligible": "지원 대상인지 확인합니다. '예/아니오'만 보냅니다.",
    "resident_of": "대구 시민 대상 사업입니다. 구·군은 보내지 않습니다.",
    "program_pseudonym": "같은 가구가 이번 사업 기간에 두 번 받지 않게 확인하는 번호입니다. 이름이나 주민번호와 연결되지 않습니다.",
    "eligible_children": "지원금은 아동 1인 기준이라 액수 계산에 필요합니다. 3명 이상은 '3'으로 묶습니다.",
}
NOTE_DEMO = "통합 시연 화면(/demo)의 신청은 여기에 기록되지 않습니다."
RESULTS = ("granted", "rebound", "already_granted", "rejected", "held")


def address_message(address: str, nonce: str, aud: str = PROGRAM_AUD) -> str:
    """주소 주인 서명(EIP-191)의 문장 틀(설계 6.3). 서버·지갑 모두 EIP-55 주소로 만든다 — 소문자로 만들면 같은 서명이 복원되지 않는다."""
    return f"대구 증명지갑 지원 신청\n받는 주소: {address}\n요청 번호: {nonce}\n받는 곳: {aud}"


def checksum(address) -> str:
    """EIP-55 로 정규화. 주소 형식이 아니면 422 BAD_REQUEST."""
    if not isinstance(address, str) or not Web3.is_address(address):
        raise codes.error("BAD_REQUEST", "지갑 주소 형식이 올바르지 않습니다.")
    return Web3.to_checksum_address(address)


def short(address: Optional[str]) -> Optional[str]:
    return None if not address else f"{address[:6]}…{address[-4:]}"


def _tx_view(tx: Optional[dict]) -> Optional[dict]:
    return None if not tx else {"hash": tx["hash"], "block": tx["block"], "explorer": tx.get("explorer")}


def _steps(result: dict) -> list:
    return [{k: s[k] for k in ("key", "label", "where", "state")} for s in result["steps"]]


def _mask_pseudo(v) -> str:
    v = str(v)
    return f"{v[:6]}…{v[-4:]}" if len(v) > 12 else v


# 공개 ----------------------------------------------------------


def program_view(world) -> dict:
    """GET /api/citizen/program — 사업·동의 화면·체인 정보."""
    with world.lock:
        s = world.settings
        c = world.chain
        now = world.now()
        claims = [{"claim": k, "label": CLAIM_LABELS[k], "need": "required", "why": CLAIM_WHY[k]} for k in REQUIRED]
        claims.append({"claim": "guardian_name", "label": CLAIM_LABELS["guardian_name"], "need": "not_needed"})
        from ..chain import profile_for_settings

        network_name = "로컬 EVM" if s.chain_mode == "local" else profile_for_settings(s)["name"]
        return {
            "world_id": world.store.world_id, "server_time": clock.wall(), "chain_now": now,
            "program": {"id": PROGRAM_ID, "name": s.program_name, "audience": PROGRAM_AUD, "operator": world.operator.name,
                        "issuer": world.issuer.name, "amount_per_child": s.monthly_amount,
                        "amount_basis": "사업 기간 동안 아동 1명당 1회",
                        "starts_at": int(world.valid_until) - s.program_days * 86400, "valid_until": int(world.valid_until),
                        "ended": now > world.valid_until, "max_per_payment": s.max_per_payment,
                        "gungu": world.merchants.gungu, "merchant_count": len(world.merchants.whitelist)},
            "claims": claims,
            "chain": {"network": c.network, "network_name": network_name, "chain_id": int(c.w3.eth.chain_id),
                      "registry": c.registry.address, "voucher": c.voucher.address, "explorer": c.explorer},
        }


# 지원 신청 -------------------------------------------------------


def new_challenge(world, program_id: str, address: str, client: str) -> dict:
    """POST /api/citizen/applications/challenge — 지급 주소가 들어간 1회용 요청 번호(300초)."""
    with world.lock:
        world.store.sweep()
        if program_id != PROGRAM_ID:
            raise codes.error("UNKNOWN_PROGRAM", "알 수 없는 지원 사업입니다.")
        address = checksum(address)
        ratelimit.check_application_challenge(world.store, client)
        nonce = world.operator.new_nonce(address, "application", APPLICATION_TTL)   # 대기 1,000개면 429 CHALLENGE_LIMIT
        rec = world.operator.peek(nonce)
        return {"nonce": nonce, "aud": PROGRAM_AUD, "server_time": clock.wall(), "expires_at": rec["expires_at"],
                "address_message": address_message(address, nonce), "required": list(REQUIRED)}


def _kb_parts(presentation: str) -> dict:
    """제시물에서 감사가 다시 검증할 조각만 뗀다: KB-JWT(iat·aud·nonce·sd_hash 뿐)와 증명에 묶인 보유자 공개키."""
    out = {"kb_jwt": None, "holder_jwk": None}
    try:
        parts = presentation.split("~")
        out["kb_jwt"] = parts[-1] or None
        payload = json.loads(sdjwt.b64u_decode(parts[0].split(".")[1]))
        jwk = (payload.get("cnf") or {}).get("jwk")
        if isinstance(jwk, dict):
            out["holder_jwk"] = {k: jwk[k] for k in ("kty", "crv", "x", "y") if k in jwk}
    except (ValueError, IndexError, TypeError, AttributeError):
        pass
    return out


def _record(world, app: dict) -> dict:
    apps = world.store.applications
    apps.append(app)
    del apps[:-APPLICATIONS_KEPT]
    return app


def apply(world, body: dict) -> dict:
    """POST /api/citizen/applications — 처리 순서와 번호 소비 규칙은 설계 5.3."""
    with world.lock:
        st = world.store
        st.sweep()
        body = body or {}
        nonce = body.get("nonce")
        presentation = body.get("presentation")
        if not isinstance(nonce, str) or not isinstance(presentation, str) or not presentation:
            raise codes.error("BAD_REQUEST", "요청 번호와 제시물이 필요합니다.")
        rec = world.operator.peek(nonce)
        if rec is None:
            raise codes.error("CHALLENGE_UNKNOWN")
        if clock.wall() > rec["expires_at"]:
            world.operator.nonces.pop(nonce, None)
            raise codes.error("CHALLENGE_EXPIRED")
        # 2. 주소 묶음 — 저장된 주소 · 번호 끝 주소 · 본문 주소가 모두 같아야 한다(소비하지 않는다)
        wallet = body.get("wallet_address")
        body_addr = Web3.to_checksum_address(wallet) if isinstance(wallet, str) and Web3.is_address(wallet) else None
        suffix = nonce.rpartition(".")[2]
        if rec["purpose"] != "application" or not rec["address"] or body_addr is None \
                or not (rec["address"] == suffix == body_addr):
            raise codes.error("ADDRESS_MISMATCH")
        # 3. 주소 주인 서명(EIP-191) — 소비하지 않는다
        signature = body.get("address_signature")
        try:
            signer = Account.recover_message(encode_defunct(text=address_message(body_addr, nonce)), signature=signature)
        except Exception:   # 길이·형식이 이상한 서명 — 종류가 많아 한 가지로 다룬다
            signer = None
        if signer != body_addr:
            raise codes.error("BAD_ADDRESS_PROOF")

        # 4. 여기부터는 성공·실패와 관계없이 번호를 소비한다
        parts = _kb_parts(presentation)
        app = {"app_id": "APP-" + secrets.token_hex(3).upper(), "at": clock.wall(), "address": body_addr,
               "result": None, "amount": 0, "moved": 0, "children": None, "error": None, "steps": [],
               "received": [], "over_disclosed": [],
               "presentation_sha256": hashlib.sha256(presentation.encode("utf-8")).hexdigest(),
               "nonce": nonce, "address_signature": signature if isinstance(signature, str) else None,
               "kb_jwt": parts["kb_jwt"], "holder_jwk": parts["holder_jwk"], "status_idx": None, "tx": None}
        result = world._verify(presentation, nonce, record_last=False)
        app["steps"] = [s["state"] for s in result["steps"]]
        world.operator.nonces.pop(nonce, None)   # 검증이 앞 단계에서 끝났어도 번호는 다시 쓰지 못한다
        if not result["ok"]:
            app.update(result="rejected", error=dict(result["error"]))
            _record(world, app)
            return {"ok": False, "result": "rejected", "error": dict(result["error"]), "verification": {"steps": _steps(result)}}

        disclosed = result["disclosed"]
        app["received"] = [{"label": CLAIM_LABELS.get(k, k),
                            "value": _mask_pseudo(disclosed[k]) if k == "program_pseudonym" else disclosed[k]}
                           for k in REQUIRED if k in disclosed]
        app["over_disclosed"] = list(result["verifier_view"]["over_disclosed"])   # 라벨만 — 값은 저장하지 않는다
        app["children"] = int(disclosed["eligible_children"])
        app["status_idx"] = int(result["status_idx"])
        try:
            g = world.grant_for(body_addr, result, source="app")
        except DemoError as exc:   # 체인 거절(ProgramEnded · IssuerInactive · UntrustedIssuerKey · CredentialRevoked …)
            app.update(result="rejected", error={"code": exc.code, "message": exc.message})
            _record(world, app)
            return {"ok": False, "result": "rejected", "error": {"code": exc.code, "message": exc.message},
                    "verification": {"steps": _steps(result)}}
        balance = world.balance_of(body_addr)
        app.update(result=g["result"], amount=int(g.get("amount") or 0), moved=int(g.get("moved") or 0),
                   tx=(g.get("tx") or {}).get("hash"), error=g.get("error"))
        _record(world, app)
        if g["result"] == "granted":
            return {"ok": True, "result": "granted", "amount": g["amount"], "children": g["children"], "balance": balance,
                    "verification": {"steps": _steps(result)}, "tx": _tx_view(g["tx"])}
        if g["result"] == "rebound":
            # 같은 지갑으로 다시 연결(서명키 교체 재발급)이면 옮긴 금액이 0 이다 — 그때는 지금 잔액을 말한다
            message = (f"남은 지원금 {g['moved']:,}원을 이 지갑으로 옮겼습니다. 새로 지급된 돈은 없습니다." if g["moved"]
                       else f"새 증명으로 다시 연결했습니다. 남은 지원금 {balance:,}원을 다시 쓸 수 있습니다. 새로 지급된 돈은 없습니다.")
            return {"ok": True, "result": "rebound", "amount": 0, "moved": g["moved"], "balance": balance,
                    "message": message,
                    "verification": {"steps": _steps(result)}, "tx": _tx_view(g["tx"])}
        if g["result"] == "already_granted":
            return {"ok": True, "result": "already_granted", "balance": balance}
        if g["result"] == "held":
            return {"ok": False, "result": "held", "error": g["error"], "previous_status_idx": g["previous_status_idx"]}
        return {"ok": False, "result": "rejected", "error": g["error"]}


# 은행 담당자 -----------------------------------------------------


def applications(world, result: Optional[str] = None) -> dict:
    """GET /api/admin/operator/applications?result= — 오늘 들어온 신청과 거절 사유(받은 값은 필요 항목만, 가명 번호는 앞뒤만)."""
    with world.lock:
        rows = list(reversed(world.store.applications))
        counts = {k: 0 for k in ("granted", "rebound", "already_granted", "rejected", "held")}
        for a in rows:
            counts[a["result"]] = counts.get(a["result"], 0) + 1
        if result:
            rows = [a for a in rows if a["result"] == result]
        items = [{"app_id": a["app_id"], "at": a["at"], "address": a["address"], "result": a["result"], "amount": a["amount"],
                  "moved": a["moved"], "children": a["children"], "error": a["error"], "steps": list(a["steps"]),
                  "received": list(a["received"]), "over_disclosed": list(a["over_disclosed"]), "tx": a["tx"]}
                 for a in rows]
        return {"items": items, "counts": counts, "note": NOTE_DEMO}


def _source_of(world, address: str, tx: Optional[str] = None) -> str:
    if address == world.wallet.address:
        return "demo"
    if tx and any(a["tx"] == tx for a in world.store.applications):
        return "app"
    return "app" if any(a["address"] == address and a["tx"] for a in world.store.applications) else "unrecorded"


def grants(world) -> dict:
    """GET /api/admin/operator/grants — 체인 기준 지급 내역(지급·재연결로 지원금이 들어온 주소마다 한 줄)."""
    with world.lock:
        v = world.chain.voucher.functions
        reg = world.chain.registry.functions
        rows: dict = {}
        granted_total = 0
        for g in world.index.grant_events():
            if g["event"] == "Granted":
                granted_total += g["amount"]
                row = rows.setdefault(g["address"], {"address": g["address"], "granted": 0, "moved_in": 0, "at": g["at"], "tx": g["tx"]})
                row["granted"] += g["amount"]
            elif g["from"] != g["address"]:
                row = rows.setdefault(g["address"], {"address": g["address"], "granted": 0, "moved_in": 0, "at": g["at"], "tx": g["tx"]})
                row["moved_in"] += g["amount"]
        items = []
        for addr, row in rows.items():
            ref = v.grantRef(addr).call()
            item = dict(row, balance=int(v.balanceOf(addr).call()), status_idx=int(ref[1]) if ref[3] else None,
                        credential=None, key_trusted=None, source=_source_of(world, addr, row["tx"]))
            if ref[3]:
                item["credential"] = "revoked" if reg.isRevoked(ref[0], ref[1]).call() else "valid"
                item["key_trusted"] = bool(reg.isTrustedKey(ref[0], ref[2]).call())
            else:
                item["credential"] = "moved"   # 재발급으로 새 지갑에 옮겨져 이 주소에는 연결이 없다
            items.append(item)
        items.sort(key=lambda r: r["at"], reverse=True)
        return {"items": items, "totals": {"granted": granted_total, "outstanding": int(v.totalSupply().call())}}


# 시민 지갑 조회 ---------------------------------------------------


def wallet_view(world, address: str) -> dict:
    """GET /api/citizen/wallet/{address} — 잔액 · 결제가 막힌 이유 · 이용 내역(체인 색인 기준). 공개 정보만 쓴다."""
    with world.lock:
        address = checksum(address)
        v = world.chain.voucher.functions
        ref = v.grantRef(address).call()
        grant = None
        if ref[3]:
            kid = world.issuer.kid if bytes(ref[0]) == world.issuer.issuer_id else "0x" + bytes(ref[0]).hex()
            grant = {"issuer_kid": kid, "status_idx": int(ref[1])}
        explorer = world.chain.explorer
        history = []
        for h in world.index.history(address):
            row = {"kind": h["kind"], "amount": h["amount"], "at": h["at"], "tx": h["tx"],
                   "explorer": f"{explorer}/tx/{h['tx']}" if explorer else None}
            if h["kind"] == "pay":
                try:
                    row["merchant_name"] = world.merchants.find(h["shop_id"])["name"] if h.get("shop_id") else None
                except DemoError:
                    row["merchant_name"] = None
                row["approval_no"] = h["approval_no"]
            history.append(row)
        now = world.now()
        return {"address": address, "balance": world.balance_of(address), "ledger_balance": world.ledger_balance_of(address),
                "blocked_reason": world.spend_block(address), "grant": grant,
                "program": {"valid_until": int(world.valid_until), "ended": now > world.valid_until,
                            "expired_total": int(v.expiredTotal().call())},
                "history": history}


def reverify_application(world, app: dict, ledger_entry: Optional[dict] = None) -> dict:
    """감사용 재검증(설계 2.5 A2) — 저장된 조각만으로 그 자리에서 다시 확인한다.

    address_signature_ok: 주소 서명이 지급 주소로 복원되는가 · kb_signature_ok: KB-JWT 가 보유자 공개키로 서명됐고 aud·nonce 가 맞는가 ·
    nonce_address_ok: 번호 끝 주소 = 지급 주소 · holder_key_matches_ledger: 발급대장의 보유자 키 지문 = 신청의 보유자 키 지문.
    """
    out = {"address_signature_ok": False, "kb_signature_ok": False, "nonce_address_ok": False,
           "holder_key_matches_ledger": None}
    address, nonce = app.get("address"), app.get("nonce") or ""
    out["nonce_address_ok"] = bool(address) and nonce.rpartition(".")[2] == address
    try:
        signer = Account.recover_message(encode_defunct(text=address_message(address, nonce)), signature=app.get("address_signature"))
        out["address_signature_ok"] = signer == address
    except Exception:
        pass
    jwk = app.get("holder_jwk")
    try:
        kb = jwt.decode(app.get("kb_jwt") or "", sdjwt.jwk_to_public_key(jwk), algorithms=["ES256"],
                        options={"verify_aud": False, "verify_iat": False, "verify_exp": False})
        out["kb_signature_ok"] = kb.get("aud") == PROGRAM_AUD and kb.get("nonce") == nonce
    except Exception:   # 서명 불일치·형식 오류 — 어느 쪽이든 재검증 실패
        pass
    if ledger_entry is not None and isinstance(jwk, dict):
        try:
            out["holder_key_matches_ledger"] = sdjwt.jwk_thumbprint(jwk).hex() == ledger_entry.get("holder_thumbprint")
        except KeyError:
            out["holder_key_matches_ledger"] = False
    return out
