"""라우터가 부르는 서비스 함수 찾기 + 서비스가 아직 없을 때만 쓰는 계약 모양의 임시 응답(APP_SPLIT 구현 순서 단계 1·2).

`service("issuance", "approve")` 는 `app.services.issuance.approve` 를 돌려준다. 그 모듈이 아직 없거나(WP1b 작업 전)
함수가 아직 없을 때만 이 파일의 `issuance_approve` 를 돌려준다. 모듈 안에서 다른 import 가 실패하거나 문법 오류가
나면 숨기지 않고 그대로 올린다. 임시 응답은 5장의 예시 값을 따른 가짜이고 체인에 아무것도 쓰지 않는다 —
화면 꾸러미(WP3·4·5)가 서버 업무 구현을 기다리지 않고 붙을 수 있게 하려는 것이다. WP1b 서비스가 모두 들어오면
이 파일의 임시 응답은 더 쓰이지 않는다.
"""
from __future__ import annotations

import importlib
import inspect

from ..services import clock, codes

DEMO_STAFF = "통합 시연 화면 · 인증 없음"


def service(module: str, name: str):
    full = f"app.services.{module}"
    try:
        mod = importlib.import_module(full)
    except ModuleNotFoundError as exc:
        if exc.name != full:
            raise
        mod = None
    fn = getattr(mod, name, None) if mod is not None else None
    return fn if fn is not None else globals()[f"{module}_{name}"]


