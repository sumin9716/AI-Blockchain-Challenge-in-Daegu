"""서구청 창구 — 발급 신청 대기열 · 승인/반려/분실 신고 접수 · 증명 받기(키 증명)/수령 확인 · 발급 대장 · 서명키.

시민 개인키는 받지 않는다. 시민은 공개키(JWK)와, 그 키로 서명한 짧은 키 소유 증명 JWT(openid4vci-proof+jwt)만 낸다(설계 6.1).
- 공개키만 받으면 남의 공개키로 신청할 수 있고, 세션만으로 받기를 허락하면 같은 주민을 고른 다른 사람이 증명 원문을 받아 가거나
  수령 확인으로 서버 사본을 지울 수 있다. 그래서 신청과 받기 모두 키 소유 증명을 요구하고, 수령 확인은 받기 응답의 1회용 토큰으로만 받는다.
- 받은 JWK 는 엄격히 검사하고 정규형으로만 저장·지문 계산·cnf.jwk 에 쓴다(strict_public_jwk). 개인키(d)가 들어 있으면
  아무 데도 저장하지 않고 로그에도 남기지 않은 채 BAD_KEY 로 거절한다.
- 되돌릴 수 없는 조치(예전 증명 멈추기, 지갑 키가 바뀌는 재발급)는 담당자의 본인 확인 체크 뒤에만 한다(결정 기록 D5).

모든 함수는 첫 인자로 world 를 받고 `with world.lock:` 안에서 일한다. 반환값은 API 응답 본문(dict) 그대로다(설계 5.3·5.5).
"""
from __future__ import annotations

import hmac
import re
import secrets
from typing import Optional

import jwt

from .. import sdjwt
from ..chain import to_bytes32
from . import clock, codes, public_demo, residents
from .common import note_ok as _note_ok
from .common import tx_view as _tx_view

PROOF_TYP = "openid4vci-proof+jwt"
OFFICE_NONCE_TTL = 300
OFFICE_NONCE_LIMIT = 5           # 구청 창구 세션당 대기 중 번호
DELIVERY_TTL = 24 * 3600         # 수령 확인이 없으면 서버 사본을 이만큼 뒤에 지운다
KINDS = ("new", "reissue")
REASONS = ("phone_lost", "phone_changed", "browser_reset", "expired", "key_rotated")
CATEGORIES = ("eligibility", "technical")
_B64U_32 = re.compile(r"^[A-Za-z0-9_-]{43}$")
_THUMB = re.compile(r"^0x[0-9a-fA-F]{64}$")


# 공용 ----------------------------------------------------------


def _st(world):
    world.store.sweep()
    public_demo.expire_stale_requests(world)   # 공개 시연에서만 — 오래된 대기 신청을 닫는다
    return world.store


def _mask(name: str) -> str:
    """'박서연 (데모)'·'박서연 (데모 007)' → '박*연'. 대장 화면에 이름 전체를 펼치지 않는다."""
    base = re.sub(r"\(데모[^)]*\)", "", name or "").strip()
    if len(base) <= 1:
        return base or "—"
    if len(base) == 2:
        return base[0] + "*"
    return base[0] + "*" * (len(base) - 2) + base[-1]


def strict_public_jwk(jwk) -> dict:
    """엄격한 P-256 공개키 검사(설계 6.1) → 정규형 {kty, crv, x, y}. 어긋나면 400 BAD_KEY.

    지금의 jwk_to_public_key 는 곡선 밖의 점에 ValueError, x 누락에 KeyError 를 던져 500 이 나고, b64u_decode 가 = 패딩과
    앞자리 0x00 을 받아 같은 공개키가 서로 다른 지문을 가졌다. 그래서 멤버·길이·인코딩·곡선을 모두 보고, 다시 만든 정규형과
    한 글자라도 다르면(마지막 글자의 남는 비트 등) 거절한다.
    """
    bad = "P-256 공개키 형식이 아니거나 개인키가 들어 있습니다(공개키만 보내야 합니다)."
    if not isinstance(jwk, dict):
        raise codes.error("BAD_KEY", bad)
    if "d" in jwk:   # 개인키를 실수로 보낸 경우 — 값은 어디에도 남기지 않는다
        raise codes.error("BAD_KEY", "개인키가 들어 있습니다. 공개키만 보내야 합니다.")
    if set(jwk) != {"kty", "crv", "x", "y"} or jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise codes.error("BAD_KEY", bad)
    for c in ("x", "y"):
        if not isinstance(jwk[c], str) or not _B64U_32.match(jwk[c]) or len(sdjwt.b64u_decode(jwk[c])) != 32:
            raise codes.error("BAD_KEY", bad)
    try:
        canon = sdjwt.public_jwk(sdjwt.jwk_to_public_key(jwk))
    except (sdjwt.VerificationError, ValueError, KeyError, TypeError):   # 곡선 밖의 점
        raise codes.error("BAD_KEY", bad) from None
    if canon != {"kty": "EC", "crv": "P-256", "x": jwk["x"], "y": jwk["y"]}:
        raise codes.error("BAD_KEY", bad)
    return canon


