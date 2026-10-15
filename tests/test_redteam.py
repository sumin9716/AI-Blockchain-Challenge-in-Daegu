"""블라인드 레드팀 라운드 1 — scripts/redteam_sim.py(별도 작성자, 탐지기를 보지 않음)와 scripts/eval_redteam.py(평가)의 구조 검사.

작은 시드(2~3)로 생성기가 부록 A 인터페이스·장부 규칙을 지키는지, 평가 JSON 이 설계 5.3 구조인지 확인한다.
탐지 성능 값 자체는 검사하지 않는다(합성 데이터 기준 · scikit-learn 버전마다 숲이 조금 다를 수 있음).
"""
import importlib.util
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import fraud

ROOT = Path(__file__).resolve().parents[1]
END, LIMIT, MONTHLY = 1790000000, 9000, 150000


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rt = _load("redteam_sim", ROOT / "scripts" / "redteam_sim.py")


def test_blind_header_and_patterns():
    assert rt.DECLARATION.strip() == "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성"
    assert rt.AUTHOR and rt.CONSULTED_FILES and rt.REPORT
    assert 3 <= len(rt.REDTEAM_PATTERNS) <= 4
    names = set(rt.REDTEAM_PATTERNS) | set(getattr(rt, "REDTEAM_VARIANTS", {}))
    assert not names & set(fraud.FRAUD_PATTERNS) and not names & set(fraud.BENIGN_EDGE)
    assert all(desc.strip() for desc in rt.REDTEAM_PATTERNS.values())


@pytest.mark.parametrize("camouflage,intensity", [(False, 1.0), (True, 0.5)])
def test_generator_keeps_ledger_rules(camouflage, intensity):
    names = set(rt.REDTEAM_PATTERNS) | set(getattr(rt, "REDTEAM_VARIANTS", {}))
    for seed in (1, 2):
        base = fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END,
                                    camouflage=camouflage, inject_fraud=False)
        sim = rt.simulate_month_redteam(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END,
                                        camouflage=camouflage, intensity=intensity)
        assert isinstance(sim, fraud.Simulation)
        # 정상 결제는 그대로 두고 추가만 한다
        by_tx = {p.tx: p for p in sim.payments}
        assert all(by_tx.get(p.tx) == p for p in base.payments)
        assert len(by_tx) == len(sim.payments)  # tx 중복 없음
        shops = {m["shop_id"] for m in sim.merchants}
        # 창: window_end 의 KST 자정 − 30일 ~ 그 자정 (부록 A.1)
        today = datetime.fromtimestamp(END, fraud.KST).replace(hour=0, minute=0, second=0, microsecond=0)
        start = int((today - timedelta(days=30)).timestamp())
        close = start + 30 * 86400
        spent = defaultdict(int)
        for p in sim.payments:
            spent[p.beneficiary] += p.amount
            assert 1000 <= p.amount <= LIMIT and p.shop_id in shops and p.source == "simulated"
            assert p.beneficiary in sim.children and start <= p.ts < close
        assert all(spent[a] <= k * MONTHLY for a, k in sim.children.items())
        injected = [p for p in sim.payments if p.tx in sim.fraud_txs]
        assert injected and set(sim.fraud_txs) <= set(by_tx)
        for p in injected:
            assert sim.truth[p.shop_id] == sim.fraud_txs[p.tx] and sim.fraud_txs[p.tx] in names
        # BENIGN_EDGE 는 건드리지 않음 · 패턴 가맹점 3~5곳 · 패턴마다 1곳 이상
        for s, r in base.truth.items():
            if r in fraud.BENIGN_EDGE:
                assert sim.truth[s] == r and not any(p.shop_id == s for p in injected)
        planted = [r for r in sim.truth.values() if r in names]
        assert 3 <= len(planted) <= 5 and set(rt.REDTEAM_PATTERNS) <= set(planted)


def test_author_selfcheck_passes():
    for seed in (1, 2):
        assert rt.selfcheck(seed, False, window_end=END) == []
        assert rt.selfcheck(seed, True, window_end=END, intensity=0.5) == []


ev = _load("eval_redteam", ROOT / "scripts" / "eval_redteam.py")


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    pytest.importorskip("sklearn")
    pytest.importorskip("scipy")
    out = tmp_path_factory.mktemp("rt") / "redteam.json"
    r = ev.run(seeds=2, n_boot=20, out=out, fig=False, reference=True,
               postmortem=out.parent / "none.md")
    return r, json.loads(out.read_text(encoding="utf-8"))


