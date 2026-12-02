"""시연 영상 초안 녹화 — 기존 통합 시연 화면 녹화 모드(/demo?present=1)의 "다음 →" 버튼을 실제로 눌러 12단계 표준 순서를 무음으로 담는다.

준비:  cd <repo> && TZ=Asia/Seoul MATCHING_ENGINE=rule PORT=8700 .venv/bin/python -m app   (다른 터미널)
실행:  .venv/bin/python docs/presentation/record_demo.py [--base http://127.0.0.1:8700] [--out docs/presentation]

결과:  <out>/시연영상_초안.mp4 (1920×1080, 30fps, H.264, 무음)
       <out>/시연영상_포스터.png (제시·지급 결과 화면)
       <out>/timeline.json      (단계별 시작 시각·자막 — 시연영상_타임라인.md 의 원본)

Playwright 의 화면 녹화(webm)를 ffmpeg 로 mp4 로 바꾼다. 브라우저 경로는 --chromium 으로 바꿀 수 있다.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

# 단계별 머무는 시간(초): 자막과 결과를 읽을 수 있게. 여섯 가지 확인이 있는 제시·지급, 30일 결제 분석, 사업 종료·소각은 길게,
# 결제 시도(거부) 두 단계는 짧게.
INTRO_DWELL = 6.0
CLOSING_DWELL = 8.0
DWELL = {
    "지원 찾기": 15.0,
    "증명 발급": 13.0,
    "제시·지급": 18.0,
    "결제 (8,000원)": 15.0,
    "화이트리스트 밖 결제 시도": 9.0,
    "증명 폐기": 14.0,
    "재검증": 15.0,
    "폐기 후 결제 시도": 9.0,
    "30일 결제 분석": 18.0,
    "1순위 가맹점 온체인 정지": 15.0,
    "정지 가맹점 결제 시도": 11.0,
    "사업 종료·소각": 18.0,
}
DEFAULT_DWELL = 12.0
NEXT_BTN = "#caption button#flow-next"


def wait_server(base: str, timeout: float = 60.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(base + "/api/state", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise SystemExit(f"서버가 응답하지 않습니다: {base}  (먼저 .venv/bin/python -m app 을 켜 주세요)")


def post(base: str, path: str) -> None:
    req = urllib.request.Request(base + path, data=b"{}", headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def wait_idle(page, timeout_ms: int = 60000) -> None:
    """동작이 끝나고(S.busy === null), 검증 결과가 있으면 여섯 확인이 모두 드러날 때까지 기다린다."""
    page.wait_for_function("() => S.busy === null", timeout=timeout_ms)
    page.wait_for_function(
        "() => !S.verification || !S.verification.steps || S.revealed >= S.verification.steps.length",
        timeout=timeout_ms,
    )
    # 재렌더/스크롤 애니메이션·토스트가 자리 잡을 시간
    page.wait_for_timeout(700)


def ensure_spot_visible(page) -> None:
    """페이지의 scrollIntoView 가 이미 처리하지만, 스포트라이트 카드가 보이지 않으면 한 번 더 맞춘다."""
    page.evaluate(
        """() => {
          const el = document.querySelector('.spot');
          if (!el) return;
          const r = el.getBoundingClientRect();
          const cap = document.getElementById('caption');
          const capTop = cap && !cap.hidden ? cap.getBoundingClientRect().top : window.innerHeight;
          if (r.top < 0 || r.top > capTop - 120) el.scrollIntoView({ block: 'start', behavior: 'auto' });
        }"""
    )


def caption_text(page) -> dict:
    return page.evaluate(
        """() => {
          const c = document.getElementById('caption');
          const q = (s) => (c.querySelector(s)?.textContent || '').trim();
          return { step: q('.cap-step'), text: q('.cap-text'), prog: q('.cap-prog'), btn: q('button#flow-next') };
        }"""
    )


def record(base: str, out_dir: Path, chromium: str | None, tmp: Path) -> tuple[Path, list[dict], float]:
    timeline: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        ctx = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=1,
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            record_video_dir=str(tmp),
            record_video_size={"width": 1920, "height": 1080},
        )
        page = ctx.new_page()
        t_start = time.time()
        page.goto(base + "/demo?present=1", wait_until="load")
        page.wait_for_function("() => typeof S !== 'undefined' && !!S.state", timeout=30000)
        page.evaluate("() => document.fonts.ready")
        page.wait_for_timeout(1500)
        page.wait_for_selector(NEXT_BTN, state="visible", timeout=10000)
        el = lambda: time.time() - t_start  # noqa: E731

        cap = caption_text(page)
        timeline.append({"n": 0, "t": round(el(), 1), "label": "시작 화면", "caption": cap["text"], "step": cap["step"]})
        page.wait_for_timeout(int(INTRO_DWELL * 1000))

        n_items = page.evaluate("() => flowItems().length")
        for i in range(n_items):
            label = page.evaluate("() => flowItems()[S.flow]?.label || ''")
            t_click = el()
            page.click(NEXT_BTN)
            wait_idle(page)
            ensure_spot_visible(page)
            cap = caption_text(page)
            timeline.append({"n": i + 1, "t": round(t_click, 1), "label": label, "caption": cap["text"], "step": cap["step"]})
            print(f"[{t_click:6.1f}s] {i + 1:2d}. {label} — {cap['text']}", flush=True)
            page.wait_for_timeout(int(DWELL.get(label, DEFAULT_DWELL) * 1000))

        # 마무리 자막
        t_click = el()
        page.click(NEXT_BTN)
        page.wait_for_timeout(700)
        cap = caption_text(page)
        timeline.append({"n": n_items + 1, "t": round(t_click, 1), "label": "마무리", "caption": cap["text"], "step": cap["step"]})
        print(f"[{t_click:6.1f}s] 마무리 — {cap['text']}", flush=True)
        page.wait_for_timeout(int(CLOSING_DWELL * 1000))
        total = el()

        video = page.video
        page.close()
        ctx.close()   # 여기서 webm 이 완성된다
        webm = Path(video.path())
        browser.close()
    return webm, timeline, total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8700")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--chromium", default=os.environ.get("PLAYWRIGHT_CHROMIUM"),
                    help="Chromium 실행 파일(기본: PLAYWRIGHT_CHROMIUM, 없으면 Playwright 가 설치한 것)")
    ap.add_argument("--crf", type=int, default=22)
    ap.add_argument("--keep-webm", action="store_true")
    a = ap.parse_args()

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    wait_server(a.base)
    post(a.base, "/api/demo/reset")

    tmp = Path(tempfile.mkdtemp(prefix="demo-rec-"))
    webm, timeline, total = record(a.base, out_dir, a.chromium, tmp)
    print(f"녹화 길이(스크립트 기준) {total:.1f}s → {webm}")

    mp4 = out_dir / "시연영상_초안.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), "-c:v", "libx264", "-preset", "slow", "-crf", str(a.crf),
         "-pix_fmt", "yuv420p", "-r", "30", "-movflags", "+faststart", "-an", str(mp4)],
        check=True,
    )
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
        capture_output=True, text=True, check=True).stdout.strip())

    # 포스터: 제시·지급 결과가 화면에 자리 잡은 시점 (클릭 + 7초)
    enroll = next((x for x in timeline if x["label"] == "제시·지급"), None)
    poster_t = min((enroll["t"] + 7.0) if enroll else 30.0, max(dur - 1.0, 0.0))
    poster = out_dir / "시연영상_포스터.png"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{poster_t:.2f}", "-i", str(mp4), "-frames:v", "1",
         "-vf", "scale=1920:1080", str(poster)],
        check=True,
    )

    (out_dir / "timeline.json").write_text(
        json.dumps({"duration": round(dur, 1), "poster_t": round(poster_t, 1), "steps": timeline}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if a.keep_webm:
        shutil.copy(webm, out_dir / "시연영상_초안.webm")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"완료: {mp4} ({dur:.1f}s, {mp4.stat().st_size / 1e6:.1f} MB), 포스터 {poster} @ {poster_t:.1f}s")


if __name__ == "__main__":
    sys.exit(main())