def thumbprint(jwk: dict) -> str:
    """RFC 7638 지문(16진). 시민 앱의 '지갑 확인 번호'는 이 값의 앞 8자리다."""
    return sdjwt.jwk_thumbprint(jwk).hex()


def _check_proof(world, proof_jwt, *, resident_id: str, purpose: str, request_id: Optional[str] = None,
                 expect_jwk: Optional[dict] = None, mismatch_code: str = "BAD_PROOF") -> dict:
    """키 소유 증명 JWT 를 확인하고 번호를 소비한다 → 헤더 jwk 의 정규형.

    순서: typ → 헤더 jwk 엄격 검사 → 기대한 키와 같은가(다르면 mismatch_code, 번호는 소비하지 않는다) → 서명·aud·iat
    → nonce 가 이 주민·이 용도(받기면 같은 신청)의 번호이고 만료 전인가 → 소비.
    """
    if not isinstance(proof_jwt, str) or not proof_jwt:
        raise codes.error("BAD_PROOF")
    try:
        header = jwt.get_unverified_header(proof_jwt)
    except jwt.PyJWTError:
        raise codes.error("BAD_PROOF") from None
    if header.get("typ") != PROOF_TYP or header.get("alg") != "ES256":
        raise codes.error("BAD_PROOF", "지갑 키 소유 확인 형식이 아닙니다.")
    jwk = strict_public_jwk(header.get("jwk"))
    if expect_jwk is not None and jwk != expect_jwk:
        raise codes.error(mismatch_code)
    try:
        payload = jwt.decode(proof_jwt, sdjwt.jwk_to_public_key(jwk), algorithms=["ES256"], audience=world.issuer_iss,
                             options={"require": ["aud", "nonce", "iat"]}, leeway=int(world.settings.kb_leeway_seconds))
        int(payload["iat"])
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise codes.error("BAD_PROOF") from None
    st = world.store
    nonce = payload.get("nonce")
    rec = st.office_nonces.get(nonce) if isinstance(nonce, str) else None
    if rec is None or rec["resident_id"] != resident_id or rec["purpose"] != purpose \
            or (purpose == "pickup" and rec.get("request_id") != request_id):
        raise codes.error("CHALLENGE_UNKNOWN")
    if clock.wall() > int(rec["expires_at"]):
        st.office_nonces.pop(nonce, None)
        raise codes.error("CHALLENGE_EXPIRED")
    if purpose == "pickup" and payload.get("request_id") != request_id:
        raise codes.error("BAD_PROOF", "다른 신청에 대한 키 소유 확인입니다.")
    st.office_nonces.pop(nonce, None)
    return jwk


def _req(world, request_id: str) -> dict:
    req = world.store.requests.get(str(request_id or ""))
    if req is None:
        raise codes.error("NOT_FOUND", "신청을 찾을 수 없습니다.")
    return req


def _own_req(world, resident_id: str, request_id: str) -> dict:
    req = world.store.requests.get(str(request_id or ""))
    if req is None or req["resident_id"] != resident_id:   # 남의 신청은 있는지조차 알려 주지 않는다
        raise codes.error("NOT_FOUND", "신청을 찾을 수 없습니다.")
    return req


def _revoked(world, idx: int) -> bool:
    return bool(world.chain.registry.functions.isRevoked(world.issuer.issuer_id, int(idx)).call())


def _subject_entries(world, subject: str) -> list:
    rows = [(idx, e) for idx, e in world.issuer.ledger.items() if e.get("subject") == subject]
    rows.sort(key=lambda r: (r[1].get("issued_at") or 0, r[0]))
    return rows


def _holder_in_use(world, holder_thumbprint: str, subject: str) -> bool:
    """이 보유자 키가 다른 가구의 유효 증명에 묶여 있는가(주소 하나에 가구 하나의 발급 쪽 대응)."""
    return any(e.get("holder_thumbprint") == holder_thumbprint and e.get("subject") != subject and not _revoked(world, idx)
               for idx, e in world.issuer.ledger.items())


