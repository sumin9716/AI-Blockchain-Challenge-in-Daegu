"""보정(calibration) — simulate_month 의 profile·inject_fraud 인자와 scripts/calibrate_synthetic.py (docs/ai/평가_설계.md 4절·7.3).

- profile=None(기본)은 인자를 추가하기 전(커밋 1811c4c)과 결제·정답이 바이트 단위로 같아야 한다 — 시연과 기존 테스트 보호.
- inject_fraud=False 는 정상 결제를 그대로 두고 부정 주입만 건너뛴다(블라인드 레드팀용 정상 한 달).
- 공식 열은 docs/business/사업화_수치.json 의 id 에서 읽고, id 가 빠지면 멈춘다.
합성 데이터 기준.
"""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from app import fraud

ROOT = Path(__file__).resolve().parents[1]
END, LIMIT, MONTHLY = 1790000000, 9000, 150000

# profile 인자를 추가하기 전 app/fraud.py(커밋 1811c4c)의 simulate_month 결과 해시.
# 결제 (tx, 주소, 가맹점, 금액, 시각, source) 를 시각순으로 이은 것 + truth + fraud_txs + children.
BASELINE = [
    (1, {}, "2109baeba81c9df4faaeeefba978c5b092690f394f439d572505a3f0926831c4"),
    (2, {}, "6420cdad4a84942669f40ab18c3781aeb39ff66a0b2fe56e44ade38e832d338e"),
    (3, {}, "02277e5ce6684867f6f910d6ec9d8655bdf1251a6d1490b9e87bd53793ebda06"),
    (1, {"camouflage": True, "intensity": 0.5}, "2e8ebd725695b93dfda197b050433e54d80fb4ded8280ac9ed87e49bf79de876"),
    (2, {"split_style": "evasive", "camouflage": True}, "f5163ede219ebf69b7280b8c7dc2ac6e4b7662f1351d4c3c323be67a8477e127"),
]


def _digest(sim) -> str:
    h = hashlib.sha256()
    for p in sim.payments:
        h.update(repr((p.tx, p.beneficiary, p.shop_id, p.amount, p.ts, p.source)).encode())
    h.update(json.dumps(sim.truth, sort_keys=True).encode())
    h.update(json.dumps(sim.fraud_txs, sort_keys=True).encode())
    h.update(json.dumps(sim.children, sort_keys=True).encode())
    return h.hexdigest()


def _sim(seed, **kw):
    return fraud.simulate_month(seed=seed, max_per_payment=LIMIT, monthly_amount=MONTHLY, window_end=END, **kw)


@pytest.mark.parametrize("seed,kw,expected", BASELINE)
def test_profile_none_is_byte_identical(seed, kw, expected):
    assert _digest(_sim(seed, **kw)) == expected
    assert _digest(_sim(seed, profile=None, inject_fraud=True, **kw)) == expected


def test_default_profile_matches_hardcoded_values():
    # DEFAULT_PROFILE 은 원래 본문에 박혀 있던 값이어야 한다(바뀌면 위 해시도 깨진다)
    assert fraud.DEFAULT_PROFILE["normal_floor"] == (0.10, 0.50)
    assert fraud.DEFAULT_PROFILE["visits_per_household"] == (12, 22)
    assert fraud.DEFAULT_PROFILE["conv_late_night_prob"] == 0.0
    # 보정 프로필은 정상 소비 손잡이만 덮어쓴다 — 새 키를 만들지 않는다
    for name, prof in fraud.PROFILES.items():
        assert set(prof) <= set(fraud.DEFAULT_PROFILE), name


