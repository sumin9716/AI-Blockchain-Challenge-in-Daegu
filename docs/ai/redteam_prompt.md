[블라인드 레드팀 작성자 과제] 저장소 sumin9716/AI-Blockchain-Challenge-in-Daegu, 브랜치 claude/presentation-story-first 에서 시작합니다. 당신은 "대구 증명지갑"(아동급식카드를 블록체인 지갑·가명 주소로 운영하는 시연 시스템)의 AI 부정사용 탐지기를 시험할 **블라인드 레드팀 작성자**입니다. 탐지기가 무엇을 보는지 모른 채로, 현실에서 일어날 법한 **새로운** 부정 사용 수법을 모의 결제에 심는 코드를 씁니다. 한국어로 작업합니다.

## 절대 규칙 — 눈가림 (가장 중요)
다음은 **열지 마세요** (cat, head, sed, grep, Read, 에디터 모두 금지):
- app/fraud.py 전체 — `from app import fraud` 로 import 해 쓰는 것만 허용, 소스를 보지 말 것. `help()`·`inspect.getsource`·`dir()` 로 내부를 들여다보는 것도 금지.
- ARCHITECTURE.md, docs/fraud_eval.json, docs/exp_children.json, docs/ai/ 아래 모든 파일(부록 A 는 아래에 전문을 복사해 두었음), docs/presentation/ 아래 전부, docs/REALDATA.md, tests/ 아래 전부, scripts/eval_fraud.py, scripts/exp_children.py, app/realdata.py, app/ 아래 다른 파일.
- 저장소 전체 grep/find 로 본문을 훑는 것(위 파일 내용이 딸려 나옵니다). `git log -p`, `git grep` 도 금지.
허용되는 참고: README.md 의 제도 설명 부분, docs/business/출처.md 의 D-F07·D-F08 항목(`grep -n -A3 "D-F07\|D-F08" docs/business/출처.md` 처럼 해당 줄만), 아래 부록 A 전문, 정부 조사·언론 보도에 대한 당신의 일반 지식.
규칙을 어겼거나 우연히 봤다면 숨기지 말고 DECLARATION 에 사실대로 적으세요. 눈가림은 코드로 강제할 수 없고 당신의 선언으로 지켜집니다.

## 만들 것 — scripts/redteam_sim.py 한 파일 (다른 파일은 만들거나 고치지 않음)
1. 머리 상수:
   - AUTHOR = "블라인드 레드팀 — 별도 Claude 세션 (탐지기 작성자 아님)"
   - DECLARATION = "FEATURES·detect·ARCHITECTURE AI 절·덱 B15~B17 을 보지 않고 작성"  (사실일 때만 그대로; 아니면 사실대로 고쳐 적음)
   - CONSULTED_FILES = [실제로 연 파일·부분 목록, 문자열]
   - REPORT = """작성 보고 — 각 패턴을 고른 이유(현실 근거), 어려웠던 점, 눈가림 준수 여부, 기존 3종과 겹치지 않는다고 판단한 근거"""  (10줄 안팎)
