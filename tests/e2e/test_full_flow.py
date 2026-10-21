"""세 화면을 실제 브라우저로 눌러 한 바퀴 — 시민 A·B, 서구청·iM뱅크·대구시·감사, 가맹점 단말(설계 8.3 test_full_flow).

시민 A(박서연, R-101)와 시민 B(이도윤, R-102)가 지원금을 받고 서구 일반음식점 M1·M2 에서 결제한다. 서구청은
발급·분실 신고 재발급·자격 사유 폐기를, iM뱅크는 부정 의심 검토·정지·일괄 정산을, 대구시는 예산 확인과 발급기관
정지·재개를, 감사는 예외·지급 추적·조치 기록을 본다. 사업 종료(체인 시각 이동·소각)는 되돌릴 수 없어 맨 끝에 한다.
금액은 끝까지 맞물린다: A 150,000 − 8,000 = 142,000 / B 450,000 − 9,000 = 441,000 → 새 폰으로 441,000 옮김 → −5,000 = 436,000
→ 소각 142,000 + 436,000 = 578,000원(주소 2곳).

모든 조작은 화면의 data-testid 로 누른다(3.7 + CHANGE_REQUESTS 의 더한 이름). page_guard 가 콘솔 오류·CSP 위반·5xx 를 0건으로 본다.
"""
from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect  # noqa: E402

from _steps import (SLOW, Shots, admin_login, citizen_approve, citizen_consent_and_apply, citizen_home, citizen_pay,  # noqa: E402
                    citizen_request, confirm, issuer_approve, issuer_open_request, pos_request, pos_today, result_line, tid)
from conftest import E2E_STAFF  # noqa: E402

DATE = re.compile(r"\d{1,2}월 \d{1,2}일")


def _two_restaurants(server):
    """서로 다른 서구 일반음식점 둘(공공데이터 화이트리스트) — 단말 가게 검색과 같은 목록에서 고른다."""
    items = server.get_json("/api/pos/shops?limit=100")["items"]
    rest = [s for s in items if s["type"] == "일반음식점" and s["source"] == "공공데이터" and s["available"]]
    assert len(rest) >= 2, items
    return rest[0], rest[1]


