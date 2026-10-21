"""제품 화면 캡처 — 기관 콘솔(iM뱅크 검토 · 서구청 재발급 · 정산 · 사업 종료 · 대구시 예산 · 감사 기록)과 단말 정산 화면을 실제 브라우저로
눌러 PNG 로 남긴다. 발표 자료(docs/presentation/build_deck.js)의 썸네일 원본이다(docs/screens/apps).

동선(tests/e2e/test_full_flow.py 의 1–17 을 줄인 것 — 모든 조작은 화면의 data-testid 로 누른다):
  1 시민 A(박서연 R-101): 지갑 → 모의 본인확인 → 서구청 자격 확인 신청 → 서구청 발급 승인 → 정보 4가지 동의 → 지원금 150,000원
  2 단말 M1 8,000원 요청 → 시민 A 승인(남은 금액 142,000원)
  3 시민 B(이도윤 R-102): 같은 흐름 → 450,000원 → 단말 M2 9,000원 결제(441,000원)
  4 시민 B 새 폰: [폰을 바꿨거나 지갑이 지워졌어요] → 새 지갑 → 같은 가구 번호로 이어 하기 → 분실 신고 재발급 신청
  5 서구청: 재발급 상세(본인 확인 체크 · [분실 신고 접수] · '승인하면 남은 지원금 …원이 새 지갑으로 옮겨집니다')  ▶ ops-reissue-detail.png
    → 분실 신고 접수(예전 폰 멈춤) → 재발급 승인 → 새 폰이 441,000원을 받음 → 발급 대장에서 시민 A 증명 폐기(자격 사유)
  6 iM뱅크: 부정 의심 검토 → [지난 30일 결제 분석] → 대기열(정지 권고 · 확인 필요 · 소명 대기 칩)  ▶ admin-operator-review-queue.png
    → 첫 '정지 권고' 가맹점 → 이유(걸린 규칙 · 이 가맹점 · 같은 업종 중앙값)  ▶ admin-operator-review.png
    → 결제 기록 확인 → 이용 정지(사건 번호) → 소명 접수 → 정지 해제 → 결정 이력 탭  ▶ ops-decisions.png
  7 iM뱅크: 정산 → M1·M2 일괄 정산(모의 이체 번호)  ▶ ops-settlement.png ; 단말 M1 오늘 매출·정산 내역 1행  ▶ ops-pos-settlement.png
  8 대구시: 예산 현황(지급/예산 · 장부 정합성 ✓ 대조식 3개)  ▶ ops-city-budget.png
  9 iM뱅크: 사업 종료(체인 시각 이동 · 공개 시연 확인 체크) → 미사용 잔액 소각  ▶ ops-program-end.png
 10 감사(읽기 전용): 관리 조치 기록(발급 승인 · 분실 신고 접수 · 폐기 · 결제 분석 · 가맹점 정지 · 소명 접수 · 정지 해제 · 정산 · 소각)  ▶ ops-audit-actions.png

서버: 공개 시연 서버(render.yaml)와 같은 설정 — 로컬 장부(CHAIN_MODE=local) · 규칙 매칭(MATCHING_ENGINE=rule) · PUBLIC_DEMO=1 ·
DEMO_API_ENABLED=0 · SERVE_SELFTEST=0. 관리자 비밀번호 4개와 단말 PIN 은 실행할 때마다 secrets 로 새로 만들고(20자 · 서로 다름 · PIN 8자리)
출력·저장하지 않는다. 로그인은 API 로 하므로 비밀번호 입력 화면은 찍히지 않는다. 저장소 .env 의 체인 키·주소(OPERATOR_PRIVATE_KEY ·
RPC_URL · EXPLORER_URL)는 빈 값으로 덮어 서버 프로세스에 넘기지 않는다. 담당자 이름은 늘 같다(STAFF) — 캡처마다 같은 글자가 보이게.

화면 크기: 시민 앱 390×844(폰) · 기관 콘솔 1440×900 · 가맹점 단말 1024×768 — tests/e2e/conftest.py 와 같다. 콘솔·단말 캡처는 보이는 화면
그대로(full_page 아님)라 PNG 크기가 늘 1440×900 · 1024×768 이고, build_deck.js 의 자르기 좌표(픽셀)는 이 크기 기준이다.
화면에서 읽은 값(금액 · 사건 번호 · 모의 이체 번호 · 캡처마다 핵심 요소의 픽셀 상자)은 <work>/facts.json 에 남긴다 — 캡션과 자르기 좌표는
여기서 읽어 쓴다(지어내지 않는다). 공개 시연 모드의 가구 번호(R-101-001 처럼)와 모의 본인확인 안내가 그대로 보인다.

실행: cd <저장소> && PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers .venv/bin/python scripts/capture_app_screens.py --port 8723 --out <폴더>
  --out 기본값은 docs/screens/apps — 이미 있는 PNG 는 덮어쓰지 않는다(--force 를 주면 덮어쓴다).
  --work 를 주면 서버 로그·facts.json 을 그 폴더에 남긴다(기본: 임시 폴더, 끝나면 facts.json 경로만 알림).
필요: playwright(requirements-dev.txt) · Chromium(PLAYWRIGHT_CHROMIUM → /opt/pw-browsers/chromium) · Noto Sans CJK 글꼴.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[1]
OUT_DEFAULT = REPO / "docs" / "screens" / "apps"
KST = timezone(timedelta(hours=9))

CITIZEN_VP = {"width": 390, "height": 844}
CONSOLE_VP = {"width": 1440, "height": 900}
POS_VP = {"width": 1024, "height": 768}

SLOW = 30000            # 체인 거래 · 자동 받기(3초 폴링) · 단말 폴링(1초)을 기다리는 한도(ms)
SCAN_TIMEOUT = 180000   # 첫 분석은 모의 가맹점 120곳을 로컬 장부에 등록하느라 수십 초 걸린다

RESIDENT_A, NAME_A = "R-101", "박서연"      # 데모 주민(실존 인물 아님) — app/services/residents.py
RESIDENT_B, NAME_B = "R-102", "이도윤"
STAFF = {"issuer": "서구청 시연 담당", "operator": "iM뱅크 시연 담당", "city": "대구시 시연 담당", "auditor": "감사 시연 담당"}

# 결과 PNG 이름(docs/screens/apps) → 어느 화면
SHOTS = {
    "ops-reissue-detail.png": "서구청 — 재발급 상세(본인 확인 · 분실 신고 접수 · 남은 지원금 옮김)",
    "admin-operator-review-queue.png": "iM뱅크 — 분석 뒤 검토 대기열(정지 권고 · 확인 필요 · 소명 대기 칩)",
    "admin-operator-review.png": "iM뱅크 — 첫 정지 권고 가맹점의 이유(걸린 규칙 · 같은 업종 중앙값)",
    "ops-decisions.png": "iM뱅크 — 결정 이력(이용 정지 → 소명 접수 → 정지 해제 · 사건 번호)",
    "ops-settlement.png": "iM뱅크 — 일괄 정산 결과(모의 이체 번호)",
    "ops-pos-settlement.png": "가맹점 단말 — 정산 대기 0원 · 정산 내역 1행",
    "ops-city-budget.png": "대구시 — 예산 현황(지급/예산 · 장부 정합성 ✓ 대조식)",
    "ops-program-end.png": "iM뱅크 — 사업 종료(미사용 잔액 소각 결과)",
    "ops-audit-actions.png": "감사(읽기 전용) — 관리 조치 기록",
}


def log(msg: str) -> None:
    print(msg, flush=True)


# ── 서버 ────────────────────────────────────────────────────────────


def port_free(port: int) -> bool:
    """포트를 한 번 잡아 본다(app/__main__.py 와 같은 검사 — SO_REUSEADDR 로 TIME_WAIT 소켓은 '사용 중'으로 세지 않는다)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def strong_secrets() -> Dict[str, str]:
    """관리자 비밀번호 4개(20자 · 서로 다름)와 단말 PIN(8자리). 실행마다 새로 만들고 어디에도 남기지 않는다."""
    alphabet = string.ascii_letters + string.digits
    while True:
        out = {role: "".join(secrets.choice(alphabet) for _ in range(20)) for role in ("issuer", "operator", "city", "auditor")}
        if len(set(out.values())) == 4:
            break
    out["pin"] = "".join(secrets.choice(string.digits) for _ in range(8))
    return out


