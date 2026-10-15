#!/usr/bin/env python3
"""Claude API 로 라벨 있는 부정 시나리오 생성기를 대량으로 만든다 (블라인드 — 탐지기 특징을 보여 주지 않음).

단계
  (a) taxonomy — claude-opus-5-5 에 docs/ai/평가_설계.md 부록 A(= docs/ai/redteam_prompt.md 의 레드팀 작성자용 인터페이스)와
      평가 전용으로 남겨 둘 수법 7종의 한 줄 설명만 주고, 급식카드·지역화폐·바우처 부정사용의 실제 유형을 바탕으로
      약 48개 시나리오를 8개 안팎 계열로 받는다(구조화 출력) → docs/ai/llm/taxonomy.json
  (b) generate — 시나리오마다 생성기 본문(inject)을 claude-opus-5-5(effort high)로 받아 고정 틀(scripts/llm_patterns.py)에 끼워
      docs/ai/llm/patterns/<family>__<scenario>.py 로 저장하고, 정적 검사 + python -I 하위 프로세스(60초) --selfcheck 를
      두 번(프로세스 간 결정성) 돌린다. 실패하면 오류만 붙여 최대 2번 수정 요청, 끝까지 실패하면 버리고 기록.
  (c) docs/ai/llm/generation.json — 분류 체계, 시나리오별 상태·수정 횟수·코드 sha256·모델·토큰·비용, 블라인드 조건,
      평가 전용 수법 목록, 누적 비용(원장 합계).

모든 API 호출은 app/llm_client.py(키 .env 의 DAEGU_ANTHROPIC_API_KEY, 주소 https://api.anthropic.com 고정, 원장, 예산 상한)를 거친다.
모든 수치는 '합성 데이터 기준'이고, 생성기는 'Claude 가 탐지기 특징을 보지 않고 쓴 시나리오'다.

사용
  LLM_BUDGET_USD=25 .venv/bin/python scripts/llm_redteam_gen.py ping
  LLM_BUDGET_USD=25 .venv/bin/python scripts/llm_redteam_gen.py run --limit 2      # dry-run (시나리오 2개)
  LLM_BUDGET_USD=25 .venv/bin/python scripts/llm_redteam_gen.py run --workers 6    # 전체 (통과한 것은 다시 만들지 않음)
  .venv/bin/python scripts/llm_redteam_gen.py summary
  .venv/bin/python scripts/llm_redteam_gen.py refresh                      # API 없이 generation.json 의 원장 요약·주석만 갱신
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pydantic import BaseModel, Field  # noqa: E402

from app import llm_client  # noqa: E402
import llm_patterns as LP  # noqa: E402

MODEL = "claude-opus-5-5"
EFFORT = "high"
BETAS = ["server-side-fallback-2026-07-01"]
FALLBACKS = "default"
TAXONOMY_MAX_TOKENS = 64000
CODE_MAX_TOKENS = 32000
MAX_FIX_REQUESTS = 2
SELFCHECK_TIMEOUT_S = 60

OUT = ROOT / "docs" / "ai" / "llm"
PATTERN_DIR = OUT / "patterns"
TAXONOMY_JSON = OUT / "taxonomy.json"
GENERATION_JSON = OUT / "generation.json"
DESIGN_DOC = ROOT / "docs" / "ai" / "평가_설계.md"
REDTEAM_PROMPT_DOC = ROOT / "docs" / "ai" / "redteam_prompt.md"

LABEL = "합성 데이터 기준 — 생성기는 Claude 가 탐지기 특징을 보지 않고 쓴 시나리오"


# ── 블라인드 입력 ───────────────────────────────────────


def appendix_a() -> str:
    """docs/ai/평가_설계.md 의 부록 A (레드팀 작성자용 인터페이스) 전문."""
    text = DESIGN_DOC.read_text(encoding="utf-8")
    return text[text.index("## 부록 A."):].strip()


def appendix_matches_redteam_prompt() -> bool:
    text = REDTEAM_PROMPT_DOC.read_text(encoding="utf-8")
    return text[text.index("## 부록 A."):].strip() == appendix_a()


# 프롬프트 판 — 1 은 이번 데이터(taxonomy.json · patterns/)를 만든 판(평가 전용 수법의 행동 명세까지 줌, 재현·해시 확인용으로 그대로 둔다).
# 2 는 다음 생성용: 평가 전용 수법은 이름·계열만 주고(행동 명세 없음), 조건 1의 '카드 대여' 예시를 지운다 — 근접성 누수 검토 반영.
# 근접 여부는 Claude 의 자기 보고(closest_holdout) 대신 scripts/train_supervised.py 의 자동 근접 점검(특징 거리)으로 다시 본다.
PROMPT_VERSION = 2
HOLDOUT_FAMILY_KO = {
    "card_cashing": "가맹점 공모 현금화 계열", "split_payment": "결제 쪼개기 계열", "month_end_drain": "월말 잔액 소진 계열",
    "card_custody": "카드 맡기기 계열", "card_lending": "카드 대여 계열", "night_adult_proxy": "보호자 대리 사용 계열",
    "overbilling": "가맹점 금액 부풀리기 계열",
}


def holdouts_for(version: int) -> Dict[str, str]:
    """판에 맞는 평가 전용 수법 설명 — 1: 행동 명세(시각·금액·빈도·거리 포함), 2: 이름·계열만."""
    full = holdout_methods()
    if version <= 1:
        return full
    return {k: HOLDOUT_FAMILY_KO.get(k, "평가 전용 수법") for k in full}


def holdout_methods() -> Dict[str, str]:
    """평가 전용으로 남겨 둘 수법 7종 — 기존 3종(app.fraud.FRAUD_PATTERNS)과 블라인드 레드팀 라운드 1의 4종.
    판 1 프롬프트가 준 그대로의 한 줄 설명(레드팀 4종은 시각·금액·빈도·거리를 담은 행동 명세)."""
    from app import fraud

    spec = importlib.util.spec_from_file_location("redteam_sim", str(ROOT / "scripts" / "redteam_sim.py"))
    rt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rt)
    out = {name: desc for name, desc in fraud.FRAUD_PATTERNS.items()}
    out["split_payment"] += " (변형: 한도를 살짝 피한 8,000~8,900원)"
    for name, desc in rt.REDTEAM_PATTERNS.items():
        out[name] = desc.split(" camouflage=True")[0].strip()
    return out


# ── 분류 체계 스키마 ────────────────────────────────────


class Scenario(BaseModel):
    scenario: str = Field(description="영어 snake_case 식별자 (전체에서 유일, 평가 전용 수법 이름과 달라야 함)")
    name_ko: str = Field(description="한국어 이름 (짧게)")
    description: str = Field(description="수법 한 줄 설명")
    evidence: str = Field(description="현실 근거 한 줄 — 출처 종류(정부 조사·감사·지자체 점검·수사·언론 보도)와 내용. 확신 없는 기사 제목·날짜·금액은 쓰지 않음")
    evidence_strength: Literal["보도·조사 사례", "일반 유형", "유추"] = Field(
        description="보도·조사 사례: 이 수법이 실제 적발·보도된 것을 알고 있음 / 일반 유형: 여러 바우처에서 알려진 유형 / 유추: 다른 제도의 수법을 이 제도에 옮겨 봄")
    source_program: Literal["아동급식카드", "지역화폐", "바우처", "여러 제도"] = Field(description="근거가 된 제도")
    camouflage_level: Literal["low", "mid", "high"] = Field(description="정상 손님 속에 숨는 정도")
    shop_type: Literal["일반음식점", "편의점", "둘 다"]
    how_it_appears: str = Field(description="결제 기록에 남는 모습: 가맹점 종류·몇 곳(1~3), 가구 수, 시각, 금액, 빈도 — 코드 작성자가 이것만 보고 구현할 수 있게 한두 문장")
    closest_holdout: str = Field(description="가장 가까운 평가 전용 수법 이름, 없으면 none")
    difference_from_holdout: str = Field(description="그 수법과 결제 행동이 어떻게 다른지 한 줄")


class Family(BaseModel):
    family: str = Field(description="영어 snake_case 계열 식별자")
    name_ko: str
    description: str = Field(description="계열 한 줄 설명")
    scenarios: List[Scenario]


class Taxonomy(BaseModel):
    families: List[Family]
    design_notes: str = Field(description="분류 기준과 평가 누수를 피한 방법을 3~5문장으로")


class SupplementScenario(Scenario):
    family: str = Field(description="기존 계열 식별자 중 하나")


class Supplement(BaseModel):
    scenarios: List[SupplementScenario]


TARGET_SCENARIOS = 48
MIN_SCENARIOS = 44  # 이보다 적게 오면 보충 요청을 한 번 한다


# ── 프롬프트 ──────────────────────────────────────────

TAXONOMY_SYSTEM = """당신은 복지 바우처 부정 사용 유형을 정리하는 조사 분석가이자, 아동급식카드 부정사용 탐지기를 시험·학습시킬 합성 시나리오를 설계하는 블라인드 레드팀입니다.

