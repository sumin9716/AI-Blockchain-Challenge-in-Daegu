"""실데이터 적재: 매핑·버림 집계·가명화(원본 subject 유출 없음)·인코딩·탐지 연결."""
import csv
import json
from pathlib import Path

import pytest

from app import realdata
from app.fraud import Payment

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "samples" / "real_payments.sample.csv"
MAP = ROOT / "data" / "samples" / "real_payments.map.json"


def raw_subjects() -> set:
    with SAMPLE.open(encoding="utf-8-sig") as f:
        return {r["회원식별키"] for r in csv.DictReader(f) if r["회원식별키"]}


def test_sample_loads_and_counts_drops():
    ds = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"test-key")
    r = ds.report
    assert r["rows_in"] == 120 and r["rows_out"] == 114 == len(ds.payments)
    assert r["dropped"] == {"shop": 1, "amount": 2, "time": 2, "duplicate_tx": 1}
    assert r["merchants"] == 12 == len(ds.merchants)
    assert r["date_range"][0].startswith("2026-06-01") and r["date_range"][1].startswith("2026-06-30")
    assert r["date_range"][0].endswith("+09:00")  # KST
    assert r["encoding"] == "utf-8-sig" and r["format"] == "csv"
    assert r["pseudonym_key_source"] == "given"
    assert r["mapping_used"]["columns"]["subject"] == "회원식별키"
    assert all(p.source == "real" and p.shop_id.startswith("real:") and p.amount > 0 for p in ds.payments)
    assert [p.ts for p in ds.payments] == sorted(p.ts for p in ds.payments)
    m = ds.merchants["real:SAMPLE-S04"]
    assert m == {"shop_id": "real:SAMPLE-S04", "name": "[샘플] 편의점 04", "type": "편의점", "gungu": "서구", "real": True}


def test_no_raw_subject_leaves_the_loader():
    subjects = raw_subjects()
    assert subjects  # 샘플에 회원 키가 있어야 이 테스트가 뜻이 있다
    ds = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"test-key")
    blob = json.dumps({"p": [p.__dict__ for p in ds.payments], "c": ds.children, "m": ds.merchants, "r": ds.report}, ensure_ascii=False)
    for s in subjects:
        assert s not in blob
    for p in ds.payments:
        assert p.beneficiary.startswith("0x") and len(p.beneficiary) == 42
        int(p.beneficiary, 16)
    assert set(ds.children) <= {p.beneficiary for p in ds.payments}


def test_pseudonym_is_keyed():
    a = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"key-1")
    b = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"key-1")
    c = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"key-2")
    assert [p.beneficiary for p in a.payments] == [p.beneficiary for p in b.payments]  # 같은 키 → 같은 가명
    assert all(x.beneficiary != y.beneficiary for x, y in zip(a.payments, c.payments))  # 다른 키 → 다른 가명
    assert a.report["beneficiaries"] == c.report["beneficiaries"] == 29


def test_random_key_when_none_given(monkeypatch):
    monkeypatch.delenv(realdata.ENV_KEY, raising=False)
    a = realdata.load_payments(SAMPLE, MAP)
    b = realdata.load_payments(SAMPLE, MAP)
    assert a.report["pseudonym_key_source"] == "random" and "난수" in a.report["pseudonym_note"]
    assert a.payments[0].beneficiary != b.payments[0].beneficiary
    monkeypatch.setenv(realdata.ENV_KEY, "0x" + "ab" * 32)
    e = realdata.load_payments(SAMPLE, MAP)
    assert e.report["pseudonym_key_source"] == "env"
    assert e.payments[0].beneficiary == realdata.load_payments(SAMPLE, MAP, pseudonym_key=bytes.fromhex("ab" * 32)).payments[0].beneficiary


def test_children_buckets_from_child_gbn():
    ds = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"k")
    assert ds.report["children_known"] is True
    assert set(ds.children.values()) == {1, 2, 3}          # 코드 9·빈칸은 버킷에 넣지 않는다
    assert 0 < len(ds.children) < ds.report["beneficiaries"]
    # 매핑에서 child_gbn 을 빼면 아동 수를 모르는 데이터셋이 된다
    m = json.loads(MAP.read_text(encoding="utf-8"))
    del m["columns"]["child_gbn"]
    blind = realdata.load_payments(SAMPLE, m, pseudonym_key=b"k")
    assert blind.children == {} and blind.report["children_known"] is False
    assert len(blind.payments) == len(ds.payments)