@pytest.mark.parametrize("camouflage", [False, True])
def test_inject_fraud_false_keeps_normal_month(camouflage):
    for seed in (1, 2):
        d = _sim(seed, camouflage=camouflage)
        v = _sim(seed, camouflage=camouflage, inject_fraud=False)
        normal = [(p.tx, p.beneficiary, p.shop_id, p.amount, p.ts) for p in d.payments if p.tx not in d.fraud_txs]
        assert [(p.tx, p.beneficiary, p.shop_id, p.amount, p.ts) for p in v.payments] == normal
        assert v.fraud_txs == {} and v.children == d.children
        for shop, role in d.truth.items():
            assert v.truth[shop] == ("vacant" if role in fraud.FRAUD_PATTERNS else role)
        assert sorted(v.truth.values()).count("vacant") == 4


def test_official_profile_runs_and_alias():
    a = _sim(1, profile="official_2025")
    b = _sim(1, profile="official-2026")
    assert _digest(a) == _digest(b)
    assert _digest(a) != BASELINE[0][2]
    counts = {}
    for p in a.payments:
        counts[p.shop_id] = counts.get(p.shop_id, 0) + 1
    fraud_shops = [s for s, r in a.truth.items() if r in fraud.FRAUD_PATTERNS]
    assert len(fraud_shops) == 4
    assert all(counts.get(s, 0) >= fraud.MIN_TX for s in fraud_shops)
    spent = {}
    for p in a.payments:
        assert 1000 <= p.amount <= LIMIT
        spent[p.beneficiary] = spent.get(p.beneficiary, 0) + p.amount
    assert all(spent.get(addr, 0) <= k * MONTHLY for addr, k in a.children.items())
    with pytest.raises(KeyError):
        _sim(1, profile="no-such-profile")


# ── scripts/calibrate_synthetic.py ──────────────────────

spec = importlib.util.spec_from_file_location("calibrate_synthetic", ROOT / "scripts" / "calibrate_synthetic.py")
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)
BUSINESS = ROOT / "docs" / "business" / "사업화_수치.json"


def test_calibration_reads_sources():
    o = cal.load_official(BUSINESS)
    items = json.loads(BUSINESS.read_text(encoding="utf-8"))["items"]
    assert o["per_tx_amount"]["value"] == pytest.approx(items["D-F07-AMOUNT"]["value"] / items["D-F07-COUNT"]["value"])
    assert o["tx_per_card_month"]["value"] == pytest.approx(
        items["D-F07-COUNT"]["value"] / items["D-F07-CARDS"]["value"] / cal.OFFICIAL_MONTHS)
    assert 0.07 < o["unspent_share"]["value"] < 0.09      # D-F06 171.3 / 2,207.4 — 문자열 값에서 읽음
    assert o["night_amount_share"]["value"] == pytest.approx(0.044)  # D-F08 "4.4%"
    assert o["conv_merchant_cap"]["value"] == pytest.approx(items["D-F31"]["value"] / 100)


