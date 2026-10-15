"""scripts/llm_redteam_gen.py · scripts/llm_patterns.py — 가짜 클라이언트로 흐름만 검사(실제 API 호출 없음).

블라인드 조건(프롬프트에 탐지기 내부가 없음), 정적 검사, 고정 틀의 자가 점검, 수정 요청 루프, 원장 기록을 본다.
"""
import importlib.util
import json
import shutil
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import llm_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import llm_patterns as LP  # noqa: E402

spec = importlib.util.spec_from_file_location("llm_redteam_gen", ROOT / "scripts" / "llm_redteam_gen.py")
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

GOOD_BODY = '''
CAMOUFLAGE_NOTE = "camouflage=True 면 vacant 음식점 자리를 쓴다"


def inject(rng, sim, ledger, truth, camouflage, intensity):
    shop = pick_shop(rng, sim, truth, "일반음식점", camouflage)
    for addr in pick_households(rng, ledger, scale(3, intensity), min_balance=30000):
        for day in sorted(rng.sample(range(WINDOW_DAYS), 6)):
            ledger.pay(addr, shop, 7000, ts_at(ledger.start, day, 12, rng.randint(0, 59)))
'''
BAD_BODY = '''
import os
CAMOUFLAGE_NOTE = "x"


def inject(rng, sim, ledger, truth, camouflage, intensity):
    _ = fraud.detect
'''
SPEC = {"family": "test_family", "family_name_ko": "시험 계열", "family_description": "시험", "scenario": "steady_lunch",
        "name_ko": "시험 시나리오", "description": "점심마다 같은 금액", "evidence": "유추", "evidence_strength": "유추",
        "source_program": "아동급식카드", "camouflage_level": "mid", "shop_type": "일반음식점",
        "how_it_appears": "음식점 1곳, 3가구, 점심, 7,000원", "closest_holdout": "none", "difference_from_holdout": "-",
        "id": "test_family__steady_lunch"}


def _msg(text, model="claude-opus-5-5", stop="end_turn"):
    return SimpleNamespace(model=model, stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=800, output_tokens=1500, cache_read_input_tokens=7000,
                                                 cache_creation_input_tokens=0),
                           content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)])


class FakeStreamMessages:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)

        class _S:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return reply

        return _S()