def _reissue_info(world, req: dict) -> dict:
    """이전 증명의 지갑 키와 새 지갑 키 비교 · 지원금에 연결된 이전 증명(체인) · 옮겨질 금액.

    이전 증명이 있는데 그 키 지문을 모르면(서버 재시작 뒤) 다르다고 본다 — 본인 확인 없이 지원금이 옮겨지지 않게.
    """
    subject = req["subject"]
    own = req.get("status_idx")   # 이 신청으로 발급한 증명(처리된 신청) — 이 신청의 "이전 증명"이 아니다
    linked = world.linked_previous(subject)
    if linked and own is not None and int(linked["status_idx"]) == int(own):
        linked = None
    entries = [(i, e) for i, e in _subject_entries(world, subject) if own is None or int(i) != int(own)]
    prev_thumb = None
    has_previous = bool(linked) or bool(entries)
    if linked and linked["status_idx"] in world.issuer.ledger:
        prev_thumb = world.issuer.ledger[linked["status_idx"]].get("holder_thumbprint")
    elif entries:
        prev_thumb = entries[-1][1].get("holder_thumbprint")
    keys_differ = bool(has_previous and prev_thumb != req["holder_thumbprint"])
    return {"linked": linked, "has_previous": has_previous, "previous_holder_thumbprint": prev_thumb,
            "new_holder_thumbprint": req["holder_thumbprint"], "keys_differ": keys_differ,
            "move_amount": int(linked["balance"]) if linked else 0}


def _identity(identity_check, staff: str) -> Optional[dict]:
    """{method, detail} → 기록용 {method, detail, staff, at}. 방법이 비면 None."""
    if not isinstance(identity_check, dict):
        return None
    method = str(identity_check.get("method") or "").strip()
    if not method:
        return None
    return {"method": method[:20], "detail": str(identity_check.get("detail") or "").strip()[:200],
            "staff": staff, "at": clock.wall()}


def _record(world, staff: str, action: str, target: str, note: str = "", tx: Optional[dict] = None) -> None:
    from . import oversight

    oversight.record_action(world, "issuer", staff, action, target, note, tx)


# 시민 — 구청 창구 ------------------------------------------------


def _request_public(world, req: dict) -> dict:
    return {"request_id": req["request_id"], "kind": req["kind"], "status": req["status"], "created_at": req["created_at"],
            "decided_at": req["decided_at"], "public_reason": req["public_reason"], "report_lost": req["report_lost"],
            "credential_ready": req["status"] == "approved" and req["request_id"] in world.store.deliveries}


def office_me(world, resident_id: str) -> dict:
    """GET /api/citizen/office/me — 내 신청·지금 유효한 증명·대상자에게 알린 폐기 사유(내부 메모는 없다)."""
    with world.lock:
        st = _st(world)
        r = residents.get(resident_id)
        mine = sorted((q for q in st.requests.values() if q["resident_id"] == resident_id),
                      key=lambda q: q["created_at"], reverse=True)
        active = None
        idx = world.issuer.active.get(r["subject"])
        if idx is not None and not _revoked(world, idx):
            active = {"status_idx": int(idx), "issued_at": world.issuer.ledger.get(idx, {}).get("issued_at")}
        revocations = []
        for i, e in _subject_entries(world, r["subject"]):
            if e.get("revoked_at") is not None:
                revocations.append({"status_idx": int(i), "at": e["revoked_at"], "category": e.get("revoke_category"),
                                    "public_reason": e.get("public_reason")})
        revocations.sort(key=lambda x: x["at"], reverse=True)
        return {"resident": residents.public(resident_id), "requests": [_request_public(world, q) for q in mine],
                "active_credential": active, "revocations": revocations}


def office_challenge(world, resident_id: str, purpose: str, request_id: Optional[str] = None,
                     session: Optional[str] = None) -> dict:
    """POST /api/citizen/office/challenge — 키 소유 증명용 1회용 번호(300초, 창구 세션당 대기 5개).

    번호는 이 주민·이 용도(받기면 같은 신청)에 묶인다. 대기 한도는 `session`(구청 창구 세션 토큰 — 라우터가 넘긴다)
    단위로 센다. 모의 본인확인이라 누구나 같은 데모 주민을 고를 수 있으므로, 주민 단위로 세면 남이 한도를 채워
    진짜 신청자의 번호 받기를 막을 수 있다. `session` 없이 부르면(직접 호출) 주민 단위로 센다.
    """
    with world.lock:
        st = _st(world)
        residents.get(resident_id)
        if purpose not in ("request", "pickup"):
            raise codes.error("BAD_REQUEST", "purpose 는 request 또는 pickup 이어야 합니다.")
        if purpose == "pickup":
            _own_req(world, resident_id, request_id)
        else:
            request_id = None
        now = clock.wall()
        if session is not None:
            waiting = sum(1 for r in st.office_nonces.values() if r.get("session") == session)
        else:
            waiting = sum(1 for r in st.office_nonces.values() if r["resident_id"] == resident_id and r.get("session") is None)
        if waiting >= OFFICE_NONCE_LIMIT:
            raise codes.error("CHALLENGE_LIMIT")
        nonce = secrets.token_urlsafe(24)
        st.office_nonces[nonce] = {"resident_id": resident_id, "purpose": purpose, "request_id": request_id,
                                   "session": session, "expires_at": now + OFFICE_NONCE_TTL}
        return {"nonce": nonce, "aud": world.issuer_iss, "server_time": now, "expires_at": now + OFFICE_NONCE_TTL}


