"""오류 코드 표(APP_SPLIT 5.7)와 시민 API 가 낼 수 있는 코드 목록.

- `ERRORS`: 코드 → (HTTP 상태, 기본 메시지). 새 앱의 서비스·라우터가 `codes.error("AUTH_REQUIRED")` 처럼 써서
  상태 코드와 문구를 한 곳에서 맞춘다. 업무상 거절(200 `ok:false`)로 나가는 검증 코드·체인 코드는 여기 없다 —
  그것은 `app.world.CODE_TO_STEP`, `app.chain.ERROR_MESSAGES` 가 기준이다.
- `CITIZEN_CODES`: 시민 앱이 받을 수 있는 서버 코드(4xx/5xx 와 200 `ok:false` 의 서버 코드). 부록 A 문구 사전
  (`app/web/app/messages.ko.json`)이 이것과 `CODE_TO_STEP`·`ERROR_MESSAGES` 를 모두 덮는지
  `tests/test_citizen_messages.py` 가 확인한다.

이 파일은 app.world 를 맨 위에서 가져오지 않는다(world.py 가 services 를 가져오므로 순환을 피한다).
"""
from __future__ import annotations

from typing import Optional

ERRORS = {
    # 로그인·세션
    "AUTH_REQUIRED": (401, "로그인이 필요합니다."),
    "SESSION_EXPIRED": (401, "로그인 시간이 지났거나 시연 환경이 초기화됐습니다. 다시 로그인해 주세요."),
    "BAD_LOGIN": (401, "역할 또는 비밀번호가 맞지 않습니다."),
    "BAD_PIN": (401, "단말 PIN 이 맞지 않습니다."),
    "LOGIN_LOCKED": (429, "여러 번 틀려 잠시 로그인할 수 없습니다."),
    "TOO_MANY_ATTEMPTS": (429, "요청이 너무 많습니다. 1분 뒤 다시 해 주세요."),
    "CHALLENGE_LIMIT": (429, "지금 받을 수 있는 요청 번호가 가득 찼습니다. 잠시 뒤 다시 해 주세요."),
    "FORBIDDEN_ROLE": (403, "이 기능은 다른 권한이 필요합니다."),
    # 요청 출처
    "BAD_ORIGIN": (403, "다른 사이트에서 보낸 요청은 받지 않습니다."),
    "DEMO_LOCAL_ONLY": (403, "통합 시연 화면의 기능은 서버를 켠 컴퓨터에서만 쓸 수 있습니다."),
    "BAD_HOST": (400, "허용하지 않는 주소로 들어온 요청입니다."),
    # 권한 있는 주체 확인
    "NOT_REQUEST_HOLDER": (403, "이 신청을 낸 지갑이 아닙니다."),
    "NOT_BENEFICIARY": (403, "지원금이 연결된 지갑만 결제를 취소할 수 있습니다."),
    # 입력
    "BAD_REQUEST": (422, "입력값이 올바르지 않습니다."),
    "NOTE_REQUIRED": (422, "사유를 5자 이상 적어 주세요."),
    "CHECK_REQUIRED": (422, "확인한 항목을 하나 이상 골라 주세요."),
    "IDENTITY_CHECK_REQUIRED": (422, "지갑 키가 바뀌는 재발급과 분실 신고 접수는 본인 확인을 마친 뒤 처리할 수 있습니다."),
    # 대상 없음
    "UNKNOWN_RESIDENT": (404, "대상을 찾을 수 없습니다."),
    "UNKNOWN_SHOP": (404, "대상을 찾을 수 없습니다."),
    "UNKNOWN_ISSUER": (404, "대상을 찾을 수 없습니다."),
    "UNKNOWN_PROGRAM": (404, "대상을 찾을 수 없습니다."),
    "NO_LEDGER_ENTRY": (404, "대상을 찾을 수 없습니다."),
    "NOT_FOUND": (404, "대상을 찾을 수 없습니다."),
    # 구청 창구 · 지원 신청
    "BAD_KEY": (400, "P-256 공개키 형식이 아니거나 개인키가 들어 있습니다(공개키만 보내야 합니다)."),
    "BAD_PROOF": (400, "지갑 키 소유 확인에 실패했습니다."),
    "CHALLENGE_UNKNOWN": (400, "요청 번호가 없거나 시간이 지났습니다. 다시 시작해 주세요."),
    "CHALLENGE_EXPIRED": (400, "요청 번호가 없거나 시간이 지났습니다. 다시 시작해 주세요."),
    "ADDRESS_MISMATCH": (400, "요청 번호를 받은 지갑 주소와 다릅니다."),
    "BAD_ADDRESS_PROOF": (400, "지갑 주소의 주인 서명이 맞지 않습니다."),
    "REQUEST_PENDING": (409, "이미 확인 중인 신청이 있습니다."),
    "REQUEST_CLOSED": (409, "이미 처리된 신청입니다."),
    "NOT_ELIGIBLE": (409, "판정 결과가 '대상 아님'이라 발급할 수 없습니다."),
    "HOLDER_KEY_IN_USE": (409, "이 지갑 키는 다른 가구의 유효 증명에 쓰이고 있습니다."),
    "NO_PREVIOUS": (409, "멈출 이전 증명이 없습니다."),
    "NOT_READY": (409, "아직 승인되지 않았습니다."),
    "ALREADY_PICKED_UP": (410, "이미 받아 간 증명입니다(서버 사본 삭제됨)."),
    # 결제
    "PAYMENT_CODE_UNKNOWN": (404, "결제 번호를 찾을 수 없습니다."),
    "PAYMENT_EXPIRED": (410, "결제 요청 시간이 지났습니다."),
    "PAYMENT_CLOSED": (409, "이미 끝난 결제 요청입니다."),
    "STALE_NONCE": (409, "그사이 다른 결제가 처리됐습니다. 다시 확인해 주세요."),
    "BAD_SIGNATURE": (400, "결제 서명이 이 지갑 것이 아닙니다."),
    "AMOUNT_OVER_LIMIT": (400, "1회 9,000원까지 결제할 수 있습니다."),
    "SHOP_SUSPENDED": (409, "이용이 정지된 가맹점입니다."),
    "PROGRAM_ENDED": (409, "지원 사업 기간이 끝났습니다."),
    # 집행 · 감독
    "SETTLE_HELD": (409, "정지된 가맹점은 정산을 보류합니다."),
    "AMOUNT_CHANGED": (409, "정산 대기액이 바뀌었습니다."),
    "REVIEW_RECORDS_FIRST": (409, "결제 기록을 먼저 확인해 주세요."),
    "REAL_MERCHANT_PROTECTED": (409, "실존 가맹점은 테스트넷에서 정지할 수 없습니다."),
    "APPEAL_NOT_EXPECTED": (409, "소명을 기다리는 사건이 아닙니다."),
    "ALREADY_SUSPENDED": (409, "이미 그 상태입니다."),
    "NOT_SUSPENDED": (409, "이미 그 상태입니다."),
    "ALREADY_ACTIVE": (409, "이미 그 상태입니다."),
    # 공개 시연(app/services/public_demo.py)
    "PUBLIC_CONFIRM_REQUIRED": (422, "공개 시연 서버에서는 모든 방문자에게 영향을 주는 조치라 확인 항목을 체크해야 합니다."),
    "NOT_PUBLIC_DEMO": (404, "공개 시연 서버에서만 쓰는 기능입니다."),
    "SCAN_STALE": (409, "분석하는 동안 시연 세계가 초기화됐습니다. [결제 분석]을 다시 눌러 주세요."),
    "POOL_EXHAUSTED": (409, "오늘 시연 가구를 모두 썼습니다 — 대구시 담당자가 [시연 초기화]를 누르면 다시 쓸 수 있습니다."),
    # 기존 코드(app/world.py) — 상태는 그대로 400
    "NOT_LOCAL": (400, "테스트넷에서는 체인 시각을 옮길 수 없습니다."),
    "NO_KEY": (400, "서구청이 쓴 적 없는 키입니다."),
    "NO_MERCHANT": (400, "가맹점을 찾을 수 없습니다."),
    "NO_CREDENTIAL": (400, "지갑에 증명이 없습니다."),
    # 기존 처리기(app/main.py)
    "INTERNAL": (500, "서버에서 예상하지 못한 오류가 났습니다."),
}

