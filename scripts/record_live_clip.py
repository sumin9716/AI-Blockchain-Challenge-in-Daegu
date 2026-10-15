"""지금 제품이 움직이는 25초 클립 — 시민 앱 · 서구청 콘솔 · 가맹점 단말을 실제 브라우저로 눌러 녹화하고 한 화면으로 엮는다.

동선(tests/e2e/test_full_flow.py 의 1–6 · 10–11 을 줄인 것):
  1 시민 앱: 지갑 만들기 → 모의 본인확인(데모 주민 박서연) → 서구청 자격 확인 신청
  2 서구청 콘솔: 들어온 신청 열기 → 발급 승인
  3 시민 앱: (자동 받기) 보낼 정보 4가지 동의 → 지원금 150,000원
  4 가맹점 단말: 8,000원 결제 요청 → 6자리 번호
  5 시민 앱: 번호 입력 → 결제 승인 — 단말에도 승인
  6 서구청 콘솔: 같은 증명 폐기(자격 사유)
  7 단말 5,000원 요청 → 시민 앱 승인 시도 → 로컬 장부의 컨트랙트(PurposeVoucher.payWithSig)가 CredentialRevoked 로 거절

서버: 로컬 장부(CHAIN_MODE=local) · 규칙 매칭 · 공개 시연 서버(render.yaml)와 같은 설정(PUBLIC_DEMO=1 · DEMO_API_ENABLED=0 ·
SERVE_SELFTEST=0). 관리자 비밀번호 4개와 단말 PIN 은 실행할 때마다 secrets 로 새로 만든다(20자 · 서로 다름 · PIN 8자리 — 공개 시연
시작 검사보다 세다). 로그인은 API 로 해서 비밀번호 입력 화면이 녹화되지 않고, 비밀번호·PIN 은 출력·저장하지 않는다. 저장소 .env 의
체인 키·주소(OPERATOR_PRIVATE_KEY · RPC_URL · EXPLORER_URL)는 빈 값으로 덮어 서버 프로세스에 넘기지 않는다(app/config.py 의 .env
읽기는 이미 있는 변수를 건드리지 않는다).

녹화: Playwright record_video — 브라우저 3개(폰 크기 시민 앱 390×844, 콘솔 1280×800, 단말 1024×768). 누른 자리에 민트 원을 잠깐 그린다.
세 녹화의 시각은 시작 때 세 화면 왼쪽 위에 동시에 띄운 자홍 사각형(동기 신호)이 처음 보이는 프레임으로 맞춘다.
편집: ffmpeg — 왼쪽에 시민 앱, 오른쪽에 그 장면의 상대 화면(콘솔 또는 단말). 장면 구간은 [첫 동작 - PRE, 결과 + hold] 이고 장면 안은
실제 속도다. 장면 사이의 기다림(자동 받기 폴링 등)만 잘려 나간다. 합이 REAL_UP_TO 초를 넘을 때만 모든 장면을 같은 배속으로 줄여 TARGET_TOTAL 초로 맞추고,
그 배속을 아래 띠에 적는다. 위에 장면 자막, 아래에 '로컬 장부 · 합성 데이터 · 본인확인 모의'를 drawtext 로 얹는다.
1280×720 · 30fps · H.264 · 무음 · 27초 이하, 3MB 이하가 되게 CRF 를 고른다.

실행: .venv/bin/python scripts/record_live_clip.py [--out docs/presentation/media] [--keep-raw DIR]
결과: <out>/live_clip.mp4 · <out>/live_clip_poster.png(첫 장면) · <out>/live_clip.json(장면 시작 시각·자막·원본 구간·배속·화면에서
      읽은 값·해시). 숫자(150,000원·8,000원·142,000원)는 화면에서 읽어 맞는지 확인하고, 다르면 클립을 만들지 않는다.
필요: playwright(requirements-dev.txt) · Chromium(PLAYWRIGHT_CHROMIUM → /opt/pw-browsers/chromium) · ffmpeg/ffprobe · Noto Sans CJK 글꼴.
"""
from __future__ import annotations

import argparse
import hashlib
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
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
OUT_DEFAULT = REPO / "docs" / "presentation" / "media"
KST = timezone(timedelta(hours=9))

# ── 화면 크기 · 편집 틀 ───────────────────────────────────────────────

CITIZEN_VP = {"width": 390, "height": 844}
CONSOLE_VP = {"width": 1280, "height": 800}
POS_VP = {"width": 1024, "height": 768}

W, H, FPS = 1280, 720, 30
TOP = 64            # 장면 자막 띠
BOTTOM = 40         # 정직 표기 띠
LABEL = 26          # 화면 이름 줄
GAP = 16
PANEL_TOP = TOP + LABEL + 6
PANEL_H = H - BOTTOM - PANEL_TOP - 8           # 화면이 들어가는 높이
PHONE_W = round(PANEL_H * CITIZEN_VP["width"] / CITIZEN_VP["height"]) // 2 * 2
PHONE_X = GAP + 8
RIGHT_X = PHONE_X + PHONE_W + GAP + 8
RIGHT_MAX_W = W - RIGHT_X - GAP - 8

INK, INK2, MINT, MUTED, DIM = "0x16202B", "0x243140", "0x00C4A6", "0xB8C2CC", "0x3A4756"   # build_deck.js 의 C.ink · C.ink2 · C.mint
MAX_BYTES = 3 * 1024 * 1024
MAX_SECONDS = 27.0
HONEST = "로컬 장부 · 합성 데이터 · 본인확인 모의"
SCREEN_NAMES = {"citizen": "시민 앱 (폰)", "console": "서구청 콘솔", "pos": "가맹점 단말"}