def create_request(world, resident_id: str, body: dict) -> dict:
    """POST /api/citizen/office/credential-requests — 발급(재발급) 신청. 신청 순간에는 아무것도 폐기하지 않는다(D5)."""
    with world.lock:
        st = _st(world)
        r = residents.get(resident_id)
        body = body or {}
        kind = body.get("kind")
        reason = body.get("reason")
        report_lost = body.get("report_lost", False)
        if kind not in KINDS or (reason is not None and reason not in REASONS) or not isinstance(report_lost, bool):
            raise codes.error("BAD_REQUEST", "신청 종류·사유 값이 올바르지 않습니다.")
        if kind == "new" and (reason is not None or report_lost):
            raise codes.error("BAD_REQUEST", "새 신청에는 재발급 사유를 넣지 않습니다.")
        if kind == "reissue" and reason is None:
            raise codes.error("BAD_REQUEST", "재발급 사유를 골라 주세요.")
        holder = strict_public_jwk(body.get("holder_jwk"))
        if any(q["resident_id"] == resident_id and q["status"] == "pending" for q in st.requests.values()):
            raise codes.error("REQUEST_PENDING")
        _check_proof(world, body.get("proof_jwt"), resident_id=resident_id, purpose="request", expect_jwk=holder)
        request_id = "REQ-" + secrets.token_hex(3).upper()
        while request_id in st.requests:
            request_id = "REQ-" + secrets.token_hex(3).upper()
        a = residents.assessment(resident_id)
        req = {
            "request_id": request_id, "resident_id": resident_id, "subject": r["subject"], "kind": kind, "reason": reason,
            "report_lost": bool(report_lost), "holder_jwk": holder, "holder_thumbprint": thumbprint(holder),
            "status": "pending", "assessment": {k: a[k] for k in ("eligible", "children", "reasons", "source")},
            "created_at": clock.wall(), "decided_at": None, "decided_by": None, "public_reason": None, "internal_note": None,
            "identity_check": None, "previous_stopped": None, "override_note": None, "status_idx": None,
            "revoked_previous": None,
        }
        st.requests[request_id] = req
        return {"request": {"request_id": request_id, "kind": kind, "status": "pending", "created_at": req["created_at"],
                            "holder_thumbprint": req["holder_thumbprint"]}}


def request_status(world, resident_id: str, request_id: str) -> dict:
    with world.lock:
        _st(world)
        req = _own_req(world, resident_id, request_id)
        return {"request_id": req["request_id"], "status": req["status"], "public_reason": req["public_reason"],
                "decided_at": req["decided_at"]}


def pickup(world, resident_id: str, request_id: str, proof_jwt: str) -> dict:
    """POST …/pickup — 승인된 증명 받기. 신청 때 등록한 보유자 키로 서명한 키 소유 증명이 있어야 한다."""
    with world.lock:
        st = _st(world)
        req = _own_req(world, resident_id, request_id)
        if req["status"] in ("pending", "rejected"):   # 반려는 office/me 의 신청 상태·사유로 알린다
            raise codes.error("NOT_READY")
        d = st.deliveries.get(request_id)
        if req["status"] == "delivered" or d is None:
            raise codes.error("ALREADY_PICKED_UP")
        # 같은 주민을 고른 다른 사람(다른 키)은 여기서 403 — 진짜 신청자의 번호는 소비되지 않는다
        _check_proof(world, proof_jwt, resident_id=resident_id, purpose="pickup", request_id=request_id,
                     expect_jwk=req["holder_jwk"], mismatch_code="NOT_REQUEST_HOLDER")
        d["ack_token"] = secrets.token_urlsafe(24)   # 받을 때마다 새 토큰 — 저장 실패 뒤 다시 받으면 앞의 토큰은 무효
        return {"credential": dict(d["credential"], sd_jwt=d["sd_jwt"]), "ack_token": d["ack_token"]}


def ack(world, resident_id: str, request_id: str, ack_token: str) -> dict:
    """POST …/ack — 지갑이 저장했음 → 서버 사본 삭제. 키 증명을 거친 받기 응답의 토큰으로만 받는다."""
    with world.lock:
        st = _st(world)
        req = _own_req(world, resident_id, request_id)
        d = st.deliveries.get(request_id)
        if d is None:
            raise codes.error("ALREADY_PICKED_UP")
        if not d.get("ack_token") or not isinstance(ack_token, str) or not hmac.compare_digest(d["ack_token"], ack_token):
            raise codes.error("NOT_REQUEST_HOLDER")
        del st.deliveries[request_id]
        req["status"] = "delivered"
        return {"ok": True, "deleted": True}


