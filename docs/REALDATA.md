# 실데이터 전환 — 부정사용 탐지 입력을 합성 거래에서 실제 결제로

부정사용 탐지(`app/fraud.py`)는 지금 **가상 가맹점 120곳의 한 달치 모의 거래**로 시연합니다. 성능 수치도 우리가 직접 부정 패턴을 심은 합성 데이터 기준이라 실제 성능이 아닙니다. 이 문서는 실제 결제 내역(대구로 등)이 들어왔을 때 **코드 수정 없이 파일과 매핑만 바꿔** 같은 탐지기에 넣는 경로를 설명합니다. 구현은 `app/realdata.py`.

## 1. 데이터 받기 — DIP 빅데이터활용센터

- 대상: 대구로(대구 지역 배달·결제 플랫폼) 거래 데이터 중 아동급식카드 결제분. `CHILD_GBN`(아동 구분) 컬럼이 있는 것으로 안내받았습니다.
- 절차: 대구디지털혁신진흥원(DIP) 빅데이터활용센터에 이용 신청 → 센터 내 분석 환경에서 작업 → 결과·정제 데이터 **반출 승인**. 원본은 센터 밖으로 나오지 않는 것이 원칙이므로, 아래 정책은 반출 승인된 파일에도 그대로 적용합니다.
- 요청할 때 함께 확인할 것: 컬럼 목록과 각 컬럼의 뜻, 시각 컬럼의 형식(KST 여부, 초 단위 유무), 회원 식별 컬럼이 이미 가명(토큰)인지, `CHILD_GBN` 코드표(예: 1·2·3 = 아동 수인지, 구분 코드인지), 파일 인코딩(cp949가 흔함).

**파일을 아직 아무도 받지 못했습니다.** 따라서 `realdata.default_mapping()` 의 컬럼명(`승인번호`, `회원식별키`, `가맹점ID`, `승인금액`, `승인일시`, `CHILD_GBN` …)은 **추정값**입니다. 실제 헤더를 보고 매핑 파일에서 고치면 되고, 코드는 건드릴 필요가 없습니다.

## 2. 매핑 파일 채우기

`data/samples/real_payments.map.json` 을 복사해서 씁니다.

```json
{
 "columns": {
  "tx_id":     "승인번호",      // 선택 — 없으면 행 번호로 만든다
  "subject":   "회원식별키",    // 필수 — 카드 토큰·회원 ID. 가명화 원본
  "shop_id":   "가맹점ID",      // 필수
  "shop_name": "가맹점명",      // 선택
  "shop_type": "업종명",        // 선택 — 없으면 "기타". 업종 안에서 z-점수를 내므로 있으면 좋다
  "gungu":     "구군",          // 선택
  "amount":    "승인금액",      // 필수 — 원 단위. "9,000원" 도 읽는다
  "paid_at":   "승인일시",      // 필수 — 아래 형식
  "child_gbn": "CHILD_GBN"      // 선택 — 있으면 아동 수 기준 특징을 켠다
 },
 "child_gbn_values": {"1": 1, "2": 2, "3": 3},   // 원본 코드 → 아동 수 버킷(1·2·3). 없는 코드는 '모름'
 "shop_id_prefix": "real:",                      // 모의 가맹점(SIM-)·공공데이터 가맹점과 섞이지 않게
 "timezone": "Asia/Seoul"                        // 시간대 없는 시각을 해석할 때
}
```

(JSON에는 주석을 쓸 수 없습니다. 위 `//` 는 설명입니다.)

읽을 수 있는 시각 형식: ISO 8601(`2026-06-01T07:09:41+09:00`, `…Z`), `YYYY-MM-DD HH:MM:SS`, `YYYYMMDDHHMMSS`, epoch 초·밀리초. 시간대가 없으면 `timezone` 으로 봅니다. 날짜만 있는 값(`20260601`)은 시간대 특징을 못 쓰므로 버립니다.

버리는 행과 사유(`report["dropped"]`): `subject`(빈 식별자) · `shop`(빈 가맹점) · `amount`(빈 값·0 이하·숫자 아님) · `time`(형식 불명) · `duplicate_tx`(승인번호 중복). 매핑에 적힌 컬럼이 파일 헤더에 없으면 **어느 컬럼인지 이름을 들어** `ValueError` 로 멈춥니다.