# 장면: 왼쪽은 늘 시민 앱, right 는 오른쪽 화면, active 는 민트 테두리를 두를 화면.
# 원본 구간은 [장면 시작 표시 - PRE, 장면 끝 표시 + hold] — 결과를 hold 초 보여 준다. 녹화는 끝 표시 뒤 hold + PRE 동안 아무것도
# 누르지 않아 구간이 겹치지 않는다.
SCENES = [
    {"key": "request", "caption": "시민 앱 — 지갑 만들고 데모 주민으로 서구청 자격 확인 신청",
     "right": "console", "active": ["citizen"], "hold": 0.8},
    {"key": "approve", "caption": "서구청 콘솔 — 들어온 신청을 열어 발급 승인",
     "right": "console", "active": ["console"], "hold": 0.9},
    {"key": "grant", "caption": "시민 앱 — 보낼 정보 4가지 동의 → 지원금 150,000원",
     "right": "console", "active": ["citizen"], "hold": 1.2},
    {"key": "pos", "caption": "가맹점 단말 — 8,000원 결제 요청 → 6자리 번호",
     "right": "pos", "active": ["pos"], "hold": 0.8},
    {"key": "pay", "caption": "시민 앱 — 번호 입력 → 결제 승인, 단말에도 승인",
     "right": "pos", "active": ["citizen", "pos"], "hold": 1.2},
    {"key": "revoke", "caption": "서구청 콘솔 — 같은 증명 폐기(자격 사유)",
     "right": "console", "active": ["console"], "hold": 1.0},
    {"key": "reject", "caption": "폐기 뒤 결제 시도 — 장부(컨트랙트)가 거절",
     "right": "pos", "active": ["citizen", "pos"], "hold": 1.6},
]
PRE = 0.35                   # 장면 첫 동작 앞 여유(초) — 새 자막과 '전' 화면
PRE_MS = int((PRE + 0.15) * 1000)   # 장면 밖에서 화면을 바꾼 뒤 장면 시작 전에 기다리는 시간
TARGET_TOTAL = 25.5          # 장면 합이 REAL_UP_TO 초를 넘으면 모든 장면을 같은 배속으로 줄여 이 길이로 맞춘다
REAL_UP_TO = 26.5            # 이 길이까지는 실제 속도 그대로
MAX_SPEED = 1.6
HOLDS = {s["key"]: s["hold"] for s in SCENES}

RESIDENT = "R-101"            # 데모 주민 '박서연 (데모)' — app/services/residents.py, 실존 인물 아님
RESIDENT_NAME = "박서연"
STAFF = {"issuer": "서구청 시연 담당"}

# 누른 자리에 민트 원(녹화에서 무엇을 눌렀는지 보이게). CSSOM 으로만 그려 CSP(style-src) 와 부딪히지 않는다.
# 화면이 바뀌면(hashchange) 바로 지운다 — 새 화면의 엉뚱한 단추 위에 남아 그것을 누른 것처럼 보이지 않게.
CLICK_RING = """
(() => {
  const rings = new Set();
  addEventListener('hashchange', () => { rings.forEach((d) => d.remove()); rings.clear(); });
  const ring = (x, y, target) => {
    const host = (target && target.closest && target.closest('dialog[open]')) || document.body || document.documentElement;
    const d = document.createElement('div');
    const s = d.style;
    s.position = 'fixed'; s.left = (x - 20) + 'px'; s.top = (y - 20) + 'px'; s.width = '40px'; s.height = '40px';
    s.borderRadius = '50%'; s.border = '4px solid rgba(0,196,166,0.95)'; s.background = 'rgba(0,196,166,0.28)';
    s.pointerEvents = 'none'; s.zIndex = '2147483647'; s.boxSizing = 'border-box';
    s.transition = 'transform .9s ease-out, opacity .9s ease-out'; s.transform = 'scale(0.7)'; s.opacity = '1';
    host.appendChild(d);
    rings.add(d);
    requestAnimationFrame(() => requestAnimationFrame(() => { s.transform = 'scale(1.5)'; s.opacity = '0'; }));
    setTimeout(() => { d.remove(); rings.delete(d); }, 1000);
  };
  addEventListener('pointerdown', (e) => ring(e.clientX, e.clientY, e.target), true);
})();
"""
# 동기 신호: 왼쪽 위 48px 자홍 사각형. 두 번 그려진 뒤(rAF 두 번) 돌아온다 — 그 시각을 전역 시각으로 적는다.
FLASH_ON = """() => new Promise((done) => {
  const d = document.createElement('div'); d.id = '__clip_sync'; const s = d.style;
  s.position = 'fixed'; s.left = '0'; s.top = '0'; s.width = '48px'; s.height = '48px'; s.background = 'rgb(255,0,255)';
  s.zIndex = '2147483647'; s.pointerEvents = 'none';
  document.body.appendChild(d);
  requestAnimationFrame(() => requestAnimationFrame(() => done(true)));
})"""
FLASH_OFF = "() => { const d = document.getElementById('__clip_sync'); if (d) d.remove(); }"


def log(msg: str) -> None:
    print(msg, flush=True)


# ── 서버 ────────────────────────────────────────────────────────────


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
    """`python -m app` 을 빈 포트에 별도 프로세스로 켠다(tests/e2e/conftest.py 와 같은 방식)."""

    def __init__(self, sec: Dict[str, str], log_path: Path, timeout: float = 120.0):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log_path = log_path
        with open(log_path, "w", encoding="utf-8") as fh:
            self.proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=str(REPO), env=server_env(self.port, sec),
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


# ── 녹화 ────────────────────────────────────────────────────────────