눈가림: 탐지기가 어떤 특징을 보는지, 어떤 모델인지, 지금 성능이 어떤지는 알려 주지 않으며 추측해서 맞추려 하지 마십시오. 현실에서 실제로 일어나는(또는 일어날 법한) 행동을 기준으로 고르십시오.

근거 정직성: 아동급식카드·지역화폐(지역사랑상품권 등)·바우처(국민행복카드·문화누리카드 등) 부정 사용에 대해 정부 조사·감사·지자체 점검·수사·언론 보도로 알려진 유형을 근거로 씁니다. 기사 제목·날짜·금액·기관명을 확신할 수 없으면 지어내지 말고 일반적으로 서술하고 evidence_strength 를 '일반 유형' 또는 '유추'로 표시하십시오. 한국어로 씁니다."""


def taxonomy_user(appendix: str, holdouts: Dict[str, str], version: int = 1) -> str:
    if version >= 2:
        return _taxonomy_user_v2(appendix, holdouts)
    hold = "\n".join("- %s: %s" % (k, v) for k, v in holdouts.items())
    return f"""<레드팀_작성자용_인터페이스>
{appendix}
</레드팀_작성자용_인터페이스>

<평가_전용_수법>
아래 7종은 탐지기 평가에만 쓰도록 남겨 둔 수법입니다(기존 3종 + 블라인드 레드팀 라운드 1의 4종). 학습용 시나리오가 이것과 같으면 평가가 새어 나갑니다.
{hold}
</평가_전용_수법>

<과제>
위 인터페이스의 시뮬레이션(아동급식카드, 지정 가맹점 120곳: 일반음식점 80·편의점 40, 1건 1,000~9,000원, 가구 월 지원금 한도, 30일 창)에서 결제 기록으로 표현할 수 있는 부정 사용 시나리오 약 48개를 8개 안팎의 '수법 계열(family)'로 묶어 주십시오(계열당 4~8개).

조건
1. 평가 전용 수법 7종과 같은 수법은 만들지 마십시오. 같은 계열(예: 가맹점 공모, 카드 대여)에 속해도 되지만 결제 기록에 남는 행동(누가·어디서·언제·얼마·몇 번)이 분명히 달라야 합니다. 시각이나 금액만 조금 바꾼 것은 같은 수법으로 봅니다. 각 시나리오에 가장 가까운 평가 전용 수법과 차이를 적으십시오.
2. 장부 규칙이 막는 행동(비가맹 업종 결제, 1건·월 한도 초과, 현금 인출 등)은 그 자체로 넣지 말고, 그런 의도가 지정 가맹점 결제로 우회되어 남는 모습으로 바꾸십시오.
3. 라벨 단위는 가맹점-월입니다. 각 시나리오는 부정 결제가 1~3곳의 가맹점에 모이는 모습이어야 합니다(여러 가맹점에 1~2건씩 흩어지는 것은 피함).
4. 서로 다른 시나리오끼리도 결제 행동이 겹치지 않게 하십시오. 위장 정도(low·mid·high)가 계열마다 섞이게 하고, 음식점과 편의점 시나리오를 모두 넣으십시오.
5. how_it_appears 는 생성 코드를 쓰는 사람이 이 설명만 보고 구현할 수 있을 만큼 구체적으로(가맹점 종류·곳 수, 가구 수, 시각대, 금액대, 빈도) 쓰십시오.
6. 식별자(family, scenario)는 영어 snake_case 이며 밑줄 두 개(__)를 쓰지 않습니다. scenario 는 전체에서 유일해야 합니다.
</과제>"""


def _taxonomy_user_v2(appendix: str, holdouts: Dict[str, str]) -> str:
    """판 2 — 평가 전용 수법은 이름·계열만, 조건 1의 예시 없음."""
    hold = "\n".join("- %s (%s)" % (k, v) for k, v in holdouts.items())
    return f"""<레드팀_작성자용_인터페이스>
{appendix}
</레드팀_작성자용_인터페이스>

<평가_전용_수법>
아래 7종은 탐지기 평가에만 쓰도록 남겨 둔 수법의 이름과 계열입니다. 행동 명세는 일부러 알려 주지 않습니다. 학습용 시나리오가 이것과 같으면 평가가 새어 나갑니다.
{hold}
</평가_전용_수법>

<과제>
위 인터페이스의 시뮬레이션(아동급식카드, 지정 가맹점 120곳: 일반음식점 80·편의점 40, 1건 1,000~9,000원, 가구 월 지원금 한도, 30일 창)에서 결제 기록으로 표현할 수 있는 부정 사용 시나리오 약 48개를 8개 안팎의 '수법 계열(family)'로 묶어 주십시오(계열당 4~8개).

