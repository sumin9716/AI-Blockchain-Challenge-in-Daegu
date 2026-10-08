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