def test_full_flow(server, citizen_ctx, admin_ctx, pos_ctx, new_context):
    m1, m2 = _two_restaurants(server)
    with Shots() as shots:
        # ── 1. 시민 A: 지갑 만들기 → 모의 본인확인(박서연) → ① 서구청 자격 확인 신청 ──────────────
        a = shots.add("citizen-a", citizen_ctx())
        citizen_request(a, "R-101")

        # ── 2. 서구청: 로그인 화면 → 처리할 일 → 발급 신청(모의 본인확인 배지) → 발급 승인 ─────────
        issuer = shots.add("issuer", admin_login(new_context, server, "issuer"))
        expect(tid(issuer, "staff-name")).to_contain_text(E2E_STAFF["issuer"])
        expect(tid(issuer, "todo-issuer.requests")).to_be_visible()
        expect(tid(issuer, "nav-audit.exceptions")).to_have_count(0)          # 자기 메뉴만
        issuer_approve(issuer, "박서연")
        expect(tid(issuer, "request-detail")).not_to_contain_text("재발급")     # 처리된 신규 신청에 재발급 안내가 붙지 않는다

        # ── 3. 시민 A: 자동 받기 → ② 보낼 정보 4가지 동의 → ③ 지원금 150,000원 ───────────────────
        text = citizen_consent_and_apply(a)
        assert "지원금 150,000원이 들어왔습니다." in text and "iM뱅크에는 이름·소득을 보내지 않았습니다." in text, text
        expect(tid(a, "apply-result")).to_have_attribute("data-result", "granted")
        tid(a, "result-home").click()
        expect(tid(a, "balance")).to_have_text("150,000원")
        expect(tid(a, "home")).to_have_attribute("data-state", "ENROLLED")
        tid(a, "tab-history").click()
        tid(a, "history-tab-log").click()
        expect(tid(a, "log-item")).to_have_count(1)
        expect(tid(a, "log-item")).to_contain_text("iM뱅크에 4가지")

        # ── 4. 단말 M1: 8,000원 결제 요청 → 6자리 번호 ────────────────────────────────────────
        pos1 = shots.add("pos-m1", pos_ctx(m1["shop_id"]))
        expect(tid(pos1, "pos-shop-name")).to_contain_text(m1["name"])
        code = pos_request(pos1, 8000)

        # ── 5. 시민 A: 번호 입력 → "○○식당에 8,000원을 결제할까요?" → 승인 ─────────────────────────
        expect(citizen_pay(a, code)).to_have_text(f"{m1['name']}에 8,000원을 결제할까요?")
        expect(tid(a, "pay-confirm").locator("xpath=../..")).to_contain_text("결제 후 남는 금액 142,000원")
        text = citizen_approve(a)
        m = re.search(r"승인번호 (A[0-9A-Fa-f]{8})", text)
        assert m and "남은 금액 142,000원" in text, text
        approval_no = m.group(1)
        citizen_home(a)
        expect(tid(a, "balance")).to_have_text("142,000원")

        # ── 6. 단말 M1: 결제 승인 8,000원 · 오늘 1건 · 정산 대기 8,000원(손님 정보 없음) ────────────
        expect(tid(pos1, "pay-status")).to_have_attribute("data-status", "approved", timeout=SLOW)
        expect(tid(pos1, "pay-status")).to_contain_text("결제 승인 8,000원")
        expect(tid(pos1, "approval-no")).to_have_text(approval_no)
        assert "142,000" not in pos1.locator("main").inner_text()
        pos_today(pos1)
        expect(tid(pos1, "today-total")).to_have_text("1건 · 8,000원")
        expect(tid(pos1, "receivable")).to_have_text("8,000원")
        expect(tid(pos1, "sale-row")).to_have_count(1)

        # ── 7. 시민 B(이도윤, 아동 3명): 1–3 반복 → 450,000원, 단말 M2 에서 9,000원 결제 ────────────
        b_old = shots.add("citizen-b-old", citizen_ctx())
        citizen_request(b_old, "R-102")
        issuer_approve(issuer, "이도윤")
        text = citizen_consent_and_apply(b_old)
        assert "지원금 450,000원이 들어왔습니다." in text, text
        tid(b_old, "result-home").click()
        expect(tid(b_old, "balance")).to_have_text("450,000원")
        pos2 = shots.add("pos-m2", pos_ctx(m2["shop_id"]))
        code = pos_request(pos2, 9000)
        expect(citizen_pay(b_old, code)).to_have_text(f"{m2['name']}에 9,000원을 결제할까요?")
        text = citizen_approve(b_old)
        assert "남은 금액 441,000원" in text, text
        expect(tid(pos2, "pay-status")).to_have_attribute("data-status", "approved", timeout=SLOW)
        expect(tid(pos2, "pay-status")).to_contain_text("결제 승인 9,000원")

        # ── 8. 시민 B 새 폰: [폰을 바꿨거나 지갑이 지워졌어요] → 새 지갑 → 본인 확인 → 분실 신고 재발급 신청 ──
        b_new = shots.add("citizen-b-new", citizen_ctx())
        tid(b_new, "recover-start").click()
        tid(b_new, "wallet-create").click()
        tid(b_new, "verify-start").click()
        tid(b_new, "resident-R-102").click()
        expect(tid(b_new, "reissue-reason")).to_have_value("phone_lost")
        tid(b_new, "reissue-submit").click()
        expect(tid(b_new, "request-status")).to_contain_text("분실 신고를 접수했습니다")
        expect(tid(b_new, "journey-step-3")).to_contain_text("남은 지원금 이 폰으로 옮기기")
        b_new.evaluate("location.hash = '#/pay'")                                # 옮기는 중인 새 폰의 결제 화면 — '지원 받기'로 보내지 않는다(다시 신청하면 새 가구)
        expect(tid(b_new, "pay-no-credential")).to_contain_text("옮기는 중")
        b_new.get_by_role("link", name="진행 상황 보기").click()                   # ① 화면으로 되돌아간다 — 서구청 승인 뒤 그 화면만 ②로 넘어간다
        expect(tid(b_new, "request-status")).to_contain_text("분실 신고를 접수했습니다")

        # ── 9. 서구청: 재발급 상세 → 본인 확인 → [분실 신고 접수] → 예전 폰 멈춤 → [재발급 승인] → 새 폰으로 옮김 ──
        detail = issuer_open_request(issuer, "이도윤")
        expect(detail).to_contain_text("이전 증명의 지갑 키와 새 지갑 키가 다릅니다")
        expect(detail).to_contain_text("승인하면 남은 지원금 441,000원이 새 지갑으로 옮겨집니다.")
        expect(tid(issuer, "action-approve")).to_be_disabled()
        expect(tid(issuer, "action-stop-previous")).to_be_disabled()
        tid(issuer, "identity-checked").check()
        tid(issuer, "identity-method").select_option("전화")
        issuer.locator("#id-detail").fill("등록 연락처로 통화")
        tid(issuer, "action-stop-previous").click()
        confirm(issuer, {"reason-input": "새 폰 신고 — 등록 연락처 통화로 확인"}, expect_text="되돌릴 수 없습니다")
        result_line(issuer, "을 멈췄습니다")
        citizen_home(b_old)
        b_old.reload()
        expect(tid(b_old, "blocked-reason")).to_contain_text("분실 신고로 이 폰의 증명을 멈췄습니다", timeout=SLOW)
        expect(tid(b_old, "contact-info")).to_be_visible()
        assert "등록 연락처 통화로 확인" not in b_old.locator("body").inner_text()     # 내부 메모는 시민에게 보이지 않는다

        detail = issuer_open_request(issuer, "이도윤")
        expect(detail).to_contain_text("본인 확인을 마쳤습니다")
        tid(issuer, "action-approve").click()
        confirm(issuer, expect_text="남은 지원금 441,000원이 새 지갑으로 옮겨집니다.")
        result_line(issuer, "발급했습니다")
        text = citizen_consent_and_apply(b_new)
        assert "남은 지원금 441,000원을 이 폰으로 옮겼습니다." in text and "새로 지급된 돈은 없습니다." in text, text
        expect(tid(b_new, "apply-result")).to_have_attribute("data-result", "rebound")
        tid(b_new, "result-home").click()
        expect(tid(b_new, "balance")).to_have_text("441,000원")
        b_old.reload()
        expect(tid(b_old, "blocked-reason")).to_have_attribute("data-reason", "MOVED_AWAY", timeout=SLOW)
        expect(tid(b_old, "blocked-reason")).to_contain_text("이 지갑의 지원금은 재발급된 새 지갑으로 옮겨졌습니다.")

        # ── 10. 서구청: 발급 대장 → 시민 A 증명 폐기(자격 사유 · 대상자에게 보일 사유) ──────────────
        tid(issuer, "nav-issuer.ledger").click()
        row = issuer.locator("tr", has_text="R-101").filter(has=issuer.get_by_test_id("action-revoke")).first
        row.get_by_test_id("action-revoke").click()
        dlg = issuer.locator("dialog.dialog[open]")
        dlg.get_by_test_id("public-reason-input").fill("가구 소득이 지원 기준을 넘었습니다.")
        expect(dlg.get_by_test_id("confirm-ok")).to_be_disabled()               # 폐기 분류를 고르기 전
        dlg.get_by_test_id("revoke-category").select_option(label="소득 기준 초과")
        assert dlg.get_by_test_id("revoke-category").input_value() == "eligibility"
        expect(dlg).to_contain_text("대상 아님")
        confirm(issuer, {"public-reason-input": "가구 소득이 지원 기준을 넘었습니다.", "reason-input": "10월 소득 재조사 결과"},
                expect_text="되돌릴 수 없습니다")
        result_line(issuer, "폐기했습니다")
        expect(tid(issuer, "result-line")).to_contain_text("이 증명의 지원금 사용이 멈췄습니다")

        # ── 11. 시민 A: 홈의 막힘 띠(날짜·사유·이의 신청 안내) → 결제 시도 거절 / 단말은 "고객 쪽" 한 줄 ──
        code = pos_request(pos1, 5000)
        # 단말을 새로고침해도 진행 중 요청을 잃지 않는다 — 결제 화면의 [번호 다시 보기]로 대기 화면에 돌아간다
        tid(pos1, "nav-sale").click()
        pos1.reload()
        tid(pos1, "pending-link").click()
        expect(tid(pos1, "pay-status")).to_have_attribute("data-status", "waiting")
        expect(tid(pos1, "pay-code")).to_have_text(f"{code[:3]} {code[3:]}")
        citizen_home(a)
        a.reload()
        band = tid(a, "blocked-reason")
        expect(band).to_have_attribute("data-reason", "REVOKED", timeout=SLOW)
        expect(band).to_contain_text("서구청이 증명을 폐기해 지원금 사용이 멈췄습니다. 사유: 가구 소득이 지원 기준을 넘었습니다.")
        assert DATE.search(band.inner_text()), band.inner_text()
        assert "10월 소득 재조사" not in a.locator("body").inner_text()     # 내부 메모는 보이지 않는다
        expect(tid(a, "appeal-info")).to_be_visible()
        for again in ("journey-start", "apply-start", "request-again", "reissue-key"):
            expect(tid(a, again)).to_have_count(0)                               # 재신청 버튼 없음
        tid(a, "appeal-info").click()
        expect(tid(a, "info-sheet")).to_contain_text("가구 소득이 지원 기준을 넘었습니다.")
        tid(a, "sheet-close").click()
        expect(tid(a, "balance-blocked")).to_contain_text("폐기")                  # 막힌 잔액 카드 — 사용 기한·한도·[쓸 수 있는 곳] 대신 한 줄
        expect(tid(a, "places-link")).to_have_count(0)
        citizen_pay(a, code)
        expect(tid(a, "pay-blocked")).to_be_visible()
        assert "primary" not in (tid(a, "pay-confirm").get_attribute("class") or "")   # 막힌 지갑이면 [결제 승인]은 주 단추가 아니다
        text = citizen_approve(a)
        expect(tid(a, "pay-result")).to_have_attribute("data-result", "failed")
        assert "폐기" in text and "[사유 보기]" not in text, text                   # 없는 단추를 가리키지 않는다
        expect(tid(a, "pay-retry")).to_have_count(0)                              # 되돌릴 수 없는 실패에 재시도를 권하지 않는다
        assert "primary" in (tid(a, "pay-home").get_attribute("class") or "")      # [홈으로]가 주 단추
        expect(tid(pos1, "pay-attempt-note")).to_contain_text("고객 쪽", timeout=SLOW)
        expect(tid(pos1, "pay-status")).to_have_attribute("data-status", "waiting")
        for word in ("폐기", "자격", "Revoked"):
            assert word not in pos1.locator("main").inner_text(), word
        tid(pos1, "pay-cancel").click()
        expect(tid(pos1, "pay-status")).to_have_attribute("data-status", "cancelled")

        # ── 12. iM뱅크: 부정 의심 검토 → 분석 → 정지 권고 1위 → 결제 기록 탭 → 확인 항목 → 이용 정지 ─────
        op = shots.add("operator", admin_ctx("operator"))
        expect(tid(op, "todo-operator.review")).to_be_visible()
        tid(op, "nav-operator.review").click()
        tid(op, "action-scan").click()
        confirm(op)
        result_line(op, "분석했습니다")
        expect(op.locator("body")).not_to_contain_text("AI")
        first = op.locator(".queue-item", has_text="정지 권고").first
        suspect = first.get_attribute("data-testid").removeprefix("row-")
        assert suspect not in (m1["shop_id"], m2["shop_id"])
        first.click()
        expect(tid(op, "action-suspend")).to_be_disabled()                       # 결제 기록을 열기 전
        tid(op, "tab-payments").click()
        expect(tid(op, "checked-payments")).to_be_visible()
        expect(tid(op, "action-suspend")).to_be_disabled()                       # 확인 항목을 고르기 전
        tid(op, "checked-payments").check()
        tid(op, "checked-limit_share").check()
        expect(tid(op, "action-suspend")).to_be_enabled()
        tid(op, "action-suspend").click()
        confirm(op, {"public-reason-input": "결제 기록 확인 중입니다.", "reason-input": "한도 결제 몰림 확인, 소명 요청"})
        line = result_line(op, "이용을 정지했습니다")
        case = re.search(r"사건 번호 (검토-\d{8}-\d{4})", line)
        assert case, line
        tid(op, "tab-decisions").click()
        expect(tid(op, "review-detail")).to_contain_text(E2E_STAFF["operator"])
        expect(tid(op, "review-detail")).to_contain_text("한도 결제 몰림 확인")

        # ── 13. 단말: 정지된 모의 가맹점 → 정지 띠(정지일·사건 번호·사유·소명 안내), 결제 요청 꺼짐 ─────────
        pos3 = shots.add("pos-suspended", pos_ctx(suspect))
        banner = tid(pos3, "suspended-banner")
        expect(banner).to_contain_text("이용 정지 중")
        expect(banner).to_contain_text(case.group(1))
        expect(banner).to_contain_text("결제 기록 확인 중입니다.")
        expect(banner).to_contain_text("소명")
        assert DATE.search(banner.inner_text()), banner.inner_text()
        assert "한도 결제 몰림" not in pos3.locator("body").inner_text()         # 내부 메모는 가맹점에 보이지 않는다
        expect(tid(pos3, "request-pay")).to_be_disabled()

        # ── 14. iM뱅크: 정산 → M1·M2 선택 → 일괄 정산 → 단말 M1 정산 대기 0 · 정산 내역 1행 ────────────────
        tid(op, "nav-operator.settlement").click()
        tid(op, f"settle-select-{m1['shop_id']}").check()
        tid(op, f"settle-select-{m2['shop_id']}").check()
        tid(op, "action-settle-batch").click()
        confirm(op, expect_text="17,000원")
        result_line(op, "정산했습니다")
        rows = tid(op, "settle-result-row")
        expect(rows).to_have_count(2)
        expect(rows.filter(has_text=m1["name"])).to_contain_text("8,000원")
        expect(rows.filter(has_text=m2["name"])).to_contain_text("9,000원")
        pos_today(pos1)                                                          # 취소 화면에서 오늘 매출로
        expect(tid(pos1, "receivable")).to_have_text("0원")
        expect(tid(pos1, "settlement-row")).to_have_count(1)
        expect(tid(pos1, "settlement-row")).to_contain_text("8,000원")

        # ── 15. 대구시: 예산 현황 → 발급기관 정지 → 시민 B 결제 거절 → 재개 → 다시 결제(436,000원) ─────────
        city = shots.add("city", admin_ctx("city"))
        tid(city, "nav-city.budget").click()
        expect(tid(city, "budget-figure-budget_use")).to_contain_text("600,000원 / 30,000,000원")
        expect(tid(city, "ledger-integrity")).to_contain_text("장부 정합성 ✓")
        tid(city, "nav-city.issuers").click()
        tid(city, "action-issuer-suspend").click()
        confirm(city, {"reason-input": "발급 절차 점검"}, expect_text="서구청의 폐기도 막힙니다")
        result_line(city, "정지했습니다")

        code = pos_request(pos2, 5000)
        citizen_pay(b_new, code)
        expect(tid(b_new, "pay-blocked")).to_contain_text("대구시가 발급기관을 확인하고 있습니다")
        text = citizen_approve(b_new)
        assert "대구시가 발급기관을 확인하고 있습니다" in text, text
        expect(tid(pos2, "pay-attempt-note")).to_contain_text("고객 쪽", timeout=SLOW)
        expect(tid(pos2, "pay-status")).to_have_attribute("data-status", "waiting")

        tid(city, "action-issuer-resume").click()
        confirm(city, {"reason-input": "점검 완료, 재개"})
        result_line(city, "다시 신뢰 목록에 올렸습니다")
        tid(b_new, "pay-retry").click()                                          # 요청은 열려 있다 — 같은 번호로 다시
        expect(tid(b_new, "pay-blocked")).to_have_count(0)
        text = citizen_approve(b_new)
        assert "남은 금액 436,000원" in text, text
        expect(tid(pos2, "pay-status")).to_have_attribute("data-status", "approved", timeout=SLOW)
        expect(tid(pos2, "pay-status")).to_contain_text("결제 승인 5,000원")

        # ── 17. 감사(읽기 전용): 확인할 일 0건 → 지급 건 추적(Granted 2 · Rebound 1) → 관리 조치 기록 ────────
        aud = shots.add("auditor", admin_ctx("auditor"))
        expect(tid(aud, "todo-audit.exceptions")).to_contain_text("0")
        expect(aud.locator("main")).to_contain_text("확인할 예외가 없습니다")
        expect(tid(aud, "exception-row")).to_have_count(0)
        tid(aud, "nav-audit.grants").click()
        grants = tid(aud, "grant-trace-row")
        expect(grants).to_have_count(3)
        expect(grants.filter(has_text="재연결")).to_have_count(1)
        for i in range(3):
            assert "확인 필요" not in grants.nth(i).inner_text(), grants.nth(i).inner_text()   # 공개 기록 형식 통과
        for i in range(3):
            grants.nth(i).click()
            det = tid(aud, "grant-detail")
            expect(det).to_contain_text("③ iM뱅크 지원 신청 기록과 재검증")
            expect(det).not_to_contain_text("✕")
            expect(det).not_to_contain_text("발급대장에 없음")
        expect(aud.locator("button[data-testid^='action-']")).to_have_count(0)    # 상태를 바꾸는 단추가 없다
        tid(aud, "nav-audit.actions").click()
        log = tid(aud, "action-log-row")
        expect(log.first).to_be_visible()
        expected = {   # 2·7·9·10·12·14·15 의 조치와 담당자 이름
            "발급 승인": (E2E_STAFF["issuer"], 3), "분실 신고 접수": (E2E_STAFF["issuer"], 1), "폐기": (E2E_STAFF["issuer"], 1),
            "결제 분석": (E2E_STAFF["operator"], 1), "가맹점 정지": (E2E_STAFF["operator"], 1),
            "정산": (E2E_STAFF["operator"], 1), "발급기관 정지": (E2E_STAFF["city"], 1), "발급기관 재개": (E2E_STAFF["city"], 1),
        }
        texts = [log.nth(i).inner_text() for i in range(log.count())]
        for label, (staff, at_least) in expected.items():
            hits = [t for t in texts if re.search(rf"\t{re.escape(label)}\t", "\t" + t.replace("\n", "\t") + "\t") and staff in t]
            assert len(hits) >= at_least, (label, staff, texts)
        assert not any("담당자 기록 없음" in t for t in texts), texts

        # ── 16. iM뱅크: 사업 종료(되돌릴 수 없어 맨 끝) → 체인 시각 이동 → 미사용 잔액 소각 ───────────────────
        tid(op, "nav-operator.program").click()
        expect(tid(op, "action-burn")).to_be_disabled()
        tid(op, "action-advance").click()
        confirm(op, expect_text="되돌릴 수 없습니다")
        result_line(op, "종료일 뒤로 옮겼습니다")
        tid(op, "action-burn").click()
        confirm(op)
        line = result_line(op, "소각(반납)했습니다")
        assert "578,000원" in line and "주소 2곳" in line, line
        citizen_home(b_new)
        b_new.reload()
        expect(tid(b_new, "blocked-reason")).to_contain_text("지원 기간이 끝났습니다", timeout=SLOW)
        tid(aud, "refresh").click()
        expect(tid(aud, "action-log-row").filter(has_text="미사용 잔액 소각")).to_have_count(1)


