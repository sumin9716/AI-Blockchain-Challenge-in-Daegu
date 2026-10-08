"""E2E 두 시험(test_full_flow · test_demo_and_reset)이 함께 쓰는 화면 조작 묶음(설계 8.3).

모든 조작은 실제 화면의 data-testid(3.7 과 CHANGE_REQUESTS 의 더한 이름)로 누른다. API 를 직접 부르는 것은
화면 밖의 준비(가게 고르기)뿐이다. 시민 앱·관리자 콘솔·단말의 문구는 부록 A·2장의 쉬운 말 그대로 확인한다.
"""
from __future__ import annotations

import re
from typing import Optional

from playwright.sync_api import Page, expect

from conftest import ADMIN_VIEWPORT, E2E_STAFF

SLOW = 30000   # 체인 거래·자동 받기(3초 폴링)·관리자 목록 폴링(5초)을 기다리는 한도(ms)


def tid(page: Page, name: str):
    return page.get_by_test_id(name)


def won(n: int) -> str:
    return f"{n:,}원"


# ── 시민 앱 ─────────────────────────────────────────────────────────


def citizen_request(page: Page, resident: str) -> None:
    """첫 화면 → 시작 → 지갑 만들기 → 본인 확인(모의) → ① 서구청 자격 확인 신청. 확인 대기 화면에서 멈춘다."""
    tid(page, "start").click()
    tid(page, "wallet-create").click()
    expect(tid(page, "wallet-ready")).to_be_visible()
    tid(page, "setup-next").click()
    expect(tid(page, "demo-identity-notice")).to_contain_text("시연용 모의 본인확인")
    tid(page, f"resident-{resident}").click()
    tid(page, "request-credential").click()
    expect(tid(page, "request-status")).to_contain_text("서구청이 확인하고 있습니다")
    expect(tid(page, "journey-step-1")).to_have_attribute("aria-current", "step")


def citizen_consent_and_apply(page: Page) -> str:
    """(서구청 승인 뒤 자동 받기) ② 보낼 정보 확인·동의 → ③ 지원금 받기. 결과 카드 글자를 돌려준다."""
    expect(tid(page, "apply-consent")).to_be_visible(timeout=SLOW)
    expect(tid(page, "journey-step-2")).to_have_attribute("aria-current", "step")
    expect(page.locator("#c-send")).to_contain_text("iM뱅크에 보낼 정보 4가지")
    expect(tid(page, "not-sent-list")).to_contain_text("보호자 이름")
    expect(tid(page, "apply-submit")).to_be_disabled()
    tid(page, "apply-consent").check()
    tid(page, "apply-submit").click()
    result = tid(page, "apply-result")
    expect(result).to_be_visible(timeout=SLOW)
    return result.inner_text()


def citizen_home(page: Page) -> None:
    tid(page, "tab-home").click()
    expect(tid(page, "home")).to_be_visible()


def citizen_pay(page: Page, code: str):
    """결제 탭 → 6자리 번호 → 확인 화면. 확인 화면의 질문 글자(가게·금액)를 확인할 수 있게 locator 를 돌려준다."""
    tid(page, "tab-pay").click()
    # 결제 탭은 번호 입력칸이나 지난 결제의 결과 카드 중 하나를 그린다 — 그린 뒤에 고른다(그리기 전의 DOM 으로 가르지 않는다)
    expect(tid(page, "pay-code-input").or_(tid(page, "pay-new")).first).to_be_visible(timeout=SLOW)
    if tid(page, "pay-new").is_visible():
        tid(page, "pay-new").click()
    tid(page, "pay-code-input").fill(code)
    tid(page, "pay-lookup").click()
    expect(tid(page, "pay-confirm")).to_be_visible()
    return tid(page, "pay-question")


def citizen_approve(page: Page) -> str:
    """확인 화면의 [결제 승인] → 결과 카드 글자."""
    tid(page, "pay-confirm").click()
    result = tid(page, "pay-result")
    expect(result).to_be_visible(timeout=SLOW)
    return result.inner_text()


# ── 관리자 콘솔 ────────────────────────────────────────────────────


def admin_login(new_context, server, role: str, staff: Optional[str] = None) -> Page:
    """로그인 화면을 실제로 눌러 들어간다(역할 카드 → 담당자 이름 → 비밀번호)."""
    ctx = new_context(viewport=ADMIN_VIEWPORT, base_url=server.url)
    page = ctx.new_page()
    page.goto(server.url + "/admin")
    tid(page, f"login-role-{role}").click()
    tid(page, "login-staff").fill(staff or E2E_STAFF[role])
    tid(page, "login-password").fill(server.passwords[role])
    tid(page, "login-submit").click()
    expect(tid(page, "role-badge")).to_be_visible()
    return page


