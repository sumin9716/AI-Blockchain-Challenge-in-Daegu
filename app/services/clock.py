"""벽시계. 시험이 `monkeypatch.setattr(app.services.clock, "wall", lambda: t)` 로 바꿔 끼운다.

시계는 둘이다(APP_SPLIT 4.5). 여기 있는 벽시계는 요청 번호·구청 창구 번호·세션·수령 대기 증명의 만료,
challenge 응답의 server_time, KB-JWT·키 소유 증명의 iat 검사, 속도 제한에 쓴다.
결제 deadline·사업 종료처럼 컨트랙트와 비교하는 일은 체인 시계(world.now())를 쓴다.
부르는 쪽은 `from app.services import clock` 뒤 `clock.wall()` 로 불러야 바꿔 끼운 값이 보인다.
"""
from __future__ import annotations

import time


def wall() -> int:
    return int(time.time())