입력 파일: CSV(utf-8-sig 먼저 시도하고 안 되면 cp949) 또는 JSON 객체 배열(`{"records": [...]}` 도 됨).

## 3. 개인정보 정책 (핵심)

1. **매핑에 없는 컬럼은 읽지 않습니다.** CSV 파서가 만든 행에서 매핑된 컬럼만 뽑고 행은 즉시 버립니다. 이름·전화번호·주소 컬럼이 파일에 있어도 메모리에 남지 않습니다.
2. **subject 는 가명으로만 존재합니다.** `HMAC-SHA256(가명 키, subject)` 의 앞 160비트를 `0x…` 주소꼴로 바꿔 씁니다. 탐지기·보고서·화면·JSON 출력·예외 메시지 어디에도 원본이 없습니다(`tests/test_realdata.py::test_no_raw_subject_leaves_the_loader`).
3. **가명 키**는 `pseudonym_key` 인자 → 환경변수 `REAL_PSEUDONYM_KEY`(32자리 이상 hex 또는 문자열) → 실행마다 새 난수 순으로 정합니다. 난수 키면 실행 간 가명이 이어지지 않으며 보고서에 `pseudonym_key_source: "random"` 으로 표시됩니다. 키는 저장하지 않습니다.
4. **판정 대상은 가맹점**입니다. 수급자(가명)를 부정수급자로 표시하는 출력은 없습니다. 아동 수(`child_gbn`)는 "한 자리에서 아동 수보다 많이 결제됐는가"를 세는 데만 쓰고, 가명별로 남는 것은 1·2·3 버킷뿐입니다.
5. 평가 결과 JSON은 기본으로 **집계만** 담습니다. 가맹점 이름·ID는 `--names` 를 줄 때만 넣습니다.

## 4. 실행

```bash
# 샘플(합성)로 경로 확인
.venv/bin/python scripts/eval_fraud.py --real data/samples/real_payments.sample.csv --map data/samples/real_payments.map.json

# 반출본으로
REAL_PSEUDONYM_KEY=$(openssl rand -hex 32) \
.venv/bin/python scripts/eval_fraud.py --real /경로/대구로_아동급식.csv --map /경로/mapping.json --out docs/fraud_real.json [--names]

# 합성 평가(docs/ai/AI_평가.md)와 같은 정의의 가맹점-월 지표 — 라벨 없으면 검토 부담만, 담당자 확인 결과가 있으면 --labels 로 ROC·PR AUC·혼동행렬
.venv/bin/python scripts/eval_real_metrics.py --real /경로/대구로_아동급식.csv --map /경로/mapping.json [--labels 확인결과.csv] --out docs/ai/real_metrics.json
```

`eval_real_metrics.py` 는 결제를 달력월(한국 시간)로 나눠 가맹점-월 단위로 판정하고, 점수 (a)(b)(c)·운영점(정지 권고 · 확인 필요 이상 · 참고 이상 · IF 상위 10%)은 `scripts/eval_metrics.py` 의 정의를 그대로 씁니다. 라벨 파일은 `shop_id,label[,month]`(label 1 = 부정 확인, 0 = 정상 확인, month = `YYYY-MM`)이고, 확인은 탐지기가 올린 가맹점 위주로 이루어지므로(확인 편향) 놓친 부정이 보이지 않는다는 주의가 결과 JSON 에 함께 적힙니다. 결과에는 가맹점 ID 없이 집계만 남습니다.

출력: 등급별 가맹점 수(정지 권고 · 확인 필요 · 참고 · 정상), 판정 대상·데이터 부족 가맹점 수, 자주 나온 이유. 1회 한도·월 지원액은 `app/config.py` 설정값(`.env` 의 `PROGRAM_MAX_PER_PAYMENT`, `PROGRAM_MONTHLY_AMOUNT`)을 쓰므로 실제 사업 단가에 맞춰 바꿔야 한도 특징이 뜻을 가집니다. 탐지 창의 끝은 파일의 마지막 결제 시각입니다(월말 특징 기준).