def test_calibration_stops_on_missing_id_or_quote(tmp_path):
    data = json.loads(BUSINESS.read_text(encoding="utf-8"))
    broken = copy.deepcopy(data)
    del broken["items"]["D-F07-COUNT"]
    p = tmp_path / "missing.json"
    p.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(KeyError):
        cal.load_official(p)
    bad_quote = copy.deepcopy(data)
    bad_quote["items"]["D-F08"]["quote"] = "인용이 바뀜"
    q = tmp_path / "quote.json"
    q.write_text(json.dumps(bad_quote, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        cal.load_official(q)


def test_calibration_small_run(tmp_path):
    pytest.importorskip("sklearn")
    pytest.importorskip("scipy")
    out = tmp_path / "calibration.json"
    r = cal.run(seeds=2, n_boot=20, out=out, fig=False, detection=True)
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["rows"] == r["rows"] and "합성 데이터 기준" in r["note"]
    rows = {row["stat"]: row for row in r["rows"]}
    for stat in ("meals_per_child_month", "amount_per_child_month", "night_amount_share", "unspent_share", "conv_merchant_share"):
        assert rows[stat]["comparable"] and rows[stat]["official"]["value"] > 0
        assert set(rows[stat]["synthetic"]) == {"default", "official_2025"}
        assert rows[stat]["official_scope"]  # 행마다 공식 값의 범위·기간
    assert rows["per_tx_amount"]["comparable"] is False  # 결제 단위가 달라 비교하지 않음
    assert rows["tx_per_child_month"]["comparable"] is False and "단위 불일치" in rows["tx_per_child_month"]["comparability"]  # 공식 1건 ≈ 1.7식
    assert "대구" in rows["conv_merchant_share"]["official_scope"]  # 편의점 비중은 전국 공식 집계가 아님
    assert rows["meal_window_share"]["official"] is None  # 출처 없음은 빈칸
    for t in r["profile_params"]["targets"].values():
        assert set(t["achieved"]) == {"default", "official_2025"} and "gap_all" in t and "gap_normal" in t
        # 달성 판정은 정상 결제만(심은 부정이 섞인 전체 열이 아님)
        assert t["closer_than_default"] == (abs(t["gap_normal"]["official_2025"]["abs"]) < abs(t["gap_normal"]["default"]["abs"]))
    assert set(r["profile_params"]["side_effects"]) == {"amount_per_child_month", "meals_per_child_month"}
    assert r["summary"]["counts"] and r["reference_public"]["status"] in ("ok", "skipped")
    assert r["benign_edge_check"]["popular_lunch"]["measured"]["default"]["lunch_ratio"]["mean"] > 1
    assert r["source"]["sha256"]["app/fraud.py"]
    conds = {c["id"]: c for c in r["detection"]["conditions"]}
    assert set(conds) == {"base", "camo_50", "profile_official", "profile_official_camo_50"}
    for c in conds.values():
        assert c["pos"] == 8  # 시드 2 × 부정 가맹점 4
        for op in ("suspend", "review", "note", "if_only"):
            o = c["operating_points"][op]
            assert o["tp"] + o["fn"] == c["pos"] and o["fp"] + o["tn"] == c["neg"]
        for k in ("anomaly_pct", "rule", "level"):
            assert 0.0 <= c["auc"][k]["roc"] <= 1.0 and 0.0 <= c["auc"][k]["ap"] <= 1.0


def test_calibration_figure(tmp_path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("sklearn")
    fig = tmp_path / "calibration.png"
    cal.run(seeds=2, n_boot=5, out=tmp_path / "c.json", fig=fig, detection=False)
    assert fig.exists() and fig.stat().st_size > 10_000


def test_seoul_reference_from_tiny_file(tmp_path):
    """서울 상권 참고값은 업종 묶음·시간대 구간 합계에서 비중을 낸다(cp949 CSV, 열 이름은 원본 그대로)."""
    pd = pytest.importorskip("pandas")
    cols = {"기준_년분기_코드": [20251, 20251, 20251], "행정동_코드": [1, 1, 2], "서비스_업종_코드_명": ["한식음식점", "편의점", "분식전문점"]}
    for i, c in enumerate(cal.SEOUL_AMOUNT_COLS.values()):
        cols[c] = [10 * (i + 1), 1, 0]
    for c in cal.SEOUL_COUNT_COLS.values():
        cols[c] = [1, 1, 1]
    f = tmp_path / "seoul.csv"
    pd.DataFrame(cols).to_csv(f, index=False, encoding="cp949")
    d = cal.load_seoul(f)
    a = d["shares"]["일반음식점"]["amount"]
    assert abs(sum(a.values()) - 1) < 1e-9 and a["21~24"] == pytest.approx(60 / 210)
    assert d["shares"]["편의점"]["count"]["00~06"] == pytest.approx(1 / 6)
    synth = {p: {"slots": {k: {w: {s: 1 / 6 for s, _a, _b in cal.SEOUL_SLOTS} for w in ("amount", "count")} for k in ("일반음식점", "편의점")}}
             for p in ("default", "official_2025")}
    ref = cal.reference_public(f, synth)
    assert ref["status"] == "ok" and "급식카드 결제가 아니다" in ref["note"] and len(ref["rows"]) == 2 * 2 * 6
    assert cal.reference_public(tmp_path / "없음.csv", synth)["status"] == "skipped"
