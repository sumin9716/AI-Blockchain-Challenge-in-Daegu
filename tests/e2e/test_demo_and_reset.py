"""기존 통합 시연 화면(/demo) 보존과 시민 앱의 특수 상태(설계 8.3 test_demo_and_reset, 7장 · 3.2.1).

별도 서버 프로세스(모듈마다)에서 돈다 — capture_demo.py 의 사업 종료(체인 시각 이동)와 /demo 의 '처음부터 다시'가
test_full_flow 의 상태를 건드리지 않게.

1. scripts/capture_demo.py 가 이 서버를 상대로 8단계와 녹화 모드 패스까지 끝까지 간다(옮기기 전과 같은 결과).
2. /demo?present=1 의 "다음 →" 3번(지원 찾기·발급·제시·지급) — flowItems().length = 12 이고, 단계 이름이
   docs/presentation/record_demo.py 의 머무는 시간 표(DWELL)와 같다 → 지급 150,000원.
3. 시민 C(R-101)가 시민 앱으로 150,000원을 받는다 → 서구청 서명키 유출 대응 교체 → 홈 KEY_UNTRUSTED 띠 →
   [증명 다시 받기] → 서구청 승인(본인 확인 체크 없음) → 같은 주소로 다시 연결, 잔액 그대로.
4. 서구청 발급 대장 · iM뱅크 지급 내역에서 /demo 항목에 "통합 시연 화면" 배지.
5. /demo 의 '처음부터 다시' → 시민 C 홈 WORLD_RESET 문구·[처음부터 다시 신청], 관리자 화면은 로그인 화면과 초기화 안내.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect  # noqa: E402

from _steps import (SLOW, Shots, admin_login, citizen_consent_and_apply, citizen_home, citizen_request, confirm,  # noqa: E402
                    issuer_approve, issuer_open_request, result_line, tid)
from conftest import REPO, chromium_executable, free_port  # noqa: E402

sys.path.insert(0, str(REPO / "docs" / "presentation"))
import record_demo  # noqa: E402  (녹화 스크립트의 "다음" 단추·기다리기·단계별 머무는 시간 표를 그대로 쓴다)

DEMO_VIEWPORT = {"width": 1440, "height": 900}
CAPTURE_STEPS = ["1_match", "2_issue", "3_enroll", "4_pay", "4b_pay_outside", "5_revoke", "6_reverify",
                 "6b_pay_after_revoke", "7_scan", "7b_suspend", "7c_pay_suspended", "8_end", "9_present_mode"]


def _demo_page(new_context, server):
    """/demo 를 여는 1440×900 화면. Google Fonts 는 빈 응답으로 바꿔 끼운다(오프라인 CI 에서도 콘솔 오류가 없게 — 화면 동작과 무관)."""
    ctx = new_context(viewport=DEMO_VIEWPORT, base_url=server.url)
    ctx.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(status=200, content_type="text/css", body=""))
    ctx.route("https://fonts.gstatic.com/**", lambda route: route.fulfill(status=204, body=""))
    return ctx.new_page()


def test_capture_demo_runs_to_the_end(server, pw, tmp_path):
    """옮긴 /demo 를 scripts/capture_demo.py 가 처음부터 끝까지(8단계 + 녹화 모드) 그대로 돌린다."""
    # 샌드박스 없이 띄운다 — root 가 아닌 CI(ubuntu 24.04 의 사용자 네임스페이스 제한)에서도 크롬이 뜨게
    env = dict(os.environ, DEMO_URL=server.url, CHROME=chromium_executable(pw), CHROME_PORT=str(free_port()),
               CHROME_FLAGS="--no-sandbox", TZ="Asia/Seoul", PYTHONIOENCODING="utf-8")
    run = subprocess.run([sys.executable, str(REPO / "scripts" / "capture_demo.py"), str(tmp_path)], cwd=str(REPO), env=env,
                         capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
    results = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    steps = {s["key"]: s for s in results["steps"]}
    assert [s["key"] for s in results["steps"]] == CAPTURE_STEPS

    enroll = steps["3_enroll"]["snapshot"]["verification"]
    assert enroll["ok"] is True and all(s["state"] == "ok" for s in enroll["steps"]), enroll
    assert steps["4_pay"]["snapshot"]["lastPay"]["ok"] is True
    assert steps["4b_pay_outside"]["snapshot"]["lastPay"]["ok"] is False             # 화이트리스트 밖
    assert steps["6_reverify"]["snapshot"]["verification"]["ok"] is False           # 폐기된 증명
    assert steps["6b_pay_after_revoke"]["snapshot"]["lastPay"]["ok"] is False
    assert steps["7c_pay_suspended"]["snapshot"]["lastPay"]["ok"] is False
    assert steps["8_end"]["snapshot"]["state"]["program"]["ended"] is True
    present = steps["9_present_mode"]["snapshot"]
    assert present["present"] and present["flow"] == 3 and present["flow_total"] == 12, present
    for name in ("00_start.png", "03_enroll.png", "07_full.png", "08_end.png", "09_present_mode.png"):
        assert (tmp_path / name).stat().st_size > 10_000, name


def test_demo_present_mode_and_citizen_special_states(server, citizen_ctx, admin_ctx, new_context):
    with Shots() as shots:
        # ── 1. /demo 녹화 모드: 처음부터 다시(녹화 스크립트처럼) → "다음 →" 3번 → 지급 150,000원 ────────────────
        demo = shots.add("demo", _demo_page(new_context, server))
        assert demo.request.post(server.url + "/api/demo/reset", data={}).ok
        demo.goto(server.url + "/?present=1")                                    # 옛 녹화 주소 → /demo?present=1
        assert demo.url.endswith("/demo?present=1"), demo.url
        demo.wait_for_function("() => typeof S !== 'undefined' && !!S.state")
        assert demo.evaluate("() => flowItems().length") == 12
        labels = demo.evaluate("() => flowItems().map((f) => f.label)")
        assert labels == list(record_demo.DWELL), labels                         # 녹화 스크립트의 단계 표와 같은 순서
        for _ in range(3):
            demo.click(record_demo.NEXT_BTN)
            record_demo.wait_idle(demo)
        assert demo.evaluate("() => S.flow") == 3
        assert demo.evaluate("() => S.verification && S.verification.ok") is True
        expect(demo.locator("#wallet")).to_contain_text("150,000")

        # ── 2. 시민 C(박서연): 시민 앱으로 신청 → 서구청 승인 → ② → ③ 150,000원 ───────────────────────────────
        c = shots.add("citizen-c", citizen_ctx())
        citizen_request(c, "R-101")
        issuer = shots.add("issuer", admin_login(new_context, server, "issuer"))
        issuer_approve(issuer, "박서연")
        text = citizen_consent_and_apply(c)
        assert "지원금 150,000원이 들어왔습니다." in text, text
        tid(c, "result-home").click()
        expect(tid(c, "balance")).to_have_text("150,000원")
        address = c.evaluate("async () => (await DaeguWallet.status()).address")

        # ── 3. 서구청 서명키 유출 대응 교체 → 시민 C 홈 KEY_UNTRUSTED → [증명 다시 받기] → 같은 주소로 다시 연결 ──────
        tid(issuer, "nav-issuer.keys").click()
        tid(issuer, "action-rotate-compromised").click()
        confirm(issuer, {"reason-input": "서명키 유출 의심 — 시험 교체"}, expect_text="그 지원금 사용이 바로 멈춥니다")
        result_line(issuer, "서명키를 바꿨습니다")
        c.reload()
        band = tid(c, "blocked-reason")
        expect(band).to_have_attribute("data-reason", "KEY_UNTRUSTED", timeout=SLOW)
        expect(band).to_contain_text("서구청 서명이 바뀌어 증명을 새로 받아야 합니다.")
        tid(c, "reissue-key").click()
        expect(tid(c, "request-status")).to_contain_text("서구청이 확인하고 있습니다", timeout=SLOW)
        detail = issuer_open_request(issuer, "박서연")
        expect(detail).to_contain_text("지갑 키가 그대로입니다")
        expect(tid(issuer, "identity-checked")).to_have_count(0)                # 본인 확인 체크 없이
        expect(tid(issuer, "action-approve")).to_be_enabled()
        tid(issuer, "action-approve").click()
        confirm(issuer)
        result_line(issuer, "발급했습니다")
        text = citizen_consent_and_apply(c)
        assert "새 증명으로 다시 연결했습니다. 남은 지원금 150,000원을 다시 쓸 수 있습니다." in text, text
        expect(tid(c, "apply-result")).to_have_attribute("data-result", "rebound")
        tid(c, "result-home").click()
        expect(tid(c, "balance")).to_have_text("150,000원")
        expect(tid(c, "home")).to_have_attribute("data-overlay", "")
        assert c.evaluate("async () => (await DaeguWallet.status()).address") == address   # 같은 지갑 주소

        # ── 4. /demo 의 지급·증명에 "통합 시연 화면" 배지 — 서구청 발급 대장 · iM뱅크 지급 내역 ────────────────────
        tid(issuer, "nav-issuer.ledger").click()
        expect(issuer.locator("tr", has_text="통합 시연 화면").first).to_be_visible()
        expect(issuer.locator("tr", has_text="시민 앱").first).to_be_visible()
        op = shots.add("operator", admin_ctx("operator"))
        tid(op, "nav-operator.grants").click()
        expect(op.locator("tr", has_text="통합 시연 화면").first).to_be_visible()
        expect(op.locator("tr", has_text="시민 앱").first).to_be_visible()

        # ── 5. /demo 의 '처음부터 다시' → 시민 C 는 WORLD_RESET, 관리자 화면은 로그인 화면과 초기화 안내 ───────────
        demo.click("#reset")
        demo.wait_for_function("() => S.busy === null && S.flow === 0")
        citizen_home(c)
        c.reload()
        band = tid(c, "blocked-reason")
        expect(band).to_have_attribute("data-reason", "WORLD_RESET", timeout=SLOW)
        expect(band).to_contain_text("시연 환경이 새로 시작되어 이 증명은 더 이상 쓸 수 없습니다.")
        expect(tid(c, "restart")).to_have_text("처음부터 다시 신청")
        for page in (issuer, op):
            expect(tid(page, "login-notice")).to_contain_text("로그인 시간이 지났거나 시연 환경이 초기화됐습니다", timeout=SLOW)
            expect(tid(page, "login-submit")).to_be_visible()
        tid(c, "restart").click()
        confirm(c)
        expect(tid(c, "home")).to_have_attribute("data-state", "READY", timeout=SLOW)