조건
1. 평가 전용 수법 7종과 같은 수법은 만들지 마십시오. 이름만 알려 준 수법을 추측해 비슷하게 만들지도 마십시오. 각 시나리오에 가장 가까워 보이는 평가 전용 수법 이름을 적되, 근접 여부는 나중에 결제 기록으로 따로 검사합니다.
2. 장부 규칙이 막는 행동(비가맹 업종 결제, 1건·월 한도 초과, 현금 인출 등)은 그 자체로 넣지 말고, 그런 의도가 지정 가맹점 결제로 우회되어 남는 모습으로 바꾸십시오.
3. 라벨 단위는 가맹점-월입니다. 각 시나리오는 부정 결제가 1~3곳의 가맹점에 모이는 모습이어야 합니다(여러 가맹점에 1~2건씩 흩어지는 것은 피함).
4. 서로 다른 시나리오끼리도 결제 행동이 겹치지 않게 하십시오. 위장 정도(low·mid·high)가 계열마다 섞이게 하고, 음식점과 편의점 시나리오를 모두 넣으십시오.
5. how_it_appears 는 생성 코드를 쓰는 사람이 이 설명만 보고 구현할 수 있을 만큼 구체적으로(가맹점 종류·곳 수, 가구 수, 시각대, 금액대, 빈도) 쓰십시오.
6. 식별자(family, scenario)는 영어 snake_case 이며 밑줄 두 개(__)를 쓰지 않습니다. scenario 는 전체에서 유일해야 합니다.
</과제>"""


def supplement_user(base_user: str, families: List[dict], need: int) -> str:
    listing = []
    for f in families:
        listing.append("## %s (%s): %s" % (f["family"], f["name_ko"], f["description"]))
        for sc in f["scenarios"]:
            listing.append("- %s: %s [가장 가까운 평가 전용 수법: %s]" % (sc["scenario"], sc["description"], sc["closest_holdout"]))
    return (base_user + "\n\n<이미_받은_분류_체계>\n" + "\n".join(listing) + "\n</이미_받은_분류_체계>\n\n"
            + "<보충_과제>\n이미 받은 시나리오는 %d개로 목표(약 %d개)보다 적습니다. 위 계열 가운데 하나에 속하는 새 시나리오 %d개를 더 주십시오"
              "(계열마다 1~3개씩 고르게, family 는 위 식별자 중 하나). 이미 받은 시나리오·평가 전용 수법 7종과 결제 행동이 겹치면 안 되며, "
              "<과제>의 조건 1~6을 그대로 지킵니다.\n</보충_과제>"
              % (sum(len(f["scenarios"]) for f in families), TARGET_SCENARIOS, need))


CODE_SYSTEM_RULES = """당신은 아동급식카드 부정사용 탐지기를 시험할 합성 데이터의 '블라인드 레드팀 생성기'를 씁니다. 탐지기가 무엇을 보는지 모르며, 추측해서 피하거나 맞추려 하지 말고 시나리오의 현실 행동을 충실히 재현하십시오. 한국어 주석을 짧게 씁니다.

당신이 쓰는 것은 '본문' 하나입니다. 파일 머리(도우미)와 꼬리(진입점)는 아래 <고정_틀> 그대로 자동으로 붙습니다. 본문에는 다음 두 가지가 꼭 있어야 합니다.
  CAMOUFLAGE_NOTE = "camouflage=True 일 때 무엇을 하는지 한 줄"
  def inject(rng, sim, ledger, truth, camouflage, intensity) -> None
inject 는 꼬리의 simulate_month_redteam 이 정상 한 달(sim, inject_fraud=False)을 받은 뒤 부릅니다. truth 는 sim.truth 의 사본(읽기용)이고, 가맹점 라벨은 꼬리가 ledger.shops() 로 붙입니다.

규칙
1. 부정 결제는 ledger.pay(addr, shop_id, amount, ts) 로만 추가합니다. 정상 결제는 바꾸거나 지울 수 없습니다(추가만). pay 는 잔액 부족·금액 범위 밖이면 None(체인 거절)을 돌려주므로, 잔액(ledger.balance)을 보고 금액을 정하십시오. 목록 밖 가맹점·BENIGN_EDGE 가맹점·4번째 가맹점·창 밖 시각·int 가 아닌 값은 ValueError 입니다.
2. 부정 결제가 모이는 가맹점은 1~3곳(MAX_SHOPS)입니다. pick_shop(..., camouflage) 을 쓰면 camouflage=True 일 때 같은 업종의 'vacant' 자리(손님 40가구가 이미 붙은 곳; 음식점 3·편의점 1)를 먼저 줍니다. 같은 업종 vacant 를 다 쓰면 truth 에 없는 가맹점을 줍니다. 여러 곳을 고를 때는 avoid 로 중복을 피하십시오.
3. intensity 는 주입 규모 배율입니다 — 가구 수나 건수에 scale(base, intensity) 로 곱하십시오(최소 1).
4. 결정성: 난수는 인자로 받은 rng 하나만 씁니다(random 모듈 함수 직접 호출 금지). set 을 순회하지 말고 sorted(...) 를 쓰십시오. 같은 시드면 프로세스가 달라도 같은 결과여야 합니다.
5. 규모: intensity 1.0 의 한 달 주입 결제는 3~600건 사이(대개 10~200건)가 되게 하십시오. 수법이 원래 적게 남는 것이면 적게. 가구 잔액이 바닥나 결제가 거절되는 일이 잦지 않게 하십시오.
6. 시나리오 명세의 camouflage_level 을 반영하십시오: high 면 금액·시각·빈도를 정상 손님과 비슷하게 하고 수법의 흔적은 미묘하게, low 면 수법이 뚜렷하게. 정상 결제의 모습은 sim.payments 와 household_profile(sim) 에서 직접 읽어 참고할 수 있습니다.
7. 시각은 KST 이고 ts_at(ledger.start, day, hour, minute, second) 로 만듭니다(day 0~29). 창 밖이 되지 않게 day=29 의 hour 24 이상(다음 날)은 피하십시오.
8. import 는 random, math, datetime, collections, typing, itertools, bisect, statistics, functools, heapq 만 됩니다(머리에 random·datetime·timedelta·defaultdict·typing 이 이미 있음). app.fraud 에서는 KST·BENIGN_EDGE·FRAUD_PATTERNS·Payment·Simulation·simulated_merchants 만 쓸 수 있습니다(fraud.simulate_month 를 다시 부르지 마십시오). 파일·네트워크·출력(print)·eval/exec/getattr/globals·밑줄로 시작하는 속성 접근은 금지입니다(정적 검사로 거부됨). 최상위에는 import·상수·함수·클래스만 둡니다. 고정 틀의 이름(Ledger, pick_shop, PATTERN 등)을 다시 정의하지 마십시오.
9. Python 3.9 문법만(X | Y 타입 힌트·match 문 금지), 한 번 실행에 1초 안팎.
10. <평가_전용_수법> 과 같은 행동을 만들지 마십시오. 시나리오 명세의 how_it_appears 와 difference_from_holdout 을 따르십시오.