2. REDTEAM_PATTERNS: dict  (이름 → 한 줄 설명) — **새 패턴 3~4종**. 설명에는 수법과 현실 근거 한 줄(출처가 있으면 D-F07/D-F08 같은 id, 또는 '언론 보도'·'정부 조사' 식으로). 부록 A.5 의 기존 3종과 **다른 행동**이어야 하며, 기존 수법의 시각·금액만 바꾼 것은 '변형'이라 새 패턴 수에 넣지 않습니다(만들었다면 REDTEAM_VARIANTS 로 따로 두고 truth 에는 변형 이름으로 등록). 수법은 장부 규칙 안에서 가능한 것만(현실에서도 컨트랙트가 막는 행동은 일어날 수 없음).
3. simulate_month_redteam(*, seed, max_per_payment, monthly_amount, window_end, n_households=160, camouflage=False, intensity=1.0) -> fraud.Simulation — 부록 A.3·A.4 대로.
   - 정상 한 달은 아래 `_normal_month` 로 받습니다. 탐지기 담당이 `simulate_month` 에 `inject_fraud=False` 인자를 지금 추가하는 중이라 당신의 체크아웃에는 **아직 없을 수 있습니다**. 그래서 이 도우미를 그대로 넣으세요(구버전에서도 같은 결과):
     ```python
     def _normal_month(**kw):
         try:
             return fraud.simulate_month(**kw, inject_fraud=False)
         except TypeError:  # 구버전: 심어진 부정 결제를 걷어 내면 inject_fraud=False 와 같은 정상 결제가 된다
             sim = fraud.simulate_month(**kw)
             pays = [p for p in sim.payments if p.tx not in sim.fraud_txs]
             truth = {s: ("vacant" if r in fraud.FRAUD_PATTERNS else r) for s, r in sim.truth.items()}
             return fraud.Simulation(pays, truth, sim.merchants, sim.children, {})
     ```
   - 패턴당 가맹점 1곳 이상, 한 달 합계 3~5곳. `truth[shop] = 패턴 이름`, `fraud_txs[tx] = 패턴 이름`, tx 는 f"rt-{seed}-{n}", source="simulated". 반환 전 payments 를 ts 로 정렬.
   - 장부 규칙(부록 A.1) 안에서만: 1,000 ≤ amount ≤ max_per_payment, 가명 주소의 한 달 누적(정상 결제 포함) ≤ 아동 수 × monthly_amount, 가맹점은 sim.merchants 안, 시각은 [start, start + 30일) 안(start = window_end 의 KST 자정 − 30일; `datetime.fromtimestamp(window_end, KST).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=30)`), BENIGN_EDGE 2곳("popular_lunch", "night_convenience" 가맹점)은 건드리지 않음.
   - intensity 는 주입 규모 배율(가구 수·건수에 곱하되 최소 1). camouflage=True 면 `_normal_month(camouflage=True)` 의 "vacant" 가맹점(손님 40가구가 이미 붙어 있음)을 패턴 자리로 쓰거나, 패턴 안에 정상처럼 보이는 결제를 섞습니다 — 어느 쪽인지 패턴 설명이나 REPORT 에 적으세요.
   - 난수는 `random.Random(seed * 1000 + 7)` 하나만 (정상 결제의 난수와 분리).
4. CLI `--selfcheck [--seeds 3] [--camouflage]`: 시드마다 위 규칙 위반(금액 범위·누적 한도 초과·가맹점 목록 밖·창 밖 시각·BENIGN_EDGE 침범·tx 중복·source)·truth/fraud_txs 정합(fraud_txs 의 모든 결제 가맹점이 truth 에 같은 패턴 이름으로 등록, truth 의 새 패턴 가맹점마다 결제 1건 이상)·패턴당 가맹점 1곳 이상·합계 3~5곳·기존 FRAUD_PATTERNS 이름 미사용을 검사하고, 위반이면 메시지와 함께 exit 1. 통과 시 패턴별 가맹점 수·결제 건수·금액 합계를 출력. **탐지기를 부르지 않습니다.**
5. Python 3.9 호환 문법(런타임 `X | Y` 타입 금지 — Optional/Union 사용). 외부 패키지 없이 표준 라이브러리 + `app.fraud` 만.
6. 실행 확인: 저장소 루트에서 `python3 scripts/redteam_sim.py --selfcheck --seeds 3` 와 `--camouflage` 를 붙인 것 둘 다 통과해야 합니다(.venv 가 있으면 `.venv/bin/python`, 없으면 시스템 python3 — app.fraud 의 모듈 수준 import 는 표준 라이브러리뿐입니다). 실패하면 고치세요. 한 시드의 주입 결제가 몇 건인지도 출력해 보세요(패턴 1곳당 대략 10~60건 정도가 자연스럽고, 수법에 따라 더 적어도 됩니다 — 수법이 원래 적게 남기는 것이면 적은 대로).

## 마무리
`scripts/redteam_sim.py` **하나만** 커밋하고(다른 변경 없음) 브랜치 `claude/redteam-blind-r1` 로 푸시합니다(이 세션의 outcome 브랜치). 커밋 메시지: "블라인드 레드팀 라운드 1 — 새 부정 패턴 N종 (scripts/redteam_sim.py)". 푸시가 안 되면 오류 메시지를 마지막 응답에 그대로 적으세요. 마지막 응답에는 DECLARATION, CONSULTED_FILES, 패턴 이름·설명, selfcheck 출력, 커밋 해시를 적습니다.

