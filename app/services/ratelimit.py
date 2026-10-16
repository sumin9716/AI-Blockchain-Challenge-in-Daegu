"""고정 창 계수기와 실패 잠금(APP_SPLIT 4.5). 상태는 `world.store` 에 두므로 `World.reset()` 이 함께 지운다.

클라이언트 키는 라우터가 넘기는 `request.client.host` 다(`app.api.deps.client_key` — IPv6 는 /64 대역으로 묶는다).
잠금 키에 클라이언트를 넣어, 남이 틀려서 그 역할·가게 전체가 잠기는 일(잠금의 악용)을 막는다.

| 대상 | 한도 | 넘으면 | 부르는 곳 |
|---|---|---|---|
| 결제 번호 조회 실패 | 클라이언트별 1분 20회 · 전체 1분 300회(넘으면 그 1분에 실패가 있는 클라이언트만) | 429 TOO_MANY_ATTEMPTS | `check_payment_lookup` → (번호 없음) `note_payment_lookup_failure` |
| 지원 신청 요청 번호 | 클라이언트별 1분 30회 | 429 TOO_MANY_ATTEMPTS | `check_application_challenge` |
| 구청 창구 모의 로그인(공개 시연만) | 클라이언트별 1분 40회(회장 NAT — IP 하나를 수십 명이 같이 쓴다) | 429 TOO_MANY_ATTEMPTS | `check_office_session` |
| 관리자 로그인 실패 | (클라이언트, 역할) 60초 5회 → 60초 잠금 | 429 LOGIN_LOCKED | services/sessions.py |
| 단말 로그인 실패 | (클라이언트, 가게) 60초 5회 → 60초, (클라이언트) 10분 20회 → 2분 | 429 LOGIN_LOCKED | services/sessions.py |
| 단말 로그인 실패(전체) | 전체 10분 200회(넘으면 그 10분에 실패가 있는 클라이언트만) | 429 TOO_MANY_ATTEMPTS | `check_pos_global` → `note_pos_failure` |
"""
from __future__ import annotations

from typing import Optional

from . import clock, codes

PAY_LOOKUP_PER_CLIENT = 20
PAY_LOOKUP_GLOBAL = 300
APP_CHALLENGE_PER_CLIENT = 30
OFFICE_SESSION_PER_CLIENT = 40   # 회장 와이파이는 IP 하나 — 수십 명이 같은 분에 카드를 누른다. 10분 400 < 주민당 500가구(residents.POOL_SIZE)
POS_FAIL_GLOBAL = 200            # 단말 PIN 실패 전체 한도(10분) — 주소를 바꿔 가며 PIN 을 맞히는 것을 늦춘다
POS_FAIL_WINDOW = 600
MINUTE = 60


# 고정 창 계수기 ----------------------------------------------


def _key(name: str, key: str, window: int, now: int) -> tuple:
    return (name, key, now - now % window, window)


def hit(store, name: str, key: str, window: int, now: Optional[int] = None) -> int:
    """지금 창의 횟수를 하나 올리고, 올린 뒤의 횟수를 돌려준다."""
    now = clock.wall() if now is None else now
    k = _key(name, key, window, now)
    store.rate[k] = store.rate.get(k, 0) + 1
    return store.rate[k]


def count(store, name: str, key: str, window: int, now: Optional[int] = None) -> int:
    now = clock.wall() if now is None else now
    return store.rate.get(_key(name, key, window, now), 0)


# 결제 번호 조회 -------------------------------------------------


def check_payment_lookup(store, client: str) -> None:
    """조회 전에 부른다. 이 클라이언트가 1분에 20번 틀렸거나, 전체 실패가 300번을 넘은 1분 동안 실패 기록이 있으면 429."""
    mine = count(store, "pay-fail", client, MINUTE)
    if mine >= PAY_LOOKUP_PER_CLIENT:
        raise codes.error("TOO_MANY_ATTEMPTS", "결제 번호를 여러 번 잘못 입력했습니다. 1분 뒤 다시 해 주세요.")
    if mine and count(store, "pay-fail-all", "*", MINUTE) > PAY_LOOKUP_GLOBAL:
        # 전체 한도는 실패한 적 있는 클라이언트만 막는다 — 정상 시민까지 막는 서비스 거부가 되지 않게(결정 기록 D12)
        raise codes.error("TOO_MANY_ATTEMPTS", "결제 번호 조회가 너무 많습니다. 1분 뒤 다시 해 주세요.")


