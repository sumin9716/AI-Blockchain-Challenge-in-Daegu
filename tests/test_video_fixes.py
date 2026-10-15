"""시연 영상 정정판(scripts/fix_demo_video.py → docs/presentation/시연영상_정정.mp4 · video_fixes.json · 시연영상_포스터_정정.png).

다시 만들려면 ffmpeg 로 3분 넘게 인코딩해야 해서 시험에서 다시 하지 않는다. 대신 커밋된 결과가 서로 맞는지 본다:
해시, 원본과 같은 길이·크기(타임라인 동일), 고친 곳 여덟 자리와 대본 표의 구간, 정정 문구가 발표 내용(지갑 번호 기록은 남는다 ·
녹화는 규칙 기반 · 추가 지급 없음 · 잔액 회수는 이 녹화에 없음)과 맞고 반대 주장을 되풀이하지 않는지, 원본은 그대로인지. 외부 도구·네트워크 없이 돈다.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRES = ROOT / "docs" / "presentation"
SCRIPT = ROOT / "scripts" / "fix_demo_video.py"

spec = importlib.util.spec_from_file_location("fix_demo_video", SCRIPT)
fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fix)


def _meta() -> dict:
    return json.loads((PRES / "video_fixes.json").read_text(encoding="utf-8"))


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _mvhd_seconds(path: Path) -> float:
    """moov/mvhd 의 길이(초) — 외부 도구 없이."""
    data = path.read_bytes()

    def boxes(start: int, end: int):
        i = start
        while i + 8 <= end:
            size, kind = struct.unpack(">I4s", data[i:i + 8])
            head = 8
            if size == 1:
                size, head = struct.unpack(">Q", data[i + 8:i + 16])[0], 16
            elif size == 0:
                size = end - i
            if size < head:
                return
            yield kind, i + head, i + size
            i += size

    (ms, me), = [(s, e) for k, s, e in boxes(0, len(data)) if k == b"moov"]
    (hs, _), = [(s, e) for k, s, e in boxes(ms, me) if k == b"mvhd"]
    if data[hs] == 1:
        timescale, duration = struct.unpack(">IQ", data[hs + 20:hs + 32])
    else:
        timescale, duration = struct.unpack(">II", data[hs + 12:hs + 20])
    return duration / timescale


def test_output_matches_record_and_keeps_the_timeline():
    meta = _meta()
    src, out = ROOT / meta["source"]["path"], ROOT / meta["output"]["path"]
    assert src.name == "시연영상_초안.mp4" and out.name == "시연영상_정정.mp4"
    assert _sha(src) == meta["source"]["sha256"]          # 원본은 그대로
    assert _sha(out) == meta["output"]["sha256"]
    s, o = meta["source"], meta["output"]
    assert (o["width"], o["height"], o["fps"]) == (s["width"], s["height"], s["fps"]) == (1920, 1080, 30)
    assert o["frames"] == s["frames"]                      # 프레임을 더하거나 빼지 않았다
    assert abs(o["duration"] - s["duration"]) < 0.05
    assert abs(_mvhd_seconds(out) - _mvhd_seconds(src)) < 0.05
    timeline = json.loads((PRES / "timeline.json").read_text(encoding="utf-8"))
    assert abs(timeline["duration"] - o["duration"]) < 0.1  # 대본·덱이 읽는 길이와 같다
    assert 0.5 <= o["size_bytes"] / s["size_bytes"] <= 1.5   # 크기도 원본과 비슷하게


def test_poster_comes_from_corrected_video():
    meta = _meta()
    png = ROOT / meta["poster"]["path"]
    head = png.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", head[16:24]) == (1920, 1080)
    assert _sha(png) == meta["poster"]["sha256"]
    timeline = json.loads((PRES / "timeline.json").read_text(encoding="utf-8"))
    assert meta["poster"]["t"] == timeline["poster_t"]


def test_places_from_the_script_table():
    meta = _meta()
    assert meta["places"] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert [f["id"] for f in meta["fixes"]] == [f["id"] for f in fix.FIXES]
    talk = (PRES / "발표대본_10분.md").read_text(encoding="utf-8")
    table = talk[talk.index("## 시연 영상 구간"):]
    for f in meta["fixes"]:
        for row in f["script_rows"]:
            assert row.split(" ")[0] in table, row          # 대본 표에 있는 구간
        assert f["frames_covered"] > 0 and f["frames_text"] > 0
        assert f["text_px_wide"] <= f["room_px"]            # 글자가 덮개 안에 들어간다
        assert f["font_px"] >= 17 if f["kind"] == "caption" else f["font_px"] >= 12
        for sp in f["spans"]:
            assert 0 <= sp["from_frame"] <= sp["to_frame"] < meta["output"]["frames"]
    for n in meta["not_changed"]:
        assert n["script_row"].split(" ")[0] in table and n["reason"]


def test_corrections_say_what_the_talk_says():
    by_id = {f["id"]: f for f in _meta()["fixes"]}
    for f in by_id.values():
        text = f["corrected"]
        for claim in ("개인정보는 기록되지", "누가 지원받았는지", "발행했습니다", "비트", "개인정보 기록", "자동 반납", "AI가 지원을"):
            assert claim not in text, (f["id"], claim)
        if f["kind"] in ("track", "fixed"):
            assert f["shown_text"].startswith("정정 · ")      # 편집에서 고친 문구임을 드러낸다
    assert "규칙" in by_id["caption_rule_based"]["corrected"] and "AI 대신" in by_id["caption_rule_based"]["corrected"]
    assert "새 지급 없이" in by_id["bank_rebound"]["corrected"]
    assert "지원금 결제" in by_id["pos_not_received"]["corrected"]
    for fid in ("caption_revoke", "issuer_revoke_alert", "caption_closing"):
        assert "지갑 번호" in by_id[fid]["corrected"] and "이름·소득" in by_id[fid]["corrected"]
    assert by_id["privacy_counter"]["corrected"] == "이름·소득 기록"
    # 위쪽 단계 막대(영상 내내 보임): 1단계 부제는 규칙 기반 녹화, 8단계 부제는 이 녹화에 없는 단계
    assert "규칙" in by_id["stepbar_find"]["corrected"] and "없음" in by_id["stepbar_expire"]["corrected"]
    assert by_id["stepbar_find"]["original"] == "AI가 지원을 찾아줌" and by_id["stepbar_expire"]["original"] == "미사용 잔액 자동 반납"
    # 카운터·단말 줄·단계 막대는 영상 대부분에 보인다 — 첫 단계(0:09.6) 전에 이미 덮여 있어야 한다
    for fid in ("privacy_counter", "pos_not_received", "stepbar_find", "stepbar_expire"):
        assert by_id[fid]["spans"][0]["from_frame"] < 9.6 * 30


def test_caption_fixes_sit_in_their_script_rows():
    by_id = {f["id"]: f for f in _meta()["fixes"]}
    steps = {s["label"]: s["t"] for s in json.loads((PRES / "timeline.json").read_text(encoding="utf-8"))["steps"]}
    windows = {
        "caption_rule_based": (0.0, steps["증명 발급"] + 1.5),
        "caption_revoke": (steps["증명 폐기"], steps["재검증"] + 1.5),
        "caption_closing": (steps["마무리"], 999.0),
    }
    for fid, (a, b) in windows.items():
        for sp in by_id[fid]["spans"]:
            assert a * 30 - 1 <= sp["from_frame"] and sp["to_frame"] <= b * 30, (fid, sp)


def test_run_grouping_helpers():
    states = [None, ("full", 5), ("full", 5), ("full", 7), None, ("part", 9), ("full", 9)]
    assert fix.runs(states) == [(1, 2, ("full", 5)), (3, 3, ("full", 7)), (5, 5, ("part", 9)), (6, 6, ("full", 9))]
    assert fix.spans(states) == [(1, 3), (5, 6)]
    assert fix.mmss(30 * 92 + 3) == "1:32.1"
