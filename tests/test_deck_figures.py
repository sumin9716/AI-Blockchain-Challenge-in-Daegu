"""덱 전용 그림(scripts/deck_figures.py → docs/presentation/fig/b23_roc_pr.png · .json).

덱 생성기(docs/presentation/build_deck.js)는 옆의 b23_roc_pr.json 이 지금 docs/ai/metrics.json 과 같을 때만 그림을 싣는다.
여기서는 같은 대조를 파이썬 쪽에서 먼저 해, metrics.json 을 다시 만들고 그림을 다시 그리지 않은 채 커밋하는 일을 막는다.
(곡선을 다시 돌리는 일은 30시드에 수십 초가 걸려 테스트에서는 하지 않는다 — 스크립트가 그릴 때 AUC 를 대조한다.)
"""
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIG = ROOT / "docs" / "presentation" / "fig"


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def test_b23_sidecar_matches_metrics():
    side = _load(FIG / "b23_roc_pr.json")
    metrics = _load(ROOT / "docs" / "ai" / "metrics.json")
    by_id = {c["id"]: c for c in metrics["conditions"]}
    assert side["made_by"] == "scripts/deck_figures.py" and (ROOT / side["made_by"]).exists()
    assert "docs/presentation/fig/b23_roc_pr.json" in (ROOT / "docs" / "presentation" / "build_deck.js").read_text(encoding="utf-8")
    assert side["seeds"] == metrics["seeds"]
    assert set(side["conditions"]) == {"base", "camo_50", "camo_10"}
    for cid, v in side["conditions"].items():
        lv = by_id[cid]["auc"]["level"]
        # build_deck.js 는 === 로 비교한다 — 반올림 차이도 허용하지 않는다
        assert v["roc"] == lv["roc"] and v["ap"] == lv["ap"], cid
        assert v["prevalence"] == by_id[cid]["prevalence"], cid
    assert "합성 데이터 기준" in side["note"]


def test_b23_png_drawn_at_slide_size():
    png = FIG / "b23_roc_pr.png"
    head = png.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", head[16:24])
    side = _load(FIG / "b23_roc_pr.json")
    # 덱에 놓일 인치 그대로 200dpi 로 그렸는가(그래야 그림 안 14pt 가 슬라이드에서도 14pt)
    assert (w, h) == (round(side["size_in"][0] * 200), round(side["size_in"][1] * 200))