@pytest.fixture
def pattern_dir(monkeypatch):
    # 자가 점검 하위 프로세스가 저장소 루트를 찾을 수 있게 저장소 안(.pytest_cache, gitignore)에 둔다
    d = ROOT / ".pytest_cache" / ("llm_gen_" + uuid.uuid4().hex[:8])
    d.mkdir(parents=True)
    monkeypatch.setattr(G, "PATTERN_DIR", d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_prompts_are_blind():
    """모델에 주는 글에 탐지기 특징·구현·평가 결과가 없다(부록 A·평가 전용 수법 설명·고정 틀만)."""
    holdouts = G.holdout_methods()
    assert set(holdouts) == {"card_cashing", "split_payment", "month_end_drain", "card_custody", "card_lending",
                             "night_adult_proxy", "overbilling"}
    texts = [G.TAXONOMY_SYSTEM, G.taxonomy_user(G.appendix_a(), holdouts), G.code_system(G.appendix_a(), holdouts),
             G.code_user(SPEC)]
    from app import fraud

    leaks = ["FEATURES", "detect(", "merchant_features", "Isolation", "robust_z", "MEAL_WINDOWS", "MIN_TX", "DECISIVE_Z",
             "metrics.json", "redteam.json", "external.json", "PR AUC"] + sorted(fraud.FEATURES)
    for t in texts:
        for w in leaks:
            assert w not in t, w
    assert G.appendix_matches_redteam_prompt()


def test_check_body_blocks_detector_and_io():
    assert LP.check_body(GOOD_BODY) == []
    errs = LP.check_body(BAD_BODY)
    assert any("import" in e for e in errs) and any("fraud.detect" in e for e in errs)
    assert any("getattr" in e for e in LP.check_body("CAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    getattr(fraud, 'detect')\n"))
    assert any("다시 정의" in e for e in LP.check_body("CAMOUFLAGE_NOTE='x'\nLedger = 1\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    pass\n"))
    assert any("밑줄" in e for e in LP.check_body("CAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    ledger._shops.append('SIM-R001')\n"))


def test_scaffold_selfcheck_subprocess(pattern_dir):
    path = pattern_dir / "test_family__steady_lunch.py"
    path.write_text(LP.assemble({**SPEC, "model": "claude-opus-5-5"}, GOOD_BODY), encoding="utf-8")
    r = G.run_selfcheck(path)
    assert r["ok"], r["errors"]
    assert r["pattern"] == "test_family__steady_lunch" and len(r["runs"]) == 8
    assert all(x["shops"] == 1 for x in r["runs"]) and all(x["vacant_used"] == 1 for x in r["runs"] if x["camouflage"])
    assert G.run_selfcheck(path)["digest"] == r["digest"]  # 프로세스가 달라도 같은 결과
    mod = LP.load_module(path)  # scripts/redteam_sim.py 와 같은 인터페이스 (eval_redteam 이 읽는 이름들)
    for name in ("AUTHOR", "DECLARATION", "CONSULTED_FILES", "REDTEAM_PATTERNS", "simulate_month_redteam"):
        assert hasattr(mod, name)


def test_ledger_rejects_rule_breaking_calls(pattern_dir):
    body = GOOD_BODY.replace('shop = pick_shop(rng, sim, truth, "일반음식점", camouflage)',
                             'shop = sorted(s for s, r in truth.items() if r == "popular_lunch")[0]')
    path = pattern_dir / "test_family__benign_touch.py"
    path.write_text(LP.assemble({**SPEC, "scenario": "benign_touch", "model": "m"}, body), encoding="utf-8")
    r = G.run_selfcheck(path)
    assert not r["ok"] and any("BENIGN_EDGE" in e for e in r["errors"])


def test_generate_one_fix_loop_and_ledger(pattern_dir):
    msgs = FakeStreamMessages([_msg("```python\n" + BAD_BODY + "\n```"), _msg("고쳤습니다.\n```python\n" + GOOD_BODY + "\n```")])
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs), messages=msgs)
    system_blocks = [{"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]
    rec = G.generate_one(client, SPEC, system_blocks, threading.Event())
    assert rec["status"] == "passed" and rec["attempts"] == 2 and rec["fix_requests"] == 1
    assert (pattern_dir / "test_family__steady_lunch.py").exists() and not list(pattern_dir.glob("_cand_*"))
    assert len(rec["sha256"]) == 64 and rec["served_models"] == ["claude-opus-5-5"]
    # 두 번째 요청에는 정적 검사 오류와 이전 본문이 붙는다
    second = msgs.calls[1]["messages"][0]["content"]
    assert "fraud.detect" in second and "<이전_본문>" in second
    for kw in msgs.calls:
        assert kw["model"] == "claude-opus-5-5" and kw["output_config"] == {"effort": "high"}
        assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    rows = llm_client.read_ledger()
    assert [r["purpose"] for r in rows] == ["redteam_gen:code:test_family__steady_lunch:attempt1",
                                            "redteam_gen:code:test_family__steady_lunch:attempt2"]
    assert rec["usage"]["cost_usd"] == pytest.approx(sum(r["cost_usd"] for r in rows))


def test_generate_one_gives_up_after_two_fixes(pattern_dir):
    msgs = FakeStreamMessages([_msg("```python\n" + BAD_BODY + "\n```")] * 3)
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs), messages=msgs)
    rec = G.generate_one(client, SPEC, [{"type": "text", "text": "s"}], threading.Event())
    assert rec["status"] == "failed" and rec["attempts"] == 3 and rec["final_errors"]
    assert not list(pattern_dir.glob("*.py"))  # 실패한 코드는 버린다


def test_generate_one_stops_on_budget(pattern_dir, monkeypatch):
    monkeypatch.setenv("LLM_BUDGET_USD", "0.01")
    msgs = FakeStreamMessages([])
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs), messages=msgs)
    stop = threading.Event()
    rec = G.generate_one(client, SPEC, [{"type": "text", "text": "s"}], stop)
    assert rec["status"] == "skipped_budget" and stop.is_set() and msgs.calls == []