# 시민 앱(/api/citizen/*)이 받을 수 있는 서버 코드. 검증 코드(CODE_TO_STEP)와 체인 코드(ERROR_MESSAGES)는 시험이 따로 더한다.
CITIZEN_CODES = (
    # 모든 경로
    "BAD_ORIGIN", "BAD_HOST", "BAD_REQUEST", "INTERNAL",
    # 구청 창구(세션)
    "AUTH_REQUIRED", "SESSION_EXPIRED", "UNKNOWN_RESIDENT", "NOT_FOUND", "POOL_EXHAUSTED",
    "CHALLENGE_LIMIT", "CHALLENGE_UNKNOWN", "CHALLENGE_EXPIRED",
    "BAD_KEY", "BAD_PROOF", "REQUEST_PENDING", "NOT_REQUEST_HOLDER", "NOT_READY", "ALREADY_PICKED_UP",
    # 공개 조회
    "UNKNOWN_ISSUER",
    # iM뱅크 창구(지원 신청) — 200 ok:false 의 서버 코드 포함
    "UNKNOWN_PROGRAM", "TOO_MANY_ATTEMPTS", "ADDRESS_MISMATCH", "BAD_ADDRESS_PROOF",
    "ISSUER_INACTIVE", "PREVIOUS_NOT_REVOKED", "already_granted",
    # 결제
    "PAYMENT_CODE_UNKNOWN", "PAYMENT_EXPIRED", "PAYMENT_CLOSED", "STALE_NONCE", "BAD_SIGNATURE",
    "NOT_BENEFICIARY", "PROGRAM_ENDED",
    # 발급 승인 때 걸려 시민 화면(반려·상태)으로 이어지는 코드
    "HOLDER_KEY_IN_USE",
)


def error(code: str, message: Optional[str] = None, status: Optional[int] = None):
    """표의 상태 코드·기본 메시지로 DemoError 를 만든다. `raise codes.error("AUTH_REQUIRED")`."""
    from ..world import DemoError   # 순환을 피하려고 여기서 가져온다

    default_status, default_message = ERRORS.get(code, (400, code))
    return DemoError(code, message or default_message, default_status if status is None else status)
