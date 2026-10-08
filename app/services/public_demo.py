"""공개 시연 서버(PUBLIC_DEMO=1 — Render 에서는 기본) — 인터넷에 연 서버 하나를 여러 방문자가 함께 쓸 때의 보호 장치.

모든 방문자가 메모리 속 시연 세계(World) 하나를 같이 쓴다. 한 사람의 동작이 다른 사람의 시연을 막거나 끝내지 않게:

1. 데모 주민 배정(services/residents.assign) — 시민이 데모 주민 카드를 고르면 그 주민의 빈 가구(R-101-007 처럼 번호가
   붙은 같은 판정의 가구)를 준다. 다른 폰에서 이어 하려면 그 번호를 직접 넣는다(시민 앱 본인 확인 화면).
2. 오래된 대기 신청 자동 반려(expire_stale_requests) — PENDING_TTL 동안 서구청이 처리하지 않은 신청을 닫는다.
3. 모든 방문자에게 영향을 주는 조치는 공개 시연 확인(confirm_public — 콘솔 확인창의 체크)이 있어야 하고 저절로 되돌아간다.
   - 사업 종료(체인 시각 이동) · 유출 대응 키 교체 · 과거 키 폐기: 모든 방문자의 증명·지급이 멈춘다 →
     PUBLIC_DEMO_END_RESET_MINUTES 분 뒤 세계가 처음 상태로(note_disrupted).
   - 대구시의 발급기관 정지 · iM뱅크의 가맹점 이용 정지: PUBLIC_DEMO_RESTORE_MINUTES 분 뒤 자동 재개·해제
     (schedule_restore — 담당자가 먼저 재개·해제하면 취소). 모의 가맹점(방문자가 결제하지 않는 곳)의 정지는 확인 없이 하고
     자동 해제만 한다.
4. 매일 PUBLIC_DEMO_RESET_HOUR 시(한국 시간)에 처음 상태로. 대구시 담당자는 콘솔에서 바로 초기화할 수 있다
   (POST /api/admin/city/demo-reset — 누른 사람의 로그인은 이어진다).
5. 구청 창구 모의 로그인 속도 제한(api/citizen · ratelimit).

초기화는 World.reset() 그대로다(로컬 EVM 을 새로 배포 — 세션·신청·기록도 지운다. 새 체인은 잠금 밖에서 만든다).
무료 인스턴스는 15분 동안 접속이 없으면 잠들고, 깨어날 때 프로세스를 새로 켜므로 그때도 처음 상태다.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from . import clock, codes

KST = timezone(timedelta(hours=9))
PENDING_TTL = 60 * 60          # 대기 신청을 자동 반려하기까지(초) — 시민 창구 세션 유효 시간과 같다
CHECK_EVERY = 30               # 자동 초기화 조건을 보는 간격(초)
EXPIRED_REASON = "1시간 동안 처리되지 않아 자동으로 닫았습니다(공개 시연). 다시 신청해 주세요."
RESTORE_NOTE = "공개 시연 — {minutes}분 뒤 자동 복구"
log = logging.getLogger("daegu-wallet")


def enabled(world) -> bool:
    return bool(getattr(world.settings, "public_demo", False))


def next_daily_reset(after: int, hour: int) -> Optional[int]:
    """after(벽시계 초) 뒤에 처음 오는 한국 시간 hour 시 정각. hour 가 0–23 밖이면 None(매일 초기화 끔)."""
    if not 0 <= int(hour) <= 23:
        return None
    t = datetime.fromtimestamp(int(after), KST)
    target = t.replace(hour=int(hour), minute=0, second=0, microsecond=0)
    if target.timestamp() <= after:
        target += timedelta(days=1)
    return int(target.timestamp())


def status(world) -> dict:
    """화면에 싣는 공개 시연 정보 {enabled, next_reset_at, end_reset_minutes, end_reset_at, disrupted, restore_minutes}."""
    s, st = world.settings, world.store
    on = enabled(world)
    minutes = max(0, int(s.public_demo_end_reset_minutes))
    at = st.demo_disrupted_at
    return {"enabled": on,
            "next_reset_at": next_daily_reset(st.started_at, s.public_demo_reset_hour) if on else None,
            "end_reset_minutes": minutes if on else 0,
            "end_reset_at": at + minutes * 60 if on and at is not None and minutes else None,
            "disrupted": st.demo_disrupted_what if on and at is not None else None,
            "restore_minutes": max(0, int(s.public_demo_restore_minutes)) if on else 0}


def due(world, now: Optional[int] = None) -> Optional[str]:
    """지금 자동 초기화해야 하면 그 사유, 아니면 None."""
    if not enabled(world):
        return None
    now = clock.wall() if now is None else now
    info = status(world)
    if info["end_reset_at"] is not None and now >= info["end_reset_at"]:
        return f"{info['disrupted']} 시연 뒤 자동 초기화"
    if info["next_reset_at"] is not None and now >= info["next_reset_at"]:
        return "매일 자동 초기화"
    return None


def require_confirm(world, confirmed: bool) -> None:
    """공개 시연에서 모든 방문자에게 영향을 주는 조치는 확인(confirm_public)이 있어야 한다 — 없으면 422."""
    if enabled(world) and not confirmed:
        raise codes.error("PUBLIC_CONFIRM_REQUIRED")


def note_disrupted(world, what: str) -> None:
    """모든 방문자의 증명·지급을 멈추는 조치를 한 시각 — end_reset_minutes 뒤 자동 초기화의 기준(처음 것 하나만)."""
    if enabled(world) and world.store.demo_disrupted_at is None:
        world.store.demo_disrupted_at = clock.wall()
        world.store.demo_disrupted_what = what


def note_ended(world) -> None:
    """사업 종료(체인 시각 이동)."""
    note_disrupted(world, "사업 종료")


def schedule_restore(world, kind: str, target: str) -> None:
    """정지(kind = "issuer" | "merchant")를 restore_minutes 뒤 자동으로 되돌리게 적어 둔다(world.lock 안)."""
    minutes = int(world.settings.public_demo_restore_minutes)
    if enabled(world) and minutes > 0:
        world.store.demo_restores[(kind, str(target))] = clock.wall() + minutes * 60


def cancel_restore(world, kind: str, target: str) -> None:
    """담당자가 먼저 재개·해제했다(world.lock 안)."""
    world.store.demo_restores.pop((kind, str(target)), None)


def restore_due(world, now: Optional[int] = None) -> int:
    """때가 된 자동 재개·해제를 한다. 한 건수."""
    from ..world import DemoError
    from . import oversight

    if not enabled(world):
        return 0
    now = clock.wall() if now is None else now
    done = 0
    with world.lock:
        table = world.store.demo_restores
        note = RESTORE_NOTE.format(minutes=int(world.settings.public_demo_restore_minutes))
        for kind, target in sorted(k for k, at in table.items() if now >= at):
            table.pop((kind, target), None)
            try:
                if kind == "issuer":
                    oversight.set_issuer_active(world, target, True, "자동 복구", note)
                else:
                    oversight.restore(world, target, "자동 복구", {"note": note})
                done += 1
            except DemoError as exc:   # 이미 재개·해제됐거나 대상이 사라졌다
                log.info("자동 복구 건너뜀 %s %s: %s", kind, target, exc.code)
        return done


def reset(world, reason: str, *, role: str = "demo", staff: str = "자동 초기화", keep_admin: Optional[dict] = None) -> dict:
    """시연 세계를 처음 상태로. keep_admin(관리자 세션 + token)을 주면 그 로그인 하나는 새 세계에 옮겨 이어 준다."""
    from . import oversight

    world.reset()   # 새 로컬 체인은 잠금 밖에서 만든다(World.reset) — 그동안 다른 방문자를 세우지 않게
    with world.lock:
        if keep_admin:
            record = {k: v for k, v in keep_admin.items() if k != "token"}
            world.store.admin_sessions[keep_admin["token"]] = record
        oversight.record_action(world, role, staff, "demo.reset", "시연 세계", reason)
        log.warning("시연 세계를 처음 상태로 돌렸습니다: %s", reason)
        return {"reset": True, "world_id": world.store.world_id, "reason": reason, "public_demo": status(world)}


def expire_stale_requests(world, now: Optional[int] = None) -> int:
    """공개 시연: PENDING_TTL 이 지난 대기 신청을 반려로 닫는다(world.lock 안에서 부른다). 닫은 수."""
    if not enabled(world):
        return 0
    from . import oversight

    now = clock.wall() if now is None else now
    closed = 0
    for q in world.store.requests.values():
        if q["status"] == "pending" and int(q["created_at"]) + PENDING_TTL <= now:
            q.update(status="rejected", decided_at=now, decided_by="자동 정리", public_reason=EXPIRED_REASON,
                     internal_note="공개 시연 — 처리되지 않은 대기 신청 자동 반려")
            oversight.record_action(world, "issuer", "자동 정리", "issuer.auto_close", q["request_id"],
                                    "공개 시연 — 1시간 동안 처리되지 않은 신청")
            closed += 1
    return closed


async def run(get_world: Callable, every: float = CHECK_EVERY) -> None:
    """서버가 켜져 있는 동안 자동 초기화 조건을 본다(app/main.py lifespan 이 공개 시연일 때만 띄운다)."""
    while True:
        await asyncio.sleep(every)
        try:
            world = get_world()
            reason = due(world)
            if reason:
                await asyncio.to_thread(reset, world, reason)
            elif world.store.demo_restores:
                await asyncio.to_thread(restore_due, world)
        except asyncio.CancelledError:
            raise
        except Exception:   # 초기화 한 번이 실패해도 다음 확인은 계속한다
            log.exception("자동 초기화 확인 중 오류")