def server_env(port: int, sec: Dict[str, str]) -> dict:
    env = dict(os.environ)
    env.update({
        "CHAIN_MODE": "local",              # 로컬 장부(서버 안 EVM)
        "MATCHING_ENGINE": "rule",          # 외부 AI 호출 없이
        "PUBLIC_DEMO": "1",                 # 공개 시연 서버(render.yaml)와 같은 보호 장치
        "DEMO_API_ENABLED": "0",
        "SERVE_SELFTEST": "0",
        "HOST": "127.0.0.1",
        "PORT": str(port),
        "PUBLIC_HOST": "", "PUBLIC_ORIGIN": "", "RENDER_EXTERNAL_URL": "", "TRUSTED_PROXY": "",
        "SSL_CERTFILE": "", "SSL_KEYFILE": "",
        "OPERATOR_PRIVATE_KEY": "", "RPC_URL": "", "EXPLORER_URL": "",   # .env 의 시험망 키·주소를 넘기지 않는다
        "DAEGU_ANTHROPIC_API_KEY": "", "ANTHROPIC_API_KEY": "",          # 외부 AI 키도 넘기지 않는다(규칙 매칭)
        "ADMIN_PASSWORD_ISSUER": sec["issuer"], "ADMIN_PASSWORD_OPERATOR": sec["operator"],
        "ADMIN_PASSWORD_CITY": sec["city"], "ADMIN_PASSWORD_AUDITOR": sec["auditor"],
        "POS_PIN": sec["pin"],
        "PROGRAM_BUDGET": "30000000",
        "KB_LEEWAY_SECONDS": "60",
        "TZ": "Asia/Seoul",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    return env


class Server:
    """`python -m app` 을 정해진 포트에 별도 프로세스로 켠다(tests/e2e/conftest.py 와 같은 방식)."""

    def __init__(self, port: int, sec: Dict[str, str], log_path: Path, timeout: float = 120.0):
        if not port_free(port):
            raise SystemExit(f"포트 {port} 이 이미 사용 중입니다(--port 로 다른 포트).")
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.log_path = log_path
        with open(log_path, "w", encoding="utf-8") as fh:
            self.proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=str(REPO), env=server_env(port, sec),
                                         stdout=fh, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + timeout
        while True:
            if self.proc.poll() is not None:
                raise SystemExit(f"서버가 켜지지 않았습니다(종료 코드 {self.proc.returncode}):\n{self.tail()}")
            try:
                self.get_json("/api/citizen/program", timeout=2)
                return
            except (urllib.error.URLError, ConnectionError, OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                self.stop()
                raise SystemExit(f"서버가 {timeout:.0f}초 안에 응답하지 않았습니다:\n{self.tail()}")
            time.sleep(0.25)

    def tail(self, n: int = 3000) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-n:]
        except OSError:
            return ""

    def get_json(self, path: str, timeout: float = 10.0):
        with urllib.request.urlopen(self.url + path, timeout=timeout) as res:   # noqa: S310 - 로컬 서버
            return json.loads(res.read().decode("utf-8"))

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)


# ── 브라우저 ─────────────────────────────────────────────────────────


def chromium_path() -> Optional[str]:
    for cand in (os.environ.get("PLAYWRIGHT_CHROMIUM"), "/opt/pw-browsers/chromium"):
        if cand and Path(cand).exists():
            return cand
    return None


class Facts:
    """화면에서 읽은 값과 캡처별 핵심 요소의 픽셀 상자(캡션·자르기 좌표의 근거). 비밀값은 넣지 않는다."""

    def __init__(self):
        self.seen: Dict[str, object] = {}
        self.shots: Dict[str, dict] = {}
        self.problems: List[str] = []

    def watch(self, name: str, page) -> None:
        page.on("pageerror", lambda err: self.problems.append(f"[{name} 예외] {err}"))

        def on_console(msg):
            if msg.type == "error" and not re.match(r"^Failed to load resource: the server responded with a status of 4\d\d", msg.text):
                self.problems.append(f"[{name} 콘솔] {msg.text}")
        page.on("console", on_console)

        def on_response(res):
            if res.status >= 500:
                self.problems.append(f"[{name} {res.status}] {res.request.method} {re.sub(r'^https?://[^/]+', '', res.url.split('?')[0])}")
        page.on("response", on_response)


def box_of(locator) -> Optional[dict]:
    """보이는 화면 기준 픽셀 상자(정수) — full_page 가 아닌 캡처와 같은 좌표."""
    b = locator.bounding_box()
    if not b:
        return None
    return {"x": int(round(b["x"])), "y": int(round(b["y"])), "w": int(round(b["width"])), "h": int(round(b["height"]))}


def clean(text: str) -> str:
    return " ".join(text.split())


def capture(base: str, sec: Dict[str, str], out: Path, facts: Facts, chromium: str, force: bool) -> None:
    from playwright.sync_api import expect, sync_playwright

    def tid(page, name):
        return page.get_by_test_id(name)

    def pause(page, ms: int) -> None:
        page.wait_for_timeout(ms)

    def shot(page, name: str, boxes: Dict[str, object], note: str = "") -> None:
        """보이는 화면 그대로 저장 + 핵심 요소의 픽셀 상자를 facts 에 적는다."""
        if name not in SHOTS:
            raise SystemExit(f"모르는 캡처 이름: {name}")
        path = out / name
        if path.exists() and not force:
            raise SystemExit(f"{path} 가 이미 있습니다 — 덮어쓰려면 --force")
        page.evaluate("() => document.fonts.ready")
        pause(page, 350)
        page.screenshot(path=str(path), full_page=False)
        vp = page.viewport_size
        facts.shots[name] = {"what": SHOTS[name], "viewport": f"{vp['width']}x{vp['height']}", "note": note,
                             "boxes": {k: (box_of(v) if hasattr(v, "bounding_box") else v) for k, v in boxes.items()}}
        log(f"  캡처 {name} ({vp['width']}×{vp['height']})")

    def confirm(page, fields: Optional[dict] = None, expect_text: Optional[str] = None, checks: Optional[List[str]] = None) -> None:
        """열린 확인창의 칸을 채우고(체크도) [확인] — tests/e2e/_steps.confirm 과 같다."""
        dlg = page.locator("dialog.dialog[open]")
        expect(dlg).to_be_visible()
        if expect_text:
            expect(dlg).to_contain_text(expect_text)
        for k, v in (fields or {}).items():
            dlg.get_by_test_id(k).fill(v)
        for k in (checks or []):
            dlg.get_by_test_id(k).check()
        dlg.get_by_test_id("confirm-ok").click()
        expect(page.locator("dialog.dialog[open]")).to_have_count(0)

    def result_line(page, contains: str, timeout: int = SLOW) -> str:
        line = tid(page, "result-line")
        expect(line).to_contain_text(contains, timeout=timeout)
        if "fail" in (line.get_attribute("class") or ""):
            raise SystemExit("처리 실패: " + clean(line.inner_text()))
        return clean(line.inner_text())

    # ── 시민 앱 ──
    def citizen_request(page, resident: str) -> str:
        """첫 화면 → 지갑 → 모의 본인확인(카드) → 자격 확인 신청. 공개 시연이라 배정된 가구 번호(R-101-001 모양)를 돌려준다."""
        tid(page, "start").click()
        tid(page, "wallet-create").click()
        expect(tid(page, "wallet-ready")).to_be_visible()
        tid(page, "setup-next").click()
        expect(tid(page, "demo-identity-notice")).to_contain_text("시연용 모의 본인확인")
        tid(page, f"resident-{resident}").click()
        expect(tid(page, "request-credential")).to_be_visible()
        me = page.request.get(base + "/api/citizen/office/me").json()      # 같은 context 의 쿠키 — 가구 번호만 읽는다
        rid = me["resident"]["resident_id"]
        tid(page, "request-credential").click()
        expect(tid(page, "request-status")).to_contain_text("서구청이 확인하고 있습니다")
        return rid

    def citizen_consent_and_apply(page) -> str:
        """(서구청 승인 뒤 자동 받기) 동의 → 지원금 받기 → 결과 카드 글자. [홈으로]를 눌러 홈(잔액)으로 돌아온다."""
        expect(tid(page, "apply-consent")).to_be_visible(timeout=SLOW)
        expect(page.locator("#c-send")).to_contain_text("iM뱅크에 보낼 정보 4가지")
        tid(page, "apply-consent").check()
        tid(page, "apply-submit").click()
        result = tid(page, "apply-result")
        expect(result).to_be_visible(timeout=SLOW)
        text = clean(result.inner_text())
        tid(page, "result-home").click()
        expect(tid(page, "balance")).to_be_visible()
        return text

    def citizen_home(page) -> None:
        tid(page, "tab-home").click()
        expect(tid(page, "home")).to_be_visible()

    def citizen_pay(page, code: str) -> str:
        tid(page, "tab-pay").click()
        expect(tid(page, "pay-code-input").or_(tid(page, "pay-new")).first).to_be_visible(timeout=SLOW)
        if tid(page, "pay-new").is_visible():
            tid(page, "pay-new").click()
        tid(page, "pay-code-input").fill(code)
        tid(page, "pay-lookup").click()
        expect(tid(page, "pay-confirm")).to_be_visible()
        tid(page, "pay-confirm").click()
        result = tid(page, "pay-result")
        expect(result).to_have_attribute("data-result", "approved", timeout=SLOW)
        return clean(result.inner_text())

    # ── 단말 ──
    def pos_request(page, amount: int) -> str:
        expect(tid(page, "new-sale").or_(tid(page, "amount-input")).or_(tid(page, "nav-sale")).first).to_be_visible(timeout=SLOW)
        if tid(page, "new-sale").is_visible():
            tid(page, "new-sale").click()
        elif not page.url.endswith("#/sale"):
            tid(page, "nav-sale").click()
            page.wait_for_url("**#/sale")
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
        expect(tid(page, "pay-amount")).to_have_text(f"{amount:,}원")
        code = tid(page, "pay-code").inner_text().replace(" ", "")
        if not re.fullmatch(r"\d{6}", code):
            raise SystemExit("결제 번호 모양이 다릅니다.")
        return code

    # ── 콘솔 ──
    def issuer_open_request(page, resident_name: str):
        page.goto(base + "/admin#/issuer/requests")
        row = page.locator("tr[data-testid^='row-REQ']", has_text=resident_name).first
        for _ in range(10):
            try:
                expect(row).to_be_visible(timeout=1000)
                break
            except AssertionError:
                tid(page, "refresh").click()
        expect(row).to_be_visible(timeout=SLOW)
        row.click()
        detail = tid(page, "request-detail")
        expect(detail).to_contain_text(resident_name)
        return detail

    def issuer_approve(page, resident_name: str) -> str:
        issuer_open_request(page, resident_name)
        tid(page, "action-approve").click()
        confirm(page)
        return result_line(page, "발급했습니다")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium, headless=True, args=["--no-sandbox"])

        def context(vp: dict, **extra):
            ctx = browser.new_context(viewport=vp, locale="ko-KR", timezone_id="Asia/Seoul", device_scale_factor=1, base_url=base, **extra)
            ctx.set_default_timeout(SLOW)
            return ctx

        def login(ctx, path: str, body: dict) -> None:
            res = ctx.request.post(base + path, data=body)
            if not res.ok:   # 비밀번호가 담긴 요청 본문은 출력하지 않는다
                raise SystemExit(f"로그인 실패 {path}: {res.status}")

        def citizen_page(name: str):
            ctx = context(CITIZEN_VP, is_mobile=True, has_touch=True)
            page = ctx.new_page()
            facts.watch(name, page)
            page.goto(base + "/app")
            expect(tid(page, "start").or_(tid(page, "recover-start")).first).to_be_visible()
            return page

        def admin_page(role: str):
            ctx = context(CONSOLE_VP)
            login(ctx, "/api/admin/session", {"role": role, "password": sec[role], "staff_name": STAFF[role]})
            page = ctx.new_page()
            facts.watch(role, page)
            page.goto(base + "/admin")
            expect(tid(page, "role-badge")).to_be_visible()
            return page

        def pos_page(shop: dict):
            ctx = context(POS_VP, has_touch=True)
            login(ctx, "/api/pos/session", {"shop_id": str(shop["shop_id"]), "pin": sec["pin"]})
            page = ctx.new_page()
            facts.watch("pos-" + str(shop["shop_id"]), page)
            page.goto(base + "/pos")
            expect(tid(page, "pos-shop-name")).to_contain_text(shop["name"])
            return page

        # 가게 둘: 서구 일반음식점(공공데이터 화이트리스트) — tests/e2e 와 같은 고르기
        with urllib.request.urlopen(base + "/api/pos/shops?limit=100", timeout=10) as r:   # noqa: S310 - 로컬 서버
            items = json.loads(r.read().decode("utf-8"))["items"]
        rest = [s for s in items if s["type"] == "일반음식점" and s["source"] == "공공데이터" and s["available"]]
        if len(rest) < 2:
            raise SystemExit("결제할 서구 일반음식점이 둘 이상 필요합니다.")
        m1, m2 = rest[0], rest[1]
        facts.seen["shops"] = {"m1": m1["name"], "m2": m2["name"], "source": "공공데이터 · 서구 일반음식점 화이트리스트"}

        # 1 시민 A → 서구청 승인 → 150,000원
        log("1 시민 A — 신청 · 발급 · 지원금")
        a = citizen_page("citizen-a")
        rid_a = citizen_request(a, RESIDENT_A)
        issuer = admin_page("issuer")
        issuer_approve(issuer, NAME_A)
        text = citizen_consent_and_apply(a)
        if "지원금 150,000원이 들어왔습니다." not in text:
            raise SystemExit("A 지원 결과가 예상과 다릅니다: " + text)
        expect(tid(a, "balance")).to_have_text("150,000원")

        # 2 단말 M1 8,000원 → A 승인
        log("2 단말 M1 — 8,000원 결제")
        pos1 = pos_page(m1)
        code = pos_request(pos1, 8000)
        text = citizen_pay(a, code)
        if "남은 금액 142,000원" not in text:
            raise SystemExit("A 결제 결과가 예상과 다릅니다: " + text)
        expect(tid(pos1, "pay-status")).to_have_attribute("data-status", "approved", timeout=SLOW)

        # 3 시민 B → 450,000원 → 단말 M2 9,000원
        log("3 시민 B — 신청 · 발급 · 지원금 · 결제")
        b_old = citizen_page("citizen-b-old")
        rid_b = citizen_request(b_old, RESIDENT_B)
        issuer_approve(issuer, NAME_B)
        text = citizen_consent_and_apply(b_old)
        if "지원금 450,000원이 들어왔습니다." not in text:
            raise SystemExit("B 지원 결과가 예상과 다릅니다: " + text)
        expect(tid(b_old, "balance")).to_have_text("450,000원")
        pos2 = pos_page(m2)
        code = pos_request(pos2, 9000)
        text = citizen_pay(b_old, code)
        if "남은 금액 441,000원" not in text:
            raise SystemExit("B 결제 결과가 예상과 다릅니다: " + text)
        expect(tid(pos2, "pay-status")).to_have_attribute("data-status", "approved", timeout=SLOW)
        facts.seen["residents"] = {"a": rid_a, "b": rid_b, "note": "공개 시연 모드의 가구 번호(데모 주민 R-101 박서연 · R-102 이도윤, 실존 인물 아님)"}

        # 4 시민 B 새 폰 — 같은 가구 번호로 이어 하기 → 분실 신고 재발급 신청
        log("4 시민 B 새 폰 — 분실 신고 재발급 신청")
        b_new = citizen_page("citizen-b-new")
        tid(b_new, "recover-start").click()
        tid(b_new, "wallet-create").click()
        tid(b_new, "verify-start").click()
        expect(tid(b_new, "demo-identity-notice")).to_be_visible()
        if tid(b_new, "resident-code").count():        # 공개 시연: 카드를 다시 고르면 새 가구가 배정된다 — 번호로 잇는다
            tid(b_new, "resident-code").fill(rid_b)
            tid(b_new, "resident-code-go").click()
        else:
            tid(b_new, f"resident-{RESIDENT_B}").click()
        expect(tid(b_new, "reissue-reason")).to_have_value("phone_lost")
        tid(b_new, "reissue-submit").click()
        expect(tid(b_new, "request-status")).to_contain_text("분실 신고를 접수했습니다")

        # 5 서구청 — 재발급 상세 ▶ ops-reissue-detail.png → 분실 신고 접수 → 재발급 승인 → A 폐기
        log("5 서구청 — 재발급 상세 · 분실 신고 접수 · 재발급 승인 · 폐기")
        detail = issuer_open_request(issuer, NAME_B)
        expect(detail).to_contain_text("이전 증명의 지갑 키와 새 지갑 키가 다릅니다")
        move_line = detail.locator("p.strong", has_text="승인하면 남은 지원금")
        expect(move_line).to_contain_text("새 지갑으로 옮겨집니다")
        tid(issuer, "identity-checked").check()
        tid(issuer, "identity-method").select_option("전화")
        issuer.locator("#id-detail").fill("등록 연락처로 통화")
        expect(tid(issuer, "action-stop-previous")).to_be_enabled()
        issuer.locator("fieldset.identity").scroll_into_view_if_needed()
        facts.seen["reissue_move_line"] = clean(move_line.inner_text())
        shot(issuer, "ops-reissue-detail.png", {
            "request_detail": detail, "detail_head": detail.locator("header.detail-head"),
            "identity_fieldset": issuer.locator("fieldset.identity"), "keys_differ_banner": detail.locator("p.banner.warn", has_text="지갑 키"),
            "move_line": move_line, "stop_button": tid(issuer, "action-stop-previous"), "approve_button": tid(issuer, "action-approve"),
            "actions_row": detail.locator(".actions")}, note="본인 확인 체크 뒤 — [분실 신고 접수] 켜짐 · 승인 전")
        tid(issuer, "action-stop-previous").click()
        confirm(issuer, {"reason-input": "새 폰 신고 — 등록 연락처 통화로 확인"}, expect_text="되돌릴 수 없습니다")
        result_line(issuer, "을 멈췄습니다")
        detail = issuer_open_request(issuer, NAME_B)
        expect(detail).to_contain_text("본인 확인을 마쳤습니다")
        tid(issuer, "action-approve").click()
        confirm(issuer, expect_text="새 지갑으로 옮겨집니다.")
        result_line(issuer, "발급했습니다")
        text = citizen_consent_and_apply(b_new)
        if "을 이 폰으로 옮겼습니다." not in text:
            raise SystemExit("재발급 결과가 예상과 다릅니다: " + text)
        facts.seen["rebound"] = text.split(" 새로 지급된")[0]
        bal_b = clean(tid(b_new, "balance").inner_text())
        # 시민 A 증명 폐기(자격 사유) — 감사 조치 기록의 '폐기' 줄
        tid(issuer, "nav-issuer.ledger").click()
        row = issuer.locator("tr", has_text=rid_a).filter(has=issuer.get_by_test_id("action-revoke")).first
        expect(row).to_be_visible()
        row.get_by_test_id("action-revoke").click()
        dlg = issuer.locator("dialog.dialog[open]")
        dlg.get_by_test_id("revoke-category").select_option(label="소득 기준 초과")
        confirm(issuer, {"public-reason-input": "가구 소득이 지원 기준을 넘었습니다.", "reason-input": "10월 소득 재조사 결과"},
                expect_text="되돌릴 수 없습니다")
        result_line(issuer, "폐기했습니다")

        # 6 iM뱅크 — 분석 ▶ 대기열 ▶ 이유 → 정지 → 소명 접수 → 해제 ▶ 결정 이력
        log("6 iM뱅크 — 결제 분석 · 검토 · 정지 · 소명 · 해제")
        op = admin_page("operator")
        tid(op, "nav-operator.review").click()
        tid(op, "action-scan").click()
        confirm(op)
        scan_line = result_line(op, "분석했습니다", timeout=SCAN_TIMEOUT)
        facts.seen["scan_line"] = scan_line
        if "AI" in op.locator("body").inner_text():
            raise SystemExit("검토 화면에 'AI' 글자가 있습니다 — 캡션 약속과 다릅니다.")
        first = op.locator(".queue-item", has_text="정지 권고").first
        expect(first).to_be_visible()
        filters = op.locator("nav.seg[aria-label='검토 대기열 거르기']")
        method = op.locator("p.method")
        shot(op, "admin-operator-review-queue.png", {
            "screen_head": op.locator("header.screen-head"), "result_line": tid(op, "result-line"), "method_line": method,
            "filter_chips": filters, "queue_list": op.locator("ul.queue"), "first_recommended": first,
            "detail_placeholder": op.locator(".detail-card")}, note="분석 직후 · 아직 가맹점을 고르지 않음")
        facts.seen["filter_chips"] = [clean(t) for t in filters.locator("a.seg-item").all_inner_texts()]
        facts.seen["first_queue_item"] = clean(first.inner_text())
        suspect = (first.get_attribute("data-testid") or "").removeprefix("row-")
        if suspect in (m1["shop_id"], m2["shop_id"]) or not suspect:
            raise SystemExit("첫 정지 권고가 실존 가게입니다 — 캡처하지 않습니다.")
        first.click()
        rd = tid(op, "review-detail")
        expect(rd).to_be_visible()
        reasons = rd.locator("#panel-reasons table tbody tr")
        expect(reasons.first).to_be_visible()
        if reasons.count() < 2:
            raise SystemExit(f"걸린 규칙이 {reasons.count()}개라 '이유 2개 이상' 캡처가 되지 않습니다.")
        facts.seen["review_reasons"] = [clean(t) for t in reasons.all_inner_texts()]
        facts.seen["review_head"] = clean(rd.locator("header.detail-head").inner_text())
        shot(op, "admin-operator-review.png", {
            "filter_chips": filters, "first_recommended": first, "queue_list": op.locator("ul.queue"),
            "review_detail": rd, "detail_head": rd.locator("header.detail-head"), "tabs": rd.locator(".tabs"),
            "reasons_table": rd.locator("#panel-reasons table"), "reasons_rows": reasons.count(),
            "actions_row": rd.locator(".actions")}, note="첫 정지 권고 가맹점을 고른 뒤 — 이유 탭")
        tid(op, "tab-payments").click()
        expect(tid(op, "checked-payments")).to_be_visible()
        tid(op, "checked-payments").check()
        tid(op, "checked-limit_share").check()
        expect(tid(op, "action-suspend")).to_be_enabled()
        tid(op, "action-suspend").click()
        confirm(op, {"public-reason-input": "결제 기록 확인 중입니다.", "reason-input": "한도 결제 몰림 확인, 소명 요청"})
        line = result_line(op, "이용을 정지했습니다")
        case = re.search(r"사건 번호 (검토-\d{8}-\d{4})", line)
        if not case:
            raise SystemExit("사건 번호가 없습니다: " + line)
        facts.seen["case_no"] = case.group(1)
        # 소명 접수 → 정지 해제(검토 화면은 조치 뒤 다시 그려진다 — 고른 가맹점은 그대로)
        tid(op, "action-appeal-received").click()
        confirm(op, {"reason-input": "소명서 접수(시연) — 다자녀 가구 결제 설명"})
        result_line(op, "소명을 접수했습니다")
        tid(op, "action-restore").click()
        confirm(op, {"reason-input": "소명 자료 확인 — 다자녀 가구 결제로 설명됨"})
        result_line(op, "정지를 해제했습니다")
        rd = tid(op, "review-detail")
        tid(op, "tab-decisions").click()
        timeline = rd.locator("#panel-decisions ol.timeline")
        expect(timeline).to_be_visible()
        expect(timeline).to_contain_text("정지 해제")
        expect(timeline).to_contain_text("소명 접수")
        expect(timeline).to_contain_text("이용 정지")
        # 이력 세 건(이용 정지 → 소명 접수 → 정지 해제)이 다 보이게 이력 목록의 머리를 화면 위(머리 띠 아래)로 올린다 — 아래 조치 단추 줄에 가리지 않는 높이
        op.evaluate("""() => { const t = document.querySelector('#panel-decisions ol.timeline');
          const bar = (document.getElementById('topbar') || {}).offsetHeight || 0;
          window.scrollTo(0, window.scrollY + t.getBoundingClientRect().top - bar - 14); }""")
        pause(op, 300)
        facts.seen["decisions"] = [clean(t) for t in timeline.locator(":scope > li").all_inner_texts()]
        shot(op, "ops-decisions.png", {
            "review_detail": rd, "detail_head": rd.locator("header.detail-head"), "tabs": rd.locator(".tabs"),
            "timeline": timeline, "timeline_items": timeline.locator(":scope > li").count(), "result_line": tid(op, "result-line"),
            "actions_row": rd.locator(".actions")}, note="결정 이력 탭 — 위가 최근(정지 해제) · 아래가 처음(이용 정지)")

        # 7 iM뱅크 — 일괄 정산 ▶ ops-settlement.png ; 단말 M1 ▶ ops-pos-settlement.png
        log("7 iM뱅크 — 일괄 정산 · 단말 정산 내역")
        tid(op, "nav-operator.settlement").click()
        tid(op, f"settle-select-{m1['shop_id']}").check()
        tid(op, f"settle-select-{m2['shop_id']}").check()
        tid(op, "action-settle-batch").click()
        confirm(op, expect_text="17,000원")
        settle_line = result_line(op, "정산했습니다")
        rows = tid(op, "settle-result-row")
        expect(rows).to_have_count(2)
        facts.seen["settlement_line"] = settle_line
        facts.seen["settlement_rows"] = [clean(t) for t in rows.all_inner_texts()]
        last_block = op.locator("section.stack.tight", has_text="이번 정산 결과")
        shot(op, "ops-settlement.png", {
            "result_line": tid(op, "result-line"), "last_block": last_block, "last_block_title": last_block.locator("h2"),
            "result_table": last_block.locator("table"), "pending_section": op.locator("section.stack.tight", has_text="정산 대기").first,
            "history_section": op.locator("section.stack.tight", has_text="정산 내역").first}, note="정산 직후 — 이번 정산 결과 표(모의 이체 번호)")
        tid(pos1, "nav-today").click()
        expect(tid(pos1, "today-total")).to_be_visible()
        expect(tid(pos1, "receivable")).to_have_text("0원", timeout=SLOW)
        srow = tid(pos1, "settlement-row")
        expect(srow).to_have_count(1)
        facts.seen["pos_settlement_row"] = clean(srow.inner_text())
        facts.seen["pos_today_total"] = clean(tid(pos1, "today-total").inner_text())
        shot(pos1, "ops-pos-settlement.png", {
            "figures": pos1.locator(".figures"), "today_total": tid(pos1, "today-total"), "receivable": tid(pos1, "receivable"),
            "settled_total": tid(pos1, "settled-total"), "settlement_section": pos1.locator("section[aria-labelledby='settle-title']"),
            "settlement_row": srow, "sales_section": pos1.locator("section[aria-labelledby='sales-title']")}, note="정산 뒤 — 정산 대기 0원 · 정산 내역 1행")

        # 8 대구시 — 예산 현황 ▶ ops-city-budget.png
        log("8 대구시 — 예산 현황")
        city = admin_page("city")
        tid(city, "nav-city.budget").click()
        integ = tid(city, "ledger-integrity")
        expect(integ).to_contain_text("장부 정합성 ✓")
        integ.locator("summary").click()                     # 대조식 3개를 펼친다
        checks = integ.locator("table tbody tr")
        expect(checks.first).to_be_visible()
        facts.seen["budget_use"] = clean(tid(city, "budget-figure-budget_use").inner_text())
        facts.seen["integrity_summary"] = clean(integ.locator("summary").inner_text())
        facts.seen["integrity_checks"] = [clean(t) for t in checks.all_inner_texts()]
        shot(city, "ops-city-budget.png", {
            "figures": city.locator(".figures"), "budget_use": tid(city, "budget-figure-budget_use"),
            "by_type": tid(city, "budget-figure-by_type"), "integrity": integ, "integrity_summary": integ.locator("summary"),
            "checks_table": integ.locator("table"), "checks_rows": checks.count()}, note="장부 정합성 ✓ 를 펼친 상태(대조식)")

        # 9 iM뱅크 — 사업 종료(공개 시연 확인 체크) → 소각 ▶ ops-program-end.png
        log("9 iM뱅크 — 사업 종료 · 소각")
        tid(op, "nav-operator.program").click()
        expect(tid(op, "action-burn")).to_be_disabled()
        tid(op, "action-advance").click()
        dlg = op.locator("dialog.dialog[open]")
        expect(dlg).to_be_visible()
        checks_needed = ["confirm-public"] if dlg.get_by_test_id("confirm-public").count() else []
        confirm(op, checks=checks_needed)
        result_line(op, "종료일 뒤로 옮겼습니다")
        tid(op, "action-burn").click()
        confirm(op, expect_text="소각(반납)합니다")
        burn_line = result_line(op, "소각(반납)했습니다")
        facts.seen["burn_line"] = re.sub(r"0x[0-9a-fA-F]{4}…?[0-9a-fA-F]*", "0x…", burn_line)
        facts.seen["burn_expected"] = f"A 142,000원 + B {bal_b} (화면에서 읽은 값)"
        shot(op, "ops-program-end.png", {
            "result_line": tid(op, "result-line"), "figures": op.locator(".figures"),
            "program_left": op.locator("[data-testid='program-left']"), "program_outstanding": op.locator("[data-testid='program-outstanding']"),
            "program_expired": op.locator("[data-testid='program-expired']"), "end_card": op.locator("section.card.stack", has_text="종료 처리")},
            note="소각 직후 — 결과 줄 + 수치 칸(유통 잔액 0 · 소각 누계)")

        # 10 감사 — 관리 조치 기록 ▶ ops-audit-actions.png
        log("10 감사 — 관리 조치 기록")
        aud = admin_page("auditor")
        tid(aud, "nav-audit.actions").click()
        rows = tid(aud, "action-log-row")
        expect(rows.first).to_be_visible()
        expect(rows.filter(has_text="미사용 잔액 소각")).to_have_count(1)
        texts = [clean(t) for t in rows.all_inner_texts()]
        facts.seen["audit_rows"] = texts
        facts.seen["audit_actions_seen"] = sorted({lbl for lbl in ("발급 승인", "분실 신고 접수", "폐기", "결제 분석", "가맹점 정지", "소명 접수",
                                                                "정지 해제", "정산", "미사용 잔액 소각") if any(lbl in t for t in texts)})
        if any("담당자 기록 없음" in t for t in texts):
            facts.problems.append("감사 기록에 '담당자 기록 없음' 줄이 있습니다.")
        shot(aud, "ops-audit-actions.png", {
            "screen_head": aud.locator("header.screen-head"), "table_note": aud.locator("p.table-note"),
            "table": aud.locator("table"), "rows": rows.count(), "first_row": rows.first, "last_row": rows.last},
            note="사업 종료 뒤 — 맨 위가 가장 최근(미사용 잔액 소각)")

        browser.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8723, help="서버 포트(기본 8723)")
    ap.add_argument("--out", default=str(OUT_DEFAULT), help="PNG 를 둘 폴더(기본 docs/screens/apps — 있는 파일은 덮어쓰지 않음)")
    ap.add_argument("--work", default="", help="서버 로그·facts.json 을 남길 폴더(기본: 임시 폴더)")
    ap.add_argument("--force", action="store_true", help="같은 이름의 PNG 가 있으면 덮어쓴다")
    args = ap.parse_args()

    chromium = chromium_path()
    if not chromium:
        raise SystemExit("Chromium 을 찾지 못했습니다(PLAYWRIGHT_CHROMIUM 또는 /opt/pw-browsers/chromium).")
    try:
        import playwright  # noqa: F401
    except ImportError:
        raise SystemExit("playwright 모듈이 없습니다(requirements-dev.txt).") from None

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if not args.force:
        taken = [n for n in SHOTS if (out / n).exists()]
        if taken:
            raise SystemExit("이미 있는 PNG 를 덮어쓰지 않습니다(--force 또는 다른 --out): " + ", ".join(taken))
    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="app-screens-"))
    work.mkdir(parents=True, exist_ok=True)

    sec = strong_secrets()
    facts = Facts()
    log(f"서버를 켭니다(:{args.port}) — 로컬 장부 · 공개 시연 설정 · 임시 관리자 비밀번호/단말 PIN(출력하지 않음)")
    server = Server(args.port, sec, work / "server.log")
    try:
        capture(server.url, sec, out, facts, chromium, args.force)
    finally:
        server.stop()
        sec.clear()
        for _ in range(20):          # 프로세스가 끝난 뒤 포트가 풀리기까지 잠깐 걸린다
            if port_free(args.port):
                break
            time.sleep(0.25)
        log(f"서버를 끝냈습니다 — 포트 {args.port} {'비었음' if port_free(args.port) else '아직 사용 중(확인 필요)'}")
    if facts.problems:
        log("화면 문제(콘솔 오류·예외·5xx):\n  " + "\n  ".join(facts.problems))

    meta = {
        "what": "제품 화면 캡처 — 기관 콘솔 · 가맹점 단말(발표 자료 썸네일 원본)",
        "generated_by": "scripts/capture_app_screens.py",
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "honesty": ["로컬 장부(CHAIN_MODE=local) — 시험망·실서비스 아님", "합성 데이터 · 데모 주민(실존 인물 아님) · 모의 가맹점 120곳",
                    "본인확인 모의 · 정산의 이체 번호는 모의 번호", "공개 시연 모드(PUBLIC_DEMO=1)와 같은 서버 설정"],
        "server": {"chain_mode": "local", "matching_engine": "rule", "public_demo": True, "demo_api_enabled": False, "serve_selftest": False,
                   "credentials": "실행마다 새로 만든 임시 관리자 비밀번호(20자·서로 다름)·단말 PIN(8자리) — 출력·저장하지 않음"},
        "viewports": {"citizen": CITIZEN_VP, "console": CONSOLE_VP, "pos": POS_VP},
        "staff": STAFF,
        "seen_on_screen": facts.seen,
        "shots": facts.shots,
        "screen_problems": facts.problems,
    }
    (work / "facts.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"완료: {len(facts.shots)}장 → {out}  · 화면에서 읽은 값·픽셀 상자 → {work / 'facts.json'}")
    for name in SHOTS:
        if name in facts.shots:
            log(f"  {name}  {facts.shots[name]['viewport']}  {SHOTS[name]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