# 서구청 담당자 ----------------------------------------------------


def _request_item(world, req: dict) -> dict:
    r = residents.get(req["resident_id"])
    a = residents.assessment(req["resident_id"])
    history = _subject_entries(world, req["subject"])
    return {
        "request_id": req["request_id"], "kind": req["kind"], "reason": req["reason"], "report_lost": req["report_lost"],
        "status": req["status"], "created_at": req["created_at"], "decided_at": req["decided_at"],
        "resident": {"resident_id": r["resident_id"], "name": r["display_name"], "district": r["district"], "demo_identity": True,
                     "household": r["household"], "income_band": r["income_band"]},
        "assessment": {k: a[k] for k in ("eligible", "children", "reasons", "source")} | {"after_revoke": a["after_revoke"]},
        "holder_thumbprint": req["holder_thumbprint"],
        "flags": {"revocation_history": any(e.get("revoked_at") is not None or _revoked(world, i) for i, e in history),
                  "holder_key_in_use": _holder_in_use(world, req["holder_thumbprint"], req["subject"])},
    }


def list_requests(world, status: Optional[str] = None) -> dict:
    """GET /api/admin/issuer/requests?status= — pending · approved · rejected · delivered · done(처리됨) · 비우면 전체."""
    with world.lock:
        st = _st(world)
        rows = sorted(st.requests.values(), key=lambda q: q["created_at"], reverse=True)
        counts = {"pending": 0, "approved": 0, "rejected": 0}
        for q in rows:
            key = "approved" if q["status"] == "delivered" else q["status"]
            counts[key] = counts.get(key, 0) + 1
        if status == "done":
            rows = [q for q in rows if q["status"] != "pending"]
        elif status:
            rows = [q for q in rows if q["status"] == status]
        return {"items": [_request_item(world, q) for q in rows], "counts": counts}


def request_detail(world, request_id: str) -> dict:
    """GET /api/admin/issuer/requests/{id} — 가구 증명 이력 · 지원금에 연결된 증명(체인) · 재발급 정보. 주소는 내지 않는다."""
    with world.lock:
        _st(world)
        req = _req(world, request_id)
        info = _reissue_info(world, req)
        history = []
        for idx, e in _subject_entries(world, req["subject"]):
            history.append({"status_idx": int(idx), "issued_at": e.get("issued_at"), "revoked": _revoked(world, idx),
                            "revoked_at": e.get("revoked_at"), "revoke_category": e.get("revoke_category"),
                            "public_reason": e.get("public_reason"), "revoked_by": e.get("revoked_by"),
                            "approved_by": e.get("approved_by"), "source": e.get("source")})
        linked = info["linked"]
        item = _request_item(world, req)
        item.update(identity_check=req["identity_check"], previous_stopped=req["previous_stopped"],
                    override_note=req["override_note"], public_reason=req["public_reason"],
                    internal_note=req["internal_note"], decided_by=req["decided_by"], status_idx=req["status_idx"])
        reissue = None
        # 재발급 칸은 재발급 신청이거나, 아직 대기 중인 신규 신청에 이전 증명이 있을 때만 — 처리된 신규 신청은 방금 이 신청으로
        # 발급한 증명이 "이전 증명"으로 잡혀 재발급 안내가 잘못 붙는다(_reissue_info 가 그 증명을 빼지만, 칸 자체도 그리지 않는다)
        if req["kind"] == "reissue" or (req["status"] == "pending" and info["has_previous"]):
            # has_previous=False 인 재발급: 이 가구에 이전 증명이 없다 — 공개 시연 서버에서 카드를 다시 골라 새 가구 번호를 받은
            # 신청일 때 그렇다(옮길 지원금이 없고 분실 신고 접수도 NO_PREVIOUS). 콘솔이 담당자에게 알린다.
            reissue = {"has_previous": bool(info["has_previous"]),
                       "previous_holder_thumbprint": info["previous_holder_thumbprint"],
                       "new_holder_thumbprint": info["new_holder_thumbprint"], "keys_differ": info["keys_differ"],
                       "move_amount": int(linked["balance"]) if linked else 0}
        return {"request": item, "history": history,
                "linked_previous": None if not linked else {**linked, "source": "chain"},
                "reissue": reissue}