def test_consent_double_tap_still_shows_result(server, citizen_ctx, admin_ctx):
    """[동의하고 신청] 더블탭 회귀(APP-01): 둘째 탭이 결과 화면을 다시 그려 ③ 결과(프라이버시 문장)를 건너뛰지 않고,
    지원 신청(POST /api/citizen/applications)은 한 번만 간다. 앞 시험이 사업을 끝냈으므로 시연 세계를 처음 상태로 되돌린 뒤 한다."""
    a = citizen_ctx()
    assert a.request.post(server.url + "/api/demo/reset", data={}).ok
    a.goto(server.url + "/app")
    posts = []
    a.context.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/api/citizen/applications") else None)
    citizen_request(a, "R-101")
    rid = a.request.get(server.url + "/api/citizen/office/me").json()["requests"][0]["request_id"]
    issuer = admin_ctx("issuer")
    ok = issuer.request.post(server.url + f"/api/admin/issuer/requests/{rid}/approve", data={})
    assert ok.ok, ok.text()

    expect(tid(a, "apply-consent")).to_be_visible(timeout=SLOW)   # 승인을 보고 증명을 스스로 받아 ② 로 넘어온다
    tid(a, "apply-consent").check()
    tid(a, "apply-submit").dblclick()
    result = tid(a, "apply-result")
    expect(result).to_be_visible(timeout=SLOW)
    expect(result).to_have_attribute("data-result", "granted")
    expect(result).to_contain_text("지원금 150,000원이 들어왔습니다.")
    expect(result).to_contain_text("iM뱅크에는 이름·소득을 보내지 않았습니다.")
    expect(tid(a, "journey-step-3")).to_have_class(re.compile(r"\bdone\b"))
    assert posts == [server.url + "/api/citizen/applications"], posts
    tid(a, "result-home").click()
    expect(tid(a, "home")).to_have_attribute("data-state", "ENROLLED")
    expect(tid(a, "balance")).to_have_text("150,000원")
