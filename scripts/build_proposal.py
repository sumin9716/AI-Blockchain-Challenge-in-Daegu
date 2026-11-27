"""제안요약서(붙임4)를 PDF로 만든다. 한글 서식에 옮길 구조도 PNG와 본문 텍스트도 함께 뽑는다.

  .venv/bin/python scripts/build_proposal.py --team "홍길동 외 2명"
출력: docs/proposal/제안요약서.pdf · 구조도.png · 순환구조.png · 제안요약서_본문.txt · preview/page-N.png
검사: 과제요약 500자 이하, 5쪽, 쪽마다 내용이 아래 쪽 번호 영역을 침범하지 않음
필요: Chrome/Chromium(CHROME 환경변수, 없으면 흔한 경로 탐색 — capture_demo.py 와 같음), requirements-dev 의 websockets·pypdf, Google Fonts 접속
"""
import argparse
import base64
import html
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "proposal"
TEMPLATE = DOC / "제안요약서.html"
PLACEHOLDER_TEAM = '<span class="fill">〔대표자 성명〕 외 〔n〕명</span>'

spec = importlib.util.spec_from_file_location("capture_demo", ROOT / "scripts" / "capture_demo.py")
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)


def summary_length(source: str) -> int:
    m = re.search(r'<p id="summary">(.*?)</p>', source, re.S)
    text = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    return len(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", default=None, help='예: "홍길동 외 2명" (없으면 채울 칸으로 표시)')
    args = ap.parse_args()

    source = TEMPLATE.read_text(encoding="utf-8")
    n = summary_length(source)
    if n > 500:
        sys.exit(f"과제요약이 {n}자입니다. 500자 이하로 줄여 주세요.")
    team = html.escape(args.team) if args.team else PLACEHOLDER_TEAM
    rendered = source.replace("{{TEAM}}", team).replace("{{SUMMARY_LEN}}", str(n))
    work = DOC / ".render.html"  # 이미지 상대경로(../screens)를 유지하려고 같은 폴더에 둔다
    work.write_text(rendered, encoding="utf-8")

    profile = tempfile.mkdtemp(prefix="daegu-proposal-")
    port = 9334
    extra = os.environ.get("CHROME_FLAGS", "").split()
    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0 and "--no-sandbox" not in extra:
        extra.append("--no-sandbox")  # 컨테이너의 root 세션에서는 샌드박스 없이만 뜬다 (capture_demo.py 와 같은 규칙)
    chrome = subprocess.Popen(
        [cap.find_chrome(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--allow-file-access-from-files", *extra, "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                ws = next(t["webSocketDebuggerUrl"] for t in httpx.get(f"http://127.0.0.1:{port}/json", timeout=2).json() if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        else:
            sys.exit("헤드리스 크롬에 연결하지 못했습니다.")
        p = cap.Page(ws)
        p.send("Page.enable")
        p.send("Runtime.enable")
        p.send("Emulation.setDeviceMetricsOverride", {"width": 900, "height": 1200, "deviceScaleFactor": 2, "mobile": False})
        p.send("Page.navigate", {"url": work.as_uri()})
        waited = p.js("""(async () => {
                 const limit = (promise, ms) => Promise.race([promise, new Promise(r => setTimeout(() => r('timeout'), ms))]);
                 const t0 = performance.now();
                 for (let i = 0; i < 250 && document.readyState !== 'complete'; i++) await new Promise(r => setTimeout(r, 100));
                 const fonts = await limit(document.fonts.ready.then(() => 'ok'), 25000);
                 const images = await limit(Promise.all([...document.images].map(img => img.complete ? 0 : new Promise(r => { img.onload = img.onerror = r; }))).then(() => 'ok'), 15000);
                 await new Promise(r => setTimeout(r, 500));
                 return {fonts, images, seconds: Math.round((performance.now() - t0) / 1000)}; })()""", timeout=120)
        print("로딩:", waited)

        broken = p.js("[...document.images].filter(i => !i.naturalWidth).map(i => i.getAttribute('src'))")
        fonts = p.js("[...new Set([...document.fonts].filter(f => f.status === 'loaded').map(f => f.family))]")
        if not {"Noto Sans KR", "Noto Serif KR"} <= set(fonts):
            print("경고: 웹 글꼴을 받지 못해 시스템 글꼴로 대체됐습니다. 네트워크 확인 후 다시 빌드하세요.")
        report = p.js("""[...document.querySelectorAll('.page')].map((pg, i) => {
            const folio = pg.querySelector('.folio').getBoundingClientRect();
            let bottom = 0, last = '';
            for (const el of pg.querySelectorAll('*')) {
              if (el.closest('.folio') || !el.getClientRects().length) continue;
              let b = el.getBoundingClientRect().bottom;
              for (let a = el.parentElement; a && a !== pg; a = a.parentElement) {  // 잘려서 안 보이는 부분은 세지 않는다
                if (getComputedStyle(a).overflow !== 'visible') b = Math.min(b, a.getBoundingClientRect().bottom);
              }
              if (b > bottom) { bottom = b; last = (el.textContent || el.tagName).trim().slice(0, 30); }
            }
            return {page: i + 1, gap_px: Math.round(folio.top - bottom), overflow: pg.scrollHeight > pg.clientHeight + 1, last};
        })""")
        # 쪽 번호는 아래 안쪽 여백 안에 있으므로, 실제 잘림·겹침은 '쪽 번호까지의 여백'으로 판단한다
        problems = [r for r in report if r["gap_px"] < 6]
        print("쪽별 여백(쪽 번호까지 px):", [(r["page"], r["gap_px"]) for r in report])
        print("불러온 글꼴:", fonts)
        if broken:
            print("경고: 이미지 로드 실패:", broken)
        if problems:
            print("경고: 넘침:", problems)

        (DOC / "preview").mkdir(exist_ok=True)
        for i in range(len(report)):
            p.shot(DOC / "preview" / f"page-{i + 1}.png", f".page:nth-of-type({i + 1})")
        p.send("Emulation.setDeviceMetricsOverride", {"width": 900, "height": 1200, "deviceScaleFactor": 3, "mobile": False})
        p.shot(DOC / "구조도.png", "#architecture svg", 6)
        p.shot(DOC / "순환구조.png", "figure:not(#architecture) > svg", 6)  # 1쪽 순환 그림 (구조도와 같은 그림을 두 번 찍지 않도록 id 로 구분)

        text = p.js("""[...document.querySelectorAll('.page')].map((pg, i) => {
            const clone = pg.cloneNode(true); clone.querySelectorAll('.folio, svg, .shots').forEach(e => e.remove());
            document.body.appendChild(clone); const t = clone.innerText; clone.remove();
            return `──────── ${i + 1}쪽 ────────\\n` + t.replace(/\\n{3,}/g, '\\n\\n'); }).join('\\n\\n')""")
        (DOC / "제안요약서_본문.txt").write_text(text + "\n\n[이미지] 1쪽 순환구조.png, 2쪽 구조도.png, 5쪽 docs/screens 캡처 5장\n", encoding="utf-8")

        p.send("Emulation.clearDeviceMetricsOverride")
        p.send("Emulation.setEmulatedMedia", {"media": "print"})
        pdf = p.send("Page.printToPDF", {"printBackground": True, "preferCSSPageSize": True,
                                          "marginTop": 0, "marginBottom": 0, "marginLeft": 0, "marginRight": 0}, timeout=120)
        out = DOC / "제안요약서.pdf"
        out.write_bytes(base64.b64decode(pdf["data"]))
    finally:
        chrome.terminate()
        try:
            chrome.wait(timeout=10)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)
        work.unlink(missing_ok=True)

    from pypdf import PdfReader

    reader = PdfReader(str(out))
    body = "".join(pg.extract_text() or "" for pg in reader.pages)
    print(f"PDF {len(reader.pages)}쪽 · {out.stat().st_size // 1024}KB · 과제요약 {n}자 · 팀명 {'입력됨' if args.team else '미입력(노란 칸)'}")
    for must in ("낙인 없는 복지 집행", "제안내용의 목적 및 필요성", "구조 및 기술", "차별성", "기대효과"):
        if must.replace(" ", "") not in body.replace(" ", "").replace("\n", ""):
            print(f"경고: PDF 본문에서 '{must}'를 찾지 못했습니다(글꼴 추출 문제일 수 있음).")
    if len(reader.pages) != 5 or problems or broken:
        sys.exit("검사 실패 — 위 경고를 확인하세요.")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