def approve(world, request_id: str, staff: str, identity_check: Optional[dict] = None,
            override_note: Optional[str] = None) -> dict:
    """POST …/approve — 발급 승인. 지원금에 연결된 이전 증명(체인에서 찾음)이 미폐기면 함께 폐기한다(D20)."""
    with world.lock:
        st = _st(world)
        req = _req(world, request_id)
        if req["status"] != "pending":
            raise codes.error("REQUEST_CLOSED")
        a = residents.assessment(req["resident_id"])
        action = "issuer.approve"
        if not a["eligible"]:
            if a["after_revoke"] and _note_ok(override_note):
                action = "issuer.approve_after_revoke"   # 판정과 다르게 승인 — 소명 자료를 확인한 담당자의 별도 조치
            else:
                raise codes.error("NOT_ELIGIBLE")
        if _holder_in_use(world, req["holder_thumbprint"], req["subject"]):
            raise codes.error("HOLDER_KEY_IN_USE")
        info = _reissue_info(world, req)
        checked = _identity(identity_check, staff)
        if info["keys_differ"] and checked is None and req["identity_check"] is None:
            # 지갑 키가 바뀌면 승인이 남은 지원금을 새 지갑으로 옮긴다 — 모의 본인확인만으로는 하지 않는다
            raise codes.error("IDENTITY_CHECK_REQUIRED")

        revoked_previous = None
        linked = info["linked"]
        if linked:
            if linked["revoked"]:
                revoked_previous = {"status_idx": linked["status_idx"], "already_revoked": True}
            else:
                done = world.revoke_index(linked["status_idx"], category="technical",
                                          public_reason="재발급으로 예전 증명을 멈췄습니다.", staff=staff)
                revoked_previous = {"status_idx": linked["status_idx"], "tx": _tx_view(done["tx"])}
        out = world.issue_credential(subject=req["subject"], claims=residents.claims(req["resident_id"]),
                                     holder_jwk=req["holder_jwk"],
                                     meta={"resident_id": req["resident_id"], "request_id": request_id,
                                           "approved_by": staff, "source": "app"})
        # 발급 함수는 대장의 유효 증명도 멈춘다 — 체인에 연결된 증명과 다르면(지급 뒤 다시 받은 증명 등) 둘 다 알리고 기록한다
        also = [{"status_idx": r["status_idx"], "tx": _tx_view(r["tx"])} for r in out.get("revoked_all", [])
                if not revoked_previous or r["status_idx"] != revoked_previous["status_idx"]]
        if revoked_previous is None and also:
            revoked_previous = also.pop(0)
        cred = out["cred"]
        now = clock.wall()
        st.deliveries[request_id] = {
            "sd_jwt": cred["sd_jwt"], "expires_at": now + DELIVERY_TTL, "ack_token": None,
            "credential": {"status_idx": cred["status_idx"], "issuer_name": cred["issuer_name"], "issuer_kid": cred["issuer_kid"],
                           "vct": cred["vct"], "issued_at": cred["issued_at"], "expires_at": cred["expires_at"]},
        }
        req.update(status="approved", decided_at=now, decided_by=staff, status_idx=cred["status_idx"],
                   revoked_previous=revoked_previous, override_note=override_note if action != "issuer.approve" else None)
        if checked is not None:
            req["identity_check"] = checked
        tx = (revoked_previous or {}).get("tx")
        _record(world, staff, action, request_id,
                override_note.strip() if action != "issuer.approve" else f"증명 #{cred['status_idx']}", tx)
        for r in also:   # 함께 멈춘 증명마다 조치 기록 — 감사 "담당자 기록 없음"에 잘못 뜨지 않게
            _record(world, staff, "issuer.revoke", f"#{r['status_idx']}", f"재발급 {request_id} 승인 — 같은 가구의 예전 증명", r["tx"])
        result = {"request_id": request_id, "status": "approved", "status_idx": cred["status_idx"],
                  "revoked_previous": revoked_previous}
        if also:
            result["revoked_also"] = also
        return result


def reject(world, request_id: str, staff: str, public_reason: str, internal_note: Optional[str] = None) -> dict:
    with world.lock:
        _st(world)
        req = _req(world, request_id)
        if not _note_ok(public_reason):
            raise codes.error("NOTE_REQUIRED")
        if req["status"] != "pending":
            raise codes.error("REQUEST_CLOSED")
        req.update(status="rejected", decided_at=clock.wall(), decided_by=staff, public_reason=public_reason.strip(),
                   internal_note=(internal_note or "").strip() or None)
        _record(world, staff, "issuer.reject", request_id, public_reason.strip())
        return {"request_id": request_id, "status": "rejected"}