def test_eval_structure(small):
    r, saved = small
    assert saved["conditions"][0]["id"] == r["conditions"][0]["id"]
    assert "패턴 설계자가 특징을 보지 않음" in r["note"] and "합성 데이터 기준" in r["note"]
    bp = r["blind_protocol"]
    assert bp["declaration_matches"] and bp["round"] == 1 and bp["author_report"]
    assert bp["git_evidence"]["pattern_sha256"]
    assert r["patterns"] == rt.REDTEAM_PATTERNS and set(r["pattern_short_names"]) >= set(rt.REDTEAM_PATTERNS)
    assert r["population"]["default"] == "all"
    assert [c["id"] for c in r["conditions"]] == ["redteam_base", "redteam_camo_100", "redteam_camo_50"]
    for c in r["conditions"]:
        assert c["n"] == 2 * 120 and c["population"] == "all"  # 모집단 B: 가맹점 120곳 × 시드 전부
        assert c["pos"] + c["neg"] == c["n"] and c["pos"] >= 2 * 3
        assert c["ledger_check"]["months_with_violations"] == 0
        assert c["author_selfcheck"]["months_failed"] == 0
        for op in ("suspend", "review", "note", "if_only"):
            o = c["operating_points"][op]
            assert o["tp"] + o["fn"] == c["pos"] and o["fp"] + o["tn"] == c["neg"]
            assert set(o["per_pattern_recall"]) == set(rt.REDTEAM_PATTERNS)
            assert sum(v[1] for v in o["per_pattern_recall"].values()) == c["pos"]
            assert sum(v[0] for v in o["per_pattern_recall"].values()) == o["tp"]
            lo, hi = o["recall_ci_exact"]
            assert 0.0 <= lo <= o["recall"] <= hi <= 1.0
        for k in ("anomaly_pct", "anomaly_raw", "rule", "level"):
            assert 0.0 <= c["auc"][k]["roc"] <= 1.0 and 0.0 <= c["auc"][k]["ap"] <= 1.0
        assert c["population_scored"]["population"] == "scored"
        assert set(c["diagnostics"]) == set(rt.REDTEAM_PATTERNS)
        h = r["headline"][c["id"]]
        assert h["false_suspend"] == c["operating_points"]["suspend"]["fp"]
        assert h["n_patterns"] == len(rt.REDTEAM_PATTERNS)
    import hashlib
    assert bp["prompt_sha256"] == hashlib.sha256((ROOT / bp["prompt_file"]).read_bytes()).hexdigest()  # 지시문 전송본이 저장소에 있다
    assert "10~60건" in bp["given_to_author"] and bp["prompt_caveats"]
    adj = r["adjudication"]["patterns"]
    assert set(adj) == set(rt.REDTEAM_PATTERNS) and all(v["verdict"] for v in adj.values())
    h0 = r["headline"]["redteam_base"]
    assert h0["n_patterns_excl_borderline"] == len(rt.REDTEAM_PATTERNS) - len(h0["borderline"])
    assert h0["patterns_reviewed_any_excl_borderline"] <= h0["patterns_reviewed_any"]
    assert h0["auc_population_scored"]["level"]["roc"] is not None and h0["review_scored"]["tp"] is not None
    ref = r["reference_existing_patterns"]["conditions"]
    assert [c["id"] for c in ref] == ["existing_base", "existing_camo_100", "existing_camo_50"]
    assert all(set(c["operating_points"]["suspend"]["per_pattern_recall"]) == set(fraud.FRAUD_PATTERNS) for c in ref)


def test_operating_points_match_levels(small):
    # 운영점 = 탐지기 등급 그대로 (정지 권고 ⇔ level ≥ 3) — 레드팀 조건에서도 행 단위로 맞는지 다시 센다
    r, _ = small
    for c in r["conditions"]:
        lv = c["levels_per_month"]
        n_months = c["n_months"]
        flagged = round(sum(lv["정지 권고"].values()) * n_months)
        o = c["operating_points"]["suspend"]
        assert flagged == o["tp"] + o["fp"]
        review = round((sum(lv["정지 권고"].values()) + sum(lv["확인 필요"].values())) * n_months)
        v = c["operating_points"]["review"]
        assert review == v["tp"] + v["fp"]


def test_detector_diff_helper():
    src = (ROOT / "app" / "fraud.py").read_text(encoding="utf-8")
    same = ev.detector_diff(src)
    assert same["changed_top_level"] == [] and same["detector_changed"] is False
    changed = ev.detector_diff(src.replace("DECISIVE_Z = 8.0", "DECISIVE_Z = 7.0"))
    assert changed["detector_changed"] is True and "DECISIVE_Z" in changed["detector_names_changed"]


def test_eval_figure(small, tmp_path):
    pytest.importorskip("matplotlib")
    r, _ = small
    fig = tmp_path / "redteam.png"
    ev.plot(r, fig)
    assert fig.exists() and fig.stat().st_size > 10_000