> **실데이터에는 정답이 없으므로 이 결과는 탐지율이 아니라 검토 대기열 규모다.** 합성 평가의 "120/120" 같은 숫자와 비교하지 마세요. 실데이터에서 볼 것은 (1) 정상 행동 분포가 우리 가정(추가 결제 10%, 디저트 4% 등)과 얼마나 다른가, (2) 한 달에 사람이 봐야 하는 가맹점이 몇 곳인가, (3) 이유가 업종 편향(24시 편의점의 심야 결제 등)을 보이는가입니다.

인자 없이 실행하면(`scripts/eval_fraud.py [시드 수]`) 이전과 똑같이 합성 시드 평가를 돌리고 `docs/fraud_eval.json` 을 씁니다.

## 5. 시연 화면 전환

서버는 `.env` 의 아래 환경변수를 읽어(`app/config.py` → `World`) "지난 30일 결제 분석"을 모의 한 달치 대신 실데이터로 돌립니다.

```
REAL_PAYMENTS_CSV=/경로/대구로_아동급식.csv
REAL_PAYMENTS_MAP=/경로/mapping.json      # 없으면 default_mapping() 추정값
REAL_PSEUDONYM_KEY=…                      # 없으면 서버 기동마다 난수
```

동작(`tests/test_rpc_paths.py::test_real_payments_replace_simulation`):

- `REAL_PAYMENTS_CSV` 가 있으면 `World.monitor_simulate` 는 `realdata.load_payments` 로 파일을 한 번 읽고 모의 거래를 만들지 않고 이 데이터셋의 `payments`·`children`·`merchants` 를 씁니다. 시연 중 발생한 실제 온체인 결제는 지금처럼 함께 분석합니다.
- 실데이터에는 심어 둔 정답이 없으므로 **"정답 확인" 패널은 숨기고** `answer_key`·`evaluation` 은 넣지 않습니다.
- 가맹점 목록에서 실데이터 가맹점은 `real: True` 로 구분해 **"실데이터"** 로 표시합니다(모의 가맹점의 "[모의]" 표시와 대응). 정지 권고가 뜨더라도 화면 문구는 "권고"이며, 온체인 정지는 지금처럼 담당자가 누릅니다.
- 실데이터 가맹점은 `shop_id_prefix`(`real:`) 가 붙은 ID로 온체인 화이트리스트에 등록돼 공공데이터 가맹점·모의 가맹점과 섞이지 않습니다. 파일을 읽지 못하면 `DemoError("REAL_DATA")` 로 이유를 말합니다.

## 6. 파일

| 파일 | 내용 |
|---|---|
| `app/realdata.py` | 적재기 · 가명화 · 매핑 · 환경변수 연결 |
| `data/samples/real_payments.sample.csv` | DIP 추정 레이아웃의 **합성** 샘플 120행(지저분한 행 6개 포함). 실제 인물·업소 없음 |
| `data/samples/real_payments.map.json` | 샘플용 매핑 = 추정 기본값 |
| `scripts/eval_fraud.py --real` | 실데이터 실행 · 집계 JSON |
| `scripts/eval_real_metrics.py` | 합성 평가와 같은 정의의 가맹점-월 지표(검토 부담 · 라벨이 있으면 ROC/PR AUC · 혼동행렬) — `tests/test_ai_report.py` |
| `tests/test_realdata.py` | 버림 집계 · 원본 유출 없음 · 키별 가명 · cp949 · 탐지 연결 · 매핑 오류 메시지 |

## 알려진 한계

- 컬럼명·`CHILD_GBN` 코드표는 추정입니다. 반출본을 열어 보기 전까지 매핑이 맞다고 가정하지 않습니다.
- 회원 식별 컬럼이 이미 토큰이어도 그대로 쓰지 않고 한 번 더 HMAC 을 겁니다. 반대로 식별 컬럼이 없거나 결제마다 바뀌면 "같은 수급자의 재결제" 특징이 무의미해집니다 — 반출 요청 때 결제 간 연결이 되는 키인지 확인해야 합니다.
- 실데이터의 업종 분류가 공공데이터 가맹점 파일의 분류(일반음식점·편의점 등)와 다르면 업종 내 정규화 기준이 달라집니다. 필요하면 `shop_type` 값을 미리 정규화한 뒤 넣습니다.
- 한 달치 안에서 가맹점당 결제가 8건 미만이면 판정하지 않습니다(`fraud.MIN_TX`). 소규모 가맹점이 많은 실데이터에서는 "데이터 부족"이 많을 수 있습니다.