def note_payment_lookup_failure(store, client: str) -> None:
    """번호가 없을 때(PAYMENT_CODE_UNKNOWN) 부른다."""
    hit(store, "pay-fail", client, MINUTE)
    hit(store, "pay-fail-all", "*", MINUTE)


# 지원 신청 요청 번호 ---------------------------------------------


def check_application_challenge(store, client: str) -> None:
    """요청 번호를 만들 때마다 부른다(이 호출도 센다). 대기 1,000개 상한(CHALLENGE_LIMIT)은 요청 번호 저장소의 몫이다."""
    if hit(store, "app-challenge", client, MINUTE) > APP_CHALLENGE_PER_CLIENT:
        raise codes.error("TOO_MANY_ATTEMPTS")


# 구청 창구 모의 로그인 ---------------------------------------------


def check_office_session(store, client: str) -> None:
    """창구 세션을 만들 때마다 부른다(이 호출도 센다). 세션 수 상한(sessions.CITIZEN_SESSION_LIMIT)은 세션 저장소의 몫이다."""
    if hit(store, "office-session", client, MINUTE) > OFFICE_SESSION_PER_CLIENT:
        raise codes.error("TOO_MANY_ATTEMPTS", "본인 확인을 너무 자주 했습니다. 1분 뒤 다시 해 주세요.")


# 단말 PIN 실패 전체 한도 --------------------------------------------


def check_pos_global(store, client: str) -> None:
    """단말 로그인 전에 부른다. 전체 실패가 10분에 POS_FAIL_GLOBAL 번을 넘으면, 그 10분에 실패한 적 있는 클라이언트만 429.

    실패한 적 없는 클라이언트(처음 PIN 을 바르게 넣는 가게)는 막지 않는다 — 전체 한도가 서비스 거부가 되지 않게(D12 와 같다).
    """
    if count(store, "pos-fail", client, POS_FAIL_WINDOW) and count(store, "pos-fail-all", "*", POS_FAIL_WINDOW) >= POS_FAIL_GLOBAL:
        raise codes.error("TOO_MANY_ATTEMPTS", "단말 로그인 실패가 너무 많습니다. 10분 뒤 다시 해 주세요.")


def note_pos_failure(store, client: str) -> None:
    """PIN 이 틀렸을 때 부른다."""
    hit(store, "pos-fail", client, POS_FAIL_WINDOW)
    hit(store, "pos-fail-all", "*", POS_FAIL_WINDOW)


# 실패 잠금 -----------------------------------------------------


def locked_for(store, key: tuple, now: Optional[int] = None) -> int:
    """잠겨 있으면 풀릴 때까지 남은 초, 아니면 0."""
    now = clock.wall() if now is None else now
    until = store.login_locks.get(key, 0)
    return max(0, until - now)


def note_failure(store, key: tuple, *, limit: int, window: int, lock: int, now: Optional[int] = None) -> int:
    """실패를 적고, `window` 초 안에 `limit` 번이 되면 `lock` 초 동안 잠근다. 잠갔으면 잠금 초를, 아니면 0 을 돌려준다.

    잠금이 창보다 짧으면(단말 클라이언트별 — 20회/10분 → 2분) 잠근 뒤에도 창 안의 실패를 지우지 않는다. 지우면 2분마다 20회씩
    새로 세어 10분에 100회가 되기 때문이다 — 풀린 뒤 창 안에서 한 번 더 틀리면 바로 다시 잠근다. 잠금이 창 이상이면
    (관리자·가게별 — 60초 5회 → 60초) 예전처럼 풀리면 처음부터 다시 센다. 맞게 들어오면 clear_failures 가 지운다.
    """
    now = clock.wall() if now is None else now
    recent = [t for t in store.login_failures.get(key, []) if t > now - window] + [now]
    if len(recent) >= limit:
        store.login_locks[key] = now + lock
        if lock >= window:
            store.login_failures.pop(key, None)   # 잠금이 풀리면 처음부터 다시 센다
        else:
            store.login_failures[key] = recent    # 창 안의 실패는 계속 센다 — 창 한도가 실제로 묶이게
        return lock
    store.login_failures[key] = recent
    return 0


def clear_failures(store, key: tuple) -> None:
    store.login_failures.pop(key, None)