def confirm(page: Page, fields: Optional[dict] = None, expect_text: Optional[str] = None) -> None:
    """열린 확인창의 칸을 채우고 [확인]."""
    dlg = page.locator("dialog.dialog[open]")
    expect(dlg).to_be_visible()
    if expect_text:
        expect(dlg).to_contain_text(expect_text)
    for name, value in (fields or {}).items():
        dlg.get_by_test_id(name).fill(value)
    dlg.get_by_test_id("confirm-ok").click()
    expect(page.locator("dialog.dialog[open]")).to_have_count(0)


def result_line(page: Page, contains: str) -> str:
    line = tid(page, "result-line")
    expect(line).to_contain_text(contains, timeout=SLOW)
    assert "fail" not in (line.get_attribute("class") or ""), line.inner_text()
    return line.inner_text()


def issuer_open_request(page: Page, resident_name: str):
    """발급 신청 목록에서 그 주민의 대기 신청을 연다(목록은 5초마다 다시 읽지만, 기다리지 않게 [새로 고침])."""
    page.goto(page.url.split("#")[0] + "#/issuer/requests")
    row = page.locator("tr[data-testid^='row-REQ']", has_text=resident_name).first
    for _ in range(10):   # 짧게 기다리고, 없으면 [새로 고침] — 고정 대기 없이
        try:
            expect(row).to_be_visible(timeout=1000)
            break
        except AssertionError:
            tid(page, "refresh").click()
    expect(row).to_be_visible(timeout=SLOW)
    expect(row).to_contain_text("모의 본인확인")
    row.click()
    detail = tid(page, "request-detail")
    expect(detail).to_contain_text(resident_name)
    return detail


def issuer_approve(page: Page, resident_name: str) -> str:
    """대기 신청 → [발급 승인] → 확인창 → 결과 줄 "발급했습니다 · 증명 #…". 증명 번호를 돌려준다."""
    issuer_open_request(page, resident_name)
    tid(page, "action-approve").click()
    confirm(page)
    text = result_line(page, "발급했습니다")
    m = re.search(r"증명 #(\d+)", text)
    assert m, text
    return m.group(1)


# ── 가맹점 단말 ────────────────────────────────────────────────────


def pos_request(page: Page, amount: int) -> str:
    """결제 화면에서 금액을 넣고 [결제 요청] → 대기 화면의 6자리 번호(띄어쓰기 없이)."""
    # 결과 카드([새 결제])·결제 화면·다른 화면 중 하나가 그려진 뒤에 고른다
    expect(tid(page, "new-sale").or_(tid(page, "amount-input")).or_(tid(page, "nav-sale")).first).to_be_visible(timeout=SLOW)
    if tid(page, "new-sale").is_visible():
        tid(page, "new-sale").click()
    elif not page.url.endswith("#/sale"):
        tid(page, "nav-sale").click()
        page.wait_for_url("**#/sale")
    # 메뉴를 누른 직후에는 hashchange 로 결제 화면을 한 번 더 그린다 — 그 사이 옛 칸에 넣은 값이 사라질 수 있어 확인하고 다시 넣는다
    for _ in range(3):
        tid(page, "amount-input").fill(str(amount))
        try:
            expect(tid(page, "amount-input")).to_have_value(f"{amount:,}", timeout=2000)
            break
        except AssertionError:
            continue
    expect(tid(page, "amount-input")).to_have_value(f"{amount:,}")
    tid(page, "request-pay").click()
    expect(tid(page, "pay-status")).to_have_attribute("data-status", "waiting")
    expect(tid(page, "pay-amount")).to_have_text(won(amount))
    code = tid(page, "pay-code").inner_text().replace(" ", "")
    assert re.fullmatch(r"\d{6}", code), code
    return code


def pos_today(page: Page) -> None:
    tid(page, "nav-today").click()
    expect(tid(page, "today-total")).to_be_visible()


class Shots:
    """시험이 실패하면 열어 둔 화면을 E2E_SHOTS 폴더에 한 장씩 남긴다(환경변수가 없으면 아무것도 하지 않는다)."""

    def __init__(self):
        self.pages = {}

    def add(self, name: str, page: Page) -> Page:
        self.pages[name] = page
        return page

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        import os
        from pathlib import Path

        folder = os.environ.get("E2E_SHOTS")
        if exc_type is None or not folder:
            return False
        Path(folder).mkdir(parents=True, exist_ok=True)
        for name, page in self.pages.items():
            try:
                page.screenshot(path=str(Path(folder) / f"fail-{name}.png"), full_page=True)
            except Exception:   # noqa: BLE001 - 닫힌 화면은 건너뛴다
                pass
        return False
