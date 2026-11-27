"""지금 제품이 움직이는 클립(scripts/record_live_clip.py → docs/presentation/media/live_clip.mp4 · _poster.png · .json).

녹화는 브라우저·ffmpeg 가 있어야 해서 시험에서 다시 하지 않는다. 대신 커밋된 결과가 덱 규칙과 서로 맞는지 본다:
영상 1280×720 · H.264 · 무음 · 27초 이하 · 3MB 이하, JSON 의 해시가 파일과 같음, 장면 시작 시각이 이어짐,
정직 표기(로컬 장부 · 합성 데이터 · 본인확인 모의), 거절이 컨트랙트의 CredentialRevoked 였다는 기록, 화면에서 읽은 금액.
스크립트 쪽은 브라우저 없이 되는 부분(임시 비밀번호 세기, 서버 환경, 편집 틀)만 본다. 네트워크 없이 돈다.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs" / "presentation" / "media"
SCRIPT = ROOT / "scripts" / "record_live_clip.py"
HARNESS = ROOT / "scripts" / "browser_harness.py"   # 서버 환경 · 임시 비밀번호(record_live_clip.py 가 쓴다)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


clip = _load("record_live_clip", SCRIPT)
harness = _load("browser_harness", HARNESS)


def _meta() -> dict:
    return json.loads((MEDIA / "live_clip.json").read_text(encoding="utf-8"))


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _boxes(data: bytes, start: int, end: int):
    i = start
    while i + 8 <= end:
        size, kind = struct.unpack(">I4s", data[i:i + 8])
        head = 8
        if size == 1:
            size = struct.unpack(">Q", data[i + 8:i + 16])[0]
            head = 16
        elif size == 0:
            size = end - i
        if size < head:
            return
        yield kind.decode("latin-1"), i + head, i + size
        i += size


def _child(data: bytes, start: int, end: int, kind: str):
    return [(s, e) for k, s, e in _boxes(data, start, end) if k == kind]


def _mp4_info(path: Path) -> dict:
    """moov 의 mvhd(길이) · trak 마다 tkhd(크기) · hdlr(종류) · stsd(코덱) — 외부 도구 없이."""
    data = path.read_bytes()
    (ms, me), = _child(data, 0, len(data), "moov")
    (hs, _), = _child(data, ms, me, "mvhd")
    if data[hs] == 1:
        timescale, duration = struct.unpack(">IQ", data[hs + 20:hs + 32])
    else:
        timescale, duration = struct.unpack(">II", data[hs + 12:hs + 20])
    tracks = []
    for ts, te in _child(data, ms, me, "trak"):
        (ks, _), = _child(data, ts, te, "tkhd")
        off = ks + (88 if data[ks] == 1 else 76)
        w, h = struct.unpack(">II", data[off:off + 8])
        (ds, de), = _child(data, ts, te, "mdia")
        (rs, _), = _child(data, ds, de, "hdlr")
        handler = data[rs + 8:rs + 12].decode("latin-1")
        (ns, ne), = _child(data, ds, de, "minf")
        (bs, be), = _child(data, ns, ne, "stbl")
        (ss, se), = _child(data, bs, be, "stsd")
        codec = next(k for k, _, _ in _boxes(data, ss + 8, se))
        tracks.append({"handler": handler, "codec": codec, "width": w >> 16, "height": h >> 16})
    return {"duration": duration / timescale, "tracks": tracks}


# ── 결과 파일 ─────────────────────────────────────────────────────


def test_clip_matches_its_record_and_deck_limits():
    meta = _meta()
    mp4 = MEDIA / meta["video"]["file"]
    assert meta["generated_by"] == "scripts/record_live_clip.py" and SCRIPT.exists()
    assert _sha(mp4) == meta["video"]["sha256"]
    assert mp4.stat().st_size == meta["video"]["bytes"] <= 3 * 1024 * 1024
    info = _mp4_info(mp4)
    assert [t["handler"] for t in info["tracks"]] == ["vide"]            # 무음 — 소리 트랙 없음
    (v,) = info["tracks"]
    assert v["codec"] == "avc1" and (v["width"], v["height"]) == (1280, 720)
    assert 22.0 <= info["duration"] <= 27.0
    assert abs(info["duration"] - meta["video"]["duration_s"]) < 0.05
    assert meta["video"]["audio_streams"] == 0 and meta["video"]["fps"] == 30


def test_poster_is_first_scene_frame():
    meta = _meta()
    png = MEDIA / meta["poster"]["file"]
    head = png.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", head[16:24]) == (1280, 720)
    assert _sha(png) == meta["poster"]["sha256"]
    first = meta["scenes"][0]
    assert meta["poster"]["scene"] == 1 and first["start_s"] <= meta["poster"]["at_s"] < first["end_s"]


def test_scenes_are_contiguous_and_cover_the_clip():
    meta = _meta()
    scenes = meta["scenes"]
    assert [s["n"] for s in scenes] == list(range(1, len(scenes) + 1)) and len(scenes) == len(clip.SCENES)
    assert [s["key"] for s in scenes] == [s["key"] for s in clip.SCENES]
    assert scenes[0]["start_s"] == 0
    for a, b in zip(scenes, scenes[1:]):
        assert b["start_s"] == a["end_s"]
        assert b["raw_window_s"][0] >= a["raw_window_s"][1]          # 원본 구간이 겹치지 않는다(같은 장면을 두 번 보여 주지 않음)
    assert abs(scenes[-1]["end_s"] - meta["video"]["duration_s"]) < 0.1
    for s in scenes:
        assert 1.5 <= s["end_s"] - s["start_s"] <= 8.0
        assert 0 < len(s["caption"]) <= 40 and s["screens"][0] == "citizen"
        assert set(s["active"]) <= set(s["screens"])


def test_honesty_labels_and_local_ledger():
    meta = _meta()
    bottom = meta["layout"]["bottom"]
    for word in ("로컬 장부", "합성 데이터", "본인확인 모의"):
        assert word in bottom
    assert clip.HONEST == "로컬 장부 · 합성 데이터 · 본인확인 모의"
    joined = " ".join(meta["honesty"])
    assert "시험망·실서비스 아님" in joined and "데모" in joined
    assert meta["server"]["chain_mode"] == "local" and meta["server"]["public_demo"] is True
    speed = meta["video"]["speed"]
    assert 1.0 <= speed <= clip.MAX_SPEED
    assert ("실제 속도" in bottom) == (speed == 1.0)                     # 빠르게 했으면 아래 띠에 배속을 적는다
    if speed != 1.0:
        assert f"×{speed:.2f}" in bottom


def test_rejection_came_from_the_contract_and_amounts_were_read():
    meta = _meta()
    rej = meta["contract_rejection"]
    assert rej["api_error"] == "CredentialRevoked"
    assert [c["ok"] for c in rej["pay_approve_calls"]] == [True, False]
    assert "revert CredentialRevoked()" in (ROOT / "contracts" / "PurposeVoucher.sol").read_text(encoding="utf-8")
    seen = meta["seen_on_screen"]
    assert "지원금 150,000원이 들어왔습니다." in seen["grant"]
    assert "142,000원" in seen["pay"]["citizen"] and seen["pay"]["pos"] == "결제 승인 8,000원"
    assert "폐기" in seen["reject_citizen"] and "고객 쪽" in seen["reject_pos"]
    assert "폐기" not in seen["reject_pos"]                              # 단말에는 시민 쪽 사유를 보이지 않는다
    assert meta["screen_problems"] == []


def test_record_holds_no_secrets():
    text = (MEDIA / "live_clip.json").read_text(encoding="utf-8")
    assert not re.search(r"0x[0-9a-fA-F]{64}", text)                   # 개인키 모양 없음
    assert not re.search(r"(?i)\"(password|pin|private_key)\"\s*:", text)


# ── 스크립트(브라우저 없이) ──────────────────────────────────────────


def test_temporary_credentials_are_strong_and_fresh():
    a, b = harness.strong_secrets(), harness.strong_secrets()
    roles = ("issuer", "operator", "city", "auditor")
    assert len({a[r] for r in roles}) == 4
    assert all(len(a[r]) >= 12 and a[r].isalnum() for r in roles)        # 공개 시연 시작 검사(12자 이상·서로 다름)보다 세다
    assert a["pin"].isdigit() and len(a["pin"]) >= 6
    assert a != b


def test_server_env_is_local_public_demo_without_chain_keys(monkeypatch):
    monkeypatch.setenv("OPERATOR_PRIVATE_KEY", "0x" + "11" * 32)
    monkeypatch.setenv("CHAIN_MODE", "rpc")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-fake")
    sec = harness.strong_secrets()
    env = harness.server_env(8123, sec)
    assert env["CHAIN_MODE"] == "local" and env["PUBLIC_DEMO"] == "1" and env["MATCHING_ENGINE"] == "rule"
    assert env["DEMO_API_ENABLED"] == "0" and env["HOST"] == "127.0.0.1" and env["PORT"] == "8123"
    assert env["OPERATOR_PRIVATE_KEY"] == "" and env["RPC_URL"] == ""   # .env 의 시험망 키가 서버로 넘어가지 않는다
    assert env["ANTHROPIC_API_KEY"] == ""                               # 외부 AI 키도 넘기지 않는다
    assert env["ADMIN_PASSWORD_ISSUER"] == sec["issuer"] and env["POS_PIN"] == sec["pin"]


def test_layout_fits_the_frame():
    assert clip.PHONE_X + clip.PHONE_W < clip.RIGHT_X
    assert clip.RIGHT_X + clip.RIGHT_MAX_W <= clip.W
    assert clip.PANEL_TOP + clip.PANEL_H <= clip.H - clip.BOTTOM
    for vp in (clip.CONSOLE_VP, clip.POS_VP):
        w, h = clip.fit(vp, clip.RIGHT_MAX_W, clip.PANEL_H)
        assert w <= clip.RIGHT_MAX_W and h <= clip.PANEL_H and w % 2 == 0 and h % 2 == 0
    keys = [s["key"] for s in clip.SCENES]
    assert len(set(keys)) == len(keys) and all(s["right"] in ("console", "pos") for s in clip.SCENES)