def test_cp949_roundtrip_and_json_input(tmp_path):
    with SAMPLE.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    p = tmp_path / "cp949.csv"
    with p.open("w", encoding="cp949", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ds = realdata.load_payments(p, MAP, pseudonym_key=b"k")
    ref = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"k")
    assert ds.report["encoding"] == "cp949"
    assert ds.payments == ref.payments and ds.children == ref.children

    j = tmp_path / "rows.json"
    j.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    dj = realdata.load_payments(j, MAP, pseudonym_key=b"k")
    assert dj.report["format"] == "json" and dj.payments == ref.payments


def test_time_formats_and_amount_parsing():
    from zoneinfo import ZoneInfo

    kst = ZoneInfo("Asia/Seoul")
    t = 1780265381  # 2026-06-01 07:09:41 KST
    for s in ("2026-06-01 07:09:41", "2026-06-01T07:09:41+09:00", "2026-05-31T22:09:41Z", "20260601070941", str(t), str(t * 1000)):
        assert realdata.parse_time(s, kst) == t, s
    for bad in ("", "20260601", "어제", "2026-13-40 99:99:99"):
        with pytest.raises(ValueError):
            realdata.parse_time(bad, kst)
    assert realdata.parse_amount("9,000원") == 9000 and realdata.parse_amount("7000.0") == 7000
    for bad in ("", "0", "-5", "abc", "12.5"):
        with pytest.raises(ValueError):
            realdata.parse_amount(bad)


def test_detect_runs_on_real_dataset():
    pytest.importorskip("sklearn")
    from app import fraud

    ds = realdata.load_payments(SAMPLE, MAP, pseudonym_key=b"k")
    rep = fraud.detect(ds.payments, ds.merchants, max_per_payment=9000, window_end=realdata.window_end(ds), children=ds.children)
    assert "rows" in rep and rep["payments_by_source"] == {"real": 114}
    assert rep["merchants_scored"] == 10 and rep["merchants_insufficient"] == 2
    assert sum(rep["counts"].values()) == 10
    assert all(r["simulated"] is False for r in rep["rows"])
    assert "아동 수" in rep["model"]


def test_missing_mapping_column_names_the_column():
    m = json.loads(MAP.read_text(encoding="utf-8"))
    m["columns"]["amount"] = "APRV_AMT"
    with pytest.raises(ValueError, match="APRV_AMT"):
        realdata.load_payments(SAMPLE, m)
    m2 = json.loads(MAP.read_text(encoding="utf-8"))
    del m2["columns"]["subject"]
    with pytest.raises(ValueError, match="subject"):
        realdata.load_payments(SAMPLE, m2)
    with pytest.raises(ValueError, match="columns"):
        realdata.load_mapping({"tx_id": "x"})


def test_default_mapping_is_labelled_a_guess():
    m = realdata.default_mapping()
    assert "추정" in m["note"] and set(realdata.REQUIRED) <= set(m["columns"])
    ds = realdata.load_payments(SAMPLE, None, pseudonym_key=b"k")  # 샘플은 추정 레이아웃을 따른다
    assert ds.report["guess"] and len(ds.payments) == 114


def test_env_wiring(monkeypatch):
    monkeypatch.delenv(realdata.ENV_CSV, raising=False)
    assert realdata.configured() is False and realdata.load_from_env() is None
    monkeypatch.setenv(realdata.ENV_CSV, str(SAMPLE))
    monkeypatch.setenv(realdata.ENV_MAP, str(MAP))
    ds = realdata.load_from_env()
    assert ds is not None and len(ds.payments) == 114 and isinstance(ds.payments[0], Payment)


def test_eval_script_real_mode_writes_aggregates_only(tmp_path):
    pytest.importorskip("sklearn")
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import eval_fraud

    out = tmp_path / "fraud_real.json"
    eval_fraud.main(["--real", str(SAMPLE), "--map", str(MAP), "--out", str(out)])
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["merchants_scored"] == 10 and res["source"]["rows_out"] == 114
    assert "rows" not in res and "검토 대기열" in res["note"]
    blob = out.read_text(encoding="utf-8")
    assert "SAMPLE-S01" not in blob and "[샘플]" not in blob
    for s in raw_subjects():
        assert s not in blob
    eval_fraud.main(["--real", str(SAMPLE), "--map", str(MAP), "--out", str(out), "--names"])
    res = json.loads(out.read_text(encoding="utf-8"))
    assert len(res["rows"]) == 10 and res["rows"][0]["name"].startswith("[샘플]")
    for s in raw_subjects():
        assert s not in out.read_text(encoding="utf-8")


def test_empty_file_gives_a_clear_error(tmp_path):
    from app import realdata

    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="비어"):
        realdata.load_payments(empty, realdata.default_mapping())
