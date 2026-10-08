# 대구 증명지갑

**덜 보여주고, 더 받는다.** 복지를 신청할 때 서류 뭉치 대신 필요한 사실만 골라 증명하고, 통과한 지원금은 지정 가맹점에서만 쓸 수 있는 목적성 토큰으로 받는 신원 인프라입니다. 자격은 증명되지만, 누가 지원받는지는 드러나지 않습니다.

2026 AI Blockchain Challenge in Daegu · 공모주제 ⑤ 블록체인 기반 신뢰 인프라

---

## 실행하기

Python 3.9 이상만 있으면 됩니다(패키지 설치는 네트워크에 따라 수 분). Node, Docker, 블록체인 노드, 테스트 코인은 **필요 없습니다** — EVM이 서버 프로세스 안에서 함께 뜹니다.

**macOS · Linux**

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app
```

**Windows (PowerShell)**

```powershell
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m app
```

브라우저에서 **http://127.0.0.1:8700** 을 엽니다. 서버를 켤 때마다 컨트랙트를 새로 배포하고, 대구 서구 아동급식카드 가맹점 259곳을 온체인 화이트리스트에 등록합니다(약 3초). 8700 포트가 이미 쓰이고 있으면 서버가 한 줄로 알리고 종료합니다(`PORT=8701` 로 다시).

테스트: `.venv/bin/python -m pytest` (176개 — 표준 구현체 교차 검증 3개는 `pip install -r requirements-dev.txt` 후 함께 돌아가고, 외부 벤치마크 실데이터 1개는 `EXTDATA_DIR` 가 있을 때만 돕니다)

검증한 환경: macOS에서 Python 3.9 · 3.12 · 3.14 설치·테스트·서버 실행, 한국어 윈도우와 같은 EUC-KR 기본 인코딩에서 전체 테스트. 윈도우 실기기에서는 아직 확인하지 못했지만, `.github/workflows/tests.yml` 이 ubuntu · windows · macOS × Python 3.9 · 3.12(ubuntu 는 3.14 도)에서 같은 테스트를 돌려 전부 통과했고, `contracts/build/` 가 `.sol` 원본을 다시 컴파일한 결과와 일치하는지 검사합니다.

---

## 시연 순서

화면 위쪽의 8단계 표시가 순서를 안내합니다. 왼쪽은 시민 지갑, 가운데는 기관 세 곳, 오른쪽은 체인에 실제로 남은 기록입니다.

| # | 누르는 곳 | 보여줄 것 |
|---|---|---|
| 1 | 지갑 › **받을 수 있는 지원 찾기** | AI가 보호자의 상황 설명을 읽고 대구 복지서비스를 고른 뒤, 서비스마다 **보여줘야 할 최소한의 사실**을 정해 줍니다. |
| 2 | 서구청 › **자격 증명 발급** | 증명 원본은 지갑에만 들어갑니다. 오른쪽 트랜잭션 수가 **늘지 않습니다** — 발급은 체인에 아무것도 쓰지 않습니다. |
| 3 | 지갑 › **iM뱅크에 제시하고 지원금 받기** | 집행기관이 6가지를 차례로 확인합니다(온체인 2 · 오프체인 4). 집행기관이 받은 것은 **"대구광역시 거주 / 아동급식 지원 대상: 예"와, 지원금 계산·중복 방지에 필요한 아동 수·가명 번호뿐**입니다. 이름·소득·아이 정보는 해시로만 존재합니다. |
| 4 | 지갑 › **결제하기** | 실제 공공데이터 가맹점 단말에 **금액과 승인번호만** 뜹니다. "화이트리스트 밖" 업소를 고르면 컨트랙트가 결제를 거부합니다. |
| 5 | 서구청 › **가구 상황 변경 → 증명 폐기** | 체인에는 폐기 비트 하나만 켜집니다. 이름이나 개인정보는 기록되지 않습니다 — 상태 인덱스(`grantRef`)는 공개되므로 가명 수준의 연결은 가능하며, [ARCHITECTURE.md](ARCHITECTURE.md) "알려진 한계"에 적었습니다. |
| 6 | iM뱅크 › **같은 증명으로 다시 검증** | 5번째 확인(폐기 여부)에서 즉시 실패합니다. 이때 결제를 시도하면 컨트랙트가 `CredentialRevoked`로 거부합니다. |
| 7 | AI 부정사용 탐지 › **지난 30일 결제 분석** → **확인했음 → 온체인 정지** | AI가 모의 가맹점 120곳의 한 달치 결제를 분석해 이유와 함께 **정지를 권고**합니다. AI는 스스로 정지하지 않습니다. 담당자가 누르면 온체인에서 정지되고, 지갑에서 그 가맹점으로 결제하면 `MerchantNotAllowed`로 거부됩니다. 아래 "정답 확인"에서 심어 둔 패턴과 대조할 수 있습니다. |
| 8 | iM뱅크 › **사업 기간 종료 → 미사용 잔액 소각** | 로컬 EVM 의 시각을 종료일 뒤로 옮기고 `burnExpired` 로 남은 잔액을 소각(예산 반납)합니다. 지갑 잔액은 0원이 되고 오른쪽에 "소각(반납) N원"이 남으며, 이후 결제는 `ProgramEnded`로 거부됩니다. 가맹점 정산 대기액은 그대로입니다. 테스트넷에서는 시각을 옮길 수 없어 버튼이 비활성화되며, 종료일이 지난 뒤 누구나 같은 함수를 호출하면 됩니다. |

다른 시연 포인트: 증명 카드에서 체크를 더 켜고 제시하면 집행기관 화면에 **"필요 이상으로 받은 항목"** 경고가, 체크를 끄면 **요건 미충족**이 뜹니다. 서구청의 **증명 다시 발급**을 누른 뒤 다시 제시하면, 이전 증명은 자동 폐기되고 **추가 지급 없이** 남은 잔액만 새 증명에 연결됩니다.

**녹화 모드** — 화면 위 `녹화 모드` 버튼(또는 `http://127.0.0.1:8700/?present=1`)을 누르면 글씨가 커지고, 세 단이 각각 스크롤되며, 방금 실행한 동작의 결과가 나타난 카드에 테두리가 켜집니다. 아래 자막 막대에는 그 단계에서 말할 한 줄과 진행도가 표시되고, `다음 →` 버튼(→ 키 또는 Space)이 표준 순서를 대신 눌러 줍니다: 지원 찾기 → 증명 발급 → 제시·지급 → 결제 → 화이트리스트 밖 결제 시도 → 증명 폐기 → 재검증 → 폐기 후 결제 시도 → 30일 결제 분석 → 1순위 가맹점 온체인 정지 → 정지 가맹점 결제 시도 → 사업 종료·소각 (로컬 EVM 12단계 · 테스트넷은 마지막을 뺀 11단계). 설정은 브라우저에 저장되며 `처음부터 다시`로 진행도도 초기화됩니다.

