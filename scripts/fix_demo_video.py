"""시연 영상 정정판 — 발표 내용과 반대인 영상 속 자막·화면 문구를 ffmpeg 로 덮고(drawbox) 사실대로 고친 짧은 문구(drawtext)를 얹는다.

원본 docs/presentation/시연영상_초안.mp4(3:21, 1920×1080, 30fps, 무음)는 그대로 두고 docs/presentation/시연영상_정정.mp4 를 새로 만든다.
프레임 수·길이·단계 시각(timeline.json)은 원본과 같다 — 프레임을 더하거나 빼지 않고 그림만 덮는다.

고치는 곳(대본 '시연 영상 구간' 표의 '자막·화면 정정' 열 가운데 화면이 발표와 반대로 말하는 것 — FIXES 에 근거와 함께 적음):
  1 오른쪽 위 카운터 '개인정보 기록 0'            → '이름·소득 기록'  (영상 내내 보이는 카운터라 보이는 프레임 전부)
  2 자막 'AI가 … 정합니다'(0:00–0:25)              → 이 녹화는 AI 대신 미리 정한 규칙으로 돌렸다
  3 은행 카드 '… 지원금을 발행했습니다'              → 이번 달 몫은 이미 받아 새 지급 없이 남은 지원금을 새 증명에 연결
  4 가게 단말 '받지 않은 정보: 급식 지원 대상 여부'  → 증명 내용 — 단, 지원금 결제인 것은 보임
  5 자막·서구청 알림 '이름이나 개인정보는 기록되지 않습니다'(1:32–1:48) → 이름·소득은 없지만 지갑 번호의 기록은 남는다
  6 마무리 자막 '누가 지원받았는지는 체인에 남지 않았습니다'(3:12–3:21) → 지갑 번호의 지원·결제 기록은 남았다
  7 위쪽 단계 막대 1단계 부제 'AI가 지원을 찾아줌'(영상 내내 보임)   → 녹화는 규칙으로 찾음
  8 위쪽 단계 막대 8단계 부제 '미사용 잔액 자동 반납'(영상 내내 보임) → 잔액 소각(이 녹화엔 없음) — 시험망 잔액 회수는 미실행

정직 표기: 덮은 자리는 모두 '정정' 표시(호박색 — 녹화 화면의 경고 알림과 같은 계열)를 달아, 원래 제품 화면이 띄운 문구가 아니라 편집에서
고친 문구임을 드러낸다. 제품 화면(app/web/demo/app.js)의 문구는 이 스크립트가 바꾸지 않는다.

자리 찾기: 녹화 모드는 세 단(지갑·기관·체인)이 따로 부드럽게 스크롤되므로, 고칠 문구의 위치를 프레임마다 찾는다 — 원본의 기준 프레임에서
잘라 낸 문구 그림(템플릿)을 같은 x 에서 세로로 훑어 정규화 상관(NCC)이 가장 큰 자리를 고른다. 화면 가장자리에 걸려 일부만 보이는
프레임은 보이는 줄만으로 맞추고, 그때는 글자 없이 덮개만 그린다(잘린 글자가 머리말 위로 넘치지 않게). 자막은 위치가 고정이라
기준 자막과 같은 프레임에만 얹는다. 위쪽 단계 막대(fixed)도 고정 위치라 자막처럼 기준 문구와 닮은 프레임에만 덮는다. 같은 자리가 이어지는 프레임끼리 묶어 drawbox/drawtext 의 enable='between(n,a,b)' 로 켠다.

실행:  .venv/bin/python scripts/fix_demo_video.py [--check-dir DIR] [--crf 22]
결과:  docs/presentation/시연영상_정정.mp4 · docs/presentation/시연영상_포스터_정정.png(timeline.json 의 poster_t 프레임)
       docs/presentation/video_fixes.json(고친 곳·원문·정정 문구·근거·적용 프레임 구간·해시·길이)
       --check-dir 를 주면 고친 곳마다 원본/정정 비교 그림(PNG)을 그 폴더에 남긴다(눈으로 글자 잘림·가독성 확인용).
필요:  ffmpeg/ffprobe(drawbox·drawtext·libx264) · numpy · Noto Sans/Serif CJK 글꼴(/usr/share/fonts/opentype/noto) · (선택) Pillow — 글자 폭 확인
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PRES = ROOT / "docs" / "presentation"
SRC = PRES / "시연영상_초안.mp4"
OUT = PRES / "시연영상_정정.mp4"
POSTER_OUT = PRES / "시연영상_포스터_정정.png"
FIXES_JSON = PRES / "video_fixes.json"
TIMELINE = PRES / "timeline.json"

W, H, FPS = 1920, 1080, 30
# 녹화 모드(app/web/demo/style.css body.present .stage: padding 14px 18px 74px)에서 세 단이 스크롤되는 창의 위·아래(픽셀, 아래는 미포함)
VIEW_TOP, VIEW_BOTTOM = 156, 1006

FONT_DIR = Path("/usr/share/fonts/opentype/noto")
FONTS = {  # drawtext 는 .ttc 의 0번 글꼴(JP)을 쓴다 — 한글 글리프는 지역판이 같다. 폭 확인(Pillow)도 같은 0번으로 잰다.
    "sans": FONT_DIR / "NotoSansCJK-Regular.ttc",
    "sans_bold": FONT_DIR / "NotoSansCJK-Bold.ttc",
    "serif_bold": FONT_DIR / "NotoSerifCJK-Bold.ttc",
}

# 정정 표시 색 — 녹화 화면의 경고 알림(.alert.warn: --warn #8a5a12 · --warn-soft #f5ead3)과 같은 계열. 글자는 더 짙게(대비 약 9:1).
FIX_BG, FIX_EDGE, FIX_INK = "0xf5ead3", "0x8a5a12", "0x5c3a08"
CAPTION_INK = "0xffffff"

MATCH_MIN = 0.85      # 온전히 보일 때 NCC 하한
CAPTION_MIN = 0.55    # 자막 띠: 페이지를 막 연 0.7초(프레임 42–61)는 웹 글꼴이 덜 받아져 같은 문장이 다른 글꼴로 보인다(NCC 0.64–0.73).
                      # 다른 단계 자막과의 NCC 는 0.36 이하라 이 값으로 둘을 가른다.
PARTIAL_MIN = 0.90    # 가장자리에 걸려 일부만 보일 때 NCC 하한(보이는 줄이 적으니 더 엄격하게)
PARTIAL_ROWS = 6      # 일부만 보일 때 맞춰 볼 최소 줄 수
PARTIAL_NEAR = 3      # 일부 보임은 온전히 찾은 프레임에서 이 프레임 수 안에서만 인정
STATIC_DIFF = 4       # 앞 프레임과 이만큼도 다르지 않으면 앞 결과를 그대로 쓴다
LEAK_FULL, LEAK_PARTIAL, LEAK_ROWS = 0.70, 0.80, 5   # 정정판 점검: 원래 문구가 이 이상 닮게 남아 있으면 '샌 프레임'으로 센다
LEAK_CAPTION = 0.50

# ── 고칠 곳 ────────────────────────────────────────────────────────────────────────────────────────────
# ref_frame/tmpl: 원본에서 템플릿을 잘라 낼 기준 프레임과 사각형(x0, y0, x1, y1 — x1·y1 미포함).
# box: 기준 프레임에서 덮을 사각형(같은 좌표계). 찾은 위치만큼 함께 옮긴다. text_x: 글자 시작 x(같은 좌표계).
# kind: track(스크롤 따라 찾음) · caption(아래 자막 띠 — 고정 위치, 기준 자막과 같은 프레임에만)
#       · fixed(위쪽 단계 막대 — 스크롤 창 밖 고정 위치, 기준 문구와 닮은 프레임에만. 그리기는 track 과 같은 '정정' 덮개).
FIXES: List[dict] = [
    {
        "id": "privacy_counter",
        "place": 1,
        "script_rows": ["0:00.0–0:09.6 시작 화면"],
        "target": "오른쪽 '체인에 남은 것' 카운터의 이름표(숫자 0 아래)",
        "original": "개인정보 기록",
        "corrected": "이름·소득 기록",
        "why": "장부에 이름·소득은 없지만 이름 대신 쓰는 지갑 번호의 지원·결제 기록은 남는다(대본 0:00–0:09.6 '개인정보 0은 이름과 소득이 없다는 뜻' · 9번 '아직 부족한 점'). 카운터가 영상 내내 보여 보이는 프레임 전부를 고쳤다.",
        "kind": "track",
        "ref_frame": 150, "tmpl": [1733, 274, 1805, 291], "search_x": [1700, 1910],
        "box": [1731, 271, 1889, 295], "text_x": 1736, "font": "sans", "size": 12, "edge": 0,
        "prefix": "정정 · ",
    },
    {
        "id": "caption_rule_based",
        "place": 2,
        "script_rows": ["0:00.0–0:09.6 시작 화면", "0:09.6–0:25.4 ① 지원 찾기"],
        "target": "아래 자막 띠(1/8)",
        "original": "AI가 보호자의 상황 설명을 읽고 받을 수 있는 지원과, 보여줘야 할 최소한의 사실을 정합니다",
        "corrected": "보호자의 상황 설명으로 받을 수 있는 지원과 보여 줄 최소한의 사실을 고릅니다 — 이 녹화는 AI 대신 미리 정한 규칙으로 돌렸습니다",
        "why": "녹화는 규칙 기반 매칭(MATCHING_ENGINE=rule — docs/presentation/record_demo.py 준비 줄, 화면의 '규칙 기반' 표시)으로 돌렸다. 대본 ① '이 녹화는 AI 대신 미리 정한 규칙으로 돌렸습니다'.",
        "kind": "caption",
        "ref_frame": 150, "tmpl": [66, 1028, 1690, 1064],
        "box": [68, 1022, 1662, 1070], "text_x": 126, "font": "serif_bold", "size": 17,
    },
    {
        "id": "bank_rebound",
        "place": 3,
        "script_rows": ["0:39.5–1:03.2 ③ 골라 보여 주고 지원금 받기"],
        "target": "iM뱅크 카드의 초록 알림(검증 통과)",
        "original": "검증 통과 — 증명이 유효하다는 사실만 확인하고 지원금을 발행했습니다.",
        "corrected": "검증 통과 — 증명이 유효한지만 확인했습니다. 이번 달 몫은 이미 받아, 새 지급 없이 남은 지원금을 새 증명에 연결했습니다.",
        "why": "이 구간의 실제 기록은 새 지급이 아니라 Rebound(재발급된 증명에 기존 지원금 연결, 추가 지급 없음)다 — 같은 가구가 같은 달에 이미 받았기 때문(대본 운영 메모 · app/world.py · 화면 오른쪽 기록 '재발급된 증명에 기존 지원금 연결 (추가 지급 없음)').",
        "kind": "track",
        "ref_frame": 1500, "tmpl": [470, 603, 800, 648], "search_x": [440, 1500],
        "box": [477, 606, 1485, 646], "text_x": 492, "font": "sans", "size": 14, "edge": 3,
        "prefix": "정정 · ",
    },
    {
        "id": "pos_not_received",
        "place": 4,
        "script_rows": ["1:03.2–1:21.7 ④ 가게에서 결제"],
        "target": "가게 단말 카드 '받지 않은 정보'의 둘째 줄(오른쪽 ✕ 는 그대로)",
        "original": "급식 지원 대상 여부",
        "corrected": "증명 내용 — 단, 지원금 결제인 것은 보임",
        "why": "지원금 전용 결제라 가게는 지원금 결제인 줄 안다(대본 ④ 정정 열). 가게가 받지 않는 것은 이름·연락처와 증명 내용이다. 단말 카드가 영상 대부분에 보여 보이는 프레임 전부를 고쳤다.",
        "kind": "track",
        "ref_frame": 150, "tmpl": [995, 902, 1110, 923], "search_x": [960, 1500],
        "box": [993, 900, 1453, 926], "text_x": 999, "font": "sans", "size": 13, "edge": 0,
        "prefix": "정정 · ",
    },
    {
        "id": "caption_revoke",
        "place": 5,
        "script_rows": ["1:32.1–1:48.4 ⑥ 자격 종료"],
        "target": "아래 자막 띠(5/8)",
        "original": "가구 상황이 바뀌면 체인에는 폐기 비트 하나만 켜집니다 — 이름이나 개인정보는 기록되지 않습니다",
        "corrected": "가구 형편이 바뀌어 구청이 자격을 끝냅니다 — 이름·소득은 없지만, 이름 대신 쓰는 지갑 번호의 기록은 장부에 남습니다",
        "why": "대본 ⑥ '이름과 소득은 없지만, 이름 대신 쓰는 지갑 번호의 기록은 장부에 남습니다' · 9번 '지갑 번호의 지원 금액, 결제한 가게, 시각은 남습니다'.",
        "kind": "caption",
        "ref_frame": 3000, "tmpl": [66, 1028, 1690, 1064],
        "box": [68, 1022, 1662, 1070], "text_x": 126, "font": "serif_bold", "size": 17,
    },
    {
        "id": "issuer_revoke_alert",
        "place": 5,
        "script_rows": ["1:32.1–1:48.4 ⑥ 자격 종료"],
        "target": "서구청 카드의 폐기 알림(자막과 같은 주장)",
        "original": "증명 #2615549928 폐기됨 — 체인에는 비트 하나만 켜졌고, 이름이나 개인정보는 기록되지 않습니다.",
        "corrected": "증명 #2615549928 폐기됨 — 장부엔 폐기 표시만 켜졌습니다. 이름·소득은 없지만, 지갑 번호의 기록은 남습니다.",
        "why": "폐기 거래 자체는 발급기관과 상태 번호만 남기지만(contracts/CredentialRegistry.sol CredentialRevoked), 같은 장부에 지갑 번호의 지원·결제 기록이 남는다 — 자막(5번)과 같은 이유로 함께 고쳤다.",
        "kind": "track",
        "ref_frame": 3150, "tmpl": [470, 338, 800, 381], "search_x": [440, 1500],
        "box": [477, 340, 1485, 380], "text_x": 492, "font": "sans", "size": 14, "edge": 3,
        "prefix": "정정 · ",
    },
    {
        "id": "caption_closing",
        "place": 6,
        "script_rows": ["3:12.0–3:20.7 마무리"],
        "target": "아래 자막 띠(끝)",
        "original": "한 바퀴가 끝났습니다 — 자격은 증명됐지만, 누가 지원받았는지는 체인에 남지 않았습니다",
        "corrected": "한 바퀴가 끝났습니다 — 이름·소득은 장부에 남지 않았지만, 지갑 번호의 지원·결제 기록은 남았습니다",
        "why": "대본 마무리 '이름 대신 쓴 지갑 번호의 기록은 남습니다' · 9번 '지갑 번호의 지원 금액, 결제한 가게, 시각은 남습니다'.",
        "kind": "caption",
        "ref_frame": 5900, "tmpl": [60, 1028, 1690, 1064],
        "box": [62, 1022, 1662, 1070], "text_x": 120, "font": "serif_bold", "size": 17,
    },
    {
        "id": "stepbar_find",
        "place": 7,
        "script_rows": ["0:09.6–0:25.4 ① 지원 찾기"],
        "target": "위쪽 단계 막대 1단계 '지원 찾기'의 부제",
        "original": "AI가 지원을 찾아줌",
        "corrected": "녹화는 규칙으로 찾음",
        "why": "녹화는 규칙 기반 매칭(MATCHING_ENGINE=rule)으로 돌렸다 — 2번(자막)과 같은 이유. 단계 막대는 영상 내내 보여 보이는 프레임 전부를 고쳤다.",
        "kind": "fixed",
        "ref_frame": 150, "tmpl": [40, 113, 150, 129],
        "box": [38, 110, 234, 133], "text_x": 44, "font": "sans", "size": 12, "edge": 0,
        "prefix": "정정 · ",
    },
    {
        "id": "stepbar_expire",
        "place": 8,
        "script_rows": ["0:00.0–0:09.6 시작 화면"],
        "target": "위쪽 단계 막대 8단계 '사업 종료·소각'의 부제",
        "original": "미사용 잔액 자동 반납",
        "corrected": "잔액 소각(이 녹화엔 없음)",
        "why": "이 녹화(시험망 11단계)에는 사업 종료 단계가 없고, 시험망에서 잔액 회수는 실행하지 않았다(9번 ④ '잔액 회수는 미실행'). 원화 반납은 체인 밖 절차(B6) — '자동 반납'은 발표와 어긋난다. 단계 막대는 영상 내내 보여 보이는 프레임 전부를 고쳤다.",
        "kind": "fixed",
        "ref_frame": 150, "tmpl": [1719, 113, 1830, 129],
        "box": [1717, 110, 1914, 133], "text_x": 1723, "font": "sans", "size": 12, "edge": 0,
        "prefix": "정정 · ",
    },
]

# 대본 표의 '자막·화면 정정' 열 가운데 화면을 고치지 않은 줄 — 화면이 발표와 반대가 아니라 말로 보충하는 것
NOT_CHANGED: List[dict] = [
    {"script_row": "1:21.7–1:32.1 ⑤ 급식카드 가맹점이 아닌 가게",
     "reason": "화면 '[데모] 급식카드 미가맹 업소'·'결제 거절'은 사실과 같다. 거절이 장부 규칙을 미리 돌려 본 결과라 장부 기록이 없다는 점은 말과 Q11 로 보충한다."},
    {"script_row": "1:48.4–2:06.9 ⑦ 같은 증명 다시 내기",
     "reason": "자막 '다섯 번째 확인'은 표현 문제일 뿐 사실과 반대가 아니다. 말로는 '자격이 끝났는지 보는 단계'라고 한다."},
    {"script_row": "2:06.9–2:17.2 ⑧ 자격 종료 뒤 결제",
     "reason": "'결제도 컨트랙트가 막습니다'는 사실과 같다(미리 돌린 장부 규칙의 거절 — 기록 없음, Q11)."},
    {"script_row": "2:41.3–2:59.6 ⑩ 담당자가 누르는 정지",
     "reason": "버튼 '1순위 가맹점 온체인 정지'는 녹화 모드가 1순위 가게를 자동으로 고른 것뿐이고 정지는 버튼을 눌러 일어난다 — 말로 밝힌다."},
    {"script_row": "2:59.6–3:12.0 ⑪ 정지된 가게 결제",
     "reason": "'소명 확인 → 정지 해제' 버튼은 통합 화면의 버튼일 뿐 사실과 반대가 아니다 — 말하지 않는다(Q8)."},
]


# ── 프레임 읽기 ─────────────────────────────────────────────────────────────────────────────────────────
def run(cmd: List[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, **kw)


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
               "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames,codec_name,pix_fmt:format=duration,size",
               "-of", "json", str(path)], capture_output=True, text=True).stdout
    j = json.loads(out)
    s, f = j["streams"][0], j["format"]
    num, den = s["r_frame_rate"].split("/")
    return {"width": s["width"], "height": s["height"], "fps": round(int(num) / int(den), 3), "codec": s["codec_name"],
            "pix_fmt": s["pix_fmt"], "frames": int(s["nb_read_frames"]), "duration": round(float(f["duration"]), 3),
            "size_bytes": int(f["size"])}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_gray(path: Path) -> Iterator[np.ndarray]:
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         stdout=subprocess.PIPE)
    assert p.stdout is not None
    size = W * H
    try:
        while True:
            b = p.stdout.read(size)
            if len(b) < size:
                break
            yield np.frombuffer(b, np.uint8).reshape(H, W)
    finally:
        p.stdout.close()
        p.wait()


def gray_frames(path: Path, ns: List[int]) -> Dict[int, np.ndarray]:
    """원하는 프레임 번호만 회색조로(템플릿용 — 훑기와 같은 디코딩·변환)."""
    want = sorted(set(ns))
    sel = "+".join(f"eq(n\\,{n})" for n in want)
    out = run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf", f"select={sel}", "-fps_mode", "passthrough",
               "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    frames = np.frombuffer(out, np.uint8).reshape(-1, H, W)
    if len(frames) != len(want):
        raise SystemExit(f"기준 프레임을 다 읽지 못했습니다: {len(frames)}/{len(want)}")
    return dict(zip(want, frames))


# ── 위치 찾기 ───────────────────────────────────────────────────────────────────────────────────────────
class Template:
    def __init__(self, img: np.ndarray, x0: int, y0: int):
        self.img = img.astype(np.float32)
        self.h, self.w = img.shape
        self.x0, self.y0 = x0, y0
        z = self.img - self.img.mean()
        self.z = z
        self.norm = float(np.sqrt((z * z).sum())) + 1e-6
        if self.norm / np.sqrt(z.size) < 8:
            raise SystemExit("템플릿에 글자가 거의 없습니다(기준 프레임·사각형 확인)")


def ncc_column(frame: np.ndarray, t: Template, y_lo: int, y_hi: int) -> Tuple[float, int]:
    """x 는 템플릿 자리 그대로, 세로 [y_lo, y_hi) 안에서 템플릿이 온전히 들어가는 자리 중 NCC 최대(값, 위쪽 y)."""
    S = frame[y_lo:y_hi, t.x0:t.x0 + t.w].astype(np.float32)
    n = S.shape[0] - t.h + 1
    if n <= 0:
        return -1.0, -1
    P = S @ t.z.T  # (rows, h) — 줄끼리의 내적; 대각선 합이 상관
    C = np.zeros(n, np.float64)
    for i in range(t.h):
        C += P[i:i + n, i]
    S64 = S.astype(np.float64)
    cs = np.concatenate([[0.0], np.cumsum(S64.sum(1))])
    cq = np.concatenate([[0.0], np.cumsum((S64 * S64).sum(1))])
    N = t.h * t.w
    sm = cs[t.h:t.h + n] - cs[:n]
    sq = cq[t.h:t.h + n] - cq[:n]
    var = sq - sm * sm / N
    ncc = C / (np.sqrt(np.maximum(var, 1e-6)) * t.norm)
    ncc[var / N < 9] = -1.0  # 거의 단색인 곳은 후보에서 뺀다
    k = int(ncc.argmax())
    return float(ncc[k]), y_lo + k


def ncc_partial(frame: np.ndarray, t: Template, min_rows: int = PARTIAL_ROWS) -> Tuple[float, int]:
    """창 위·아래 가장자리에 걸려 일부만 보이는 자리 — 보이는 줄만으로 NCC."""
    best = (-1.0, -1)
    cands = list(range(VIEW_TOP - t.h + min_rows, VIEW_TOP)) + list(range(VIEW_BOTTOM - t.h + 1, VIEW_BOTTOM - min_rows + 1))
    for y in cands:
        a, b = max(y, VIEW_TOP), min(y + t.h, VIEW_BOTTOM)
        if b - a < min_rows:
            continue
        S = frame[a:b, t.x0:t.x0 + t.w].astype(np.float64)
        T = t.img[a - y:b - y].astype(np.float64)
        Sz, Tz = S - S.mean(), T - T.mean()
        den = np.sqrt((Sz * Sz).sum() * (Tz * Tz).sum())
        if den <= 0 or (Sz * Sz).mean() < 9:
            continue
        v = float((Sz * Tz).sum() / den)
        if v > best[0]:
            best = (v, y)
    return best


def track(src: Path, n_frames: int, templates: Dict[str, Template]) -> Dict[str, List[Optional[Tuple[str, int]]]]:
    """프레임마다 고칠 곳의 위쪽 y. ('full', y) 온전히 보임 · ('part', y) 가장자리에 걸림 · None 없음."""
    fixes = {f["id"]: f for f in FIXES}
    res: Dict[str, List[Optional[Tuple[str, int]]]] = {k: [] for k in templates}
    partial_raw: Dict[str, Dict[int, int]] = {k: {} for k in templates}
    prev: Optional[np.ndarray] = None
    last: Dict[str, Optional[Tuple[str, int]]] = {}
    for n, f in enumerate(iter_gray(src)):
        for fid, t in templates.items():
            fx = fixes[fid]
            if fx["kind"] in ("caption", "fixed"):
                S = f[t.y0:t.y0 + t.h, t.x0:t.x0 + t.w].astype(np.float32)
                Sz = S - S.mean()
                den = float(np.sqrt((Sz * Sz).sum())) * t.norm
                v = float((Sz * t.z).sum() / den) if den > 0 else -1.0
                res[fid].append(("full", t.y0) if v >= CAPTION_MIN else None)
                continue
            sx0, sx1 = fx["search_x"]
            if prev is not None and fid in last:
                d = np.abs(f[VIEW_TOP:VIEW_BOTTOM, sx0:sx1].astype(np.int16) - prev[VIEW_TOP:VIEW_BOTTOM, sx0:sx1].astype(np.int16))
                if int(d.max()) <= STATIC_DIFF:
                    res[fid].append(last[fid])
                    continue
            v, y = ncc_column(f, t, VIEW_TOP, VIEW_BOTTOM)
            r: Optional[Tuple[str, int]] = ("full", y) if v >= MATCH_MIN else None
            if r is None:
                pv, py = ncc_partial(f, t)
                if pv >= PARTIAL_MIN:
                    partial_raw[fid][n] = py
            res[fid].append(r)
            last[fid] = r
        prev = f.copy()
        if (n + 1) % 1500 == 0:
            print(f"  … {n + 1}/{n_frames} 프레임", flush=True)
    # 일부 보임은 온전히 찾은 프레임 근처에서만 인정
    for fid, cand in partial_raw.items():
        full = [i for i, r in enumerate(res[fid]) if r is not None]
        fullset = set(full)
        for i, y in cand.items():
            if any((i + d) in fullset for d in range(-PARTIAL_NEAR, PARTIAL_NEAR + 1)):
                res[fid][i] = ("part", y)
    return res


def runs(states: List[Optional[Tuple[str, int]]]) -> List[Tuple[int, int, Tuple[str, int]]]:
    """같은 상태가 이어지는 프레임 묶음 [(a, b, state)] — b 포함."""
    out: List[Tuple[int, int, Tuple[str, int]]] = []
    for i, s in enumerate(states):
        if s is None:
            continue
        if out and out[-1][2] == s and out[-1][1] == i - 1:
            out[-1] = (out[-1][0], i, s)
        else:
            out.append((i, i, s))
    return out


def spans(states: List[Optional[Tuple[str, int]]]) -> List[Tuple[int, int]]:
    """덮개가 켜진 프레임 구간(자리와 무관하게 이어 붙임) — b 포함."""
    out: List[Tuple[int, int]] = []
    for i, s in enumerate(states):
        if s is None:
            continue
        if out and out[-1][1] == i - 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


# ── 그리기 ─────────────────────────────────────────────────────────────────────────────────────────────
def text_width(text: str, font: str, size: int) -> int:
    try:
        from PIL import ImageFont
    except ImportError:  # Pillow 가 없으면 한글 한 글자 = 글자 크기로 어림
        return int(sum(size if ord(c) > 0x2E80 else size * 0.55 for c in text))
    f = ImageFont.truetype(str(FONTS[font]), size, index=0)
    return int(np.ceil(f.getlength(text)))


def layout(fx: dict) -> dict:
    """글자 크기를 정하고(상자에 안 들어가면 0.5px 씩이 아니라 1px 씩 줄임 — drawtext 는 정수 크기) 폭을 잰다."""
    x0, y0, x1, y1 = fx["box"]
    text = fx.get("prefix", "") + fx["corrected"]
    size = fx["size"]
    room = x1 - (fx["text_x"]) - 6
    while text_width(text, fx["font"], size) > room and size > 11:
        size -= 1
    w = text_width(text, fx["font"], size)
    if w > room:
        raise SystemExit(f"{fx['id']}: 정정 문구가 상자보다 깁니다({w}px > {room}px)")
    return {"text": text, "size": size, "text_w": w, "room": room}


def esc_path(p: Path) -> str:
    s = str(p)
    if any(c in s for c in "':,;[]\\ "):
        raise SystemExit(f"임시 경로에 필터 특수문자가 있습니다: {s}")
    return s


def plan(fx: dict, lay: dict, states: List[Optional[Tuple[str, int]]], ref_y: int) -> List[dict]:
    """같은 자리가 이어지는 프레임 묶음마다 덮개 사각형(창에 맞춰 자름)과 글자를 얹을지."""
    bx0, by0, bx1, by1 = fx["box"]
    track_kind = fx["kind"] == "track"
    out: List[dict] = []
    for a, b, (mode, y) in runs(states):
        dy = y - ref_y
        y0, y1 = by0 + dy, by1 + dy
        cy0, cy1 = max(y0, VIEW_TOP if track_kind else 0), min(y1, VIEW_BOTTOM if track_kind else H)
        if cy1 <= cy0:
            continue
        # 글자 띠(가운데 ± 글자 크기의 0.75)가 창 안에 온전히 들어올 때만 글자를 얹는다 — 머리말·자막 띠 위로 넘치지 않게
        cy = (y0 + y1) / 2
        text = cy - 0.75 * lay["size"] >= cy0 and cy + 0.75 * lay["size"] <= cy1
        out.append({"a": a, "b": b, "mode": mode, "x0": bx0, "x1": bx1, "y0": y0, "y1": y1, "cy0": cy0, "cy1": cy1, "text": text})
    return out


def filters_for(fx: dict, lay: dict, steps: List[dict], tmp: Path) -> List[str]:
    out: List[str] = []
    tf = tmp / f"{fx['id']}.txt"
    tf.write_text(lay["text"], encoding="utf-8")
    tag_file = tmp / "tag.txt"
    tag_file.write_text("정정", encoding="utf-8")
    font = esc_path(FONTS[fx["font"]])
    for st in steps:
        x0, x1, cy0, cy1 = st["x0"], st["x1"], st["cy0"], st["cy1"]
        mid = (st["y0"] + st["y1"]) / 2
        en = f"enable='between(n,{st['a']},{st['b']})'"
        if fx["kind"] == "caption":
            out.append(f"drawbox=x={x0}:y={cy0}:w={x1 - x0}:h={cy1 - cy0}:color={fx['_caption_bg']}@1:t=fill:{en}")
            # '정정' 꼬리표 — 자막 띠 왼쪽의 단계 표시(1/8)와 비슷한 크기의 호박색 칸
            tag_x, tag_w, tag_y0 = x0 + 8, 44, int(mid) - 12
            out.append(f"drawbox=x={tag_x}:y={tag_y0}:w={tag_w}:h=24:color={FIX_BG}@1:t=fill:{en}")
            out.append(f"drawtext=fontfile={esc_path(FONTS['sans_bold'])}:textfile={esc_path(tag_file)}:expansion=none:"
                       f"fontsize=13:fontcolor={FIX_EDGE}:x={tag_x}+({tag_w}-tw)/2:y={tag_y0 + 12}-th/2:{en}")
            out.append(f"drawtext=fontfile={font}:textfile={esc_path(tf)}:expansion=none:fontsize={lay['size']}:"
                       f"fontcolor={CAPTION_INK}:x={fx['text_x']}:y={mid:.1f}-th/2:{en}")
            continue
        out.append(f"drawbox=x={x0}:y={cy0}:w={x1 - x0}:h={cy1 - cy0}:color={FIX_BG}@1:t=fill:{en}")
        if fx.get("edge"):
            out.append(f"drawbox=x={x0}:y={cy0}:w={fx['edge']}:h={cy1 - cy0}:color={FIX_EDGE}@1:t=fill:{en}")
        else:
            # 얇은 테두리(1px) — 덮개가 원래 화면의 일부가 아님을 드러낸다
            out.append(f"drawbox=x={x0}:y={cy0}:w={x1 - x0}:h={cy1 - cy0}:color={FIX_EDGE}@0.55:t=1:{en}")
        if st["text"]:
            out.append(f"drawtext=fontfile={font}:textfile={esc_path(tf)}:expansion=none:fontsize={lay['size']}:"
                       f"fontcolor={FIX_INK}:x={fx['text_x']}:y={mid:.1f}-th/2:{en}")
    return out


def leak_check(out: Path, templates: Dict[str, Template]) -> Dict[str, List[int]]:
    """정정판에서 원래 문구가 아직 보이는 프레임 — 같은 템플릿을 더 느슨한 기준(LEAK_*)으로 다시 훑는다."""
    fixes = {f["id"]: f for f in FIXES}
    leaks: Dict[str, List[int]] = {k: [] for k in templates}
    prev: Optional[np.ndarray] = None
    last: Dict[str, bool] = {}
    for n, f in enumerate(iter_gray(out)):
        for fid, t in templates.items():
            fx = fixes[fid]
            if fx["kind"] in ("caption", "fixed"):
                S = f[t.y0:t.y0 + t.h, t.x0:t.x0 + t.w].astype(np.float32)
                Sz = S - S.mean()
                den = float(np.sqrt((Sz * Sz).sum())) * t.norm
                if den > 0 and float((Sz * t.z).sum() / den) >= LEAK_CAPTION:
                    leaks[fid].append(n)
                continue
            sx0, sx1 = fx["search_x"]
            if prev is not None and fid in last:
                d = np.abs(f[VIEW_TOP:VIEW_BOTTOM, sx0:sx1].astype(np.int16) - prev[VIEW_TOP:VIEW_BOTTOM, sx0:sx1].astype(np.int16))
                if int(d.max()) <= STATIC_DIFF:
                    if last[fid]:
                        leaks[fid].append(n)
                    continue
            hit = ncc_column(f, t, VIEW_TOP, VIEW_BOTTOM)[0] >= LEAK_FULL or ncc_partial(f, t, LEAK_ROWS)[0] >= LEAK_PARTIAL
            if hit:
                leaks[fid].append(n)
            last[fid] = hit
        prev = f.copy()
    return leaks


def caption_bg(frame_rgb: np.ndarray, box: List[int]) -> str:
    x0, y0, x1, y1 = box
    region = frame_rgb[y0:y1, x0:x1].reshape(-1, 3)
    vals, counts = np.unique(region, axis=0, return_counts=True)
    r, g, b = (int(v) for v in vals[counts.argmax()])
    return f"0x{r:02x}{g:02x}{b:02x}"


def rgb_frame(path: Path, n: int) -> np.ndarray:
    out = run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf", f"select=eq(n\\,{n})", "-fps_mode", "passthrough",
               "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(out, np.uint8).reshape(H, W, 3)


def mmss(n: int) -> str:
    t = n / FPS
    return f"{int(t // 60)}:{t % 60:04.1f}"


# ── 확인 그림 ───────────────────────────────────────────────────────────────────────────────────────────
def check_frames(fx: dict, states: List[Optional[Tuple[str, int]]], steps: List[dict], leaks: List[int]) -> List[Tuple[int, str]]:
    """고친 곳마다 볼 프레임: 가장 오래 머문 자리의 가운데 · 구간마다 첫·끝 프레임 · 덮개만 그린 프레임 · 원래 문구가 남은 프레임."""
    picks: List[Tuple[int, str]] = []
    if steps:
        st = max(steps, key=lambda p: p["b"] - p["a"])
        picks.append(((st["a"] + st["b"]) // 2, "longest"))
    for a, b in spans(states)[:6]:
        picks.append((a, "span-start"))
        picks.append((b, "span-end"))
    for p in [p for p in steps if not p["text"]][:4]:
        picks.append((p["a"], "edge-only"))
    for n in leaks[:6]:
        picks.append((n, "leak"))
    seen, out = set(), []
    for n, why in picks:
        if n not in seen:
            seen.add(n)
            out.append((n, why))
    return out


def rgb_frames(path: Path, ns: List[int]) -> Dict[int, np.ndarray]:
    want = sorted(set(ns))
    sel = "+".join(f"eq(n\\,{n})" for n in want)
    raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf", f"select={sel}", "-fps_mode", "passthrough",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
    return dict(zip(want, frames))


def write_checks(check_dir: Path, src: Path, out: Path, fixes_meta: List[dict], states: Dict[str, List],
                 plans: Dict[str, List[dict]], leaks: Dict[str, List[int]]) -> List[str]:
    """원본(위)과 정정판(아래)을 같은 자리로 잘라 붙인 그림. 원래 문구가 남은 프레임은 화면 전체를 반으로 줄여 붙인다."""
    try:
        from PIL import Image
    except ImportError:
        print("Pillow 가 없어 확인 그림을 건너뜁니다")
        return []
    check_dir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for fx in fixes_meta:
        fid = fx["id"]
        for n, why in check_frames(fx, states[fid], plans[fid], leaks.get(fid, [])):
            jobs.append((fx, n, why))
    ns = [n for _, n, _ in jobs]
    a_frames, b_frames = rgb_frames(src, ns), rgb_frames(out, ns)
    made: List[str] = []
    for fx, n, why in jobs:
        st = states[fx["id"]][n]
        if st is None:
            top, bottom = a_frames[n][::2, ::2], b_frames[n][::2, ::2]
        else:
            bx0, by0, bx1, by1 = fx["box"]
            dy = st[1] - fx["_ref_y"]
            cx0, cx1 = max(0, bx0 - 40), min(W, bx1 + 40)
            cy0, cy1 = max(0, by0 + dy - 50), min(H, by1 + dy + 50)
            top, bottom = a_frames[n][cy0:cy1, cx0:cx1], b_frames[n][cy0:cy1, cx0:cx1]
        sep = np.full((4, top.shape[1], 3), (174, 53, 39), np.uint8)
        png = check_dir / f"{fx['id']}_n{n:04d}_{why}.png"
        Image.fromarray(np.vstack([top, sep, bottom])).save(png)
        made.append(str(png))
    return made


# ── 본체 ───────────────────────────────────────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", default=str(SRC))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--json", default=str(FIXES_JSON))
    ap.add_argument("--poster", default=str(POSTER_OUT))
    ap.add_argument("--crf", type=int, default=22, help="원본과 같은 값(record_demo.py 기본 22)")
    ap.add_argument("--check-dir", default=None, help="원본/정정 비교 그림을 남길 폴더")
    ap.add_argument("--skip-leak-check", action="store_true", help="정정판에 원래 문구가 남았는지 다시 훑는 단계를 건너뜀")
    a = ap.parse_args()

    src, out = Path(a.src), Path(a.out)
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} 이 없습니다")
    for fpath in FONTS.values():
        if not fpath.exists():
            raise SystemExit(f"글꼴이 없습니다: {fpath}")
    src_sha = sha256(src)
    src_info = probe(src)
    if (src_info["width"], src_info["height"]) != (W, H) or abs(src_info["fps"] - FPS) > 0.01:
        raise SystemExit(f"원본 형식이 예상과 다릅니다: {src_info}")
    print(f"원본 {src.name}: {src_info['frames']} 프레임 · {src_info['duration']}초 · sha256 {src_sha[:12]}…")

    refs = gray_frames(src, [fx["ref_frame"] for fx in FIXES])
    templates: Dict[str, Template] = {}
    for fx in FIXES:
        x0, y0, x1, y1 = fx["tmpl"]
        templates[fx["id"]] = Template(refs[fx["ref_frame"]][y0:y1, x0:x1], x0, y0)

    print("프레임마다 자리 찾기 …", flush=True)
    states = track(src, src_info["frames"], templates)
    for fx in FIXES:
        st = states[fx["id"]]
        if len(st) != src_info["frames"]:
            raise SystemExit(f"{fx['id']}: 읽은 프레임 수가 다릅니다({len(st)})")
        if st[fx["ref_frame"]] != ("full", fx["tmpl"][1]):
            raise SystemExit(f"{fx['id']}: 기준 프레임에서 제자리를 찾지 못했습니다({st[fx['ref_frame']]})")
        fx["_ref_y"] = fx["tmpl"][1]

    tmp = Path(tempfile.mkdtemp(prefix="fixvid_"))
    try:
        chain: List[str] = []
        layouts: Dict[str, dict] = {}
        plans: Dict[str, List[dict]] = {}
        for fx in FIXES:
            if fx["kind"] == "caption":
                fx["_caption_bg"] = caption_bg(rgb_frame(src, fx["ref_frame"]), fx["box"])
            layouts[fx["id"]] = layout(fx)
            plans[fx["id"]] = plan(fx, layouts[fx["id"]], states[fx["id"]], fx["_ref_y"])
            chain += filters_for(fx, layouts[fx["id"]], plans[fx["id"]], tmp)
        script = tmp / "filters.txt"
        script.write_text(",\n".join(chain), encoding="utf-8")
        print(f"필터 {len(chain)}개로 다시 인코딩 …", flush=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-filter_script:v", str(script), "-map", "0:v:0",
             "-c:v", "libx264", "-preset", "slow", "-crf", str(a.crf), "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
             "-movflags", "+faststart", "-an", "-metadata", "comment=시연영상_초안.mp4 정정판 — docs/presentation/video_fixes.json",
             str(out)])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    out_info = probe(out)
    if out_info["frames"] != src_info["frames"] or abs(out_info["duration"] - src_info["duration"]) > 0.05:
        raise SystemExit(f"정정판의 길이가 원본과 다릅니다: {out_info} vs {src_info}")
    if sha256(src) != src_sha:
        raise SystemExit("원본이 바뀌었습니다")

    poster_t = json.loads(TIMELINE.read_text(encoding="utf-8")).get("poster_t", 46.5) if TIMELINE.exists() else 46.5
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{poster_t:.2f}", "-i", str(out), "-frames:v", "1", str(a.poster)])

    leaks: Dict[str, List[int]] = {}
    if not a.skip_leak_check:
        print("정정판에 원래 문구가 남았는지 다시 훑기 …", flush=True)
        leaks = leak_check(out, templates)

    fixes_meta = []
    for fx in FIXES:
        st = states[fx["id"]]
        sp = spans(st)
        pl = plans[fx["id"]]
        n_cov = sum(p["b"] - p["a"] + 1 for p in pl)
        n_text = sum(p["b"] - p["a"] + 1 for p in pl if p["text"])
        lay = layouts[fx["id"]]
        fixes_meta.append({
            "id": fx["id"], "place": fx["place"], "script_rows": fx["script_rows"], "target": fx["target"],
            "original": fx["original"], "corrected": fx["corrected"], "shown_text": lay["text"],
            "why": fx["why"], "kind": fx["kind"],
            "font": FONTS[fx["font"]].name, "font_px": lay["size"], "text_px_wide": lay["text_w"], "room_px": lay["room"],
            "box_at_ref": {"frame": fx["ref_frame"], "x0": fx["box"][0], "y0": fx["box"][1], "x1": fx["box"][2], "y1": fx["box"][3]},
            "frames_covered": n_cov, "frames_text": n_text, "frames_edge_only": n_cov - n_text, "positions": len(pl),
            "spans": [{"from_frame": s0, "to_frame": s1, "from": mmss(s0), "to": mmss(s1 + 1)} for s0, s1 in sp],
            "leak_frames": leaks.get(fx["id"]) if leaks else None,
        })
    checks: List[str] = []
    if a.check_dir:
        for fx, meta in zip(FIXES, fixes_meta):
            meta["_ref_y"] = fx["_ref_y"]
            meta["box"] = fx["box"]
        checks = write_checks(Path(a.check_dir), src, out, fixes_meta, states, plans, leaks)
        for meta in fixes_meta:
            meta.pop("_ref_y", None)
            meta.pop("box", None)

    doc = {
        "about": "시연 영상(시연영상_초안.mp4)의 발표와 반대인 자막·화면 문구를 덮고 사실대로 고친 정정판의 기록. 만든 것: scripts/fix_demo_video.py",
        "honesty": "덮은 자리마다 '정정' 표시(호박색)를 달아 편집에서 고친 문구임을 드러낸다. 프레임·길이·단계 시각은 원본과 같다. 녹화 자체(테스트넷 거래·화면 동작)는 바꾸지 않았다.",
        "source": {"path": _rel(src), "sha256": src_sha, **src_info},
        "output": {"path": _rel(out), "sha256": sha256(out), **out_info, "crf": a.crf, "preset": "slow"},
        "poster": {"path": _rel(Path(a.poster)), "t": poster_t, "sha256": sha256(Path(a.poster))},
        "timeline": {"path": _rel(TIMELINE), "same_frames": True},
        "view": {"top": VIEW_TOP, "bottom": VIEW_BOTTOM},
        "match": {"ncc_full": MATCH_MIN, "ncc_caption": CAPTION_MIN, "ncc_partial": PARTIAL_MIN, "partial_rows": PARTIAL_ROWS},
        "leak_check": None if a.skip_leak_check else {
            "what": "정정판을 같은 템플릿으로 더 느슨하게 다시 훑어 원래 문구가 남은 프레임을 센다",
            "ncc_full": LEAK_FULL, "ncc_caption": LEAK_CAPTION, "ncc_partial": LEAK_PARTIAL, "partial_rows": LEAK_ROWS,
            "frames_with_original_text": sum(len(v) for v in leaks.values())},
        "fixes": fixes_meta,
        "places": sorted({fx["place"] for fx in FIXES}),
        "not_changed": NOT_CHANGED,
    }
    Path(a.json).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"완료: {_rel(out)} ({out_info['frames']} 프레임 · {out_info['duration']}초 · {out_info['size_bytes'] / 1e6:.1f} MB)"
          f" · 원본 {src_info['size_bytes'] / 1e6:.1f} MB · {_rel(Path(a.json))}")
    for meta in fixes_meta:
        print(f"  [{meta['place']}] {meta['id']}: {meta['frames_covered']} 프레임(글자 {meta['frames_text']} · 덮개만 {meta['frames_edge_only']})"
              f" · 자리 {meta['positions']}곳 · {meta['spans'][0]['from'] if meta['spans'] else '-'}–{meta['spans'][-1]['to'] if meta['spans'] else '-'}"
              f" · {meta['font_px']}px")
    if checks:
        print(f"확인 그림 {len(checks)}장: {a.check_dir}")
    if leaks:
        total = sum(len(v) for v in leaks.values())
        print(f"원래 문구가 남은 프레임: {total}" + "".join(f" · {k} {v[:8]}" for k, v in leaks.items() if v))
    return 0


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


if __name__ == "__main__":
    sys.exit(main())