응답은 ```python 코드 블록 하나에 본문만 담으십시오(머리·꼬리를 다시 쓰지 마십시오). 코드 블록 밖 설명은 짧게 하거나 생략합니다."""


def code_system(appendix: str, holdouts: Dict[str, str]) -> str:
    hold = "\n".join("- %s: %s" % (k, v) for k, v in holdouts.items())
    return (CODE_SYSTEM_RULES
            + "\n\n<레드팀_작성자용_인터페이스>\n" + appendix + "\n</레드팀_작성자용_인터페이스>"
            + "\n\n<평가_전용_수법>\n" + hold + "\n</평가_전용_수법>"
            + "\n\n<고정_틀>\n```python" + LP.helpers_source() + "```\n</고정_틀>")


def code_user(spec: dict, previous: Optional[str] = None, errors: Optional[List[str]] = None) -> str:
    shown = {k: spec[k] for k in ("family", "family_name_ko", "family_description", "scenario", "name_ko", "description",
                                  "evidence", "camouflage_level", "shop_type", "how_it_appears", "closest_holdout",
                                  "difference_from_holdout")}
    msg = "<시나리오>\n" + json.dumps(shown, ensure_ascii=False, indent=1) + "\n</시나리오>\n\n"
    err = "\n".join("- " + e for e in (errors or []))[:6000]
    if previous is None:
        if errors:  # 이전 응답에 쓸 만한 본문이 없었다(잘림·코드 블록 없음)
            return msg + "<이전_응답_문제>\n" + err + "\n</이전_응답_문제>\n\n이 시나리오의 생성기 본문(CAMOUFLAGE_NOTE 와 inject)을 쓰십시오."
        return msg + "이 시나리오의 생성기 본문(CAMOUFLAGE_NOTE 와 inject)을 쓰십시오."
    return (msg + "<이전_본문>\n```python\n" + previous.strip() + "\n```\n</이전_본문>\n\n"
            + "<자가_점검_결과>\n" + err + "\n</자가_점검_결과>\n\n"
            + "이전 본문이 정적 검사 또는 자가 점검(장부 규칙·결제 수·라벨 형식·결정성)을 통과하지 못했습니다. "
              "시나리오의 수법은 그대로 두고 오류를 고친 본문 전체를 다시 쓰십시오.")


# ── 공통 ──────────────────────────────────────────────


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _usage_dict(msg: Any) -> dict:
    u = getattr(msg, "usage", None)
    d = {k: int(getattr(u, k, 0) or 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                                 "cache_read_input_tokens")}
    d["cost_usd"] = round(llm_client.cost_usd(getattr(msg, "model", None) or MODEL, u), 6)
    return d


def _add_usage(acc: dict, d: dict) -> None:
    for k, v in d.items():
        acc[k] = round(acc.get(k, 0) + v, 6) if k == "cost_usd" else acc.get(k, 0) + v


def _served(msg: Any) -> str:
    return getattr(msg, "model", None) or MODEL


def _attempts(msg: Any) -> list:
    """서버측 폴백의 시도별 모델(usage.iterations) — 폴백 원인을 나중에 확인할 수 있게 남긴다(토큰만, 내용 없음)."""
    its = getattr(getattr(msg, "usage", None), "iterations", None) or []
    out = [{"type": getattr(it, "type", None), "model": getattr(it, "model", None),
            "output_tokens": int(getattr(it, "output_tokens", 0) or 0)} for it in its]
    sd = getattr(msg, "stop_details", None)
    if sd is not None:
        out.append({"stop_details_category": getattr(sd, "category", None)})
    return out


def extract_code(text: str) -> Optional[str]:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S)
    if blocks:
        return max(blocks, key=len)
    return None


def _ident(s: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", (s or "").strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s or not s[0].isalpha():
        s = "x_" + s
    return s[:48]


# ── (a) 분류 체계 ──────────────────────────────────────


def build_taxonomy(client: Any, force: bool = False) -> dict:
    if TAXONOMY_JSON.exists() and not force:
        doc = json.loads(TAXONOMY_JSON.read_text(encoding="utf-8"))
        if doc["counts"]["scenarios"] < MIN_SCENARIOS and "supplement" not in doc:
            doc = supplement_taxonomy(client, doc)
        return doc
    doc = _first_taxonomy(client)
    if doc["counts"]["scenarios"] < MIN_SCENARIOS:
        doc = supplement_taxonomy(client, doc)
    return doc


def supplement_taxonomy(client: Any, doc: dict) -> dict:
    """첫 응답의 시나리오가 목표보다 적으면 같은 지시 + 이미 받은 목록을 주고 모자란 수만큼 한 번 더 받는다."""
    version = int(doc.get("prompt_version", 1))
    appendix, holdouts = appendix_a(), holdouts_for(version)
    need = TARGET_SCENARIOS - doc["counts"]["scenarios"]
    user = supplement_user(taxonomy_user(appendix, holdouts, version), doc["families"], need)
    t0 = time.time()
    msg = llm_client.call(
        "redteam_gen:taxonomy_supplement", client=client, stream=True,
        model=MODEL, max_tokens=TAXONOMY_MAX_TOKENS,
        system=TAXONOMY_SYSTEM,
        messages=[{"role": "user", "content": user}],
        output_format=Supplement,
        output_config={"effort": EFFORT},
        betas=BETAS, fallbacks=FALLBACKS,
    )
    if msg.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError("보충 응답이 끝나지 않았습니다: stop_reason=%s" % msg.stop_reason)
    parsed = getattr(msg, "parsed_output", None)
    sup = parsed if isinstance(parsed, Supplement) else Supplement.model_validate_json(llm_client.text_of(msg))
    holdout_names = set(holdouts)
    fam_by_id = {f["family"]: f for f in doc["families"]}
    seen = {sc["scenario"] for f in doc["families"] for sc in f["scenarios"]}
    added, dropped = [], []
    for sc in sup.scenarios:
        sid, fid = _ident(sc.scenario), _ident(sc.family)
        if fid not in fam_by_id:
            dropped.append({"scenario": sc.scenario, "family": sc.family, "reason": "없는 계열"})
            continue
        if sid in holdout_names or sid in seen:
            dropped.append({"scenario": sc.scenario, "reason": "평가 전용 수법 이름과 같음" if sid in holdout_names else "중복"})
            continue
        seen.add(sid)
        row = sc.model_dump()
        row.pop("family", None)
        row["scenario"] = sid
        row["added_by"] = "supplement"
        fam_by_id[fid]["scenarios"].append(row)
        added.append(fid + "__" + sid)
    doc["supplement"] = {
        "reason": "첫 응답의 시나리오 %d개가 목표(약 %d개)보다 적어 보충 요청 1회" % (doc["counts"]["scenarios"], TARGET_SCENARIOS),
        "requested": need, "received": len(sup.scenarios), "added": added, "dropped": dropped,
        "model": MODEL, "served_model": _served(msg), "stop_reason": msg.stop_reason,
        "elapsed_s": round(time.time() - t0, 1), "usage": _usage_dict(msg),
        "prompt_sha256": LP.sha256_text(user), "generated_at": _now(),
    }
    doc["counts"] = {"families": len(doc["families"]), "scenarios": sum(len(f["scenarios"]) for f in doc["families"]),
                     "first_response": doc["counts"].get("first_response", doc["counts"]["scenarios"])}
    TAXONOMY_JSON.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return doc


def _first_taxonomy(client: Any) -> dict:
    appendix, holdouts = appendix_a(), holdouts_for(PROMPT_VERSION)
    user = taxonomy_user(appendix, holdouts, PROMPT_VERSION)
    t0 = time.time()
    msg = llm_client.call(
        "redteam_gen:taxonomy", client=client, stream=True,
        model=MODEL, max_tokens=TAXONOMY_MAX_TOKENS,
        system=TAXONOMY_SYSTEM,
        messages=[{"role": "user", "content": user}],
        output_format=Taxonomy,
        output_config={"effort": EFFORT},
        betas=BETAS, fallbacks=FALLBACKS,
    )
    if msg.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError("분류 체계 응답이 끝나지 않았습니다: stop_reason=%s" % msg.stop_reason)
    parsed = getattr(msg, "parsed_output", None)
    tax = parsed if isinstance(parsed, Taxonomy) else Taxonomy.model_validate_json(llm_client.text_of(msg))
    holdout_names = set(holdouts)
    seen, dropped, renamed = set(), [], []
    families = []
    for fam in tax.families:
        fid = _ident(fam.family)
        scen_rows = []
        for sc in fam.scenarios:
            sid = _ident(sc.scenario)
            if sid != sc.scenario:
                renamed.append({"from": sc.scenario, "to": sid})
            if sid in holdout_names or sid in seen:
                dropped.append({"scenario": sc.scenario, "reason": "평가 전용 수법 이름과 같음" if sid in holdout_names else "중복"})
                continue
            seen.add(sid)
            row = sc.model_dump()
            row["scenario"] = sid
            scen_rows.append(row)
        families.append({"family": fid, "name_ko": fam.name_ko, "description": fam.description, "scenarios": scen_rows})
    doc = {
        "generated_at": _now(),
        "label": LABEL,
        "prompt_version": PROMPT_VERSION,
        "model": MODEL, "served_model": _served(msg), "effort": EFFORT, "fallbacks": FALLBACKS,
        "stop_reason": msg.stop_reason,
        "elapsed_s": round(time.time() - t0, 1),
        "usage": _usage_dict(msg),
        "attempts": _attempts(msg),
        "prompt_sha256": {"system": LP.sha256_text(TAXONOMY_SYSTEM), "user": LP.sha256_text(user)},
        "evidence_note": "근거(evidence)는 Claude 가 학습한 지식으로 쓴 한 줄이며 사람이 출처를 확인하지 않았다. evidence_strength 로 확신 정도를 스스로 표시했다.",
        "design_notes": tax.design_notes,
        "families": families,
        "dropped": dropped,
        "renamed": renamed,
        "counts": {"families": len(families), "scenarios": sum(len(f["scenarios"]) for f in families)},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    TAXONOMY_JSON.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return doc


def scenario_specs(tax: dict) -> List[dict]:
    specs = []
    for fam in tax["families"]:
        for sc in fam["scenarios"]:
            specs.append({**sc, "family": fam["family"], "family_name_ko": fam["name_ko"],
                          "family_description": fam["description"], "id": fam["family"] + "__" + sc["scenario"]})
    return specs


def interleave(specs: List[dict]) -> List[dict]:
    """계열을 번갈아 — --limit 이 한 계열에 몰리지 않게."""
    by_fam: Dict[str, List[dict]] = {}
    for s in specs:
        by_fam.setdefault(s["family"], []).append(s)
    out = []
    while any(by_fam.values()):
        for fam in list(by_fam):
            if by_fam[fam]:
                out.append(by_fam[fam].pop(0))
    return out


# ── (b) 생성기 ────────────────────────────────────────


def run_selfcheck(path: Path) -> dict:
    """격리 하위 프로세스(LP.sandbox_run — python -I -B, 최소 환경, 임시 작업 폴더, 60초, 쓸 수 있으면 네트워크 분리·nobody)로 --selfcheck."""
    try:
        proc = LP.sandbox_run([str(path), "--selfcheck", "--json"], timeout=SELFCHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"ok": False, "errors": ["자가 점검이 %d초 시간 제한을 넘음 (무한 루프나 지나치게 큰 반복)" % SELFCHECK_TIMEOUT_S],
                "runs": [], "warnings": []}
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    if lines:
        try:
            return json.loads(lines[-1])
        except ValueError:
            pass
    tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-10:])
    return {"ok": False, "errors": ["모듈 실행 오류 (exit %d):\n%s" % (proc.returncode, tail)], "runs": [], "warnings": []}


def generate_one(client: Any, spec: dict, system_blocks: list, stop: threading.Event) -> dict:
    sid = spec["id"]
    final = PATTERN_DIR / (sid + ".py")
    cand = PATTERN_DIR / ("_cand_" + sid + ".py")
    rec = {"id": sid, "family": spec["family"], "scenario": spec["scenario"], "name_ko": spec["name_ko"],
           "camouflage_level": spec["camouflage_level"], "shop_type": spec["shop_type"],
           "closest_holdout": spec["closest_holdout"], "status": "pending", "attempts": 0, "fix_requests": 0,
           "model": MODEL, "served_models": [], "usage": {}, "attempt_log": [], "run": os.environ.get("LLM_RUN_TAG")}
    previous, errors = None, None
    t0 = time.time()
    for attempt in range(1, MAX_FIX_REQUESTS + 2):
        if stop.is_set():
            rec["status"] = "skipped_budget" if rec["attempts"] == 0 else "failed_budget"
            break
        try:
            msg = llm_client.call(
                "redteam_gen:code:%s:attempt%d" % (sid, attempt), client=client, stream=True,
                model=MODEL, max_tokens=CODE_MAX_TOKENS,
                system=system_blocks,
                messages=[{"role": "user", "content": code_user(spec, previous, errors)}],
                output_config={"effort": EFFORT},
                betas=BETAS, fallbacks=FALLBACKS,
            )
        except llm_client.BudgetExceeded as exc:
            stop.set()
            rec["status"] = "skipped_budget" if rec["attempts"] == 0 else "failed_budget"
            rec["budget_note"] = str(exc)
            break
        except Exception as exc:  # 네트워크·API 오류 — 이 시나리오만 실패로 기록
            rec["attempt_log"].append({"attempt": attempt, "api_error": llm_client.redact("%s: %s" % (type(exc).__name__, exc))[:300]})
            rec["attempts"] = attempt
            rec["status"] = "api_error"
            if isinstance(exc, (llm_client.MissingAPIKey,)) or "authentication" in type(exc).__name__.lower():
                stop.set()
            break
        rec["attempts"] = attempt
        rec["fix_requests"] = attempt - 1
        u = _usage_dict(msg)
        _add_usage(rec["usage"], u)
        if _served(msg) not in rec["served_models"]:
            rec["served_models"].append(_served(msg))
        entry = {"attempt": attempt, "stop_reason": msg.stop_reason, "served_model": _served(msg), **u}
        body = extract_code(llm_client.text_of(msg)) if msg.stop_reason != "refusal" else None
        if msg.stop_reason == "refusal":
            errors = ["모델이 응답을 거절함(refusal)"]
        elif msg.stop_reason == "max_tokens":
            errors = ["응답이 max_tokens 에서 잘림 — 본문을 더 짧게 쓰십시오"]
            body = None
        elif body is None:
            errors = ["```python 코드 블록을 찾지 못함"]
        else:
            errors = ["정적 검사: " + e for e in LP.check_body(body)]
        if body is not None and not errors:
            code = LP.assemble({**spec, "model": _served(msg)}, body)
            cand.write_text(code, encoding="utf-8")
            r1 = run_selfcheck(cand)
            errors = list(r1.get("errors") or [])
            if r1.get("ok"):
                r2 = run_selfcheck(cand)  # 다른 프로세스(다른 해시 시드)에서도 같은 결과인가
                if not r2.get("ok") or r2.get("digest") != r1.get("digest"):
                    errors = ["프로세스를 바꿔 돌린 결과가 다름(비결정적) — set 순회 대신 sorted 를, 난수는 rng 만 쓰십시오"]
            entry["selfcheck_ok"] = not errors
            if not errors:
                cand.replace(final)
                rec.update({"status": "passed", "file": str(final.relative_to(ROOT)), "sha256": LP.sha256_text(code),
                            "body_sha256": LP.sha256_text(body), "selfcheck": _selfcheck_summary(r1),
                            "selfcheck_warnings": r1.get("warnings") or []})
                rec["attempt_log"].append(entry)
                break
            cand.unlink(missing_ok=True)
        entry["errors"] = [llm_client.redact(e)[:400] for e in errors[:8]]
        if body is not None:
            entry["body_sha256"] = LP.sha256_text(body)
        rec["attempt_log"].append(entry)
        previous = body if body is not None else previous
    if rec["status"] == "pending":
        rec["status"] = "failed"
        rec["final_errors"] = [llm_client.redact(e)[:400] for e in (errors or [])[:8]]
    rec["elapsed_s"] = round(time.time() - t0, 1)
    if rec["status"] != "passed" and cand.exists():
        cand.unlink()
    return rec