---

## 무엇이 실제이고 무엇이 모의인가

| 구성 | 상태 | 설명 |
|---|---|---|
| 스마트컨트랙트 2종 | **실제 · Polygon Amoy 테스트넷 실배포** | `CredentialRegistry`(발급기관 신뢰 목록·폐기 비트맵), `PurposeVoucher`(목적성 토큰). 로컬 EVM에서 실제 트랜잭션으로 실행되며, 2026-10-01 Polygon Amoy 테스트넷(chain id 80002)에 배포해 시연 한 바퀴를 기록했습니다 — `CredentialRegistry` [`0xC2a1…6344`](https://amoy.polygonscan.com/address/0xC2a1c1Cb0875Bd75F7A9118CDe7e63B393A66344), `PurposeVoucher` [`0x9dc9…D1d2`](https://amoy.polygonscan.com/address/0x9dc9568c72F8295cD8D09710FF4d7470ad4aD1d2), 트랜잭션 15건·총 가스 24.9M ([docs/deck/testnet_evidence.md](docs/deck/testnet_evidence.md)). |
| SD-JWT 선택적 공개 | **실제** | IETF SD-JWT 형식을 직접 구현했습니다. ES256 서명, disclosure 해시, 가짜 해시, 보유자 키 바인딩(KB-JWT), 재사용 방지 nonce. 표준 공저자의 구현체(`sd-jwt` 0.10.4)와 **양방향 교차 검증**을 통과합니다. |
| 가맹점 화이트리스트 | **실데이터** | 공공데이터포털 「대구광역시_아동급식카드가맹점정보」 4,659곳. 대표자명·전화번호·사업자번호는 받자마자 버립니다. |
| 가스비 대납 결제 | **실제** | 수급자는 EIP-712 결제 의사에 서명만 하고, 집행기관이 제출합니다. 시민은 코인도 가스비도 모릅니다. |
| 사업 종료 소각 | **실제** | `burnExpired` 는 권한 검사 없이 누구나 호출할 수 있어 keeper 로 자동화됩니다. 소각액은 `expiredTotal` 에 합산돼 예산 반납액과 대조합니다. 로컬 EVM에서는 시각을 옮겨 시연하고, 테스트넷에서는 종료일이 지난 뒤 같은 함수를 호출합니다. |
| AI 복지 매칭 | **실제 (키 필요)** | Claude Opus 5 구조화 출력. 키가 없으면 규칙 기반으로 자동 전환되고 화면에 표시됩니다. |
| AI 부정사용 탐지 | **실제 모델 · 모의 거래 → 실데이터 전환 가능** | Isolation Forest + 규모 보정 초과 건수 + 아동 수 기준 결제 자리 분석. 실존 가맹점에 의심 딱지를 붙이지 않도록 **가상 가맹점 120곳과 한 달치 모의 거래**로 시연합니다. 시연 중 실제 온체인 결제도 함께 분석합니다. 성능 수치는 합성 데이터 기준이며 실제 성능이 아닙니다. <!-- ai-readme -->표준 지표(합성 데이터 기준, 가맹점-월): 위장 10%에서 운영 순서 ROC AUC 0.969 · PR AUC 0.773, 정상 가맹점 정지 권고는 조건마다 0건 · 블라인드 레드팀(패턴 설계자가 특징을 보지 않음 — 별도 AI 세션) 새 수법 4종 중 2종 검토 대기열(경계 사례 제외 시 3종 중 1종) · 외부 벤치마크(다른 도메인) creditcard ROC AUC 0.941 · PR AUC 0.031 — [docs/ai/AI_평가.md](docs/ai/AI_평가.md)<!-- /ai-readme -->. DIP 대구로 반출본이 오면 `.env` 의 `REAL_PAYMENTS_CSV`·`REAL_PAYMENTS_MAP` 만으로 실데이터로 바뀝니다([docs/REALDATA.md](docs/REALDATA.md)). |
| 체인 어댑터 | **구현 1개 · 프로필 3개** | `Chain`(EVM) 하나로 로컬 EVM · Polygon Amoy · 대구체인을 다룹니다. 대구체인은 EVM 호환을 가정하고 `DAEGUCHAIN_RPC_URL` · `DAEGUCHAIN_CHAIN_ID` 만 채우면 되도록 자리를 비워 두었습니다(API 확보 대기). D마일 게이트웨이는 모의 장부만 있고 시연 흐름에는 연결하지 않았습니다. [docs/ADAPTERS.md](docs/ADAPTERS.md) |
| 복지서비스 목록 | **샘플 → 실데이터 전환 가능** | 기본은 샘플(화면에 "샘플" 표시). 복지로 API 키를 넣고 `fetch_public_data.py welfare-api` 를 실행하면 대구 실제 서비스로 바뀝니다. |
| 주민 정보·발급 판단 | **모의** | 구청이 자격을 판정하는 과정은 시연용 고정값입니다. 실서비스에서는 사회보장정보시스템 판정 결과를 받아 발급합니다. |
| 지갑 키 보관 | **모의** | 시연을 위해 서버 메모리에 둡니다. 실서비스에서는 단말 보안영역(Secure Enclave/StrongBox)에 둡니다. |
| 마이데이터 연동 | **미구현** | 본인신용정보관리업 허가가 필요한 영역이라 이번 프로토타입 범위에서 제외했습니다. |
| 금액 | **시연용 설정값** | 월 150,000원, 1회 9,000원은 실제 지원 단가가 아닙니다. `.env` 에서 바꿀 수 있습니다. |

---

## 선택 설정

`cp .env.example .env` 후 필요한 값만 채웁니다. 비워 두어도 시연은 전부 동작합니다.

**AI 매칭을 Claude로** — `.env` 의 `DAEGU_ANTHROPIC_API_KEY` 를 채우고(예전 이름 `ANTHROPIC_API_KEY` 도 읽음) 서버를 다시 켭니다. 모든 Claude 호출은 `app/llm_client.py` 를 거쳐 사용량 원장(`docs/ai/llm/usage_ledger.jsonl`)에 남고, 누적 비용이 `LLM_BUDGET_USD`(기본 30달러)를 넘으려 하면 규칙 기반으로 돌아갑니다.

**공공데이터를 최신으로** — 공공데이터포털에서 아래 두 API를 활용신청합니다(둘 다 자동승인). `DATA_GO_KR_SERVICE_KEY` 에 Decoding 키를 넣고:

```bash
.venv/bin/python scripts/fetch_public_data.py welfare-api     # 복지로 지자체 복지서비스(대구)
.venv/bin/python scripts/fetch_public_data.py mealcard-api    # 급식카드 가맹점 최신본(휴·폐업 상태 포함)
```

키 없이 가맹점 파일데이터를 다시 받으려면 `fetch_public_data.py mealcard-file`.

**Polygon Amoy 테스트넷에 기록** — 테스트넷 전용 새 지갑에 파우셋에서 테스트 POL을 **1.2 POL 이상** 받고(배포 ≈ 16.4M gas — Amoy 실측값. 우선순위 수수료는 30 gwei 로 고정하므로 ≈ 0.49 POL, 시연 한 바퀴에 ≈ 0.2 POL 이 더 듭니다. 노드가 제안하는 수수료는 빈 블록에서도 30→95 gwei 로 널뛰어 그대로 쓰면 두 배 넘게 나갑니다), `.env` 에 `OPERATOR_PRIVATE_KEY` 를 넣은 뒤:

```bash
.venv/bin/python scripts/deploy_amoy.py     # 배포 + 서구청 등록 + 가맹점 259곳 등록
```

기본 RPC(`rpc-amoy.polygon.technology`)가 막힌 네트워크에서는 `RPC_URL` 에 다른 공개 Amoy 끝점(예: `https://polygon-amoy-bor-rpc.publicnode.com`)을 넣으면 됩니다. Polygon 은 PoA 체인이라 블록 헤더가 이더리움과 다른데, 연결 계층이 PoA 미들웨어를 자동으로 붙입니다.

`deployments/amoy.json`(주소·chain id·배포 블록·트랜잭션별 해시·가스)과 `deployments/amoy.issuer.json`(서구청 서명키 — 비밀, 저장소에 올라가지 않음)이 생깁니다. `.env` 에서 `CHAIN_MODE=rpc` 로 바꾸고 서버를 켜면 기존 배포에 붙어 모든 트랜잭션이 테스트넷에 남고, 화면의 해시가 Polygonscan 링크가 됩니다. 노드의 chain id 가 배포 기록과 다르면 `WRONG_NETWORK` 로 켜지지 않습니다. 서명키를 교체·폐기하면 서버가 서명키 파일을 현재 키 + 모든 키로 다시 써서, 다시 켜도 이전 증명이 검증됩니다. 사업 종료 시연(8단계)은 체인 시각을 옮겨야 해서 로컬 EVM 전용입니다.

**대구체인** — 대구시 블록체인 플랫폼의 RPC·chain id 를 받으면 `.env` 에 `DAEGUCHAIN_RPC_URL`, `DAEGUCHAIN_CHAIN_ID` 를 채우고 `scripts/deploy_amoy.py --network daeguchain` 으로 배포한 뒤 `CHAIN_MODE=rpc NETWORK=daeguchain` 으로 켭니다(EVM 호환 가정). 값이 비어 있으면 서버가 무엇을 채울지 알려 줍니다. `GET /api/adapters` 가 현재 프로필과 설정 상태를 보여 줍니다. 절차는 [docs/ADAPTERS.md](docs/ADAPTERS.md).

**실제 결제 데이터로 탐지하기** — DIP 빅데이터활용센터 반출본(CSV·cp949 가능)을 받으면 매핑 JSON을 채우고:

```bash
.venv/bin/python scripts/eval_fraud.py --real 반출본.csv --map mapping.json     # 집계만 → docs/fraud_real.json
```

`.env` 에 `REAL_PAYMENTS_CSV`·`REAL_PAYMENTS_MAP` 을 넣으면 시연 화면의 "지난 30일 결제 분석"도 실데이터를 씁니다(정답지가 없으므로 "정답 확인" 표는 사라지고 "실데이터" 표시가 붙습니다). 회원 식별값은 HMAC 가명으로만 존재하고, 매핑에 없는 컬럼은 읽지 않습니다. 컬럼명은 반출본을 보기 전까지 추정값입니다 — [docs/REALDATA.md](docs/REALDATA.md).

**테스트넷 기록으로 발표 덱 채우기** — 배포 후 `CHAIN_MODE=rpc` 로 시연을 한 바퀴 돌린 직후(훑을 블록이 적습니다 — Amoy ≈ 2초/블록):

```bash
.venv/bin/python scripts/testnet_evidence.py                 # 배포 블록 → 최신 블록, docs/deck/testnet_evidence.js·.md 생성
.venv/bin/python scripts/testnet_evidence.py --to-block N    # 나중에 만들 때는 시연이 끝난 블록까지만
```

`docs/deck/index.html` 10번 슬라이드가 실제 트랜잭션 해시·블록·가스·Polygonscan 링크로 바뀝니다. 배포 전에는 `--from-results docs/screens/results.json`(마지막 캡처의 로컬 EVM 기록) 또는 `--local` 로 미리 볼 수 있으며, 슬라이드에 "로컬 EVM 기록"으로 표시됩니다. 저장소의 파일은 2026-10-01 Polygon Amoy 실배포·시연 기록(트랜잭션 15건)이고, `docs/screens/` 도 같은 테스트넷 시연에서 캡처했습니다(8단계 소각 화면 두 장만 로컬 EVM).

**화면 캡처** — 서버를 켠 채로 `TZ=Asia/Seoul CHROME=<크롬 경로> .venv/bin/python scripts/capture_demo.py` 를 실행하면 8단계를 자동 진행하며 `docs/screens/` 에 캡처하고, 마지막에 녹화 모드 화면도 한 장 남깁니다. 화면의 시계·결제 시각이 한국 시간으로 찍히도록 서버도 같은 `TZ` 로 켭니다. Chrome/Chromium 이 필요하고(`CHROME` 이 없으면 흔한 설치 경로를 찾음, 리눅스 root 세션에서는 `--no-sandbox` 를 알아서 붙임), 캡처와 제안요약서 PDF 빌드(`scripts/build_proposal.py`)는 `requirements-dev.txt` 의 `websockets`·`pypdf` 가 필요합니다.

**제출 ZIP** — `sh scripts/package_submission.sh 팀명` 이 `dist/팀명_프로토타입.zip` 을 만듭니다(macOS · Linux, `zip` 필요 — 윈도우는 스크립트가 PowerShell `Compress-Archive` 안내를 출력). `docs/deck` · `docs/screens` 는 들어가고, `.env` · 서명키 · 가상환경과 함께 `docs/proposal/*.pdf` · `docs/forms/` 는 뺍니다 — 제안요약서 PDF와 서식은 제출물로 따로 올리기 때문입니다.

**컨트랙트 수정 후 재컴파일** — `(cd tools/solcjs && npm install solc@0.8.24) && node scripts/compile.js`. 빌드 결과(`contracts/build/`)는 저장소에 포함돼 있어 실행만 할 때는 필요 없습니다.

---

## 폴더 구조

```
contracts/          CredentialRegistry.sol · PurposeVoucher.sol · build/(ABI·바이트코드)
app/
  sdjwt.py          SD-JWT 발급·제시·검증
  chain.py          EVM 연결(로컬 · Amoy · 대구체인 프로필), 거부 사유 해석, EIP-712 결제 서명
  adapters.py       체인 어댑터 경계(ChainAdapter) · 대구체인 구현 슬롯 · 설정 상태 요약
  dmile.py          D마일(대구체인 마일리지) 게이트웨이 — 모의 장부 + HTTP 뼈대 (시연 미연결)
  world.py          서구청 · 시민 지갑 · 집행기관 · 가맹점 시나리오
  matching.py       AI 복지 매칭 (Claude + 규칙 기반 대체)
  fraud.py          AI 부정사용 탐지 (모의 거래 생성 · 특징 · Isolation Forest · 판정 정책)
  realdata.py       실제 결제 파일(대구로 반출본) 적재 · 매핑 · HMAC 가명화
  evidence.py       온체인 이벤트 수집 → 트랜잭션별 표 (개인정보 검사 포함)
  main.py           웹 API
  web/              시연 화면 (8단계 · 녹화 모드)
data/
  snapshots/        공공데이터 정규화본 (개인정보 컬럼 제거)
  samples/          복지서비스 샘플 · 실데이터 레이아웃 추정 샘플(real_payments.sample.csv · map.json)
deployments/        배포 기록 (<network>.json) · 서구청 서명키 (<network>.issuer.json, 비밀) · 대구체인 예시
scripts/            fetch_public_data.py · deploy_amoy.py(--network) · compile.js · package_submission.sh
                    capture_demo.py(화면 8단계 자동 진행·캡처 + 녹화 모드 화면) · testnet_evidence.py(체인 기록 → 덱 10번)
                    eval_fraud.py(부정사용 탐지 평가, --real) · exp_children.py(아동 수 공개 실험)
                    eval_metrics.py(표준 지표 — 혼동행렬·ROC/PR AUC·95% CI) · calibrate_synthetic.py(공식 집계 보정표)
                    redteam_sim.py·eval_redteam.py(블라인드 레드팀) · eval_external.py(외부 벤치마크, 데이터는 저장소 밖)
                    render_ai_report.py(docs/ai/AI_평가.md 생성) · eval_real_metrics.py(실데이터 가맹점-월 지표) · deck_figures.py(덱 B23 그림)
                    build_proposal.py(제안요약서 PDF · 구조도 PNG, Chrome·pypdf 필요)
docs/
  deck/             발표 덱 12장 (index.html, 서버 없이 열림) · testnet_evidence.js·.md
  screens/          capture_demo.py 결과 · results.json
  proposal/         제안요약서 HTML/PDF · 구조도 · 본문 텍스트
  ai/               AI 부정탐지 평가 — AI_평가.md(보고서) · 평가_설계.md · metrics/calibration/redteam/external.json · fig/
  ADAPTERS.md       어댑터 경계 · 세 프로필 · 대구체인 연결 절차
  REALDATA.md       실데이터 전환 절차 · 매핑 · 개인정보 정책
tests/              컨트랙트 · SD-JWT(교차 검증 포함) · 매칭 · 탐지 · AI 평가(지표 · 보정 · 레드팀 · 외부 벤치마크 · 보고서) · 공공데이터 수집 · 온체인 증거 · 실데이터 적재 · 어댑터 · rpc 경로 · API 시나리오(동시 요청 포함)
.github/workflows/  tests.yml — 3개 OS × Python 3.9·3.12(+3.14) pytest, contracts/build 재현성 검사
```

설계와 위협 모델은 [ARCHITECTURE.md](ARCHITECTURE.md) 에 있습니다.

## 데이터 출처

- 대구광역시_아동급식카드가맹점정보 — 대구광역시 교육청소년과, 공공데이터포털 파일데이터(2022-11-01 기준), 이용허락범위 제한 없음. 스냅샷은 2026-09-16 에 받았고, 2026-09-30 에 다시 받은 파일도 4,659곳·같은 식별자로 내용이 동일했습니다.
- 대구광역시_아동급식카드가맹점정보조회서비스 — 대구광역시, 공공데이터포털 오픈API
- 한국사회보장정보원_지자체복지서비스 — 한국사회보장정보원(복지로), 공공데이터포털 오픈API
