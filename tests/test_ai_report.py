"""AI 평가 보고서 생성기(scripts/render_ai_report.py)와 실데이터 지표 스크립트(scripts/eval_real_metrics.py).

보고서의 숫자는 JSON 에서만 와야 하므로, 저장된 docs/ai/AI_평가.md 가 지금 JSON 으로 다시 만든 내용과 같은지 확인한다.
"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import render_ai_report as rar  # noqa: E402

AI = ROOT / "docs" / "ai"


@pytest.fixture(scope="module")
def text():
    return rar.render(AI)


def test_report_has_honesty_labels(text):
    assert "합성 데이터 기준" in text
    assert "패턴 설계자가 특징을 보지 않음" in text
    assert "다른 도메인" in text
    assert "실제 부정사용 탐지 성능이 아님" in text or "실제 부정사용 탐지 성능이 아닙니다" in text


def test_report_figures_exist(text):
    figs = re.findall(r"\]\((fig/[^)]+\.png)\)", text)
    assert len(figs) >= 10
    for f in figs:
        assert (AI / f).exists(), f


def test_report_numbers_come_from_json(text):
    m = json.loads((AI / "metrics.json").read_text(encoding="utf-8"))
    r = json.loads((AI / "redteam.json").read_text(encoding="utf-8"))
    c10 = next(c for c in m["conditions"] if c["id"] == "camo_10")
    assert f"ROC AUC {c10['auc']['level']['roc']:.3f}" in text
    h = r["headline"]["redteam_base"]
    assert f"{h['review_recall'][0]}/{h['review_recall'][1]}" in text
    base = next(c for c in m["conditions"] if c["id"] == "base")["operating_points"]["suspend"]
    assert f"{base['tp']} / {base['fp']} / {base['fn']} / {base['tn']:,}" in text


def test_report_structure_after_review(text):
    assert text.index("## 데이터 지도") < text.index("## 요약")  # 첫 화면은 데이터 지도
    assert "PR AUC(AP)" in text and "계단식 average precision" in text
    assert "경계" in text and "부록 A 에 드러난 축" in text  # 레드팀 경계 사례 판정
    assert "자명 기준선을 넘나(PR)" in text  # 외부 벤치마크는 ROC 와 PR 둘 다로 판정
    assert "합성 16조건과 레드팀 3조건을 합쳐" not in text  # 공유된 정상 한 달을 합산해 독립 증거처럼 쓰지 않는다


def test_result_json_sources_match_current_files():
    # 결과 JSON 이 기록한 소스 sha256 이 지금 파일과 같아야 한다 — 이 커밋의 코드에서 나온 숫자라는 확인
    for s in rar.source_status(rar.Inputs(AI)):
        assert s["recorded"] and not s["mismatch"], s


def test_saved_report_is_current(text):
    saved = (AI / "AI_평가.md").read_text(encoding="utf-8")
    assert saved == text, "docs/ai/AI_평가.md 가 JSON 과 어긋남 — .venv/bin/python scripts/render_ai_report.py 로 다시 만드세요"


def test_doc_blocks_current():
    # README · ARCHITECTURE 의 AI 수치 구역도 같은 JSON 에서 생성된 그대로여야 한다
    assert rar.sync_docs(AI, check=True) == []
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "120/120 정지 권고" in arch and "3,193건 중 **오탐 0**" in arch  # 기존 표현 유지


def test_presentation_counts_exclude_noncommercial_data():
    # 비상업 라이선스(license_deck_ok 거짓 — BAF)는 '발표 자료에는 싣지 않음' — 청중용 한 장의 개수 집계에서도 빠져야 한다
    I = rar.Inputs(AI)
    no = {x["dataset"] for x in I.external["comparison"] if x.get("license_deck_ok") is False}
    assert no == {"baf"}
    deck = rar.deck_datasets(I)
    assert not (set(deck) & no) and deck
    block = rar.handout_block(I)
    comp = [x for x in I.external["comparison"] if x["dataset"] in deck]
    assert f"/{len(comp)}</b>" in block  # 몇 개 중 몇 개 — 분모는 발표 자료에 싣는 평가 수
    assert f"외부 사기 데이터 {rar.families(deck.values())}종" in block
    assert "BAF" not in block


def test_check_flag(tmp_path, capsys):
    out = tmp_path / "r.md"
    with pytest.raises(SystemExit):
        rar.main(["--out", str(out), "--check", "--no-docs"])
    rar.main(["--out", str(out), "--no-docs"])
    rar.main(["--out", str(out), "--check", "--no-docs"])
    assert "최신" in capsys.readouterr().out


def test_real_metrics_unlabeled_and_labeled(tmp_path):
    import eval_real_metrics as erm

    sample = ROOT / "data" / "samples" / "real_payments.sample.csv"
    mapping = ROOT / "data" / "samples" / "real_payments.map.json"
    res = erm.run(str(sample), str(mapping), bootstrap=0)
    mm = res["merchant_months"]
    assert mm["scored"] + mm["unscored"] == mm["total"] > 0
    lv = res["levels_per_month"]
    assert abs(sum(v for k, v in lv.items() if k != "데이터 부족") * len(res["months"]) - mm["scored"]) < 1e-6
    assert "labels" not in res and "탐지율이 아니라" in res["note"]

    labels = tmp_path / "labels.csv"
    labels.write_text("shop_id,label\nSAMPLE-S01,1\nSAMPLE-S02,0\nSAMPLE-S03,0\nSAMPLE-S04,0\nSAMPLE-S05,1\nSAMPLE-S06,0\n", encoding="utf-8")
    res2 = erm.run(str(sample), str(mapping), labels=str(labels), bootstrap=0)
    lm = res2["labeled_metrics"]
    assert lm is not None and "확인 편향" in res2["labels"]["bias_note"]
    for op in ("suspend", "review", "note", "if_only"):
        o = lm["operating_points"][op]
        assert o["tp"] + o["fn"] == res2["labels"]["scored_pos"]
        assert o["fp"] + o["tn"] == res2["labels"]["scored_neg"]
    assert 0.0 <= lm["auc"]["level"]["roc"] <= 1.0

    bad = tmp_path / "bad.csv"
    bad.write_text("shop_id,label\nSAMPLE-S01,yes\n", encoding="utf-8")
    with pytest.raises(ValueError):
        erm.run(str(sample), str(mapping), labels=str(bad), bootstrap=0)