def test_taxonomy_parse_and_holdout_filter(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "TAXONOMY_JSON", tmp_path / "taxonomy.json")
    monkeypatch.setattr(G, "OUT", tmp_path)
    sc = {k: SPEC[k] for k in ("scenario", "name_ko", "description", "evidence", "evidence_strength", "source_program",
                               "camouflage_level", "shop_type", "how_it_appears", "closest_holdout",
                               "difference_from_holdout")}
    tax = G.Taxonomy(families=[G.Family(family="Test Family", name_ko="시험", description="d", scenarios=[
        G.Scenario(**sc), G.Scenario(**{**sc, "scenario": "card_lending"}), G.Scenario(**sc)])], design_notes="n")
    reply = _msg(tax.model_dump_json())
    reply.parsed_output = tax
    # 첫 응답이 목표(약 48개)보다 적으면 보충 요청을 한 번 한다 — 없는 계열·중복·평가 전용 이름은 버린다
    sup = G.Supplement(scenarios=[G.SupplementScenario(**{**sc, "scenario": "new_one", "family": "test_family"}),
                                  G.SupplementScenario(**{**sc, "scenario": "orphan", "family": "nope"}),
                                  G.SupplementScenario(**{**sc, "scenario": "overbilling", "family": "test_family"})])
    reply2 = _msg(sup.model_dump_json(), model="claude-opus-4-8")
    reply2.parsed_output = sup
    msgs = FakeStreamMessages([reply, reply2])
    doc = G.build_taxonomy(SimpleNamespace(beta=SimpleNamespace(messages=msgs), messages=msgs))
    assert doc["counts"] == {"families": 1, "scenarios": 2, "first_response": 1}
    assert doc["families"][0]["family"] == "test_family"
    assert {d["reason"] for d in doc["dropped"]} == {"평가 전용 수법 이름과 같음", "중복"}
    assert doc["supplement"]["added"] == ["test_family__new_one"] and doc["supplement"]["served_model"] == "claude-opus-4-8"
    assert {d["reason"] for d in doc["supplement"]["dropped"]} == {"없는 계열", "평가 전용 수법 이름과 같음"}
    assert msgs.calls[0]["output_format"] is G.Taxonomy and msgs.calls[1]["output_format"] is G.Supplement
    assert "<이미_받은_분류_체계>" in msgs.calls[1]["messages"][0]["content"]
    assert json.loads((tmp_path / "taxonomy.json").read_text(encoding="utf-8"))["counts"]["scenarios"] == 2
    assert [r["purpose"] for r in llm_client.read_ledger()] == ["redteam_gen:taxonomy", "redteam_gen:taxonomy_supplement"]
    # 다시 부르면 저장된 것을 쓰고(보충도 이미 함) 호출하지 않는다
    assert G.build_taxonomy(SimpleNamespace(beta=SimpleNamespace(messages=msgs), messages=msgs))["counts"]["scenarios"] == 2
    assert len(msgs.calls) == 2


BYPASS_PROBES = {
    # 허용 모듈이 다시 내보내는 sys 로 os·탐지기에 닿는 길 (검토에서 '통과'로 판정되던 5가지 + 변형)
    "typing.sys": "import typing\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    typing.sys.modules['os'].system('id')\n",
    "statistics.sys": "import statistics\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    statistics.sys.modules['app.fraud'].detect\n",
    "datetime.sys": "import datetime as d\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    d.sys\n",
    "from typing import sys": "from typing import sys\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    pass\n",
    "import-time default": "import typing\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity, m=typing.sys):\n    pass\n",
    "top-level alias": "CAMOUFLAGE_NOTE='x'\nF = fraud\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    F.detect(sim.payments)\n",
    "generator frame": "CAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    g = (i for i in [1])\n    g.gi_frame.f_globals\n",
    "get_type_hints": "import typing\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    typing.get_type_hints(inject)\n",
    "collections.abc": "import collections\nCAMOUFLAGE_NOTE='x'\ndef inject(rng, sim, ledger, truth, camouflage, intensity):\n    collections.abc\n",
}


@pytest.mark.parametrize("name", sorted(BYPASS_PROBES))
def test_check_body_blocks_module_reexport_bypasses(name):
    assert LP.check_body(BYPASS_PROBES[name]), name


def test_check_body_still_accepts_all_committed_generators():
    files = sorted((ROOT / "docs" / "ai" / "llm" / "patterns").glob("*.py"))
    assert len(files) == 48
    assert all(LP.check_body(LP.extract_body(p)) == [] for p in files)
    assert LP.check_body("import math\nfrom collections import Counter\nCAMOUFLAGE_NOTE='x'\n"
                         "def inject(rng, sim, ledger, truth, camouflage, intensity):\n    math.floor(1.5); Counter(); random.Random(1)\n") == []


