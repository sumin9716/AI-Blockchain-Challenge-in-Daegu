"""무대용 질의응답 카드 — docs/presentation/질의응답_카드.html 을 A4 PDF 로 렌더한다.

    node docs/presentation/build_deck.js          # 대본과 함께 질의응답_카드.md · .html 을 만든다
    .venv/bin/python scripts/build_qa_card.py     # → docs/presentation/질의응답_카드.pdf
    .venv/bin/python scripts/build_qa_card.py --png /tmp/qa_card   # 쪽마다 PNG 도(눈으로 확인용)

HTML 은 build_deck.js 가 CORE · RISKS · SCEN · CLOSING · QA_RULES 에서 만든다(손으로 고치지 않는다).
렌더 전에 쪽(.page)마다 내용이 아래 바닥글과 겹치거나 쪽 밖으로 넘치는지 브라우저에서 재고, 넘치면 멈춘다.
보조 번호표(.bt)의 칸이 잘리면(…) 멈춘다. PDF 는 임시 파일에 먼저 쓰고, 쪽수가 HTML 의 <meta name="qa-card-pages"> 값과 같을 때만 제자리로 옮긴다(틀리면 예전 PDF 를 그대로 둔다). Playwright Chromium 을 쓴다(설치는 하지 않음 — 실행 파일은 PLAYWRIGHT_CHROMIUM 또는 /opt/pw-browsers/chromium).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRES = ROOT / "docs" / "presentation"
HTML = PRES / "질의응답_카드.html"
PDF = PRES / "질의응답_카드.pdf"

def chromium_executable() -> str | None:
    """tests/e2e/conftest.py 와 같은 순서 — PLAYWRIGHT_CHROMIUM → /opt/pw-browsers/chromium → Playwright 기본값."""
    for cand in (os.environ.get("PLAYWRIGHT_CHROMIUM"), "/opt/pw-browsers/chromium"):
        if cand and Path(cand).is_file():
            return cand
    return None


# 쪽마다: 바닥글(.foot — 있으면)을 뺀 내용의 맨 아래가 바닥글 위(없으면 아래 여백 위)에 있고, 쪽 높이를 넘지 않는지
MEASURE = """() => [...document.querySelectorAll('.page')].map((p) => {
  const box = p.getBoundingClientRect();
  const foot = p.querySelector('.foot');
  const limit = foot ? foot.getBoundingClientRect().top - 0.5 : box.bottom - parseFloat(getComputedStyle(p).paddingBottom);
  let bottom = box.top;
  for (const el of p.querySelectorAll(':scope > *:not(.foot)')) bottom = Math.max(bottom, el.getBoundingClientRect().bottom);
  const minFont = Math.min(...[...p.querySelectorAll('*')].filter((e) => e.childNodes.length && [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))
    .map((e) => parseFloat(getComputedStyle(e).fontSize)));
  const clipped = [...p.querySelectorAll('.bt div')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.textContent.trim());
  return { spare_px: Math.round(limit - bottom), overflow: p.scrollHeight > p.clientHeight + 1, min_font_px: minFont, clipped };
})"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--html", type=Path, default=HTML)
    ap.add_argument("--out", type=Path, default=PDF)
    ap.add_argument("--png", type=Path, default=None, help="쪽마다 PNG 를 이 폴더에 쓴다(확인용)")
    args = ap.parse_args()
    html = args.html.resolve()
    if not html.exists():
        print(f"{html} 이 없습니다 — 먼저 node docs/presentation/build_deck.js", file=sys.stderr)
        return 2
    text = html.read_text(encoding="utf-8")
    m = re.search(r'<meta name="qa-card-pages" content="(\d+)">', text)
    want = int(m.group(1)) if m else None
    if re.search(r"(비밀번호|PIN)\s*[:=]\s*\S|sk-ant-|DAEGU_[A-Z_]*KEY", text):
        print("카드에 비밀번호·PIN·키 값처럼 보이는 문자열이 있습니다 — 렌더하지 않습니다", file=sys.stderr)
        return 3

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        exe = chromium_executable()
        browser = p.chromium.launch(executable_path=exe, headless=True) if exe else p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 794, "height": 1123})  # A4 @ 96 dpi
        page.goto(html.as_uri())
        page.emulate_media(media="print")
        page.evaluate("document.fonts.ready")
        pages = page.evaluate(MEASURE)
        bad = [i + 1 for i, q in enumerate(pages) if q["overflow"] or q["spare_px"] < 0]
        for i, q in enumerate(pages, 1):
            print(f"쪽 {i}: 바닥글 위 여백 {q['spare_px']}px · 넘침 {q['overflow']} · 가장 작은 글자 {q['min_font_px']:.1f}px({q['min_font_px'] * 0.75:.1f}pt) · 잘린 번호표 칸 {len(q['clipped'])}")
        if bad:
            print(f"쪽 {bad} 의 내용이 넘칩니다 — build_deck.js 의 카드 문구나 CSS 를 줄이세요", file=sys.stderr)
            browser.close()
            return 4
        clipped = [c for q in pages for c in q["clipped"]]
        if clipped:
            print(f"보조 번호표 칸이 잘립니다: {clipped} — build_deck.js 의 B_CARD 이름을 줄이세요", file=sys.stderr)
            browser.close()
            return 7
        small = [i + 1 for i, q in enumerate(pages) if q["min_font_px"] < 10 / 0.75 - 0.05]
        if small:
            print(f"쪽 {small} 에 10pt 보다 작은 글자가 있습니다", file=sys.stderr)
            browser.close()
            return 5
        args.out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(suffix=".pdf", prefix=".qa_card_", dir=str(args.out.parent))
        os.close(fd)
        tmp = Path(tmp_name)
        page.pdf(path=str(tmp), format="A4", print_background=True, prefer_css_page_size=True,
                 margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
        if args.png:
            args.png.mkdir(parents=True, exist_ok=True)
            for i, el in enumerate(page.query_selector_all(".page"), 1):
                el.screenshot(path=str(args.png / f"card_p{i}.png"))
        browser.close()

    n = len(re.findall(rb"/Type\s*/Page[^s]", tmp.read_bytes()))
    try:
        from pypdf import PdfReader
        n = len(PdfReader(str(tmp)).pages)
    except ImportError:
        pass
    if want is not None and n != want:
        tmp.unlink(missing_ok=True)
        print(f"PDF 가 {n}쪽입니다 — 카드는 {want}쪽이어야 합니다(예전 PDF 는 그대로 둡니다)", file=sys.stderr)
        return 6
    os.replace(tmp, args.out)
    os.chmod(args.out, 0o644)  # mkstemp 의 0600 을 보통 파일 권한으로
    print(f"wrote {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out} ({n}쪽)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