---
[부록 A 전문 — docs/ai/평가_설계.md 에서 떼어 온 레드팀 작성자용 인터페이스. 이 밖의 부분은 보지 않습니다]

## 부록 A. 레드팀 작성자용 인터페이스 요약

> 이 부록만 레드팀 작성자에게 전달합니다(별도 파일로 떼어 줄 것). 탐지기가 무엇을 보는지는 **적혀 있지 않으며**, 작성자는 `app/fraud.py` 를 열지 않습니다. 필요한 심벌은 `from app.fraud import Payment, Simulation, simulate_month, simulated_merchants, FRAUD_PATTERNS, BENIGN_EDGE, KST` 뿐입니다.

### A.1 제도와 장부 규칙 (현실의 제약 — 이 밖의 행동은 체인이 거부하므로 패턴에 넣을 수 없음)

- 수급 가구는 가명 주소(`0x…` 40자리 hex)로 식별됩니다. 가구마다 지원 대상 아동 수 `k ∈ {1, 2, 3}` 가 있고 한 달 지원금은 `k × monthly_amount`(시연 150,000원).
- 결제 1건은 `1,000원 이상, max_per_payment(시연 9,000원) 이하`. 가명 주소의 한 달 누적 결제는 지원금을 넘지 못합니다.
- 결제는 지정 가맹점(`merchants` 목록 120곳: 일반음식점 80 `SIM-R001~R080`, 편의점 40 `SIM-C001~C040`)에서만 가능합니다. 가맹점에는 `type`("일반음식점" | "편의점") 과 동네 `hood`(0~11)가 있습니다.
- 시각은 KST 기준이고, 한 달 창은 `[start, window_end)` — `start = window_end 의 KST 자정 − 30일`, 결제는 `window_close = start + 30일` 전이어야 합니다. 식사 시간대·심야 같은 시간 개념은 작성자가 상식대로 정합니다(탐지기가 무엇을 보는지는 알려 주지 않습니다).
- 공개된 현실 근거(정부 조사, `docs/business/출처.md` D-F07·D-F08): 심야(22~06시) 결제가 전체 금액의 4.4%, 부적정 업종 결제 0.6%(이 시뮬레이션에서는 허용 목록 때문에 불가), 충전금 전액을 허위 결제한 사례 55명 약 1.7억 원.

### A.2 `Payment` 구조

```python
@dataclass
class Payment:
    tx: str            # 고유 id — 레드팀은 f"rt-{seed}-{n}" 처럼 기존 "sim-…" 과 겹치지 않게
    beneficiary: str   # 가명 주소 (sim.children 의 키 중 하나)
    shop_id: str       # merchants 목록의 shop_id
    amount: int        # 원. 1,000 ≤ amount ≤ max_per_payment
    ts: int            # epoch 초 (KST 기준으로 만들 것: datetime(..., tzinfo=KST).timestamp())
    source: str        # 반드시 "simulated"
```

### A.3 정상 한 달 받기

```python
from app import fraud
sim = fraud.simulate_month(seed=seed, max_per_payment=9000, monthly_amount=150000, window_end=END,
                           n_households=160, camouflage=camouflage, intensity=intensity,
                           inject_fraud=False)   # ← 신규 인자(기본 True). False 면 기존 부정 3종을 심지 않는다
```

`inject_fraud=False` 는 탐지기 담당이 추가해 둘 인자입니다(기본값 True 로 기존 동작 불변). 반환 `Simulation`:

| 필드 | 형 | 뜻 |
|---|---|---|
| `payments` | `list[Payment]` | 시각순 정상 결제. `camouflage=True` 면 `truth` 의 부정 가맹점 자리(비어 있음)에도 손님 40가구가 배정되어 있음 |
| `truth` | `dict[shop_id, str]` | `inject_fraud=False` 면 `BENIGN_EDGE` 2곳(`"popular_lunch"`, `"night_convenience"` — **건드리지 말 것**)과, 아무 패턴도 심지 않은 빈자리 4곳(`"vacant"`: 음식점 3 · 편의점 1)이 들어 있음. 빈자리는 `camouflage=True` 일 때 손님 40가구가 붙어 있는 '손님 많은 가맹점'이라 패턴 자리로 써도 되고 안 써도 됨 |
| `merchants` | `list[dict]` | 120곳. 키 `shop_id`, `name`, `type`, `hood`, `simulated=True` |
| `children` | `dict[addr, int]` | 가명 주소 → 아동 수. **가구 목록이자 지원금 계산의 근거** |
| `fraud_txs` | `dict[tx, str]` | 비어 있음 — 레드팀이 자기 결제의 tx 를 채움 |