def call(fn, *args, **optional):
    """`optional` 인자는 함수가 그 이름의 인자를 받을 때만 넘긴다(계약에 나중에 더한 인자 — CHANGE_REQUESTS 참고)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    takes_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    return fn(*args, **{k: v for k, v in optional.items() if takes_kw or k in params})


# ── 임시 응답 ────────────────────────────────────────────────────────

_TX = {"hash": "0x" + "00" * 32, "block": 0, "explorer": None}
_DEMO_RESIDENTS = [
    {"resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구", "hint": "아이 1명 · 한부모 가구"},
    {"resident_id": "R-102", "display_name": "이도윤 (데모)", "district": "서구", "hint": "아이 3명 · 다자녀 가구"},
    {"resident_id": "R-103", "display_name": "정민준 (데모)", "district": "서구", "hint": "아이 1명 · 소득 기준 초과"},
    {"resident_id": "R-104", "display_name": "최지아 (데모)", "district": "수성구", "hint": "아이 2명 · 저소득"},
]
_NOTICE = "시연용 모의 본인확인입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증으로 확인합니다."


def _now(world) -> int:
    now = getattr(world, "now", None)
    return int(now()) if callable(now) else int(world._chain_now())


def _not_ready(what: str):
    return codes.error("NOT_READY", f"서버 업무 구현 전입니다(임시 응답): {what}", 409)


# residents
def residents_list_demo():
    return {"demo": True, "notice": _NOTICE, "items": [dict(r) for r in _DEMO_RESIDENTS]}


def residents_get(resident_id):
    return next((dict(r) for r in _DEMO_RESIDENTS if r["resident_id"] == resident_id), None)


# issuance
def issuance_office_me(world, resident_id):
    r = residents_get(resident_id) or {"resident_id": resident_id}
    return {"resident": {k: r.get(k) for k in ("resident_id", "display_name", "district")},
            "requests": [], "active_credential": None, "revocations": []}


def issuance_office_challenge(world, resident_id, purpose, request_id=None):
    now = clock.wall()
    return {"nonce": "stub-office-nonce", "aud": "https://daegu-seogu.daegu.example/issuer", "server_time": now, "expires_at": now + 300}


def issuance_create_request(world, resident_id, body):
    return {"request": {"request_id": "REQ-000000", "kind": body.get("kind"), "status": "pending",
                        "created_at": clock.wall(), "holder_thumbprint": None}}


def issuance_request_status(world, resident_id, request_id):
    return {"request_id": request_id, "status": "pending", "public_reason": None, "decided_at": None}


def issuance_pickup(world, resident_id, request_id, proof_jwt):
    raise _not_ready("증명 받기")


def issuance_ack(world, resident_id, request_id, ack_token):
    return {"ok": True, "deleted": True}


def issuance_list_requests(world, status):
    return {"items": [], "counts": {"pending": 0, "approved": 0, "rejected": 0}}


def issuance_request_detail(world, request_id):
    raise codes.error("NOT_FOUND")


def issuance_approve(world, request_id, staff, identity_check=None, override_note=None):
    raise _not_ready("발급 승인")


def issuance_reject(world, request_id, staff, public_reason, internal_note):
    raise _not_ready("반려")


def issuance_stop_previous(world, request_id, staff, identity_check, public_reason=None):
    raise _not_ready("분실 신고 접수")


def issuance_ledger(world, status, q):
    return {"items": [], "counts": {"valid": 0, "revoked": 0}}


def issuance_revoke(world, idx, staff, category, public_reason, internal_note, unlisted):
    raise _not_ready("폐기")


def issuance_keys(world):
    thumb = "0x" + world.issuer.thumbprint.hex()
    return {"current": thumb, "items": [{"thumbprint": thumb, "current": True, "trusted_onchain": True, "valid_credentials": 0}]}


def issuance_rotate(world, staff, compromised, note):
    raise _not_ready("서명키 교체")


def issuance_retire(world, staff, thumbprint, note):
    raise _not_ready("과거 키 폐기")


def issuance_credential_status(world, kid, idx):
    return {"revoked": False, "issuer_active": True, "key_trusted": True, "block": int(world.chain.w3.eth.block_number)}


# enrollment
def enrollment_program_view(world):
    s, c = world.settings, world.chain
    now = _now(world)
    return {
        "world_id": world.store.world_id, "server_time": clock.wall(), "chain_now": now,
        "program": {"id": "daegu-child-meal", "name": s.program_name, "audience": "urn:daegu:program:daegu-child-meal",
                    "operator": "iM뱅크 (대구시 지원금 집행)", "issuer": "대구광역시 서구청",
                    "amount_per_child": s.monthly_amount, "amount_basis": "사업 기간 동안 아동 1명당 1회",
                    "starts_at": world.store.started_at, "valid_until": world.valid_until, "ended": now > world.valid_until,
                    "max_per_payment": s.max_per_payment, "gungu": s.whitelist_gungu,
                    "merchant_count": len(world.merchants.whitelist)},
        "claims": [
            {"claim": "child_meal_eligible", "label": "아동급식 지원 대상", "need": "required", "why": "지원 대상인지 확인합니다. '예/아니오'만 보냅니다."},
            {"claim": "resident_of", "label": "사는 시·도", "need": "required", "why": "대구 시민 대상 사업입니다. 구·군은 보내지 않습니다."},
            {"claim": "program_pseudonym", "label": "사업 전용 가명 번호", "need": "required",
             "why": "같은 가구가 이번 사업 기간에 두 번 받지 않게 확인하는 번호입니다. 이름이나 주민번호와 연결되지 않습니다."},
            {"claim": "eligible_children", "label": "지원 대상 아동 수", "need": "required",
             "why": "지원금은 아동 1인 기준이라 액수 계산에 필요합니다. 3명 이상은 '3'으로 묶습니다."},
            {"claim": "guardian_name", "label": "보호자 이름", "need": "not_needed"},
        ],
        "chain": {"network": c.network, "network_name": world._network_name(), "chain_id": int(c.w3.eth.chain_id),
                  "registry": c.registry.address, "voucher": c.voucher.address, "explorer": c.explorer},
    }


def enrollment_new_challenge(world, program_id, address, client):
    if program_id != "daegu-child-meal":
        raise codes.error("UNKNOWN_PROGRAM")
    now, aud = clock.wall(), "urn:daegu:program:daegu-child-meal"
    nonce = f"stub-application-nonce.{address}"
    return {"nonce": nonce, "aud": aud, "server_time": now, "expires_at": now + 300,
            "address_message": f"대구 증명지갑 지원 신청\n받는 주소: {address}\n요청 번호: {nonce}\n받는 곳: {aud}",
            "required": ["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]}


def enrollment_apply(world, body):
    raise codes.error("CHALLENGE_UNKNOWN", "서버 업무 구현 전입니다(임시 응답): 지원 신청")


def enrollment_applications(world, result):
    return {"items": [], "counts": {"granted": 0, "rebound": 0, "rejected": 0, "held": 0},
            "note": "통합 시연 화면(/demo)의 신청은 여기에 기록되지 않습니다."}


def enrollment_grants(world):
    return {"items": [], "totals": {"granted": 0, "outstanding": 0}}


def enrollment_wallet_view(world, address):
    return {"address": address, "balance": 0, "ledger_balance": 0, "blocked_reason": None, "grant": None,
            "program": {"valid_until": world.valid_until, "ended": _now(world) > world.valid_until, "expired_total": 0},
            "history": []}


# payments
def payments_search_merchants(world, q, type, limit, scope="citizen"):
    from ..services.sessions import allowed_shops, shop_view

    q = (q or "").strip()
    pool = allowed_shops(world) if scope == "pos" else world.merchants.whitelist
    rows = [m for m in pool.values()
            if (not q or q in m["name"] or q in m.get("road_address", "")) and (not type or m.get("type") == type)]
    rows.sort(key=lambda m: (m.get("type") != "일반음식점", m["name"]))
    items = [{**(shop_view(m) if scope == "pos" else {k: m.get(k) for k in ("shop_id", "name", "type", "road_address")}),
              "available": True} for m in rows[: max(1, min(int(limit or 20), 100))]]
    out = {"count": len(rows), "items": items}
    if scope != "pos":
        out["source"] = "공공데이터 2022-11-01 기준 — 실제 가맹 여부는 가게에 확인해 주세요."
    return out


def payments_create_request(world, shop_id, amount):
    raise _not_ready("결제 요청")


def payments_pos_status(world, shop_id, request_id):
    raise codes.error("NOT_FOUND")


def payments_cancel(world, shop_id, request_id):
    raise codes.error("NOT_FOUND")


def payments_lookup(world, code, address, client):
    raise codes.error("PAYMENT_CODE_UNKNOWN")


def payments_approve(world, code, address, nonce, signature):
    raise codes.error("PAYMENT_CODE_UNKNOWN")


def payments_decline(world, code, address, signature):
    raise codes.error("PAYMENT_CODE_UNKNOWN")


def payments_pos_me(world, shop_id):
    from ..services.sessions import allowed_shops, shop_view
    from ..world import MerchantDirectory

    shop = allowed_shops(world).get(shop_id)
    active = world.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0]
    return {"shop": shop_view(shop) if shop else {"shop_id": shop_id},
            "suspension": None if active else {"since": None, "case_no": None, "public_reason": None,
                                               "appeal_received_at": None, "contact": "iM뱅크 가맹점 지원(시연)"},
            "today": {"date": None, "count": 0, "total": 0}, "receivable": 0, "settled_total": 0, "last_settlement": None}


def payments_sales(world, shop_id, date):
    return {"date": date, "items": [], "total": 0}


def payments_pos_settlements(world, shop_id):
    return {"items": [], "settled_total": 0, "receivable": 0}


def payments_settlements_view(world):
    return {"pending": [], "history": [], "totals": {"pending": 0, "settled": 0}}


def payments_settle_batch(world, items, staff):
    raise _not_ready("일괄 정산")


# oversight
def oversight_todo(world, role):
    keys = {"issuer": [("issuer.requests", "발급 신청"), ("issuer.lost", "분실 신고")],
            "operator": [("operator.review", "정지 권고 미결정"), ("operator.appeals", "소명 접수 대기"),
                         ("operator.held", "보류된 지원 신청"), ("operator.aged", "30일 넘은 정산 대기 가맹점")],
            "city": [("city.issuers", "정지 중인 발급기관"), ("city.budget", "예산 소진 90% 이상"),
                     ("city.aged", "30일 넘은 정산 대기 가맹점")],
            "auditor": [("audit.exceptions", "확인할 예외")]}
    return [{"key": k, "label": label, "count": 0} for k, label in keys.get(role, [])]


def oversight_scan(world, staff):
    raise _not_ready("결제 분석")


def oversight_queue(world):
    return {"scanned_at": None, "queue": []}


def oversight_merchant_payments(world, shop_id, days, viewer):
    raise _not_ready("가맹점 결제 기록")


def oversight_suspend(world, shop_id, staff, viewer, body):
    raise _not_ready("이용 정지")


def oversight_restore(world, shop_id, staff, body):
    raise _not_ready("정지 해제")


def oversight_dismiss(world, shop_id, staff, body):
    raise _not_ready("이상 없음")


def oversight_appeal_received(world, shop_id, staff, body):
    raise _not_ready("소명 접수")


def oversight_uphold(world, shop_id, staff, body):
    raise _not_ready("정지 유지")


def oversight_merchants(world, q, status, limit):
    return {"count": 0, "items": []}


def oversight_program(world):
    now = _now(world)
    return {"valid_until": world.valid_until, "chain_now": now, "ended": now > world.valid_until,
            "days_left": max(0, (world.valid_until - now) // 86400), "beneficiaries": 0, "outstanding": 0,
            "expired_total": 0, "local": world.settings.chain_mode == "local"}


def oversight_advance(world, staff):
    raise _not_ready("체인 시각 이동")


def oversight_burn(world, staff):
    raise _not_ready("미사용 잔액 소각")


def oversight_issuers(world):
    return {"items": [{"kid": world.issuer.kid, "name": world.issuer.name, "active": True, "controller": None,
                       "current_key": "0x" + world.issuer.thumbprint.hex(), "valid_credentials": 0, "registered_block": None}]}


def oversight_set_issuer_active(world, kid, active, staff, note):
    raise _not_ready("발급기관 정지·재개")


def oversight_budget(world):
    return {"as_of_block": int(world.chain.w3.eth.block_number), "chain_now": _now(world), "figures": [],
            "totals": {"granted": 0, "paid": 0, "settled": 0, "expired": 0, "outstanding": 0, "receivable": 0},
            "integrity": {"ok": True, "label": "장부 정합성", "checks": []},
            "counts": {"grants": 0, "rebinds": 0, "payments": 0, "settlements": 0, "burns": 0}}


def oversight_audit_exceptions(world):
    return {"since": {"at": world.store.started_at, "block": world.store.started_block},
            "counts": {"X1": 0, "X2": 0, "X3": 0, "X4": 0, "X5": 0}, "before_restart": 0, "items": []}


def oversight_audit_grants(world, filters):
    return {"items": []}


def oversight_audit_grant_detail(world, tx):
    raise codes.error("NOT_FOUND")


def oversight_audit_events(world, filters):
    return {"summary": {"tx_count": 0, "privacy_passed": 0, "from_block": 0, "to_block": int(world.chain.w3.eth.block_number)},
            "items": []}


def oversight_audit_actions(world, filters):
    role = (filters or {}).get("role")
    items = [a for a in world.store.actions if not role or a.get("role") == role]
    return {"since": {"at": world.store.started_at}, "items": items[::-1], "unrecorded": []}


def oversight_record_action(world, role, staff, action, target=None, note=None, tx=None):
    world.store.actions.append({"at": clock.wall(), "role": role, "staff": staff, "action": action,
                                "target": target, "note": note, "tx": tx})
