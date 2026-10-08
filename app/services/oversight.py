"""감독 — 부정 의심 검토(검토 상태·결제 기록·결정 기록) · 사업 종료 · 발급기관 정지/재개 · 예산 숫자 · 감사 · 관리 조치 기록.

원칙(설계 2.3–2.5)
- 정지 권고는 업종 안의 규칙 점수가 정하고, 이상치 순위는 참고다. 정지는 담당자가 이 로그인에서 결제 기록을 30분 안에 연 뒤에만,
  확인한 항목을 하나 이상 골라야 할 수 있다(결정 기록 D19). 화면 어디에도 "AI 판정"이라는 말을 쓰지 않는다.
- 해제해도 정지 근거(결정 기록)는 지워지지 않는다. 불리한 결정에는 가맹점에 보일 사유를 따로 적는다.
- 감사의 일은 예외를 찾는 것이다. 컨트랙트는 은행 계정 혼자 grant·rebind 를 할 수 있으므로(B1), 체인의 지급·재연결을 발급대장과
  지원 신청 기록에 대조해 서버 절차를 거치지 않은 것을 찾는다(X1–X5). 서버 시작 블록보다 앞선 건은 "재시작 전"으로 따로 센다.
- 관리 조치 기록(AuditAction)에는 개인정보를 넣지 않는다. 담당자 이름은 로그인 때 스스로 적은 값이다.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Optional

from .. import evidence
from ..chain import to_bytes32
from ..world import OUTSIDE_MERCHANT, MerchantDirectory
from . import clock, codes, public_demo
from .common import KST
from .common import directory as _directory
from .common import note_ok as _note_ok
from .common import tx_view as _tx_view
VIEW_WINDOW = 30 * 60           # 결제 기록 열람이 정지의 근거로 유효한 시간
AGED_DAYS = 30
CHECK_ITEMS = ("payments", "hours", "limit_share", "repeat_gap")
METHOD = "규칙 점수 + 이상치 순위"   # 설계 O4 문구 — 계산 방식(업종 안의 강건 z점수 · IsolationForest)은 /demo 와 문서에서 설명한다
EVALUATION_NOTE = "합성 데이터로만 평가 — 실제 성능 아님"
UNRECORDED = "담당자 기록 없음(재시작 전 또는 서버 밖 조치)"
EXCEPTION_LABELS = {
    "X1": "발급대장에 없는 근거 증명으로 지급·재연결",
    "X2": "지원 신청 기록이 없는 지급·재연결",
    "X3": "이전 증명이 폐기되기 전에 한 재연결",
    "X4": "신청 기록의 서명 재검증 실패",
    "X5": "발급대장의 지갑 키와 신청 서명 키가 다름",
}
SOURCE_KO = {"simulated": "모의", "onchain": "체인", "real": "실데이터"}


def _short(address: Optional[str]) -> Optional[str]:
    return None if not address else f"{address[:6]}…{address[-4:]}"


def _ymd(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), KST).strftime("%Y%m%d")


# 관리 조치 기록 ---------------------------------------------------


def record_action(world, role: str, staff: str, action: str, target, note: str = "", tx=None) -> dict:
    """모든 관리 조치를 남긴다(감사 A3). tx 는 트랜잭션 dict 나 해시. 개인정보를 넣지 않는다."""
    with world.lock:
        row = {"at": clock.wall(), "role": role, "staff": staff, "action": action,
               "target": None if target is None else str(target), "note": (note or "").strip(),
               "tx": tx.get("hash") if isinstance(tx, dict) else tx}
        world.store.actions.append(row)
        return row


# 처리할 일 -------------------------------------------------------


def todo(world, role: str) -> list:
    """역할별 첫 화면의 "처리할 일"(설계 5.5). 키는 화면의 바로가기·data-testid(todo-<키>)에 쓴다."""
    with world.lock:
        st = world.store
        if role == "issuer":
            public_demo.expire_stale_requests(world)
            pending = [q for q in st.requests.values() if q["status"] == "pending"]
            return [{"key": "issuer.requests", "label": "발급 신청", "count": sum(1 for q in pending if not q["report_lost"])},
                    {"key": "issuer.lost", "label": "분실 신고", "count": sum(1 for q in pending if q["report_lost"])}]
        if role == "operator":
            rows = (world.monitor_report or {}).get("rows", [])
            undecided = sum(1 for r in rows if r["level"] == "정지 권고"
                            and (st.cases.get(r["shop_id"]) or {}).get("status", "open") == "open")
            waiting = sum(1 for c in st.cases.values() if c["status"] == "suspended_waiting" and not c.get("appeal_at"))
            return [{"key": "operator.review", "label": "정지 권고 미결정", "count": undecided},
                    {"key": "operator.appeals", "label": "소명 접수 대기", "count": waiting},
                    {"key": "operator.applications", "label": "지원 신청 보류", "count": _held_count(world)},
                    {"key": "operator.settlement", "label": "30일 넘은 정산 대기", "count": _aged(world)["merchants"]}]
        if role == "city":
            inactive = 0 if world.chain.registry.functions.isActiveIssuer(world.issuer.issuer_id).call() else 1
            budget = int(world.settings.program_budget or 0)
            granted = sum(g["amount"] for g in world.index.grant_events() if g["event"] == "Granted")
            return [{"key": "city.issuers", "label": "정지 중인 발급기관", "count": inactive},
                    {"key": "city.budget", "label": "예산 소진 90% 이상", "count": 1 if budget and granted >= 0.9 * budget else 0},
                    {"key": "city.aged", "label": "30일 넘은 정산 대기 가맹점", "count": _aged(world)["merchants"]}]
        if role == "auditor":
            return [{"key": "audit.exceptions", "label": "확인할 예외", "count": sum(audit_exceptions(world)["counts"].values())}]
        return []


def _held_count(world) -> int:
    """보류(PREVIOUS_NOT_REVOKED)된 지원 신청 중 같은 주소가 그 뒤에 지급·재연결로 풀리지 않은 것."""
    apps = world.store.applications
    n = 0
    for i, a in enumerate(apps):
        if a["result"] == "held" and not any(b["address"] == a["address"] and b["result"] in ("granted", "rebound")
                                             for b in apps[i + 1:]):
            n += 1
    return n


# 부정 의심 검토 ---------------------------------------------------


def _merchant(world, shop_id: str, status: int = 400) -> dict:
    m = _directory(world).get(str(shop_id or ""))
    if m is None:
        raise codes.error("NO_MERCHANT", "검토 대상 가맹점이 아닙니다(서구 화이트리스트·시연 중 등록 가맹점만).", status)
    return m


def _active(world, shop_id: str) -> bool:
    return bool(world.chain.voucher.functions.merchants(MerchantDirectory.address(shop_id)).call()[0])


def _case_no(world) -> str:
    today = _ymd(clock.wall())
    seen = {c["case_no"] for c in world.store.cases.values()} | {d["case_no"] for d in world.store.decisions}
    n = 1 + sum(1 for no in seen if no and no.startswith(f"검토-{today}-"))
    return f"검토-{today}-{n:04d}"


def _case(world, shop_id: str, *, fresh: bool = False) -> dict:
    """가맹점마다 열린 사건 하나. fresh=True 면 끝난 사건(이상 없음·해제) 대신 새 사건을 연다(다시 걸렸거나 다시 정지)."""
    st = world.store
    c = st.cases.get(shop_id)
    if c is None or (fresh and c["status"] in ("dismissed", "restored")):
        c = {"case_no": _case_no(world), "shop_id": shop_id, "status": "open", "opened_at": clock.wall(),
             "public_reason": None, "appeal_at": None, "suspended_at": None}
        st.cases[shop_id] = c
    return c


def _case_view(c: Optional[dict]) -> Optional[dict]:
    return None if not c else {"case_no": c["case_no"], "status": c["status"]}


def _report_row(world, shop_id: str) -> Optional[dict]:
    return next((r for r in (world.monitor_report or {}).get("rows", []) if r["shop_id"] == shop_id), None)


def _category_medians(rows: list) -> dict:
    """업종 → 특징 → 중앙값(점수를 매긴 가맹점 기준)."""
    by_type: dict = defaultdict(lambda: defaultdict(list))
    for r in rows:
        for k, v in (r.get("features") or {}).items():
            if isinstance(v, (int, float)):
                by_type[r.get("type", "기타")][k].append(v)
    return {t: {k: round(statistics.median(vs), 3) for k, vs in f.items()} for t, f in by_type.items()}


def _queue_item(world, r: dict, medians: dict) -> dict:
    med = medians.get(r.get("type", "기타"), {})
    return {"shop_id": r["shop_id"], "name": r.get("name"), "type": r.get("type"), "level": r["level"],
            "reasons": [{"rule": x["label"], "feature": x["feature"], "value": x["value"],
                         "category_median": med.get(x["feature"])} for x in r.get("reasons", [])],
            "case": _case_view(world.store.cases.get(r["shop_id"])), "simulated": bool(r.get("simulated"))}


def _queue_view(world, registered: Optional[int] = None) -> dict:
    rep = world.monitor_report
    if not rep:
        return {"scanned_at": None, "queue": []}
    rows = [r for r in rep["rows"] if r["level"] in ("정지 권고", "확인 필요")]
    medians = _category_medians(rep["rows"])
    out = {"scanned_at": rep.get("scanned_at"), "source": rep.get("source"), "method": METHOD,
           "evaluation_note": EVALUATION_NOTE if rep.get("source") == "simulated" else "실데이터 — 정답지가 없어 평가하지 않았습니다",
           "counts": {"정지 권고": rep["counts"].get("정지 권고", 0), "확인 필요": rep["counts"].get("확인 필요", 0)},
           "queue": [_queue_item(world, r, medians) for r in rows]}
    if registered is not None:
        out["registered"] = registered
    return out


def scan(world, staff: str) -> dict:
    """POST /api/admin/operator/fraud/scan — 모의 가맹점 120곳의 한 달치 모의 거래와 실제 결제를 함께 분석한다(시연).

    걸러 낸 가맹점마다 검토 사건을 연다. 체인에 아무것도 정지하지 않는다 — 정지는 담당자가 결제 기록을 본 뒤에 한다.

    world.lock 은 짧게만 잡는다: 모의 거래 생성·Isolation Forest 계산은 잠금 밖에서, 모의 가맹점 등록은 10곳씩 나눠서
    (World.monitor_prepare · monitor_run). 공개 시연 서버(0.1 CPU)에서 첫 분석이 수십 초 걸려도 다른 방문자는 멈추지 않는다.
    """
    registered = world.monitor_prepare()
    with world.lock:
        if not world.sim:   # 준비와 이 사이에 세계가 초기화됐다
            raise codes.error("SCAN_STALE")
        job = world.monitor_job()
    report = world.monitor_run(job)
    with world.lock:
        rep = world.monitor_finish(job, report, timeline=False)
        for r in rep["rows"]:
            if r["level"] in ("정지 권고", "확인 필요"):
                _case(world, r["shop_id"], fresh=True)
        out = _queue_view(world, registered)
        record_action(world, "operator", staff, "operator.scan", "지난 30일 결제",
                      f"정지 권고 {out['counts']['정지 권고']} · 확인 필요 {out['counts']['확인 필요']}")
        return out


def queue(world) -> dict:
    """GET /api/admin/operator/fraud/queue — 마지막 분석 결과(다시 분석하지 않는다)."""
    with world.lock:
        return _queue_view(world)


def _payments_for(world, shop_ids: Optional[set], since: int) -> list:
    """모의(또는 실데이터) 거래 + 체인 결제(색인) — 가맹점 집합으로 거른다. fraud.Payment 모양."""
    from ..fraud import Payment

    out = []
    if world.sim:
        out += [p for p in world.sim["payments"] if (shop_ids is None or p.shop_id in shop_ids) and p.ts >= since]
    for p in world.index.payments():
        sid = p["shop_id"] or p["merchant"]
        if (shop_ids is None or sid in shop_ids) and p["at"] >= since:
            out.append(Payment(tx=p["tx"], beneficiary=p["beneficiary"] or "?", shop_id=sid, amount=p["amount"],
                               ts=p["at"], source="onchain"))
    return out


def _summary(payments: list, limit: int) -> dict:
    hours = [0] * 24
    for p in payments:
        hours[datetime.fromtimestamp(p.ts, KST).hour] += 1
    gaps = []
    by_payer: dict = defaultdict(list)
    for p in sorted(payments, key=lambda p: p.ts):
        by_payer[p.beneficiary].append(p)
    for seq in by_payer.values():
        for a, b in zip(seq, seq[1:]):
            if a.amount >= limit:
                gaps.append(b.ts - a.ts)
    n = len(payments)
    return {"hours": hours, "limit_share": round(sum(1 for p in payments if p.amount >= limit) / n, 3) if n else 0.0,
            "repeat_gap_median_s": int(statistics.median(gaps)) if gaps else None,
            "payments_per_payer": round(n / len(by_payer), 2) if by_payer else 0.0, "payers": len(by_payer)}


def merchant_payments(world, shop_id: str, days: int = 30, viewer: Optional[str] = None) -> dict:
    """GET …/merchants/{shop_id}/payments?days=30 — 결제 기록 탭. 열람을 (관리자 세션, 가맹점)마다 기록한다(정지의 전제)."""
    with world.lock:
        m = _merchant(world, shop_id, 404)
        days = max(1, min(int(days or 30), 90))
        end = max(world.now(), int((world.sim or {}).get("window_end") or 0))
        since = end - days * 86400
        limit = world.settings.max_per_payment
        children = {**((world.sim or {}).get("children") or {}), **world.operator.children}
        mine = sorted(_payments_for(world, {shop_id}, since), key=lambda p: p.ts, reverse=True)
        peers = {sid for sid, x in _directory(world).items() if x["type"] == m["type"] and sid != shop_id}
        peer_rows: dict = defaultdict(list)
        for p in _payments_for(world, peers, since):
            peer_rows[p.shop_id].append(p)
        peer_summaries = [_summary(ps, limit) for ps in peer_rows.values() if len(ps) >= 3]

        def med(key):
            vals = [s[key] for s in peer_summaries if s[key] is not None]
            return round(statistics.median(vals), 3) if vals else None

        if viewer is not None:
            world.store.payment_views[(viewer, shop_id)] = clock.wall()
        from .payments import shop_view

        return {"shop": shop_view(m),
                "items": [{"at": p.ts, "amount": p.amount, "payer": _short(p.beneficiary),
                           "payer_children": children.get(p.beneficiary), "source": SOURCE_KO.get(p.source, p.source)}
                          for p in mine[:500]],
                "summary": _summary(mine, limit),
                "category_median": {"limit_share": med("limit_share"), "repeat_gap_median_s": med("repeat_gap_median_s"),
                                    "payments_per_payer": med("payments_per_payer")}}


def _decision(world, c: dict, action: str, staff: str, note: str, *, tx=None, checked=None, level_seen=None,
              viewed_at=None, public_reason=None) -> dict:
    row = _report_row(world, c["shop_id"])
    d = {"case_no": c["case_no"], "shop_id": c["shop_id"], "action": action, "level_seen": level_seen,
         "reasons": [x["label"] for x in (row or {}).get("reasons", [])], "checked": list(checked or []),
         "viewed_payments_at": viewed_at, "public_reason": public_reason, "note": note.strip(), "staff": staff,
         "at": clock.wall(), "tx": tx.get("hash") if isinstance(tx, dict) else tx}
    world.store.decisions.append(d)
    return d


def _decision_view(d: dict) -> dict:
    return {"action": d["action"], "staff": d["staff"], "at": d["at"], "case_no": d["case_no"]}


def suspend(world, shop_id: str, staff: str, viewer: Optional[str], body: dict) -> dict:
    """POST …/merchants/{shop_id}/suspend — 이용 정지. 결제 기록을 이 로그인에서 30분 안에 연 뒤에만.

    공개 시연: 방문자가 결제하는 가게(모의 가맹점이 아닌 곳)는 confirm_public 이 있어야 하고, 정지는 모두
    restore_minutes 뒤 자동 해제된다(public_demo.schedule_restore).
    """
    with world.lock:
        body = body or {}
        m = _merchant(world, shop_id)
        if m.get("demo"):
            raise codes.error("NO_MERCHANT", "화이트리스트 밖 업소는 정지할 대상이 아닙니다.")
        if not m.get("simulated"):
            public_demo.require_confirm(world, bool(body.get("confirm_public")))
        note, public_reason = body.get("note"), body.get("public_reason")
        if not _note_ok(note) or not _note_ok(public_reason):
            raise codes.error("NOTE_REQUIRED")
        checked = body.get("checked") or []
        if not isinstance(checked, list) or not checked or any(c not in CHECK_ITEMS for c in checked):
            raise codes.error("CHECK_REQUIRED")
        if world.settings.chain_mode != "local" and not (m.get("simulated") or m.get("real")):
            # 공개 체인에 실존 가게의 의심 표시가 영구히 남는다 — 테스트넷에서는 모의·실데이터 가맹점만 정지한다(D30)
            raise codes.error("REAL_MERCHANT_PROTECTED")
        if not _active(world, shop_id):
            raise codes.error("ALREADY_SUSPENDED", "이미 이용이 정지된 가맹점입니다.")
        viewed = world.store.payment_views.get((viewer, shop_id)) if viewer is not None else None
        if viewed is None or clock.wall() - viewed > VIEW_WINDOW:
            raise codes.error("REVIEW_RECORDS_FIRST")
        out = world.set_merchant_suspended(shop_id, True, note.strip(), staff, timeline=False)
        c = _case(world, shop_id, fresh=True)
        c.update(status="suspended_waiting", public_reason=public_reason.strip(), suspended_at=clock.wall(), appeal_at=None)
        d = _decision(world, c, "suspend", staff, note, tx=out["tx"], checked=checked, level_seen=body.get("level_seen"),
                      viewed_at=viewed, public_reason=public_reason.strip())
        record_action(world, "operator", staff, "operator.suspend", shop_id, note.strip(), out["tx"])
        public_demo.schedule_restore(world, "merchant", shop_id)
        return {"shop_id": shop_id, "suspended": True, "case": _case_view(c), "tx": _tx_view(out["tx"]),
                "decision": _decision_view(d)}


def restore(world, shop_id: str, staff: str, body: dict) -> dict:
    """POST …/restore — 정지 해제(체인 기록). 정지 근거(결정 기록)는 그대로 남는다."""
    with world.lock:
        body = body or {}
        _merchant(world, shop_id)
        note = body.get("note")
        if not _note_ok(note):
            raise codes.error("NOTE_REQUIRED")
        if _active(world, shop_id):
            raise codes.error("NOT_SUSPENDED", "정지된 가맹점이 아닙니다.")
        out = world.set_merchant_suspended(shop_id, False, note.strip(), staff, timeline=False)
        public_demo.cancel_restore(world, "merchant", shop_id)
        c = _case(world, shop_id)
        c.update(status="restored")
        d = _decision(world, c, "restore", staff, note, tx=out["tx"])
        record_action(world, "operator", staff, "operator.restore", shop_id, note.strip(), out["tx"])
        return {"shop_id": shop_id, "suspended": False, "case": _case_view(c), "tx": _tx_view(out["tx"]),
                "decision": _decision_view(d)}


def dismiss(world, shop_id: str, staff: str, body: dict) -> dict:
    """POST …/dismiss — 이상 없음(체인 기록 없음)."""
    with world.lock:
        body = body or {}
        _merchant(world, shop_id)
        note = body.get("note")
        if not _note_ok(note):
            raise codes.error("NOTE_REQUIRED")
        if not _active(world, shop_id):
            raise codes.error("ALREADY_SUSPENDED", "정지 중인 가맹점은 해제나 정지 유지로 결정해 주세요.")
        c = _case(world, shop_id)
        c.update(status="dismissed")
        d = _decision(world, c, "dismiss", staff, note)
        record_action(world, "operator", staff, "operator.dismiss", shop_id, note.strip())
        return {"shop_id": shop_id, "case": _case_view(c), "decision": _decision_view(d)}


def appeal_received(world, shop_id: str, staff: str, body: dict) -> dict:
    """POST …/appeal-received — 소명 접수(체인 기록 없음). 정지·소명 대기 사건만."""
    with world.lock:
        body = body or {}
        _merchant(world, shop_id)
        note = body.get("note")
        if not _note_ok(note):
            raise codes.error("NOTE_REQUIRED")
        c = world.store.cases.get(shop_id)
        if c is None or c["status"] != "suspended_waiting":
            raise codes.error("APPEAL_NOT_EXPECTED")
        c.update(status="appeal_received", appeal_at=clock.wall())
        d = _decision(world, c, "appeal_received", staff, note)
        record_action(world, "operator", staff, "operator.appeal_received", shop_id, note.strip())
        return {"shop_id": shop_id, "case": {"case_no": c["case_no"], "status": c["status"], "appeal_at": c["appeal_at"]},
                "decision": _decision_view(d)}


def uphold(world, shop_id: str, staff: str, body: dict) -> dict:
    """POST …/uphold — 정지 유지(체인 기록 없음)."""
    with world.lock:
        body = body or {}
        _merchant(world, shop_id)
        note = body.get("note")
        if not _note_ok(note):
            raise codes.error("NOTE_REQUIRED")
        if _active(world, shop_id):
            raise codes.error("NOT_SUSPENDED", "정지된 가맹점이 아닙니다.")
        c = _case(world, shop_id)
        c.update(status="upheld")
        d = _decision(world, c, "uphold", staff, note)
        record_action(world, "operator", staff, "operator.uphold", shop_id, note.strip())
        return {"shop_id": shop_id, "case": _case_view(c), "decision": _decision_view(d)}


def decisions(world, shop_id: str) -> dict:
    """GET …/merchants/{shop_id}/decisions — 한 가맹점의 결정 이력(상세 화면의 '결정 이력' 탭), 오래된 것부터.

    해제해도 정지 근거(그때의 이유·확인 항목·결제 기록 열람 시각)가 지워지지 않는다(A7). 내부 메모(note)는 iM뱅크만 본다.
    """
    with world.lock:
        _merchant(world, shop_id, 404)
        items = [dict(d, reasons=list(d["reasons"]), checked=list(d["checked"]))
                 for d in world.store.decisions if d["shop_id"] == shop_id]
        return {"shop_id": shop_id, "case": _case_view(world.store.cases.get(shop_id)), "items": items}


def merchants(world, q: Optional[str] = None, status: Optional[str] = None, limit: int = 50) -> dict:
    """GET /api/admin/operator/merchants?q=&status=suspended|active&limit= — 허용 목록(공공데이터·모의·실데이터)."""
    with world.lock:
        from .payments import source_label

        state = world.index.merchant_state()
        totals = world.index.merchant_totals()
        text = (q or "").strip()
        rows = []
        for sid, m in _directory(world).items():
            if text and not (text in m["name"] or text in (m.get("road_address") or "") or text == sid):
                continue
            addr = MerchantDirectory.address(sid)
            active = bool(state.get(addr, {}).get("active", False))
            if status == "suspended" and active or status == "active" and not active:
                continue
            t = totals.get(addr, {"paid": 0, "settled": 0})
            rows.append({"shop_id": sid, "name": m["name"], "type": m["type"], "road_address": m.get("road_address") or "",
                         "source": source_label(m), "active_onchain": active,
                         "case": _case_view(world.store.cases.get(sid)), "receivable": t["paid"] - t["settled"]})
        rows.sort(key=lambda r: (r["active_onchain"], r["source"] != "모의", r["name"]))
        limit = max(1, min(int(limit or 50), 500))
        return {"count": len(rows), "items": rows[:limit]}


# 사업 종료 -------------------------------------------------------


def program(world) -> dict:
    """GET /api/admin/operator/program — 종료일·남은 일수·유통 잔액·수급 주소 수."""
    with world.lock:
        v = world.chain.voucher.functions
        now = world.now()
        holding = [b for b in world.beneficiaries() if int(v.balanceOf(b).call()) > 0]
        return {"valid_until": int(world.valid_until), "chain_now": now, "ended": now > world.valid_until,
                "days_left": max(0, math.ceil((world.valid_until - now) / 86400)), "beneficiaries": len(holding),
                "outstanding": int(v.totalSupply().call()), "expired_total": int(v.expiredTotal().call()),
                "local": world.settings.chain_mode == "local", "public_demo": public_demo.status(world)}


def advance(world, staff: str, confirm_public: bool = False) -> dict:
    """POST …/program/advance-to-end — 로컬 EVM 시각을 종료일 뒤로(되돌릴 수 없다).

    공개 시연(여러 방문자가 한 세계를 씀)에서는 confirm_public 이 있어야 하고, 정해 둔 시간 뒤 세계가 처음 상태로 돌아간다.
    """
    with world.lock:
        public_demo.require_confirm(world, confirm_public)
        out = world.advance_to_end()
        public_demo.note_ended(world)
        record_action(world, "operator", staff, "operator.advance", "사업 종료", "시연: 체인 시각을 종료일 뒤로")
        return {**out, "public_demo": public_demo.status(world)}


def burn(world, staff: str) -> dict:
    """POST …/program/burn — burnExpired(모든 수급 주소)."""
    with world.lock:
        out = world.burn_expired()
        record_action(world, "operator", staff, "operator.burn", f"주소 {out['addresses']}곳", f"{out['burned']:,}원 소각", out["tx"])
        return {"burned": out["burned"], "addresses": out["addresses"], "expired_total": out["expired_total"],
                "tx": _tx_view(out["tx"])}


# 대구시 — 발급기관 신뢰 목록 -----------------------------------------


def _kid_of(world, issuer_id: str) -> str:
    return world.issuer.kid if issuer_id == "0x" + world.issuer.issuer_id.hex() else issuer_id


def _valid_credentials(world) -> int:
    reg = world.chain.registry.functions
    return sum(1 for idx in world.issuer.ledger if not reg.isRevoked(world.issuer.issuer_id, idx).call())


def issuers(world) -> dict:
    """GET /api/admin/city/issuers — 체인 issuers(id) + IssuerRegistered."""
    with world.lock:
        reg = world.chain.registry.functions
        regs = {r["issuer_id"]: r for r in world.index.issuer_registrations()}
        ids = list(regs) or ["0x" + world.issuer.issuer_id.hex()]
        items = []
        for iid in ids:
            controller, key, active, name = reg.issuers(bytes.fromhex(iid[2:])).call()
            kid = _kid_of(world, iid)
            items.append({"kid": kid, "name": name, "active": bool(active), "controller": controller,
                          "current_key": "0x" + bytes(key).hex(),
                          "valid_credentials": _valid_credentials(world) if kid == world.issuer.kid else None,
                          "registered_block": (regs.get(iid) or {}).get("block")})
        return {"items": items}


def set_issuer_active(world, kid: str, active: bool, staff: str, note: str, confirm_public: bool = False) -> dict:
    """POST /api/admin/city/issuers/{kid}/suspend|resume — governor 의 setIssuerActive. 사유 필수.

    공개 시연: 정지는 모든 방문자의 신청·결제를 멈추므로 confirm_public 이 있어야 하고 restore_minutes 뒤 자동 재개된다.
    """
    with world.lock:
        if kid != world.issuer.kid:
            raise codes.error("UNKNOWN_ISSUER", "신뢰 목록에 없는 발급기관입니다.")
        if not _note_ok(note):
            raise codes.error("NOTE_REQUIRED")
        if not active:
            public_demo.require_confirm(world, confirm_public)
        now_active = bool(world.chain.registry.functions.isActiveIssuer(to_bytes32(kid)).call())
        if now_active == bool(active):
            raise codes.error("ALREADY_ACTIVE" if active else "ALREADY_SUSPENDED",
                              "이미 신뢰 목록에서 활성인 발급기관입니다." if active else "이미 정지된 발급기관입니다.")
        out = world.set_issuer_active(kid, bool(active))
        if active:
            public_demo.cancel_restore(world, "issuer", kid)
        else:
            public_demo.schedule_restore(world, "issuer", kid)
        record_action(world, "city", staff, "city.issuer_resume" if active else "city.issuer_suspend", kid, note.strip(), out["tx"])
        return {"kid": kid, "active": bool(active), "tx": _tx_view(out["tx"])}


# 예산 ------------------------------------------------------------


def _aged(world) -> dict:
    """30일 넘게 정산되지 않은 대기액 — 가맹점마다 receivable − (최근 30일 체인 시각 안의 Paid 합)의 양수 부분."""
    v = world.chain.voucher.functions
    cut = world.now() - AGED_DAYS * 86400
    amount = merchants_n = 0
    for addr, t in world.index.merchant_totals().items():
        receivable = int(v.receivable(addr).call())
        recent = sum(p["amount"] for p in t["unsettled"] if p["at"] >= cut)
        old = max(0, receivable - recent)
        if old > 0:
            amount += old
            merchants_n += 1
    return {"amount": amount, "merchants": merchants_n}


def budget(world) -> dict:
    """GET /api/admin/budget — 판단 숫자 4개와 장부 정합성(체인 이벤트 기준)."""
    with world.lock:
        idx = world.index.refresh()
        v = world.chain.voucher.functions
        s = world.settings
        grants = idx.grant_events()
        pays = idx.payments()
        settles = idx.settlements()
        burns = idx.burns()
        granted = sum(g["amount"] for g in grants if g["event"] == "Granted")
        paid = sum(p["amount"] for p in pays)
        settled = sum(x["amount"] for x in settles)
        expired = sum(b["amount"] for b in burns)
        supply = int(v.totalSupply().call())
        expired_total = int(v.expiredTotal().call())
        state = idx.merchant_state()
        receivables = {addr: int(v.receivable(addr).call()) for addr in idx.merchant_totals()}
        receivable = sum(receivables.values())

        figures = []
        budget_amount = int(s.program_budget or 0)
        if budget_amount > 0:
            note = "컨트랙트에는 발행 상한이 없어 화면에서 계산한 비교입니다."
            if budget_amount == 30_000_000:
                note = "시연 기본값 — 실제 예산 아님. " + note
            figures.append({"id": "budget_use", "label": "예산 대비 지급률", "granted": granted, "budget": budget_amount,
                            "ratio": round(granted / budget_amount, 4), "remaining": budget_amount - granted, "note": note})
        directory = _directory(world)
        by_type: dict = defaultdict(int)
        for p in pays:
            m = directory.get(p["shop_id"]) or (OUTSIDE_MERCHANT if p["shop_id"] == OUTSIDE_MERCHANT["shop_id"] else {})
            by_type[m.get("type") or "기타"] += p["amount"]
        figures.append({"id": "by_type", "label": "업종별 결제 비중",
                        "items": [{"type": t, "amount": a, "share": round(a / paid, 4) if paid else 0.0}
                                  for t, a in sorted(by_type.items(), key=lambda x: -x[1])]})
        aged = _aged(world)
        figures.append({"id": "aged_receivable", "label": "30일 넘게 정산되지 않은 대기액", **aged})
        held = [(a, r) for a, r in receivables.items() if r > 0 and not state.get(a, {}).get("active", True)]
        figures.append({"id": "held_receivable", "label": "정지 가맹점 보류액", "amount": sum(r for _, r in held),
                        "merchants": len(held)})
        checks = [
            {"id": "supply", "label": "지급 − 결제 − 소각 = 유통 잔액", "left": granted - paid - expired, "right": supply,
             "source": "이벤트 합계 · totalSupply()"},
            {"id": "expired", "label": "소각 이벤트 합계 = expiredTotal", "left": expired, "right": expired_total,
             "source": "Expired · expiredTotal()"},
            {"id": "receivable", "label": "결제 − 정산 = 정산 대기 합계", "left": paid - settled, "right": receivable,
             "source": "Paid·Settled · receivable(가맹점)"},
        ]
        for c in checks:
            c["ok"] = c["left"] == c["right"]
        return {"as_of_block": idx.next_block - 1, "chain_now": world.now(), "figures": figures,
                "totals": {"granted": granted, "paid": paid, "settled": settled, "expired": expired, "outstanding": supply,
                           "receivable": receivable},
                "integrity": {"ok": all(c["ok"] for c in checks), "label": "장부 정합성", "checks": checks},
                "counts": {"grants": sum(1 for g in grants if g["event"] == "Granted"),
                           "rebinds": sum(1 for g in grants if g["event"] == "Rebound"),
                           "payments": len(pays), "settlements": len(settles), "burns": len(burns)}}


# 감사 ------------------------------------------------------------


_ABI_TYPES: dict = {}


def _privacy_ok(event: str) -> bool:
    if not _ABI_TYPES:
        _ABI_TYPES.update(evidence._abi_types())
    return evidence._args_are_opaque(event, _ABI_TYPES.get(event, {}))


def _audit_context(world) -> dict:
    apps = {a["tx"]: a for a in world.store.applications if a.get("tx")}
    revoked_at: dict = {}
    for r in world.index.revocations():
        revoked_at.setdefault(r["status_idx"], r["block"])
    return {"apps": apps, "revoked_at": revoked_at, "grants": world.index.grant_events()}


def _source(world, g: dict, app: Optional[dict]) -> str:
    call = g["call"]
    entry = world.issuer.ledger.get(call.get("status_idx")) if call.get("decoded") else None
    if g["address"] == world.wallet.address or (entry or {}).get("source") == "demo":
        return "demo"
    return "app" if app else "unrecorded"


def _previous_idx(ctx: dict, g: dict) -> Optional[int]:
    """같은 가명 번호의 직전 grant/rebind 의 statusIndex — 재연결 전에 폐기됐어야 하는 이전 근거 증명."""
    nullifier = g["call"].get("nullifier")
    prev = None
    for x in ctx["grants"]:
        if x["tx"] == g["tx"]:
            break
        if x["call"].get("decoded") and x["call"].get("nullifier") == nullifier:
            prev = x["call"].get("status_idx")
    return prev


def _exceptions(world, g: dict, ctx: dict) -> list:
    from .enrollment import reverify_application

    call = g["call"]
    app = ctx["apps"].get(g["tx"])
    source = _source(world, g, app)
    idx = call.get("status_idx") if call.get("decoded") else None
    entry = world.issuer.ledger.get(idx) if idx is not None else None
    out = []
    if entry is None:
        out.append("X1")
    if app is None and source != "demo":
        out.append("X2")
    if g["event"] == "Rebound":
        prev = _previous_idx(ctx, g)
        if prev is not None and prev != idx:
            at = ctx["revoked_at"].get(prev)
            if at is None or at > g["block"]:
                out.append("X3")
    if app is not None:
        rv = reverify_application(world, app, entry)
        if not (rv["address_signature_ok"] and rv["kb_signature_ok"] and rv["nonce_address_ok"]) or app["address"] != g["address"]:
            out.append("X4")
        if rv["holder_key_matches_ledger"] is False:
            out.append("X5")
    return out


def audit_exceptions(world) -> dict:
    """GET /api/admin/audit/exceptions — 확인할 일(X1–X5). 서버 시작 블록보다 앞선 지급은 before_restart 로 따로 센다."""
    with world.lock:
        st = world.store
        ctx = _audit_context(world)
        counts = {k: 0 for k in EXCEPTION_LABELS}
        items = []
        before = 0
        for g in ctx["grants"]:
            if g["block"] < st.started_block:
                before += 1
                continue
            for kind in _exceptions(world, g, ctx):
                counts[kind] += 1
                items.append({"kind": kind, "label": EXCEPTION_LABELS[kind], "block": g["block"], "tx": g["tx"],
                              "event": g["event"], "address": g["address"], "amount": g["amount"],
                              "status_idx": g["call"].get("status_idx")})
        return {"since": {"at": st.started_at, "block": st.started_block}, "counts": counts, "before_restart": before,
                "items": items}


def _int_or_none(v) -> Optional[int]:
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise codes.error("BAD_REQUEST", "블록 번호가 올바르지 않습니다.") from None


def audit_grants(world, filters: Optional[dict] = None) -> dict:
    """GET /api/admin/audit/grants?kind=&address=&from_block=&to_block= — Granted·Rebound 행마다 출처·예외·공개 기록 형식."""
    with world.lock:
        f = filters or {}
        kind, address = f.get("kind") or None, (f.get("address") or "").strip().lower() or None
        lo, hi = _int_or_none(f.get("from_block")), _int_or_none(f.get("to_block"))
        st = world.store
        ctx = _audit_context(world)
        items = []
        for g in ctx["grants"]:
            if kind and g["event"] != kind:
                continue
            if address and address not in (g["address"].lower(), (g["from"] or "").lower()):
                continue
            if lo is not None and g["block"] < lo or hi is not None and g["block"] > hi:
                continue
            app = ctx["apps"].get(g["tx"])
            before = g["block"] < st.started_block
            n = g["call"].get("nullifier")
            items.append({"block": g["block"], "at": g["at"], "tx": g["tx"], "event": g["event"], "address": g["address"],
                          "from": g["from"], "amount": g["amount"], "nullifier": f"{n[:6]}…{n[-4:]}" if n else None,
                          "status_idx": g["call"].get("status_idx"), "call_decoded": bool(g["call"].get("decoded")),
                          "source": _source(world, g, app), "before_restart": before,
                          "exceptions": [] if before else _exceptions(world, g, ctx), "privacy_check": _privacy_ok(g["event"])})
        items.reverse()
        return {"items": items}


def audit_grant_detail(world, tx: str) -> dict:
    """GET /api/admin/audit/grants/{tx} — 근거 증명·발급대장·현재 상태·지원 신청 기록과 서명 재검증·같은 가명 번호의 주소 이동."""
    from .enrollment import reverify_application

    with world.lock:
        ctx = _audit_context(world)
        g = next((x for x in ctx["grants"] if x["tx"].lower() == str(tx or "").lower()), None)
        if g is None:
            raise codes.error("NOT_FOUND", "지급·재연결 기록이 아닌 트랜잭션입니다.")
        call = g["call"]
        idx = call.get("status_idx") if call.get("decoded") else None
        entry = world.issuer.ledger.get(idx) if idx is not None else None
        reg = world.chain.registry.functions
        credential_now = None
        if idx is not None:
            iid = bytes.fromhex(call["issuer_id"][2:]) if call.get("issuer_id") else world.issuer.issuer_id
            ref = world.chain.voucher.functions.grantRef(g["address"]).call()
            key = bytes.fromhex(call["key_thumbprint"][2:]) if call.get("key_thumbprint") else bytes(ref[2])
            credential_now = {"revoked": bool(reg.isRevoked(iid, idx).call()), "key_trusted": bool(reg.isTrustedKey(iid, key).call())}
        app = ctx["apps"].get(g["tx"])
        application = None
        if app is not None:
            application = {"app_id": app["app_id"], "at": app["at"], "result": app["result"],
                           **reverify_application(world, app, entry)}
        moves = []
        n = call.get("nullifier")
        if n:
            moves = [{"from": x["from"], "to": x["address"], "block": x["block"], "tx": x["tx"]} for x in ctx["grants"]
                     if x["event"] == "Rebound" and x["call"].get("nullifier") == n and x["from"] != x["address"]]
        explorer = world.chain.explorer
        before = g["block"] < world.store.started_block
        return {"event": g["event"], "block": g["block"], "at": g["at"], "tx": g["tx"], "address": g["address"], "amount": g["amount"],
                "status_idx": idx, "call": {"decoded": bool(call.get("decoded")), "label": call.get("label")},
                "source": _source(world, g, app), "before_restart": before,
                "exceptions": [] if before else _exceptions(world, g, ctx),
                "ledger": None if entry is None else {"status_idx": idx, "approved_by": entry.get("approved_by"),
                                                      "issued_at": entry.get("issued_at"), "period": entry.get("period"),
                                                      "source": entry.get("source")},
                "credential_now": credential_now, "application": application, "moves": moves,
                "explorer": f"{explorer}/tx/{g['tx']}" if explorer else None}


def audit_events(world, filters: Optional[dict] = None) -> dict:
    """GET /api/admin/audit/events?event=&address=&from_block=&to_block= — 장부 대조에서 이벤트 목록으로 내려간다."""
    with world.lock:
        f = filters or {}
        c = world.chain
        lo = _int_or_none(f.get("from_block"))
        hi = _int_or_none(f.get("to_block"))
        latest = int(c.w3.eth.block_number)
        lo = max(int(world.deploy_block), lo or 0)
        hi = latest if hi is None else min(hi, latest)   # 없는 블록까지 범위를 나눠 읽지 않게
        if lo > hi:
            return {"summary": {"tx_count": 0, "privacy_passed": 0, "from_block": lo, "to_block": hi}, "items": []}
        ev = evidence.collect(c.w3, c.registry, c.voucher, from_block=lo, to_block=hi, explorer=c.explorer,
                              network=c.network, keep_events=True)
        name = f.get("event") or None
        address = (f.get("address") or "").strip().lower() or None
        items = []
        for row in ev["rows"]:
            for e in row.get("event_details", []):
                if name and e["event"] != name:
                    continue
                if address and not any(isinstance(v, str) and v.lower() == address for v in e["args"].values()):
                    continue
                items.append({"block": row["block"], "at": row["timestamp"], "tx": row["hash"], "event": e["event"],
                              "contract": e["contract"], "args": e["args"], "label": row["label"],
                              "privacy_check": row["privacy_check"], "explorer": row["explorer"]})
        s = ev["summary"]
        return {"summary": {"tx_count": s["tx_count"], "privacy_passed": s["privacy_passed"], "from_block": lo, "to_block": hi},
                "items": items}


_CHAIN_ACTIONS = {"CredentialRevoked": "증명 폐기", "IssuerActiveChanged": "발급기관 정지·재개", "Settled": "가맹점 정산"}


def audit_actions(world, filters: Optional[dict] = None) -> dict:
    """GET /api/admin/audit/actions?role=&action= — 관리 조치 기록 + 체인에는 있는데 맞는 기록이 없는 조치."""
    with world.lock:
        f = filters or {}
        st = world.store
        rows = list(reversed(st.actions))
        if f.get("role"):
            rows = [a for a in rows if a["role"] == f["role"]]
        if f.get("action"):
            rows = [a for a in rows if a["action"] == f["action"]]
        recorded = {a["tx"] for a in st.actions if a.get("tx")}
        unrecorded = []
        idx = world.index.refresh()
        last_active: dict = {}
        for e in idx.events:
            label = None
            if e["event"] == "MerchantUpdated":
                addr, active = e["args"]["merchant"], bool(e["args"]["active"])
                if not active:
                    label = "가맹점 이용 정지"
                elif last_active.get(addr) is False:
                    label = "가맹점 정지 해제"
                last_active[addr] = active
            elif e["event"] in _CHAIN_ACTIONS:
                label = _CHAIN_ACTIONS[e["event"]]
            if label and e["tx"] not in recorded:
                unrecorded.append({"block": e["block"], "at": e["at"], "event": e["event"], "tx": e["tx"],
                                   "action": label, "label": UNRECORDED})
        unrecorded.reverse()
        return {"since": {"at": st.started_at, "block": st.started_block}, "items": rows, "unrecorded": unrecorded}

