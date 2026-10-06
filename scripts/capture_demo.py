"""기존 통합 시연 화면(/demo)의 8단계를 헤드리스 크롬으로 자동 진행하며 화면을 캡처하고, 단계별 결과를 JSON으로 남긴다.
마지막에 녹화 모드(/demo?present=1)로 다시 열어 자막·다음 버튼이 보이는 화면도 한 장 남긴다.

제안요약서 스크린샷과 시연 영상 준비용이다. 서버가 켜져 있어야 한다(.venv/bin/python -m app).
  TZ=Asia/Seoul .venv/bin/python scripts/capture_demo.py [출력폴더]      기본: docs/screens
크롬 경로가 다르면 CHROME 환경변수로, 추가 플래그는 CHROME_FLAGS로, 원격 디버깅 포트(기본 9333)는 CHROME_PORT로 지정한다.
화면의 시계·결제 시각은 브라우저의 시간대를 따르므로 TZ=Asia/Seoul 로 실행해야 한국 시간이 찍힌다(서버도 같은 TZ 로).
8단계(사업 종료·소각)는 로컬 EVM 에서만 실행된다 — 테스트넷(CHAIN_MODE=rpc)에서는 체인 시각을 옮길 수 없어 건너뛴다.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("DEMO_URL", "http://127.0.0.1:8700")
CHROME_CANDIDATES = [
    os.environ.get("CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    str(Path.home() / "Desktop/Google Chrome.app/Contents/MacOS/Google Chrome"),
    str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    str(Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "google-chrome", "chromium", "chrome", "msedge",
]


class Page:
    def __init__(self, ws_url: str):
        self.ws = connect(ws_url, max_size=64 * 1024 * 1024, open_timeout=20)
        self._id = 0

    def send(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        self._id += 1
        my = self._id
        self.ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv(timeout=timeout))
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(method)

    def js(self, expression: str, timeout: float = 60):
        r = self.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}, timeout)
        if r.get("exceptionDetails"):
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r.get("result", {}).get("value")

    def shot(self, path: Path, selector: str | None = None, pad: int = 0) -> None:
        if selector:
            rect = self.js(f"""(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
                return {{x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height}}; }})()""")
            clip = {"x": max(0, rect["x"] - pad), "y": max(0, rect["y"] - pad), "width": rect["w"] + pad * 2, "height": rect["h"] + pad * 2, "scale": 1}
        else:
            clip = {"x": 0, "y": 0, "width": 1440, "height": 900, "scale": 1}
        data = self.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True, "clip": clip})["data"]
        path.write_bytes(base64.b64decode(data))
        print(f"  캡처 {path.name}")


CLICK = """(async (label) => {
  const idle = async () => { for (let i = 0; i < 200; i++) { await new Promise(r => setTimeout(r, 100)); if (!S.busy) return; } throw new Error('응답 없음: ' + label); };
  await idle();
  const b = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === label && !x.disabled);
  if (!b) throw new Error('버튼 없음: ' + label);
  const t0 = performance.now();
  b.click();
  await new Promise(r => setTimeout(r, 120));
  await idle();
  if (S.verification) { for (let i = 0; i < 60 && S.revealed < S.verification.steps.length; i++) await new Promise(r => setTimeout(r, 100)); }
  await new Promise(r => setTimeout(r, 500));
  document.getElementById('toast').hidden = true;  // 캡처를 가리지 않게
  window.scrollTo(0, 0);
  return Math.round(performance.now() - t0);
})"""


def find_chrome() -> str:
    for c in CHROME_CANDIDATES:
        if c and (Path(c).exists() or shutil.which(c)):
            return c
    sys.exit("크롬을 찾을 수 없습니다. CHROME 환경변수로 실행 파일 경로를 지정해 주세요.")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screens"
    out.mkdir(parents=True, exist_ok=True)
    httpx.post(f"{BASE}/api/demo/reset", timeout=60).raise_for_status()
    chain = httpx.get(f"{BASE}/api/state", timeout=60).json()["chain"]
    local = chain.get("network", "local") == "local"
    if not os.environ.get("TZ", "").startswith("Asia/Seoul"):
        print("  참고: TZ=Asia/Seoul 로 실행하면 화면의 시각이 한국 시간으로 찍힙니다.")

    profile = tempfile.mkdtemp(prefix="daegu-capture-")
    # CHROME_PORT=0 이면 크롬이 빈 포트를 스스로 고르고 프로필의 DevToolsActivePort 파일에 적는다
    # (E2E — tests/e2e/test_demo_and_reset.py. 미리 고른 포트를 넘기면 고른 뒤 켜기 전 사이에 남이 잡을 수 있다)
    port = int(os.environ.get("CHROME_PORT") or 9333)
    extra = os.environ.get("CHROME_FLAGS", "").split()
    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0 and "--no-sandbox" not in extra:
        extra.append("--no-sandbox")  # 컨테이너의 root 세션에서는 샌드박스 없이만 뜬다
    chrome = subprocess.Popen(
        [find_chrome(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--window-size=1440,900", *extra, "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    results: dict = {"base_url": BASE, "started_at": int(time.time()), "steps": []}
    try:
        for _ in range(100):
            try:
                if port == 0:
                    active = Path(profile) / "DevToolsActivePort"
                    if not active.exists():
                        raise FileNotFoundError(active)
                    port = int(active.read_text(encoding="utf-8").splitlines()[0])
                targets = httpx.get(f"http://127.0.0.1:{port}/json", timeout=2).json()
                ws_url = next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        else:
            sys.exit("헤드리스 크롬에 연결하지 못했습니다.")

        p = Page(ws_url)
        p.send("Page.enable")
        p.send("Runtime.enable")
        p.send("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 2, "mobile": False})
        p.send("Page.navigate", {"url": BASE + "/demo"})
        p.js("""(async () => { for (let i = 0; i < 300; i++) { if (typeof S !== 'undefined' && S.state) break; await new Promise(r => setTimeout(r, 100)); }
                 await document.fonts.ready; await new Promise(r => setTimeout(r, 600)); return true; })()""", timeout=60)
        p.shot(out / "00_start.png")

        def step(key: str, label: str, capture: list, extra_js: str | None = None) -> dict:
            if extra_js:
                p.js(extra_js)
            ms = p.js(f"{CLICK}({json.dumps(label)})", timeout=90)
            snap = p.js("JSON.parse(JSON.stringify({match: S.match, verification: S.verification, lastPay: S.lastPay, state: S.state}))")
            for name, selector, pad in capture:
                p.shot(out / name, selector, pad)
            rec = {"key": key, "button": label, "ms": ms, "snapshot": snap}
            results["steps"].append(rec)
            print(f"{key}: {label} — {ms}ms")
            return rec

        step("1_match", "받을 수 있는 지원 찾기", [("01_match.png", None, 0), ("01_match_wallet.png", "#wallet", 12)])
        step("2_issue", "자격 증명 발급", [("02_issue.png", None, 0), ("02_issue_issuer.png", "#org-issuer", 10)])
        step("3_enroll", "iM뱅크에 제시하고 지원금 받기", [("03_enroll.png", None, 0), ("03_enroll_operator.png", "#org-operator", 10), ("03_enroll_credential.png", ".cred", 10)])
        step("4_pay", "결제하기", [("04_pay.png", None, 0), ("04_pay_pos.png", "#org-pos", 10)])
        step("4b_pay_outside", "결제하기", [("04b_outside_pos.png", "#org-pos", 10)],
             extra_js="S.payShop = 'DEMO-OUTSIDE'; S.amount = 3000; render(); true")
        step("5_revoke", "가구 상황 변경 → 증명 폐기", [("05_revoke.png", None, 0), ("05_revoke_credential.png", ".cred", 10), ("05_revoke_issuer.png", "#org-issuer", 10)],
             extra_js="S.payShop = null; S.amount = 8000; render(); true")
        step("6_reverify", "같은 증명으로 다시 검증", [("06_reverify.png", None, 0), ("06_reverify_operator.png", "#org-operator", 10)])
        step("6b_pay_after_revoke", "결제하기", [("06b_pay_after_revoke_pos.png", "#org-pos", 10), ("06_chain.png", ".chain-col", 10)])
        step("7_scan", "지난 30일 결제 분석", [("07_scan_monitor.png", "#org-monitor", 10)])
        step("7b_suspend", "확인했음 → 온체인 정지", [("07b_suspend_monitor.png", "#org-monitor", 10)])
        step("7c_pay_suspended", "결제하기", [("07c_pay_suspended_pos.png", "#org-pos", 10), ("07_full.png", None, 0)])
        if local:
            step("8_end", "사업 기간 종료 → 미사용 잔액 소각", [("08_end.png", None, 0), ("08_end_wallet.png", "#wallet", 12)])
            if not (results["steps"][-1]["snapshot"]["state"].get("program") or {}).get("ended"):
                print("  주의: 서버에 사업 종료 기능이 없어 8단계는 실행되지 않았습니다 (POST /api/program/end).")
        else:
            print(f"8_end: 건너뜀 — {chain.get('network_name') or chain['network']} 에서는 체인 시각을 옮길 수 없습니다. "
                  "사업 종료일이 지난 뒤 burnExpired 를 호출하면 같은 동작을 합니다 (로컬 EVM 에서만 캡처).")
            results["steps"].append({"key": "8_end", "button": None, "skipped": True,
                                     "reason": f"{chain['network']}: 테스트넷에서는 체인 시각 이동 불가 — 종료일 이후 burnExpired"})

        # 두 번째 패스 — 녹화 모드(/demo?present=1): 자막·다음 버튼·스포트라이트가 보이는 첫 화면
        httpx.post(f"{BASE}/api/demo/reset", timeout=60).raise_for_status()
        p.send("Page.navigate", {"url": BASE + "/demo?present=1"})
        p.js("""(async () => { for (let i = 0; i < 300; i++) { if (typeof S !== 'undefined' && S.state && S.present) break; await new Promise(r => setTimeout(r, 100)); }
                 await document.fonts.ready; await new Promise(r => setTimeout(r, 400)); return true; })()""", timeout=60)
        t0 = time.time()
        for _ in range(3):  # 다음 → 지원 찾기 · 증명 발급 · 제시·지급
            p.js("""(async () => { await flowNext();
                     for (let i = 0; i < 200 && S.busy; i++) await new Promise(r => setTimeout(r, 100));
                     if (S.verification) { for (let i = 0; i < 60 && S.revealed < S.verification.steps.length; i++) await new Promise(r => setTimeout(r, 100)); }
                     return true; })()""", timeout=90)
        p.js("(() => { document.getElementById('toast').hidden = true; window.scrollTo(0, 0); return true; })()")
        time.sleep(0.5)
        p.shot(out / "09_present_mode.png")
        # 이 패스는 초기화 뒤에 도니, 체인 기록(snapshot.state.chain)은 넣지 않는다 — testnet_evidence.py 가
        # 마지막 snapshot 의 체인 기록으로 10번 슬라이드를 만들기 때문에 8단계까지의 기록이 그대로 남아야 한다.
        results["steps"].append({"key": "9_present_mode", "button": "다음 → ×3 (?present=1)", "ms": int((time.time() - t0) * 1000),
                                 "snapshot": p.js("JSON.parse(JSON.stringify({flow: S.flow, present: S.present, flow_total: flowItems().length, tx_count: S.state.chain.tx_count}))")})
        print(f"9_present_mode: 녹화 모드 3단계 진행 — {int((time.time() - t0) * 1000)}ms")
    finally:
        chrome.terminate()
        try:
            chrome.wait(timeout=10)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)

    results["finished_at"] = int(time.time())
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n완료 → {out}")


if __name__ == "__main__":
    main()