def stop_previous(world, request_id: str, staff: str, identity_check: Optional[dict] = None,
                  public_reason: Optional[str] = None, internal_note: Optional[str] = None) -> dict:
    """POST …/stop-previous — 분실 신고 접수: 본인 확인 뒤 예전 증명을 바로 멈춘다(재발급 승인 전에도 된다).

    이 뒤에 신청을 반려해도 예전 증명은 폐기된 채로 남고, 원래 주인은 office/me 의 revocations 로 사유를 본다.
    """
    with world.lock:
        _st(world)
        req = _req(world, request_id)
        if req["kind"] != "reissue" or not req["report_lost"]:
            raise codes.error("NO_PREVIOUS", "분실 신고가 있는 재발급 신청만 예전 증명을 멈출 수 있습니다.")
        if req["status"] != "pending":
            raise codes.error("REQUEST_CLOSED")
        checked = _identity(identity_check, staff)
        if checked is None:
            raise codes.error("IDENTITY_CHECK_REQUIRED")
        candidates = []
        linked = world.linked_previous(req["subject"])
        if linked and not linked["revoked"]:
            candidates.append(linked["status_idx"])
        active = world.issuer.active.get(req["subject"])
        if active is not None and int(active) not in candidates and not _revoked(world, active):
            candidates.append(int(active))
        if not candidates:
            raise codes.error("NO_PREVIOUS")
        reason = (public_reason or "").strip() or "분실 신고로 예전 폰의 증명을 멈췄습니다."
        last = None
        for idx in candidates:
            last = world.revoke_index(idx, category="technical", public_reason=reason,
                                      note=(internal_note or "").strip() or None, staff=staff)
            _record(world, staff, "issuer.stop_previous", f"증명 #{idx}", reason, last["tx"])
        now = clock.wall()
        req["identity_check"] = checked
        req["previous_stopped"] = {"status_idx": candidates[0], "tx": last["tx"]["hash"], "at": now}
        return {"status_idx": candidates[0], "tx": _tx_view(last["tx"])}


def _ledger_item(world, idx: int, e: dict) -> dict:
    revoked = _revoked(world, idx)
    if e.get("resident_id"):
        name = residents.get(e["resident_id"])["display_name"]
    else:
        from ..world import DEMO_CLAIMS

        name = DEMO_CLAIMS["guardian_name"]
    return {"status_idx": int(idx), "issued_at": e.get("issued_at"), "resident_id": e.get("resident_id"),
            "name_masked": _mask(name), "period": e.get("period"), "status": "revoked" if revoked else "valid",
            "key_thumbprint": e.get("key_thumbprint"), "holder_thumbprint": e.get("holder_thumbprint"),
            "source": e.get("source") or "demo", "approved_by": e.get("approved_by"), "revoked_at": e.get("revoked_at"),
            "revoke_category": e.get("revoke_category"), "public_reason": e.get("public_reason")}


def ledger(world, status: Optional[str] = None, q: Optional[str] = None) -> dict:
    """GET /api/admin/issuer/ledger?status=valid|revoked&q= — 상태는 볼 때마다 체인 isRevoked 로 확인한다."""
    with world.lock:
        _st(world)
        rows = [_ledger_item(world, idx, e) for idx, e in world.issuer.ledger.items()]
        rows.sort(key=lambda r: (r["issued_at"] or 0, r["status_idx"]), reverse=True)
        counts = {"valid": sum(1 for r in rows if r["status"] == "valid"), "revoked": sum(1 for r in rows if r["status"] == "revoked")}
        if status in ("valid", "revoked"):
            rows = [r for r in rows if r["status"] == status]
        text = (q or "").strip()
        if text:
            rows = [r for r in rows if text == str(r["status_idx"]) or text.upper() == (r["resident_id"] or "").upper()]
        return {"items": rows, "counts": counts}


def revoke(world, idx: int, staff: str, category: str, public_reason: str, internal_note: Optional[str] = None,
           unlisted: bool = False) -> dict:
    """POST /api/admin/issuer/ledger/{idx}/revoke. 대장에 없는 번호는 unlisted=True(재시작 뒤)일 때만, 분류는 technical 로만."""
    with world.lock:
        _st(world)
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            raise codes.error("BAD_REQUEST", "증명 번호가 올바르지 않습니다.") from None
        if not 0 <= idx < 2**256:
            raise codes.error("BAD_REQUEST", "증명 번호가 올바르지 않습니다.")
        if category not in CATEGORIES:
            raise codes.error("BAD_REQUEST", "폐기 분류는 eligibility 또는 technical 입니다.")
        if not _note_ok(public_reason):
            raise codes.error("NOTE_REQUIRED")
        if idx not in world.issuer.ledger:
            if not unlisted:
                raise codes.error("NO_LEDGER_ENTRY", "발급 대장에 없는 증명 번호입니다.")
            category = "technical"
        done = world.revoke_index(idx, category=category, public_reason=public_reason.strip(),
                                  note=(internal_note or "").strip() or None, staff=staff)
        label = "자격 사유" if category == "eligibility" else "기술적 사유"
        _record(world, staff, "issuer.revoke", f"증명 #{idx}", f"{label} · {public_reason.strip()}", done["tx"])
        return {"status_idx": idx, "tx": _tx_view(done["tx"]), "assessment_changed": done["assessment_changed"]}


