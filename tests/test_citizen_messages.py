"""시민 앱(/app)의 문구 사전과 화면 파일 점검(설계 APP_SPLIT 부록 A · 3.1 · 3.7 · 8.2 WP3).

- 문구 사전 `app/web/app/messages.ko.json` 이 시민 앱이 받을 수 있는 서버 코드를 모두 덮는다:
  검증 코드(`app.world.CODE_TO_STEP`) · 체인 코드(`app.chain.ERROR_MESSAGES`) · 시민 API 코드(`app.services.codes.CITIZEN_CODES`).
  서버가 새 코드를 더하면 이 시험이 시민 문구를 먼저 요구한다(없으면 화면이 서버 문구를 그대로 보인다).
- 시민 앱 화면은 CSP(script-src·style-src 'self')를 지킨다 — 인라인 스크립트·style 속성·인라인 처리기·innerHTML 이 없다.
- 3.7 의 시민 data-testid 가 화면 코드에 모두 있다(E2E 와 꾸러미 사이의 계약).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.chain import ERROR_MESSAGES
from app.services.codes import CITIZEN_CODES
from app.world import CODE_TO_STEP

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "web" / "app"
MESSAGES = APP / "messages.ko.json"

# 설계 3.7 시민 줄. 끝이 '-' 인 것은 뒤에 번호가 붙는 접두사(주민 번호·가맹점 번호·여정 단계).
CITIZEN_TESTIDS = (
    "start", "find-start", "recover-start", "wallet-create", "wallet-ready", "resident-",
    "journey-step-", "request-credential", "request-status", "pickup-credential", "credential-card", "credential-status",
    "apply-start", "apply-consent", "apply-submit", "apply-result", "balance", "blocked-reason", "appeal-info",
    "places-search", "place-", "pay-code-input", "pay-lookup", "pay-confirm", "pay-cancel", "pay-result",
    "history-item", "reissue-reason", "reissue-submit", "wallet-wipe",
)


def _messages() -> dict:
    return json.loads(MESSAGES.read_text(encoding="utf-8"))


def _code_only(src: str) -> str:
    """주석을 뺀 자바스크립트(설명 문구에 나오는 낱말은 검사하지 않는다)."""
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", src, flags=re.DOTALL)


def test_messages_cover_server_codes():
    """문구 사전이 검증 코드·체인 코드·시민 API 코드를 모두 덮고, 문구는 비어 있지 않은 한국어 문장이다."""
    msgs = _messages()
    need = set(CODE_TO_STEP) | set(ERROR_MESSAGES) | set(CITIZEN_CODES)
    missing = sorted(need - set(msgs))
    assert not missing, f"messages.ko.json 에 문구가 없는 서버 코드: {missing}"
    for code, text in msgs.items():
        assert isinstance(text, str) and text.strip(), code
        assert re.search(r"[가-힣]", text), f"{code}: 시민에게 보이는 문구는 한국어여야 합니다"
        # 시민 문구에 체인·암호 용어나 서버 내부 코드를 그대로 드러내지 않는다(쉬운 말 — 설계 2.1)
        for word in ("컨트랙트", "트랜잭션", "KB-JWT", "nonce", "revert", "AI 판정"):
            assert word not in text, f"{code}: '{word}' 대신 쉬운 말로 써 주세요"


def test_messages_follow_appendix_a():
    """부록 A 의 대표 문구와 자리 표시({prev}·{balance})가 그대로 있다 — 화면이 응답 값으로 채운다."""
    msgs = _messages()
    assert msgs["PREVIOUS_NOT_REVOKED"].count("{prev}") == 2
    assert "{balance}" in msgs["InsufficientBalance"]
    assert msgs["REVOKED"] == msgs["CredentialRevoked"]
    assert msgs["UNTRUSTED_ISSUER"] == msgs["UntrustedIssuerKey"]
    assert msgs["BeneficiaryInUse"] == msgs["HOLDER_KEY_IN_USE"]
    assert msgs["already_granted"].startswith("이번 사업 기간 지원금은 이미 받으셨습니다")
    assert msgs["PAYMENT_CODE_UNKNOWN"] == "결제 번호를 찾을 수 없습니다. 가게 단말의 번호를 다시 확인해 주세요."
    # 시간 초과·서명 문제는 모두 "다시 눌러 주세요" 한 문장(앱이 새 요청 번호로 한 번 자동 재시도한 뒤 보인다)
    for code in ("BAD_KB", "REPLAY", "STALE", "TAMPERED", "KB_MISSING", "WRONG_AUDIENCE", "CHALLENGE_UNKNOWN", "CHALLENGE_EXPIRED"):
        assert msgs[code] == "신청 확인 시간이 지났습니다. 다시 눌러 주세요.", code
    # 지갑이 던지는 보안 연결·저장 실패도 2.1 실패 경우의 문구 그대로
    assert msgs["INSECURE_CONTEXT"].startswith("이 주소에서는 지갑을 만들 수 없습니다")
    assert msgs["NO_STORAGE"].startswith("이 브라우저에서는 지갑을 저장할 수 없습니다")


def test_citizen_app_follows_csp():
    """index.html 에 인라인 스크립트·style 속성·인라인 처리기가 없고, app.js 는 innerHTML·eval 을 쓰지 않는다."""
    html = (APP / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script\b(?![^>]*\bsrc=)[^>]*>", html), "인라인 스크립트가 있습니다"
    assert not re.search(r"\sstyle\s*=|\son[a-z]+\s*=", html), "style 속성이나 인라인 이벤트 처리기가 있습니다"
    assert "<style" not in html
    srcs = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', html)
    assert srcs == ["/static/vendor/ethers.umd.min.js", "/static/shared/sdjwt.js", "/static/shared/wallet.js",
                    "/static/shared/ui.js", "/static/app/app.js"], "지갑 코어 → 화면 도우미 → 시민 앱 순서로 부른다"
    code = _code_only((APP / "app.js").read_text(encoding="utf-8"))
    for bad in (r"\beval\(", r"new Function\(", r"\.innerHTML\s*=", r"\.outerHTML\s*=", r"document\.write\(",
                r"insertAdjacentHTML", r"setAttribute\(\s*['\"]style['\"]", r"\bstyle:\s*['\"]"):
        assert not re.search(bad, code), f"app.js: {bad}"
    # 시민 개인키를 다루는 코드가 화면에 없다 — 서명은 DaeguWallet 에 부탁한다
    for bad in (r"privateKey", r"exportKey\(", r"\.d\b\s*[:=]"):
        assert not re.search(bad, code), f"app.js: {bad}"
    css = (APP / "style.css").read_text(encoding="utf-8")
    assert "@import" not in css and "url(http" not in css, "외부 글꼴·스타일을 부르지 않는다"


def test_citizen_testids_are_present():
    """설계 3.7 의 시민 data-testid 가 화면 코드에 모두 있다."""
    code = _code_only((APP / "app.js").read_text(encoding="utf-8"))
    ids = set(re.findall(r'testid:\s*[`"]([^`"$]+)', code))
    for want in CITIZEN_TESTIDS:
        if want.endswith("-"):
            assert any(i.startswith(want) for i in ids), f"data-testid 접두사 {want}… 가 없습니다"
        else:
            assert want in ids, f"data-testid {want} 가 없습니다"