가구의 남은 잔액은 반환값에 없으므로 직접 계산합니다.

```python
from collections import defaultdict
spent = defaultdict(int)
for p in sim.payments:
    spent[p.beneficiary] += p.amount
balance = {addr: k * 150000 - spent[addr] for addr, k in sim.children.items()}
```

패턴을 심을 가맹점은 `truth` 에 없는 가맹점이나 `"vacant"` 자리에서 고릅니다. 위장(정상 손님 속에 숨기기)은 `camouflage=True` 로 만든 `sim` 의 `"vacant"` 가맹점(손님 40가구)을 쓰거나, `camouflage=False` 로 만들고 패턴 자체에 정상처럼 보이는 결제를 섞어 만듭니다. 어느 쪽인지 패턴 설명에 적습니다.

### A.4 돌려줄 것 — `simulate_month_redteam`

```python
REDTEAM_PATTERNS = {
    "pattern_a": "한 줄 설명 (수법이 무엇인지, 현실 근거가 있으면 출처)",
    # 3~4종
}

def simulate_month_redteam(*, seed: int, max_per_payment: int, monthly_amount: int, window_end: int,
                           n_households: int = 160, camouflage: bool = False, intensity: float = 1.0) -> fraud.Simulation:
    sim = fraud.simulate_month(..., inject_fraud=False)
    rng = random.Random(seed * 1000 + 7)      # 정상 결제의 난수와 분리
    payments = list(sim.payments); truth = dict(sim.truth); fraud_txs = {}
    # ... 패턴마다 가맹점을 고르고 Payment 를 추가, truth[shop] = 패턴 이름, fraud_txs[tx] = 패턴 이름
    payments.sort(key=lambda p: p.ts)
    return fraud.Simulation(payments, truth, sim.merchants, sim.children, fraud_txs)
```

규칙 요약: `truth` 에 **새 패턴 이름**으로 가맹점을 등록하고(기존 `FRAUD_PATTERNS` 이름 재사용 금지), `fraud_txs` 에 자기 결제를 전부 등록하며, `intensity` 는 주입 규모 배율(1.0 기본)로 존중합니다. `scripts/redteam_sim.py --selfcheck` 로 장부 규칙 위반·창 밖 시각·잔액 초과·`BENIGN_EDGE` 침범·tx 중복을 검사합니다. 머리에 `AUTHOR`·`DECLARATION`·참고 파일 목록을 적고 **먼저 커밋**합니다. 그 뒤의 일(탐지기 실행·지표)은 탐지기 담당이 합니다.

### A.5 기존에 심은 수법 3종 (겹치지 않게 — 수법 설명만, 탐지 방법 설명 아님)

| 이름 (`FRAUD_PATTERNS` 키) | 수법 |
|---|---|
| `card_cashing` | 카드깡 — 식사 시간이 아닌 때 여러 수급자가 몇 분 사이 한도 금액을 연달아 결제 |
| `split_payment` | 한도 쪼개기 — 같은 수급자가 몇 분 간격으로 한도 금액을 나눠 결제 (변형: 한도를 살짝 피한 8,000~8,900원) |
| `month_end_drain` | 월말 잔액 소진 — 월말에 남은 지원금을 한 곳에서 한꺼번에 결제 |

정상 주의 사례 2곳(`BENIGN_EDGE`): 학교 앞 인기 분식집(점심 결제가 평소의 3배) · 24시 편의점(심야 소액 결제가 많음). 레드팀 패턴은 위 3종과 **다른 행동**이어야 하며, 위 3종을 조금 바꾼 것(시각·금액만 다른 같은 수법)은 '변형'으로 표시해 따로 세고 새 패턴 수(3~4종)에는 넣지 않습니다.