def _valid_with_key(world, key_thumbprint: str) -> int:
    return sum(1 for idx, e in world.issuer.ledger.items()
               if (e.get("key_thumbprint") or "").lower() == key_thumbprint.lower() and not _revoked(world, idx))


def keys(world) -> dict:
    """GET /api/admin/issuer/keys — 키마다 체인 신뢰 여부와 그 키로 발급한 유효 증명 수."""
    with world.lock:
        reg = world.chain.registry.functions
        current = "0x" + world.issuer.thumbprint.hex()
        items = []
        for t in world.issuer.keys:
            thumb = "0x" + t
            items.append({"thumbprint": thumb, "current": thumb == current,
                          "trusted_onchain": bool(reg.isTrustedKey(world.issuer.issuer_id, bytes.fromhex(t)).call()),
                          "valid_credentials": _valid_with_key(world, thumb)})
        items.sort(key=lambda k: (not k["current"], k["thumbprint"]))
        return {"current": current, "items": items}


def rotate(world, staff: str, compromised: bool = False, note: Optional[str] = None, confirm_public: bool = False) -> dict:
    """POST /api/admin/issuer/keys/rotate — 정기 교체는 이전 키 증명을 유지, 유출 대응은 그 증명과 지원금 사용을 바로 멈춘다.

    공개 시연: 유출 대응 교체는 모든 방문자의 증명을 멈추므로 confirm_public 이 있어야 하고, 정해 둔 시간 뒤 세계가 처음
    상태로 돌아간다(public_demo.note_disrupted).
    """
    with world.lock:
        _st(world)
        if compromised:
            public_demo.require_confirm(world, confirm_public)
        old = "0x" + world.issuer.thumbprint.hex()
        affected = _valid_with_key(world, old) if compromised else 0
        out = world.rotate_issuer_key(bool(compromised), timeline=False)   # 새 흐름은 /demo 타임라인에 쓰지 않는다
        if compromised:
            public_demo.note_disrupted(world, "유출 대응 키 교체")
        _record(world, staff, "issuer.rotate_key", out["new"],
                (note or "").strip() or ("유출 대응 교체" if compromised else "정기 교체"), out["tx"])
        return {"old": out["old"], "new": out["new"], "old_retired": out["old_retired"], "affected_credentials": affected,
                "tx": _tx_view(out["tx"])}


def retire(world, staff: str, thumbprint: str, note: Optional[str] = None, confirm_public: bool = False) -> dict:
    """POST /api/admin/issuer/keys/{thumbprint}/retire — 유출된 과거 키 폐기(공개 시연은 rotate 의 유출 대응과 같다)."""
    with world.lock:
        _st(world)
        if not isinstance(thumbprint, str) or not _THUMB.match(thumbprint):
            raise codes.error("BAD_REQUEST", "키 지문 형식이 올바르지 않습니다.")
        public_demo.require_confirm(world, confirm_public)
        affected = _valid_with_key(world, thumbprint)
        out = world.retire_issuer_key(thumbprint)
        public_demo.note_disrupted(world, "과거 키 폐기")
        _record(world, staff, "issuer.retire_key", out["retired"], (note or "").strip() or "과거 키 폐기", out["tx"])
        return {"retired": out["retired"], "affected_credentials": affected, "tx": _tx_view(out["tx"])}


def credential_status(world, kid: str, idx) -> dict:
    """GET /api/citizen/credential-status?kid=&idx= — 내 증명의 체인 상태(공개 정보). kid 는 'daegu-seogu' 또는 '…#키 지문 앞자리'."""
    with world.lock:
        issuer, _, key_part = str(kid or "").partition("#")
        if issuer != world.issuer.kid:
            raise codes.error("UNKNOWN_ISSUER", "알 수 없는 발급기관입니다.")
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            raise codes.error("BAD_REQUEST", "증명 번호가 올바르지 않습니다.") from None
        if not 0 <= idx < 2**256:
            raise codes.error("BAD_REQUEST", "증명 번호가 올바르지 않습니다.")
        reg = world.chain.registry.functions
        iid = to_bytes32(issuer)
        jwk = world.issuer.public_key_for(kid if key_part else issuer)
        trusted = bool(jwk is not None and reg.isTrustedKey(iid, sdjwt.jwk_thumbprint(jwk)).call())
        return {"revoked": bool(reg.isRevoked(iid, idx).call()), "issuer_active": bool(reg.isActiveIssuer(iid).call()),
                "key_trusted": trusted, "block": int(world.chain.w3.eth.block_number)}