def _selfcheck_summary(r: dict) -> dict:
    runs = r.get("runs") or []
    base = [x for x in runs if x["intensity"] == 1.0]
    return {
        "runs": len(runs),
        "injected_per_month_intensity1": [x["injected"] for x in base],
        "shops": sorted({x["shops"] for x in runs}),
        "shop_types": sorted({t for x in runs for t in x["shop_types"]}),
        "households_intensity1": [x["households"] for x in base],
        "vacant_used_when_camouflage": [x["vacant_used"] for x in base if x["camouflage"]],
        "digest": r.get("digest"),
        "elapsed_s": r.get("elapsed_s"),
    }


def _verify_existing(spec: dict, prev: Optional[dict]) -> Optional[dict]:
    """이미 통과한 파일이 그대로면(sha256 같음) 다시 만들지 않는다 — 다시 점검만 한다."""
    final = PATTERN_DIR / (spec["id"] + ".py")
    if not prev or prev.get("status") != "passed" or not final.exists():
        return None
    code = final.read_text(encoding="utf-8")
    if LP.sha256_text(code) != prev.get("sha256"):
        return None
    r = run_selfcheck(final)
    if not r.get("ok"):
        return None
    return {**prev, "selfcheck": _selfcheck_summary(r), "reverified_at": _now()}