def chromium_path() -> Optional[str]:
    for cand in (os.environ.get("PLAYWRIGHT_CHROMIUM"), "/opt/pw-browsers/chromium"):
        if cand and Path(cand).exists():
            return cand
    return None


class Recorder:
    """세 화면을 녹화하며 장면 표시(전역 초)와 화면에서 읽은 값을 모은다."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.marks: Dict[str, float] = {}
        self.opened: Dict[str, float] = {}      # 화면별 new_page() 시각(전역 초) — 동기 신호를 못 찾을 때의 대체값
        self.flash: Dict[str, float] = {}       # 화면별 동기 신호가 그려진 시각(전역 초)
        self.facts: Dict[str, object] = {}
        self.timings: Dict[str, int] = {}       # 누름 → 화면 결과(ms, 로컬)
        self.problems: List[str] = []
        self.api: List[dict] = []
        self.videos: Dict[str, str] = {}

    def now(self) -> float:
        return time.monotonic() - self.t0

    def mark(self, name: str) -> None:
        self.marks[name] = round(self.now(), 3)

    def start(self, key: str) -> None:
        self.mark(key + ".start")

    def end(self, key: str, page) -> None:
        """장면 끝 표시 → 결과를 보여 줄 hold 와 다음 장면의 PRE 만큼 아무것도 누르지 않는다(구간이 겹치지 않게)."""
        self.mark(key + ".end")
        page.wait_for_timeout(int((HOLDS[key] + PRE + 0.1) * 1000))

    def watch(self, name: str, page) -> None:
        page.on("pageerror", lambda err: self.problems.append(f"[{name} 예외] {err}"))

        def on_console(msg):
            if msg.type == "error" and not re.match(r"^Failed to load resource: the server responded with a status of 4\d\d", msg.text):
                self.problems.append(f"[{name} 콘솔] {msg.text}")
        page.on("console", on_console)

        def on_response(res):
            path = res.url.split("?")[0]
            if res.status >= 500:
                self.problems.append(f"[{name} {res.status}] {res.request.method} {re.sub(r'^https?://[^/]+', '', path)}")
            if re.search(r"/api/citizen/pay/[^/]+/approve$", path):
                try:
                    body = res.json()
                except Exception:   # noqa: BLE001 - 본문이 JSON 이 아니면 비워 둔다
                    body = {}
                self.api.append({"status": res.status, "ok": bool(body.get("ok")),
                                 "error": (body.get("error") or {}).get("code"), "at_s": round(self.now(), 3)})
        page.on("response", on_response)


def record(base: str, sec: Dict[str, str], raw: Path, chromium: str) -> Recorder:
    from playwright.sync_api import expect, sync_playwright

    rec = Recorder()
    slow = 30000

    def tid(page, name):
        return page.get_by_test_id(name)

    def pause(page, ms: int) -> None:
        page.wait_for_timeout(ms)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium, headless=True, args=["--no-sandbox"])

        def context(name: str, vp: dict, **extra):
            d = raw / name
            d.mkdir(parents=True, exist_ok=True)
            ctx = browser.new_context(viewport=vp, locale="ko-KR", timezone_id="Asia/Seoul", device_scale_factor=1,
                                      record_video_dir=str(d), record_video_size=vp, base_url=base, **extra)
            ctx.set_default_timeout(slow)
            ctx.add_init_script(CLICK_RING)
            return ctx

        def login(ctx, path: str, body: dict) -> None:
            res = ctx.request.post(base + path, data=body)
            if not res.ok:   # 비밀번호가 담긴 요청 본문은 출력하지 않는다
                raise SystemExit(f"로그인 실패 {path}: {res.status}")

        # 가게: 서구 일반음식점(공공데이터 화이트리스트) — 단말 가게 검색과 같은 목록, tests/e2e 와 같은 고르기
        with urllib.request.urlopen(base + "/api/pos/shops?limit=100", timeout=10) as r:   # noqa: S310 - 로컬 서버
            items = json.loads(r.read().decode("utf-8"))["items"]
        shops = [s for s in items if s["type"] == "일반음식점" and s["source"] == "공공데이터" and s["available"]]
        if not shops:
            raise SystemExit("결제할 서구 일반음식점이 없습니다.")
        shop = shops[0]
        rec.facts["shop"] = {"type": shop["type"], "source": "공공데이터 · 서구 화이트리스트"}

        # 세 화면을 먼저 다 열어 둔다
        c_ctx = context("citizen", CITIZEN_VP, is_mobile=True, has_touch=True)
        citizen = c_ctx.new_page()
        rec.opened["citizen"] = rec.now()
        rec.watch("citizen", citizen)

        a_ctx = context("console", CONSOLE_VP)
        login(a_ctx, "/api/admin/session", {"role": "issuer", "password": sec["issuer"], "staff_name": STAFF["issuer"]})
        console = a_ctx.new_page()
        rec.opened["console"] = rec.now()
        rec.watch("console", console)

        p_ctx = context("pos", POS_VP, has_touch=True)
        login(p_ctx, "/api/pos/session", {"shop_id": str(shop["shop_id"]), "pin": sec["pin"]})
        pos = p_ctx.new_page()
        rec.opened["pos"] = rec.now()
        rec.watch("pos", pos)

        citizen.goto(base + "/app")
        console.goto(base + "/admin")
        expect(tid(console, "role-badge")).to_be_visible()
        console.goto(base + "/admin#/issuer/requests")
        expect(tid(console, "refresh")).to_be_visible()
        pos.goto(base + "/pos")
        expect(tid(pos, "pos-shop-name")).to_be_visible()
        expect(tid(citizen, "start")).to_be_visible()
        pages = {"citizen": citizen, "console": console, "pos": pos}
        for page in pages.values():
            page.evaluate("() => document.fonts.ready")
        pause(citizen, 600)

        # 동기 신호 — 세 녹화의 시각을 맞춘다(클립 구간보다 1초 넘게 앞이라 클립에는 나오지 않는다)
        for name, page in pages.items():
            page.evaluate(FLASH_ON)
            rec.flash[name] = round(rec.now(), 3)
        pause(citizen, 500)
        for page in pages.values():
            page.evaluate(FLASH_OFF)
        pause(citizen, 1200)

        # 1 시민 앱: 지갑 만들기 → 모의 본인확인 → 자격 확인 신청
        rec.start("request")
        tid(citizen, "start").click()
        expect(tid(citizen, "wallet-create")).to_be_visible()
        pause(citizen, 300)
        tid(citizen, "wallet-create").click()
        expect(tid(citizen, "wallet-ready")).to_be_visible()
        pause(citizen, 400)
        tid(citizen, "setup-next").click()
        expect(tid(citizen, "demo-identity-notice")).to_contain_text("시연용 모의 본인확인")
        pause(citizen, 250)
        rec.mark("poster")            # 포스터: 모의 본인확인 화면(데모 주민 카드 넷) — 누르기 0.4초 전(녹화 시각 맞춤 오차보다 넉넉히)
        pause(citizen, 400)
        tid(citizen, f"resident-{RESIDENT}").click()
        expect(tid(citizen, "request-credential")).to_be_visible()
        pause(citizen, 300)
        tid(citizen, "request-credential").click()
        expect(tid(citizen, "request-status")).to_contain_text("서구청이 확인하고 있습니다")
        rec.end("request", citizen)

        # 2 서구청 콘솔: [새로 고침] → 신청 열기 → 발급 승인
        rec.start("approve")
        row = console.locator("tr[data-testid^='row-REQ']", has_text=RESIDENT_NAME).first
        pause(console, 100)
        for _ in range(10):
            tid(console, "refresh").click()
            try:
                expect(row).to_be_visible(timeout=1500)
                break
            except AssertionError:
                continue
        expect(row).to_contain_text("모의 본인확인")
        pause(console, 250)
        row.click()
        expect(tid(console, "request-detail")).to_contain_text(RESIDENT_NAME)
        pause(console, 450)
        tid(console, "action-approve").click()
        dlg = console.locator("dialog.dialog[open]")
        expect(dlg).to_be_visible()
        pause(console, 400)
        t = time.monotonic()
        dlg.get_by_test_id("confirm-ok").click()
        line = tid(console, "result-line")
        expect(line).to_contain_text("발급했습니다", timeout=slow)
        rec.timings["issuer_approve_ms"] = round((time.monotonic() - t) * 1000)
        approved_at = time.monotonic()
        rec.facts["approve_line"] = " ".join(line.inner_text().split())
        rec.end("approve", console)

        # 3 시민 앱: (자동 받기 — 이 기다림은 잘린다) 동의 → 지원금 받기
        expect(tid(citizen, "apply-consent")).to_be_visible(timeout=slow)
        rec.timings["auto_pickup_ms"] = round((time.monotonic() - approved_at) * 1000)
        expect(citizen.locator("#c-send")).to_contain_text("iM뱅크에 보낼 정보 4가지")
        expect(tid(citizen, "not-sent-list")).to_contain_text("보호자 이름")
        pause(citizen, 300)
        rec.start("grant")
        pause(citizen, 600)
        tid(citizen, "apply-consent").check()
        pause(citizen, 300)
        t = time.monotonic()
        tid(citizen, "apply-submit").click()
        result = tid(citizen, "apply-result")
        expect(result).to_be_visible(timeout=slow)
        rec.timings["apply_ms"] = round((time.monotonic() - t) * 1000)
        text = result.inner_text()
        for want in ("지원금 150,000원이 들어왔습니다.", "iM뱅크에는 이름·소득을 보내지 않았습니다."):
            if want not in text:
                raise SystemExit("지원 결과가 예상과 다릅니다: " + " ".join(text.split()))
        rec.facts["grant"] = ["지원금 150,000원이 들어왔습니다.", "iM뱅크에는 이름·소득을 보내지 않았습니다."]
        rec.end("grant", citizen)
        tid(citizen, "result-home").click()
        expect(tid(citizen, "balance")).to_have_text("150,000원")

        def pos_request(amount: int) -> str:
            """결제 화면에서 금액을 치고 [결제 요청] → 6자리 번호(tests/e2e/_steps.pos_request 와 같은 고르기)."""
            expect(tid(pos, "new-sale").or_(tid(pos, "amount-input")).or_(tid(pos, "nav-sale")).first).to_be_visible(timeout=slow)
            if tid(pos, "new-sale").is_visible():
                tid(pos, "new-sale").click()
            elif not pos.url.endswith("#/sale"):
                tid(pos, "nav-sale").click()
                pos.wait_for_url("**#/sale")
            pause(pos, 200)
            box = tid(pos, "amount-input")
            for _ in range(3):
                box.click()
                box.fill("")
                box.press_sequentially(str(amount), delay=90)
                try:
                    expect(box).to_have_value(f"{amount:,}", timeout=2000)
                    break
                except AssertionError:
                    continue
            expect(box).to_have_value(f"{amount:,}")
            pause(pos, 300)
            t0 = time.monotonic()
            tid(pos, "request-pay").click()
            expect(tid(pos, "pay-status")).to_have_attribute("data-status", "waiting")
            expect(tid(pos, "pay-amount")).to_have_text(f"{amount:,}원")
            rec.timings[f"pos_request_{amount}_ms"] = round((time.monotonic() - t0) * 1000)
            code = tid(pos, "pay-code").inner_text().replace(" ", "")
            if not re.fullmatch(r"\d{6}", code):
                raise SystemExit("결제 번호 모양이 다릅니다.")
            return code

        def citizen_pay(code: str) -> None:
            """결제 탭 → 번호(한 자씩) → [확인] → 확인 화면."""
            tid(citizen, "tab-pay").click()
            expect(tid(citizen, "pay-code-input").or_(tid(citizen, "pay-new")).first).to_be_visible(timeout=slow)
            if tid(citizen, "pay-new").is_visible():
                tid(citizen, "pay-new").click()
            box = tid(citizen, "pay-code-input")
            box.click()
            box.press_sequentially(code, delay=80)
            pause(citizen, 200)
            tid(citizen, "pay-lookup").click()
            expect(tid(citizen, "pay-confirm")).to_be_visible()

        # 4 단말: 8,000원 결제 요청 → 6자리 번호
        rec.start("pos")
        code = pos_request(8000)
        rec.end("pos", pos)

        # 5 시민 앱: 번호 → "…에 8,000원을 결제할까요?" → 승인. 단말도 승인
        rec.start("pay")
        citizen_pay(code)
        expect(tid(citizen, "pay-question")).to_have_text(f"{shop['name']}에 8,000원을 결제할까요?")
        pause(citizen, 650)
        t = time.monotonic()
        tid(citizen, "pay-confirm").click()
        result = tid(citizen, "pay-result")
        expect(result).to_have_attribute("data-result", "approved", timeout=slow)
        rec.timings["pay_approve_ms"] = round((time.monotonic() - t) * 1000)
        text = result.inner_text()
        if "남은 금액 142,000원" not in text:
            raise SystemExit("결제 결과가 예상과 다릅니다: " + " ".join(text.split()))
        expect(tid(pos, "pay-status")).to_have_attribute("data-status", "approved", timeout=slow)
        expect(tid(pos, "pay-status")).to_contain_text("결제 승인 8,000원")
        rec.timings["pos_sees_approval_ms"] = round((time.monotonic() - t) * 1000)
        rec.facts["pay"] = {"citizen": "8,000원 결제 · 남은 금액 142,000원", "pos": "결제 승인 8,000원"}
        rec.end("pay", citizen)

        # 6 서구청 콘솔: 발급 대장 → 이 증명 폐기(소득 기준 초과 — 대상자에게 보일 사유는 분류의 예시 문구가 채운다)
        tid(console, "nav-issuer.ledger").click()
        lrow = console.locator("tr", has_text=RESIDENT).filter(has=console.get_by_test_id("action-revoke")).first
        expect(lrow).to_be_visible()
        pause(console, PRE_MS)
        rec.start("revoke")
        pause(console, 200)
        lrow.get_by_test_id("action-revoke").click()
        dlg = console.locator("dialog.dialog[open]")
        expect(dlg).to_be_visible()
        pause(console, 400)
        dlg.get_by_test_id("revoke-category").select_option(label="소득 기준 초과")
        expect(dlg.get_by_test_id("public-reason-input")).not_to_have_value("")
        pause(console, 650)
        t = time.monotonic()
        dlg.get_by_test_id("confirm-ok").click()
        line = tid(console, "result-line")
        expect(line).to_contain_text("폐기했습니다", timeout=slow)
        rec.timings["revoke_ms"] = round((time.monotonic() - t) * 1000)
        # 대장이 다시 그려져 그 행이 '폐기 · 자격 사유'로 바뀐 뒤에 장면을 끝낸다('불러오는 중'에서 끊기지 않게)
        expect(console.locator("tr", has_text=RESIDENT).first).to_contain_text("자격 사유", timeout=slow)
        rec.facts["revoke_line"] = re.sub(r"0x[0-9a-fA-F]{4}…", "0x…", " ".join(line.inner_text().split()))
        rec.end("revoke", console)

        # 7 단말 5,000원 → 시민 앱 승인 시도 → 장부(컨트랙트)가 거절. 단말에는 '고객 쪽' 한 줄
        rec.start("reject")
        code = pos_request(5000)
        pause(pos, 150)
        citizen_pay(code)
        expect(tid(citizen, "pay-blocked")).to_be_visible()
        pause(citizen, 750)
        t = time.monotonic()
        tid(citizen, "pay-confirm").click()
        result = tid(citizen, "pay-result")
        expect(result).to_have_attribute("data-result", "failed", timeout=slow)
        rec.timings["reject_ms"] = round((time.monotonic() - t) * 1000)
        text = " ".join(result.inner_text().split())
        if "폐기" not in text:
            raise SystemExit("거절 결과가 예상과 다릅니다: " + text)
        rec.facts["reject_citizen"] = text.split(" 새 결제")[0]
        note = tid(pos, "pay-attempt-note")   # 단말은 1초마다 상태를 읽는다 — '고객 쪽' 줄이 뜬 뒤에 장면을 끝낸다
        expect(note).to_contain_text("고객 쪽", timeout=slow)
        rec.timings["pos_sees_reject_ms"] = round((time.monotonic() - t) * 1000)
        rec.end("reject", citizen)
        rec.facts["reject_pos"] = re.sub(r"\s*\(\d{1,2}:\d{2}:\d{2}\)$", "", " ".join(note.inner_text().split()))
        for word in ("폐기", "자격", "Revoked"):
            if word in pos.locator("main").inner_text():
                raise SystemExit(f"단말 화면에 시민 쪽 사유('{word}')가 보입니다.")

        rec.videos = {name: str(page.video.path()) for name, page in pages.items()}
        for ctx in (c_ctx, a_ctx, p_ctx):
            ctx.close()
        browser.close()
    return rec



# ── 편집 ────────────────────────────────────────────────────────────


def font(bold: bool) -> str:
    base = Path("/usr/share/fonts/opentype/noto")
    for name in (("NotoSansCJK-Bold.ttc",) if bold else ()) + ("NotoSansCJK-Regular.ttc",):
        if (base / name).exists():
            return str(base / name)
    hit = subprocess.run(["fc-match", "-f", "%{file}", "Noto Sans CJK KR"], capture_output=True, text=True).stdout.strip()
    if hit and ":" not in hit:
        return hit
    raise SystemExit("한글 글꼴(Noto Sans CJK)을 찾지 못했습니다.")


def probe_duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def find_flash(video: Path, fps: int = 50, limit: float = 40.0) -> Optional[float]:
    """동기 신호(왼쪽 위 자홍 사각형)가 처음 보이는 녹화 시각(초). 못 찾으면 None."""
    data = subprocess.run(["ffmpeg", "-v", "error", "-t", str(limit), "-i", str(video), "-vf",
                           f"fps={fps},crop=16:16:16:16,scale=1:1:flags=area,format=rgb24", "-f", "rawvideo", "-"],
                          capture_output=True, check=True).stdout
    for i in range(len(data) // 3):
        r, g, b = data[3 * i], data[3 * i + 1], data[3 * i + 2]
        if r > 180 and g < 100 and b > 180:
            return i / fps
    return None


def fit(vp: dict, max_w: int, max_h: int) -> Tuple[int, int]:
    s = min(max_w / vp["width"], max_h / vp["height"])
    return int(vp["width"] * s) // 2 * 2, int(vp["height"] * s) // 2 * 2


def drawtext(tmp: Path, key: str, text: str, *, size: int, x: str, y: str, color: str = "white", bold: bool = True) -> str:
    """글자는 파일로 넘긴다(필터 문법의 쉼표·콜론·따옴표를 피하려고)."""
    f = tmp / f"{key}.txt"
    f.write_text(text, encoding="utf-8")
    return f"drawtext=fontfile={font(bold)}:textfile={f}:fontsize={size}:fontcolor={color}:x={x}:y={y}"


def windows(rec: Recorder) -> List[Tuple[float, float]]:
    out = []
    for s in SCENES:
        a = rec.marks[s["key"] + ".start"] - PRE
        b = rec.marks[s["key"] + ".end"] + s["hold"]
        out.append((round(a, 3), round(b, 3)))
    for (a0, b0), (a1, b1) in zip(out, out[1:]):
        if a1 < b0 - 1e-3:
            raise SystemExit(f"장면 구간이 겹칩니다: {b0:.2f} > {a1:.2f}")
    return out


def build_segment(idx: int, scene: dict, window: Tuple[float, float], speed: float, offsets: Dict[str, float],
                  videos: Dict[str, Path], durations: Dict[str, float], footer: str, tmp: Path) -> float:
    a, b = window
    out_len = round((b - a) / speed, 3)
    right = scene["right"]
    rw, rh = fit(CONSOLE_VP if right == "console" else POS_VP, RIGHT_MAX_W, PANEL_H)
    rx = RIGHT_X + (RIGHT_MAX_W - rw) // 2
    ry = PANEL_TOP + (PANEL_H - rh) // 2
    boxes = {"citizen": (PHONE_X, PANEL_TOP, PHONE_W, PANEL_H), right: (rx, ry, rw, rh)}

    f = [f"color=c={INK}:s={W}x{H}:r={FPS}:d={out_len:.3f}[bg]"]
    for i, name in enumerate(("citizen", right)):
        s0, s1 = a - offsets[name], b - offsets[name]
        if s0 < 0 or s1 > durations[name] + 0.05:
            raise SystemExit(f"{scene['key']}: {name} 녹화 구간 밖입니다({s0:.2f}–{s1:.2f}, 길이 {durations[name]:.2f})")
        _, _, w_, h_ = boxes[name]
        f.append(f"[{i}:v]trim=start={s0:.3f}:end={s1:.3f},setpts=(PTS-STARTPTS)/{speed:.4f},fps={FPS},"
                 f"scale={w_}:{h_}:flags=lanczos,setsar=1[v{i}]")
    f.append(f"[bg][v0]overlay=x={PHONE_X}:y={PANEL_TOP}:eof_action=repeat[t0]")
    f.append(f"[t0][v1]overlay=x={rx}:y={ry}:eof_action=repeat[t1]")

    deco = []
    for name, (x, y, w_, h_) in boxes.items():     # 지금 움직이는 화면은 민트 테두리, 나머지는 옅은 선
        color, th = (MINT, 4) if name in scene["active"] else (DIM, 2)
        deco.append(f"drawbox=x={x - th}:y={y - th}:w={w_ + 2 * th}:h={h_ + 2 * th}:color={color}:t={th}")
        deco.append(drawtext(tmp, f"s{idx}-label-{name}", SCREEN_NAMES[name], size=17, x=str(x - 2), y=str(TOP + 6),
                             color=MINT if name in scene["active"] else MUTED))
    deco.append(f"drawbox=x=0:y=0:w={W}:h={TOP}:color={INK2}:t=fill")
    deco.append(f"drawbox=x=0:y={TOP - 3}:w={W}:h=3:color={MINT}:t=fill")
    deco.append(f"drawbox=x={GAP}:y=12:w=40:h=40:color={MINT}:t=fill")
    deco.append(drawtext(tmp, f"s{idx}-num", str(idx + 1), size=26, x=f"{GAP}+(40-tw)/2", y="12+(40-th)/2-2", color=INK))
    deco.append(drawtext(tmp, f"s{idx}-cap", scene["caption"], size=28, x=str(GAP + 56), y=f"({TOP}-th)/2-1"))
    deco.append(drawtext(tmp, f"s{idx}-live", "지금 제품 · 실제 녹화", size=16, x=f"w-tw-{GAP}", y=f"({TOP}-th)/2",
                         color=MUTED, bold=False))
    deco.append(f"drawbox=x=0:y={H - BOTTOM}:w={W}:h={BOTTOM}:color={INK2}:t=fill")
    deco.append(drawtext(tmp, f"s{idx}-honest", HONEST, size=19, x=str(GAP), y=f"{H - BOTTOM}+({BOTTOM}-th)/2", color=MINT))
    deco.append(drawtext(tmp, f"s{idx}-foot", footer, size=17, x=f"w-tw-{GAP}", y=f"{H - BOTTOM}+({BOTTOM}-th)/2",
                         color="0xE6ECF3", bold=False))
    f.append("[t1]" + ",".join(deco) + ",format=yuv420p[out]")

    script = tmp / f"seg{idx}.filter"
    script.write_text(";\n".join(f), encoding="utf-8")
    seg = tmp / f"seg{idx}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(videos["citizen"]), "-i", str(videos[right]),
                    "-filter_complex_script", str(script), "-map", "[out]", "-t", f"{out_len:.3f}", "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "medium", "-crf", "12", "-pix_fmt", "yuv420p", "-an", str(seg)], check=True)
    return out_len


def encode_final(segs: List[Path], out: Path, tmp: Path) -> int:
    """장면 조각을 잇고 3MB 이하가 되는 가장 낮은 CRF 로 다시 굽는다."""
    lst = tmp / "concat.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in segs), encoding="utf-8")
    joined = tmp / "joined.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)],
                   check=True)
    crf = 20
    for crf in (20, 22, 24, 26, 28, 30, 32):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
                        "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2), "-profile:v", "high",
                        "-movflags", "+faststart", "-an", "-map_metadata", "-1", "-fflags", "+bitexact",
                        "-flags:v", "+bitexact", str(out)], check=True)
        if out.stat().st_size <= MAX_BYTES:
            break
    return crf


def ffprobe_video(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name,profile,width,height,r_frame_rate,pix_fmt,nb_frames:format=duration,size",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    st, fm = data["streams"][0], data["format"]
    audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0",
                            str(path)], capture_output=True, text=True, check=True).stdout
    num, den = st["r_frame_rate"].split("/")
    return {"codec": st["codec_name"], "profile": st.get("profile"), "width": st["width"], "height": st["height"],
            "fps": round(int(num) / int(den), 3), "pix_fmt": st["pix_fmt"], "frames": int(st.get("nb_frames") or 0),
            "duration_s": round(float(fm["duration"]), 3), "bytes": int(fm["size"]),
            "audio_streams": len([x for x in audio.splitlines() if x.strip()])}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(OUT_DEFAULT), help="결과 폴더(기본 docs/presentation/media)")
    ap.add_argument("--keep-raw", default="", help="원본 녹화(webm)·장면 조각·서버 로그를 남길 폴더(기본: 지움)")
    args = ap.parse_args()

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} 이 없습니다.")
    chromium = chromium_path()
    if not chromium:
        raise SystemExit("Chromium 을 찾지 못했습니다(PLAYWRIGHT_CHROMIUM 또는 /opt/pw-browsers/chromium).")
    try:
        import playwright  # noqa: F401
    except ImportError:
        raise SystemExit("playwright 모듈이 없습니다(requirements-dev.txt).") from None
    font(True)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(args.keep_raw) if args.keep_raw else Path(tempfile.mkdtemp(prefix="live-clip-"))
    raw, tmp = work / "raw", work / "edit"
    for d in (raw, tmp):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    sec = strong_secrets()
    log("서버를 켭니다 — 로컬 장부 · 공개 시연 설정 · 임시 관리자 비밀번호/단말 PIN(출력하지 않음)")
    server = Server(sec, work / "server.log")
    try:
        log(f"녹화: {server.url} — 시민 앱 · 서구청 콘솔 · 가맹점 단말")
        rec = record(server.url, sec, raw, chromium)
    finally:
        server.stop()
        sec.clear()
    if rec.problems:
        log("화면 문제(콘솔 오류·예외·5xx):\n  " + "\n  ".join(rec.problems))

    videos = {k: Path(v) for k, v in rec.videos.items()}
    durations = {k: probe_duration(v) for k, v in videos.items()}
    offsets, sync = {}, {}
    for name, video in videos.items():   # 녹화 시각 0 의 전역 시각
        seen = find_flash(video)
        if seen is None:
            offsets[name] = rec.opened[name]
            sync[name] = "동기 신호 없음 — new_page() 시각으로 맞춤"
            log(f"주의: {name} 녹화에서 동기 신호를 찾지 못했습니다.")
        else:
            offsets[name] = rec.flash[name] - seen
            sync[name] = f"동기 신호 {seen:.2f}s (new_page() 기준과 {1000 * (offsets[name] - rec.opened[name]):+.0f}ms)"
    log("원본 길이: " + ", ".join(f"{k} {v:.1f}s" for k, v in durations.items()) + " · 맞춤: " + "; ".join(
        f"{k} {v}" for k, v in sync.items()))

    wins = windows(rec)
    raw_total = sum(b - a for a, b in wins)
    speed = 1.0 if raw_total <= REAL_UP_TO else round(min(MAX_SPEED, raw_total / TARGET_TOTAL), 3)
    if raw_total / speed > MAX_SECONDS:
        raise SystemExit(f"장면 합이 {raw_total:.1f}초라 ×{MAX_SPEED} 로도 {MAX_SECONDS:.0f}초를 넘습니다.")
    footer = ("실제 화면 녹화 · 장면 안은 실제 속도, 장면 사이 기다림만 잘라 냄" if speed == 1.0
              else f"실제 화면 녹화 · ×{speed:.2f} 빠르게, 장면 사이 기다림은 잘라 냄")

    segs, scenes_out, at = [], [], 0.0
    for i, (scene, win) in enumerate(zip(SCENES, wins)):
        build_segment(i, scene, win, speed, offsets, videos, durations, footer, tmp)
        segs.append(tmp / f"seg{i}.mp4")
        length = probe_duration(segs[-1])   # 30fps 프레임 수로 반올림된 실제 길이 — 장면 시작 시각이 영상과 맞게
        scenes_out.append({"n": i + 1, "key": scene["key"], "start_s": round(at, 2), "end_s": round(at + length, 2),
                           "caption": scene["caption"], "screens": ["citizen", scene["right"]], "active": scene["active"],
                           "raw_window_s": [round(win[0], 2), round(win[1], 2)]})
        at += length

    mp4 = out_dir / "live_clip.mp4"
    crf = encode_final(segs, mp4, tmp)
    info = ffprobe_video(mp4)
    if info["duration_s"] > MAX_SECONDS + 0.05:
        raise SystemExit(f"클립이 {info['duration_s']:.2f}초로 {MAX_SECONDS:.0f}초를 넘습니다.")
    poster = out_dir / "live_clip_poster.png"
    poster_at = round((rec.marks["poster"] - wins[0][0]) / speed, 2)     # 첫 장면 — 모의 본인확인 화면이 뜬 때
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{poster_at:.2f}", "-i", str(mp4), "-frames:v", "1",
                    "-update", "1", str(poster)], check=True)

    approve_api = rec.api
    meta = {
        "what": "지금 제품이 움직이는 클립 — 시민 앱 · 서구청 콘솔 · 가맹점 단말을 실제 브라우저로 눌러 녹화해 한 화면으로 엮음",
        "generated_by": "scripts/record_live_clip.py",
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "honesty": [
            "로컬 장부(CHAIN_MODE=local, 서버 안 EVM) — 시험망·실서비스 아님",
            "합성 데이터 · 데모 주민 '박서연 (데모)'(실존 인물 아님) · 가게는 공공데이터 서구 일반음식점 화이트리스트",
            "본인확인 모의(시연용 모의 본인확인 화면)",
            "실제 화면 녹화 — 장면 안은 실제 속도(speed 가 1 보다 크면 그만큼 빠르게), 장면 사이 기다림만 잘라 냄",
        ],
        "server": {"chain_mode": "local", "matching_engine": "rule", "public_demo": True, "demo_api_enabled": False,
                   "serve_selftest": False,
                   "credentials": "실행마다 새로 만든 임시 관리자 비밀번호(20자·서로 다름)·단말 PIN(8자리) — 출력·저장하지 않음. "
                                  "로그인은 API 로 해서 입력 화면이 녹화되지 않음"},
        "video": {"file": mp4.name, **info, "crf": crf, "sha256": sha256(mp4), "max_bytes": MAX_BYTES,
                  "under_max_bytes": info["bytes"] <= MAX_BYTES, "speed": speed, "raw_scene_total_s": round(raw_total, 2)},
        "poster": {"file": poster.name, "at_s": poster_at, "scene": 1, "sha256": sha256(poster)},
        "layout": {"left": f"시민 앱 {CITIZEN_VP['width']}×{CITIZEN_VP['height']}(폰)",
                   "right": f"서구청 콘솔 {CONSOLE_VP['width']}×{CONSOLE_VP['height']} 또는 가맹점 단말 {POS_VP['width']}×{POS_VP['height']}",
                   "top": "장면 번호·자막", "bottom": f"{HONEST} | {footer}", "active": "지금 움직이는 화면에 민트 테두리"},
        "scenes": scenes_out,
        "seen_on_screen": rec.facts,
        "contract_rejection": {
            "api_error": next((x["error"] for x in approve_api if not x["ok"]), None),
            "where": "PurposeVoucher.payWithSig → revert CredentialRevoked() (로컬 장부)",
            "pay_approve_calls": approve_api,
        },
        "local_timings_ms": {**rec.timings,
                             "note": "누름 → 화면 결과까지 · 이 컴퓨터 · 로컬 장부 · 헤드리스 브라우저. 시험망·실서비스 처리 시간 아님. "
                                     "auto_pickup 은 발급 승인 결과 줄이 뜬 뒤 시민 앱이 스스로 증명을 받아 동의 화면을 띄우기까지(3초 폴링 · 클립에서는 잘림), pos_sees_* 는 시민 앱의 누름부터 단말 화면이 바뀌기까지(1초 폴링)"},
        "sync": sync,
        "screen_problems": rec.problems,
    }
    (out_dir / "live_clip.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"완료: {mp4} ({info['bytes'] / 1e6:.2f}MB · {info['duration_s']:.2f}s · {info['width']}×{info['height']} · "
        f"{info['codec']} · CRF {crf} · ×{speed}) · {poster.name}({poster_at}s) · live_clip.json")
    for s in scenes_out:
        log(f"  {s['start_s']:5.2f}s  {s['n']} {s['caption']}")
    if not args.keep_raw:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