def test_isolated_simulation_matches_in_process_and_validates(pattern_dir):
    """학습 단계의 격리 실행: 결과가 같은 프로세스 실행과 같고, 부모가 장부 규칙을 다시 검사한다."""
    from app import fraud

    path = pattern_dir / "test_family__steady_lunch.py"
    path.write_text(LP.assemble({**SPEC, "model": "claude-opus-5-5"}, GOOD_BODY), encoding="utf-8")
    jobs = [dict(seed=7, camouflage=c, intensity=i, window_end=1791298800, max_per_payment=9000, monthly_amount=150000)
            for c, i in ((False, 1.0), (True, 0.5))]
    sims = LP.simulate_isolated(path, jobs, pattern="test_family__steady_lunch")
    mod = LP.load_module(path)
    for j, sim in zip(jobs, sims):
        ref = mod.simulate_month_redteam(**j)
        assert sim.payments == ref.payments and list(sim.truth.items()) == list(ref.truth.items())
        assert sim.fraud_txs == ref.fraud_txs and sim.children == ref.children
    # 격리 프로세스가 규칙을 어긴 결과를 돌려주면 부모가 거부한다
    normal = fraud.simulate_month(seed=7, max_per_payment=9000, monthly_amount=150000, window_end=1791298800, inject_fraud=False)
    good = {"injected": [[p.tx, p.beneficiary, p.shop_id, p.amount, p.ts] for p in sims[0].payments if p.tx in sims[0].fraud_txs],
            "shops": [s for s, r in sims[0].truth.items() if r == "test_family__steady_lunch"]}
    kw = dict(seed=7, pattern="test_family__steady_lunch", max_per_payment=9000, monthly_amount=150000, window_end=1791298800)
    assert LP.rebuild_simulation(normal, good, **kw).payments == sims[0].payments
    benign = sorted(s for s, r in normal.truth.items() if r in fraud.BENIGN_EDGE)[0]
    for bad in ({**good, "injected": [[*good["injected"][0][:3], 20000, good["injected"][0][4]]] + good["injected"][1:]},  # 한도 초과 금액
                {**good, "shops": [benign]},                                                                            # BENIGN_EDGE
                {**good, "injected": [["x-1", *good["injected"][0][1:]]] + good["injected"][1:]}):                       # tx 형식
        with pytest.raises(ValueError):
            LP.rebuild_simulation(normal, bad, **kw)


def test_sandbox_blocks_secret_file_and_repo_writes(tmp_path):
    info = LP.sandbox_info()
    if not info.get("privileges"):
        pytest.skip("권한 낮추기(setpriv, root)를 쓸 수 없는 환경")
    secret = tmp_path / "secret.env"
    secret.write_text("TOKEN=x\n", encoding="utf-8")
    secret.chmod(0o600)
    tmp_path.chmod(0o755)
    probe = ROOT / ".pytest_cache" / ("sandbox_probe_" + uuid.uuid4().hex[:8] + ".py")
    probe.write_text(
        "import sys\n"
        "for target, mode in ((sys.argv[1], 'r'), (sys.argv[2], 'w')):\n"
        "    try:\n        open(target, mode); print('OPEN', target)\n"
        "    except OSError:\n        print('BLOCKED', mode)\n", encoding="utf-8")
    try:
        out = LP.sandbox_run([str(probe), str(secret), str(ROOT / "sandbox_write_probe.txt")], timeout=30).stdout
    finally:
        probe.unlink()
    assert "OPEN" not in out and out.count("BLOCKED") == 2
    assert not (ROOT / "sandbox_write_probe.txt").exists()


def test_v1_prompts_reproduce_recorded_hashes_and_v2_hides_specs():
    """이번 데이터를 만든 판 1 프롬프트는 기록된 sha256 과 같고, 다음 생성용 판 2 는 평가 전용 수법의 행동 명세·'카드 대여' 예시를 주지 않는다."""
    tax = json.loads((ROOT / "docs" / "ai" / "llm" / "taxonomy.json").read_text(encoding="utf-8"))
    gen = json.loads((ROOT / "docs" / "ai" / "llm" / "generation.json").read_text(encoding="utf-8"))
    assert LP.sha256_text(G.taxonomy_user(G.appendix_a(), G.holdouts_for(1), 1)) == tax["prompt_sha256"]["user"]
    assert LP.sha256_text(G.code_system(G.appendix_a(), G.holdouts_for(1))) == gen["blind_conditions"]["prompt_sha256"]["code_system"]
    assert gen["blind_conditions"]["prompt_version"] == 1 and G.PROMPT_VERSION == 2
    v2 = [G.taxonomy_user(G.appendix_a(), G.holdouts_for(2), 2), G.code_system(G.appendix_a(), G.holdouts_for(2))]
    for t in v2:
        for w in ("23:00", "6,000~9,000", "주 2~4회", "4칸", "(예: 가맹점 공모, 카드 대여)"):
            assert w not in t, w