# ── (c) 결과 요약 ─────────────────────────────────────


# 원장 밖 호출 — 헬퍼(app/llm_client.py)를 만들기 전, 메인 세션이 키 확인으로 SDK 를 직접 부른 2회(주소는 https://api.anthropic.com 명시)
OUTSIDE_LEDGER = {
    "calls": 2,
    "detail": "헬퍼 도입 전 키 확인 2회 — models.list 1회(무료)와 claude-haiku-5-5 messages.create 1회(입력 32·출력 4토큰, 약 $0.000005). "
              "원장(usage_ledger.jsonl)에는 없다. 그 뒤의 모든 호출은 헬퍼를 거쳐 원장에 남았다.",
    "cost_usd_approx": 0.000005,
}


def taxonomy_fallback_note(tax: dict) -> dict:
    """분류 체계 첫 응답이 서버측 폴백 모델이 쓴 것인지와 그 근거(원장 비용 대 최종 시도 비용)."""
    served = tax.get("served_model")
    u = tax.get("usage") or {}
    final_only = round(llm_client.cost_usd(served or MODEL, {k: u.get(k, 0) for k in (
        "input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}), 6)
    return {
        "served_model": served, "requested_model": tax.get("model", MODEL),
        "fell_back": bool(served and served != tax.get("model", MODEL)),
        "cause": "서버측 폴백(fallbacks=default)은 요청 모델이 거절(stop_reason=refusal)할 때만 이어 받는다 — 첫 시도는 "
                 "claude-opus-5-5 가 거절했고 %s 가 분류 체계(시나리오·closest_holdout·difference_from_holdout 판단 포함)를 썼다. "
                 "이 호출은 iterations·stop_details 를 저장하기 전(dryrun-2)이라 거절 범주는 남아 있지 않다." % served,
        "evidence": {"ledger_cost_usd": u.get("cost_usd"), "final_attempt_only_cost_usd": final_only,
                     "note": "원장 비용이 최종 시도만의 비용보다 크다 — 거절된 첫 시도의 토큰이 함께 청구됐다는 뜻"},
        "attempts_recorded": tax.get("attempts"),
    }


def write_generation(tax: dict, records: Dict[str, dict], specs: List[dict], meta: dict,
                     keep: Optional[dict] = None) -> dict:
    """keep: 이전 generation.json — 주면 생성 시각·예산(그 실행의 상한)을 그대로 두고 refreshed_at 만 붙인다(API 호출 없음)."""
    version = int(tax.get("prompt_version", 1))
    holdouts = holdouts_for(version)
    ordered = [records.get(s["id"], {"id": s["id"], "family": s["family"], "scenario": s["scenario"],
                                     "name_ko": s["name_ko"], "camouflage_level": s["camouflage_level"],
                                     "status": "not_run"}) for s in specs]
    by_family: Dict[str, dict] = {}
    for r in ordered:
        f = by_family.setdefault(r["family"], {"total": 0, "passed": 0})
        f["total"] += 1
        f["passed"] += r["status"] == "passed"
    status_counts: Dict[str, int] = {}
    for r in ordered:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    gen_cost = round(sum((r.get("usage") or {}).get("cost_usd", 0) for r in ordered), 6)
    served_attempts: Dict[str, int] = {}
    for r in ordered:
        for a in r.get("attempt_log") or []:
            if a.get("served_model"):
                served_attempts[a["served_model"]] = served_attempts.get(a["served_model"], 0) + 1
    passed_by_model: Dict[str, int] = {}
    for r in ordered:
        if r["status"] == "passed":
            m = (r.get("attempt_log") or [{}])[-1].get("served_model", "?")
            passed_by_model[m] = passed_by_model.get(m, 0) + 1
    tax_cost = round((tax.get("usage") or {}).get("cost_usd", 0) + ((tax.get("supplement") or {}).get("usage") or {}).get("cost_usd", 0), 6)
    ledger = llm_client.ledger_summary()
    budget = (keep or {}).get("cost", {}).get("budget_usd") if keep else None
    doc = {
        "generated_at": (keep or {}).get("generated_at") or _now(),
        "label": LABEL,
        "script": "scripts/llm_redteam_gen.py",
        "scaffold": "scripts/llm_patterns.py (고정 틀·정적 검사·자가 점검)",
        "models": {"requested": {"taxonomy": MODEL, "codegen": MODEL}, "effort": EFFORT,
                   "thinking": "생략(Opus 5.5 기본 adaptive)", "fallbacks": {"betas": BETAS, "fallbacks": FALLBACKS},
                   "served": {"taxonomy": tax.get("served_model"),
                              "taxonomy_supplement": (tax.get("supplement") or {}).get("served_model"),
                              "codegen_attempts_by_model": served_attempts,
                              "passed_generators_by_final_model": passed_by_model},
                   "taxonomy_fallback": taxonomy_fallback_note(tax),
                   "note": "서버측 폴백(fallbacks=default)이 켜져 있어, 요청 모델(claude-opus-5-5)이 응답을 거절하면 같은 호출 안에서 "
                           "다른 모델이 이어 받는다. served 가 실제로 응답한 모델이며, 거절된 부분의 토큰도 비용에 포함된다(원장). "
                           "분류 체계 첫 응답(48개 중 첫 33개 시나리오와 closest_holdout 판단)은 서버측 폴백으로 claude-opus-4-8 이 썼다."},
        "blind_conditions": {
            "prompt_version": version,
            "given_to_model": [
                "docs/ai/평가_설계.md 부록 A 전문 (docs/ai/redteam_prompt.md 의 '레드팀 작성자용 인터페이스'와 같은 글: %s)"
                % ("동일 확인" if appendix_matches_redteam_prompt() else "다름 — 확인 필요"),
                ("평가 전용 수법 7종의 행동 명세 — 기존 3종의 한 줄 설명과 레드팀 R1 4종의 시각·금액·빈도·거리(예: 23:00~02:30, "
                 "6,000~9,000원, 주 2~4회, 동네 4칸 이상)까지 담은 설명(holdout_methods). 조건 1에는 '같은 계열(예: 가맹점 공모, 카드 대여)'이라는 예시도 있었다"
                 if version <= 1 else "평가 전용 수법 7종의 이름·계열만(행동 명세 없음)"),
                "(코드 단계) 고정 틀 소스(scripts/llm_patterns.py 의 HELPERS·FOOTER)와 시나리오 명세",
            ],
            "proximity_caveat": ("판 1: 생성기를 쓴 Claude 가 평가 전용 수법(특히 레드팀 R1)의 행동 명세를 보고 썼다 — 48개 중 37개가 R1 수법을 가장 가깝다고 "
                                 "스스로 적었다. 그래서 R1 평가는 '처음 보는 수법' 시험이 아니라 '설명을 보고 쓴 근처 분포'에 대한 시험이다. "
                                 "누수 점검: docs/ai/llm/train_eval.json 의 ablation_closest_holdout(결합 제외·무작위 대조)·proximity_check(자동 근접 점검)"
                                 if version <= 1 else "판 2: 평가 전용 수법은 이름·계열만 주었다. 근접 여부는 자동 근접 점검으로 다시 본다"),
            "not_given": ["app/fraud.py 의 FEATURES·detect·FRAUD_PATTERNS 구현(소스)", "docs/ai/metrics.json·redteam.json·external.json 등 평가 결과",
                          "발표 덱", "scripts/redteam_sim.py 코드"],
            "enforced_in_code": "정적 검사(1차 방어, scripts/llm_patterns.check_body): 허용 모듈만 import, 모듈마다 허용한 속성만(typing.sys 같은 우회 차단), "
                                "모듈 이름은 속성 접근으로만, app.fraud 는 KST·BENIGN_EDGE·FRAUD_PATTERNS·Payment·Simulation·simulated_merchants 만, "
                                "open·eval·exec·getattr 등 금지 이름, 밑줄·프레임·코드 객체 속성 금지. 실행(2차 방어): 자가 점검과 학습 단계 모두 "
                                "격리 하위 프로세스에서만 생성기를 실행한다(sandbox). 학습 단계는 그 프로세스가 돌려준 주입 결제를 부모가 장부 규칙으로 "
                                "다시 검사한다. 정적 검사는 완전한 샌드박스가 아니며, 보장은 아래 sandbox 의 범위까지다. 자가 점검은 탐지기를 부르지 않는다.",
            "sandbox": LP.sandbox_summary(),
            "prompt_sha256": {"taxonomy_system": LP.sha256_text(TAXONOMY_SYSTEM),
                              "code_system": LP.sha256_text(code_system(appendix_a(), holdouts))},
        },
        "holdout_methods": holdouts,
        "holdout_policy": "평가 전용 수법과 같은 수법은 만들지 말라고 지시(비슷한 계열은 허용, 결제 행동이 분명히 달라야 함). "
                          "시나리오마다 Claude 가 스스로 적은 closest_holdout·difference_from_holdout 을 taxonomy 에 기록. "
                          "이름이 같은 시나리오는 버림(taxonomy.dropped).",
        "selfcheck": {"timeout_s": SELFCHECK_TIMEOUT_S, "interpreter": "python -I (최소 환경 변수, 임시 작업 폴더)",
                      "runs": "seed 1~3 × camouflage {False, True} (intensity 1.0) + seed1 intensity 0.5 + seed2 camouflage intensity 2.0, "
                              "같은 시드 재실행 비교 + 프로세스 두 번 digest 비교",
                      "checks": "장부 규칙(1,000~9,000원·가구 월 한도·가맹점 목록·창 안 시각·BENIGN_EDGE 불가침·정상 결제 불변), "
                                "결제 수(intensity 1.0 에서 %d~%d건, 가맹점 1~%d곳), 라벨 형식(PATTERN=family__scenario, truth=주입 가맹점, "
                                "fraud_txs=주입 결제 전부, tx rt-<seed>-<n>), 결정성" % (LP.MIN_INJECTED, LP.MAX_INJECTED, LP.MAX_SHOPS),
                      "max_fix_requests": MAX_FIX_REQUESTS},
        "taxonomy": {k: tax[k] for k in ("generated_at", "model", "served_model", "effort", "stop_reason", "usage",
                                         "design_notes", "families", "dropped", "renamed", "counts", "evidence_note",
                                         "supplement") if k in tax},
        "scenarios": ordered,
        "summary": {"total": len(ordered), "passed": status_counts.get("passed", 0), "status_counts": status_counts,
                    "by_family": by_family,
                    "fix_requests_of_passed": {str(n): sum(1 for r in ordered if r["status"] == "passed" and r.get("fix_requests") == n)
                                               for n in range(MAX_FIX_REQUESTS + 1)}},
        "cost": {"budget_usd": budget if budget is not None else llm_client.budget_usd(), "taxonomy_usd": tax_cost,
                 "codegen_usd": gen_cost, "ledger_total_usd": ledger["total_cost_usd"], "ledger_calls": ledger["calls"],
                 "basis": "원장 기준(보수적 추정, 캐시 읽기 0.1배 적용) — 팀 규칙 단가표로 계산한 값이며 청구서 금액이 아니다. "
                          "서버측 폴백 호출은 시도별(iterations) 모델 단가로 합산했다(초기 2행은 iterations 미저장 — 기록값이 최종 시도만의 값보다 크다)",
                 "ledger_by_purpose": ledger["by_purpose"], "ledger_tokens_basis": ledger.get("basis"),
                 "outside_ledger": OUTSIDE_LEDGER, "ledger": "docs/ai/llm/usage_ledger.jsonl"},
        "runs": meta.get("runs", []),
    }
    if keep:
        doc["refreshed_at"] = _now()
        doc["refresh_note"] = "scripts/llm_redteam_gen.py refresh — API 호출 없이 원장 요약·주석만 다시 계산(시나리오 기록·생성기 파일은 그대로)"
    GENERATION_JSON.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return doc


def _load_previous() -> dict:
    if GENERATION_JSON.exists():
        try:
            return json.loads(GENERATION_JSON.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def cmd_run(args) -> int:
    os.environ.setdefault("LLM_RUN_TAG", "gen-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    client = llm_client.get_client(max_retries=4, timeout=900.0)
    print("키:", llm_client.key_source(), "| 주소:", llm_client.base_url(), "| 예산 $%.2f, 원장 누적 $%.4f"
          % (llm_client.budget_usd(), llm_client.ledger_total()))
    try:
        tax = build_taxonomy(client, force=args.force_taxonomy)
    except llm_client.BudgetExceeded as exc:
        print("예산 상한으로 분류 체계 단계에서 멈춤:", exc)
        return 2
    print("분류 체계: 계열 %d · 시나리오 %d (taxonomy.json)" % (tax["counts"]["families"], tax["counts"]["scenarios"]))
    specs = interleave(scenario_specs(tax))
    prev = _load_previous()
    records: Dict[str, dict] = {r["id"]: r for r in prev.get("scenarios", []) if r.get("status") not in (None, "not_run")}
    meta = {"runs": list(prev.get("runs", []))}
    run_meta = {"run": os.environ["LLM_RUN_TAG"], "started_at": _now(), "limit": args.limit, "workers": args.workers,
                "budget_usd": llm_client.budget_usd(), "ledger_before_usd": llm_client.ledger_total()}
    todo = specs[:args.limit] if args.limit else specs
    if args.only:
        wanted = set(args.only.split(","))
        todo = [s for s in specs if s["id"] in wanted]
    PATTERN_DIR.mkdir(parents=True, exist_ok=True)
    jobs = []
    for s in todo:
        kept = _verify_existing(s, records.get(s["id"]))
        if kept is not None:
            records[s["id"]] = kept
            print("  유지(이미 통과·재점검 통과):", s["id"])
            continue
        jobs.append(s)
    system_blocks = [{"type": "text", "text": code_system(appendix_a(), holdouts_for(int(tax.get("prompt_version", 1)))),
                      "cache_control": {"type": "ephemeral"}}]
    stop = threading.Event()
    lock = threading.Lock()
    print("생성 대상 %d개, 동시 %d" % (len(jobs), args.workers))
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(generate_one, client, s, system_blocks, stop): s for s in jobs}
        for fut in as_completed(futs):
            s = futs[fut]
            try:
                rec = fut.result()
            except Exception as exc:
                rec = {"id": s["id"], "family": s["family"], "scenario": s["scenario"], "name_ko": s["name_ko"],
                       "camouflage_level": s["camouflage_level"], "status": "harness_error",
                       "error": llm_client.redact("%s: %s" % (type(exc).__name__, exc))[:300],
                       "trace": llm_client.redact(traceback.format_exc()[-600:])}
            with lock:
                records[s["id"]] = rec
                write_generation(tax, records, specs, meta)
                print("  %-60s %-14s 시도 %s  $%.4f  (원장 누적 $%.4f)"
                      % (rec["id"], rec["status"], rec.get("attempts", "-"), (rec.get("usage") or {}).get("cost_usd", 0),
                         llm_client.ledger_total()))
    run_meta.update({"finished_at": _now(), "ledger_after_usd": llm_client.ledger_total(),
                     "budget_stop": stop.is_set()})
    meta["runs"].append(run_meta)
    doc = write_generation(tax, records, specs, meta)
    print_summary(doc)
    return 0


def print_summary(doc: dict) -> None:
    s = doc["summary"]
    print("\n통과 %d / 전체 %d   상태 %s" % (s["passed"], s["total"], s["status_counts"]))
    for fam, v in s["by_family"].items():
        print("  %-36s %d / %d" % (fam, v["passed"], v["total"]))
    c = doc["cost"]
    print("비용: 분류 체계 $%s · 코드 $%.4f · 원장 합계 $%.4f (%d회) / 예산 $%.2f"
          % (c["taxonomy_usd"], c["codegen_usd"], c["ledger_total_usd"], c["ledger_calls"], c["budget_usd"]))


def cmd_ping(args) -> int:
    client = llm_client.get_client(max_retries=2, timeout=120.0)
    print("키:", llm_client.key_source(), "| 주소:", llm_client.base_url())
    msg = llm_client.call("redteam_gen:ping", client=client, model=MODEL, max_tokens=512,
                          messages=[{"role": "user", "content": "한 단어로만 답하세요: 준비됐나요?"}],
                          output_config={"effort": "low"}, betas=BETAS, fallbacks=FALLBACKS)
    print("응답:", llm_client.text_of(msg)[:40], "| stop:", msg.stop_reason, "| 모델:", _served(msg),
          "| 비용 $%.5f" % _usage_dict(msg)["cost_usd"])
    return 0


def cmd_refresh(args) -> int:
    """API 호출 없이 generation.json 의 원장 요약·주석(폴백 원인·원장 밖 호출·격리 범위·근접성 단서)만 다시 쓴다."""
    if not GENERATION_JSON.exists() or not TAXONOMY_JSON.exists():
        print("generation.json · taxonomy.json 이 없습니다")
        return 1
    tax = json.loads(TAXONOMY_JSON.read_text(encoding="utf-8"))
    prev = _load_previous()
    specs = interleave(scenario_specs(tax))
    records = {r["id"]: r for r in prev.get("scenarios", []) if r.get("status") not in (None, "not_run")}
    doc = write_generation(tax, records, specs, {"runs": list(prev.get("runs", []))}, keep=prev)
    print_summary(doc)
    return 0


def cmd_summary(args) -> int:
    if not GENERATION_JSON.exists():
        print("generation.json 이 없습니다")
        return 1
    print_summary(json.loads(GENERATION_JSON.read_text(encoding="utf-8")))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping", help="연결 확인 (아주 작은 호출 1회)")
    r = sub.add_parser("run", help="분류 체계(없으면) + 생성기")
    r.add_argument("--limit", type=int, default=0, help="앞에서 N개 시나리오만 (dry-run)")
    r.add_argument("--only", default="", help="쉼표로 구분한 시나리오 id 만")
    r.add_argument("--workers", type=int, default=6)
    r.add_argument("--force-taxonomy", action="store_true", help="분류 체계를 다시 받는다(비용 발생)")
    sub.add_parser("summary")
    sub.add_parser("refresh", help="API 호출 없이 generation.json 의 원장 요약·주석만 다시 계산")
    args = ap.parse_args(argv)
    return {"ping": cmd_ping, "run": cmd_run, "summary": cmd_summary, "refresh": cmd_refresh}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
