"""새 앱의 메모리 상태 저장 구조(APP_SPLIT 4.4).

`World.reset()` 이 `self.store = Store(started_block=…)` 로 새로 만든다. 그래서 /demo 의 "처음부터 다시"는 새 앱의
세션·신청·기록도 모두 지우고, `world_id` 가 바뀌어 화면이 알아챈다. 영구 저장은 하지 않는다(비목표 N2) —
재시작 뒤에도 맞아야 하는 판단은 체인에서 다시 읽는다(services/chain_index.py).

레코드는 JSON 으로 그대로 내보낼 수 있게 dict 로 둔다. 필드 이름은 4.4 의 표를 따른다.
이 파일은 app.world 를 가져오지 않는다(world.py 가 이 파일을 가져오므로 순환을 만들지 않으려고).
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Optional

from . import clock


def _new_world_id() -> str:
    return secrets.token_hex(4)


@dataclass
class Store:
    world_id: str = field(default_factory=_new_world_id)   # reset 마다 새 값
    started_at: int = field(default_factory=lambda: clock.wall())   # 서버 시작(또는 reset) 벽시계 — 감사 화면의 "이후 기록" 기준
    started_block: int = 0         # 그때의 최신 블록(World 가 넘긴다) — 이보다 앞선 체인 기록은 "재시작 전"

    # 세션 (sessions.py)
    citizen_sessions: dict = field(default_factory=dict)   # token → {resident_id, created_at, expires_at}
    admin_sessions: dict = field(default_factory=dict)     # token → {role, staff_name, created_at, expires_at}
    pos_sessions: dict = field(default_factory=dict)       # token → {shop_id, created_at, expires_at}
    login_failures: dict = field(default_factory=dict)     # ("admin", client, role) | ("pos", client, shop_id) | ("pos-any", client) → [실패 시각…]
    login_locks: dict = field(default_factory=dict)        # 위와 같은 키 → 잠금이 풀리는 벽시계 시각
    rate: dict = field(default_factory=dict)               # ratelimit 계수기: (이름, 키, 창 시작, 창 길이) → 횟수

    # 구청 창구 (issuance.py)
    office_nonces: dict = field(default_factory=dict)      # nonce → {resident_id, purpose: request|pickup, request_id, expires_at}  1회용, 300초
    requests: dict = field(default_factory=dict)           # request_id → CredentialRequest
    deliveries: dict = field(default_factory=dict)         # request_id → {"sd_jwt", "expires_at", "ack_token"}  수령 확인 또는 24시간 뒤 삭제

    # iM뱅크 창구 (enrollment.py) — 요청 번호는 world.operator.nonces 에 둔다(4.3)
    applications: list = field(default_factory=list)       # Application (지원 신청 기록, 최근 1,000건)

    # 결제 (payments.py)
    payment_requests: dict = field(default_factory=dict)   # request_id → PaymentRequest
    codes: dict = field(default_factory=dict)              # 6자리 결제 번호 → request_id  (대기 중인 것만)
    settlements: list = field(default_factory=list)        # Settlement (원화 모의 이체 번호 포함)
    settle_batches: int = 0                                 # 정산 묶음 번호 계수기(행이 모두 실패한 묶음도 번호를 쓴다)

    # 감독 (oversight.py)
    cases: dict = field(default_factory=dict)              # shop_id → ReviewCase (검토 상태·사건 번호)
    decisions: list = field(default_factory=list)          # ReviewDecision (부정 의심 검토 결정)
    payment_views: dict = field(default_factory=dict)      # (admin token, shop_id) → 결제 기록 탭을 연 시각 — 정지 전 확인 근거
    actions: list = field(default_factory=list)            # AuditAction  (모든 관리 조치 — 개인정보 없음)

    # 공개 시연 (public_demo.py)
    demo_disrupted_at: Optional[int] = None                 # 모두에게 영향을 준 조치(사업 종료·유출 대응 키 교체·과거 키 폐기)의 벽시계 — 자동 초기화 기준
    demo_disrupted_what: str = ""                           # 그 조치 이름 — 자동 초기화 사유에 쓴다
    demo_restores: dict = field(default_factory=dict)      # ("issuer"|"merchant", 대상) → 자동 재개·해제할 벽시계

    def sweep(self, now: Optional[int] = None) -> None:
        """만료된 세션·구청 창구 번호·수령 대기 증명·속도 제한 창·로그인 잠금을 지운다(각 서비스 진입 때 부른다).

        벽시계로 만료를 정하는 것만 여기서 지운다. 지원 신청 요청 번호(world.operator.nonces)와
        체인 시계로 만료가 정해지는 결제 요청·결제 번호는 각 서비스가 정리한다.
        """
        now = clock.wall() if now is None else now
        for table in (self.citizen_sessions, self.admin_sessions, self.pos_sessions, self.office_nonces, self.deliveries):
            for key in [k for k, v in table.items() if int(v.get("expires_at") or 0) <= now]:
                del table[key]
        for key in [k for k, until in self.login_locks.items() if until <= now]:
            del self.login_locks[key]
        horizon = now - 3600   # 가장 긴 창(단말 전체 잠금 10분)보다 넉넉히 — 그보다 오래된 실패 기록은 판단에 쓰이지 않는다
        for key in list(self.login_failures):
            kept = [t for t in self.login_failures[key] if t > horizon]
            if kept:
                self.login_failures[key] = kept
            else:
                del self.login_failures[key]
        for key in [k for k in self.rate if k[2] + k[3] <= now]:
            del self.rate[key]
        # 결제 기록 열람 시각 — 정지 근거로 쓰이는 창(oversight.VIEW_WINDOW 30분)보다 넉넉히 1시간 지난 것은 지운다
        # (관리자 세션 토큰이 키라 로그인마다 쌓인다; 유효성 판단은 oversight 가 자기 창으로 따로 한다)
        for key in [k for k, at in self.payment_views.items() if int(at) <= horizon]:
            del self.payment_views[key]
