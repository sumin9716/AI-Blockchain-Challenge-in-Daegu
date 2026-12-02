# 대구 증명지갑

**덜 보여주고, 더 받는다.** 복지를 신청할 때 서류 뭉치 대신 필요한 사실만 골라 증명하고, 통과한 지원금은 지정 가맹점에서만 쓸 수 있는 목적성 토큰으로 받는 신원 인프라입니다. 자격은 증명되지만, 누가 지원받는지는 드러나지 않습니다.

2026 AI Blockchain Challenge in Daegu · 공모주제 ⑤ 블록체인 기반 신뢰 인프라 · 1인 팀(김수민)

---

## 무엇을 풀었나

대구 아동급식 지원을 예로 들었습니다.

- **증명 부담과 과잉 노출** — "자격이 된다"는 사실 하나를 확인받으려고 소득·가족관계 서류를 통째로 넘깁니다.
- **결제 순간의 낙인** — 자격과 지원금이 한 장의 카드에 붙어 있어, 카드를 내미는 순간 지원 대상임이 드러납니다.
- **사용처 관리** — 대구 아동급식카드 가맹점 4,659곳 중 편의점이 1,681곳(36.1%)이고, 가맹점 목록이 바뀌어도 결제 통제에 반영되기까지 별도 절차가 필요합니다(`data/snapshots/daegu_mealcard_merchants.json`).
- **부정사용 대응** — 카드깡·한도 쪼개기는 결제 기록에서만 드러나는데, 담당자가 모든 가맹점의 기록을 살펴볼 수 없습니다.

그래서 자격과 돈을 나눴습니다. 구청이 발급한 자격증명(SD-JWT)은 시민 지갑에만 있고, 신청할 때는 필요한 사실만 골라 공개합니다. 체인에는 발급기관 공개키 지문과 폐기 비트만 올라가고, 지원금은 화이트리스트 가맹점에서만 결제되는 토큰으로 지급됩니다. AI 는 보호자가 받을 수 있는 복지서비스를 찾고, 집행기관이 먼저 볼 가맹점을 이유와 함께 골라 줍니다. 정지 결정은 사람이 합니다.

## 결과물

| 무엇 | 파일 · 주소 |
|---|---|
| 최종보고서(45쪽) | [docs/report/대구증명지갑_최종보고서.pdf](docs/report/대구증명지갑_최종보고서.pdf) |
| 10분 발표 | [대구증명지갑_발표_10분.pptx](docs/presentation/대구증명지갑_발표_10분.pptx)(시연 영상 포함) · [.pdf](docs/presentation/대구증명지갑_발표_10분.pdf) · [발표대본_10분.md](docs/presentation/발표대본_10분.md) — 구성은 [docs/presentation/README.md](docs/presentation/README.md) |
| 제안요약서 | [docs/proposal/제안요약서.pdf](docs/proposal/제안요약서.pdf) |
| 시연 영상 | [시연영상_정정.mp4](docs/presentation/시연영상_정정.mp4)(Polygon Amoy 테스트넷에서 녹화, 3분 21초, 무음 — 자막·화면 문구 정정판, [video_fixes.json](docs/presentation/video_fixes.json)) · 제품 클립 [media/live_clip.mp4](docs/presentation/media/live_clip.mp4)(25.7초) |
| 공개 시연 서버 | https://daegu-wallet.onrender.com (`render.yaml`, Render 무료 플랜 — 잠들어 있으면 첫 접속이 느리고, 깨어나면 처음 상태) |
| Polygon Amoy 배포 | `CredentialRegistry` [`0xC2a1…6344`](https://amoy.polygonscan.com/address/0xC2a1c1Cb0875Bd75F7A9118CDe7e63B393A66344) · `PurposeVoucher` [`0x9dc9…D1d2`](https://amoy.polygonscan.com/address/0x9dc9568c72F8295cD8D09710FF4d7470ad4aD1d2) — 2026-10-01 배포·시연 트랜잭션 15건, 총 가스 24,858,477([docs/deck/testnet_evidence.md](docs/deck/testnet_evidence.md)) |
| AI 평가 보고서 | [docs/ai/AI_평가.md](docs/ai/AI_평가.md) — 합성 데이터 표준 지표 · 공식 집계 보정 · 블라인드 레드팀 · 외부 벤치마크 |

주요 수치:

- AI 부정사용 탐지 — <!-- ai-readme -->표준 지표(합성 데이터 기준, 가맹점-월): 위장 10%에서 운영 순서 ROC AUC 0.969 · PR AUC 0.773, 정상 가맹점 정지 권고는 조건마다 0건 · 블라인드 레드팀(패턴 설계자가 특징을 보지 않음 — 별도 AI 세션) 새 수법 4종 중 2종 검토 대기열(경계 사례 제외 시 3종 중 1종) · 외부 벤치마크(다른 도메인) creditcard ROC AUC 0.941 · PR AUC 0.031 — [docs/ai/AI_평가.md](docs/ai/AI_평가.md)<!-- /ai-readme -->. 합성 데이터 기준이라 실제 부정사용 탐지 성능이 아닙니다.
- 가맹점 화이트리스트 — 공공데이터 4,659곳 중 대구 서구 259곳을 온체인에 등록합니다(로컬 EVM 은 서버를 켤 때마다, `data/snapshots/daegu_mealcard_merchants.json`).
- 자동 시험 489개(E2E 22개 포함, `pytest --collect-only -q`). Chromium 이 있는 Linux 환경에서 전체를 돌리면 479개 통과 · 8개 건너뜀(WebKit 확인 7 · 외부 데이터 1) · 2개 xfail(아래 '한계'의 은행 단독 권한을 기록한 시험)입니다.

## 무엇이 실제이고 무엇이 모의인가

| 구성 | 상태 | 설명 |
|---|---|---|
| 스마트컨트랙트 2종 | **실제 · Polygon Amoy 테스트넷 실배포** | `CredentialRegistry`(발급기관 신뢰 목록·폐기 비트맵), `PurposeVoucher`(목적성 토큰). 로컬 EVM에서 실제 트랜잭션으로 실행되며, Amoy(chain id 80002)에 배포해 시연 한 바퀴를 기록했습니다(위 표). |
| SD-JWT 선택적 공개 | **실제** | IETF SD-JWT 형식을 직접 구현했습니다. ES256 서명, disclosure 해시, 가짜 해시, 보유자 키 바인딩(KB-JWT), 재사용 방지 nonce. 표준 공저자의 구현체(`sd-jwt` 0.10.4)와 **양방향 교차 검증**을 통과합니다(`tests/test_sdjwt_interop.py`). |
| 가맹점 화이트리스트 | **실데이터** | 공공데이터포털 「대구광역시_아동급식카드가맹점정보」 4,659곳. 대표자명·전화번호·사업자번호는 받자마자 버립니다. |
| 가스비 대납 결제 | **실제** | 수급자는 EIP-712 결제 의사에 서명만 하고, 집행기관이 제출합니다. 시민은 코인도 가스비도 모릅니다. |
| 사업 종료 소각 | **실제** | `burnExpired` 는 권한 검사 없이 누구나 호출할 수 있어 keeper 로 자동화됩니다. 소각액은 `expiredTotal` 에 합산돼 예산 반납액과 대조합니다. 로컬 EVM에서는 시각을 옮겨 시연하고, 테스트넷에서는 종료일이 지난 뒤 같은 함수를 호출합니다. |
| AI 복지 매칭 | **실제 (키 필요)** | Claude 구조화 출력(모델은 `app/matching.py` 의 `MODEL`). 키가 없으면 규칙 기반으로 자동 전환되고 화면에 표시됩니다. 공개 시연 서버는 규칙 기반입니다. |
| AI 부정사용 탐지 | **실제 모델 · 모의 거래 → 실데이터 전환 가능** | Isolation Forest + 규모 보정 초과 건수 + 아동 수 기준 결제 자리 분석. 실존 가맹점에 의심 딱지를 붙이지 않도록 **가상 가맹점 120곳과 한 달치 모의 거래**로 시연합니다. 시연 중 실제 온체인 결제도 함께 분석합니다. DIP 대구로 반출본이 오면 `.env` 의 `REAL_PAYMENTS_CSV`·`REAL_PAYMENTS_MAP` 만으로 실데이터로 바뀝니다([docs/REALDATA.md](docs/REALDATA.md)). |
| 체인 어댑터 | **구현 1개 · 프로필 3개** | `Chain`(EVM) 하나로 로컬 EVM · Polygon Amoy · 대구체인을 다룹니다. 대구체인은 EVM 호환을 가정하고 `DAEGUCHAIN_RPC_URL` · `DAEGUCHAIN_CHAIN_ID` 만 채우면 되도록 자리를 비워 두었습니다(API 확보 대기). D마일 게이트웨이는 모의 장부만 있고 시연 흐름에는 연결하지 않았습니다. [docs/ADAPTERS.md](docs/ADAPTERS.md) |
| 복지서비스 목록 | **샘플 → 실데이터 전환 가능** | 기본은 샘플(화면에 "샘플" 표시). 복지로 API 키를 넣고 `fetch_public_data.py welfare-api` 를 실행하면 대구 실제 서비스로 바뀝니다. |
| 주민 정보·발급 판단 | **모의** | 구청이 자격을 판정하는 과정은 시연용 고정값입니다(데모 주민 4명). 실서비스에서는 사회보장정보시스템 판정 결과를 받아 발급합니다. 서구청이 자격 사유로 폐기하면 그 주민의 판정이 "대상 아님"으로 바뀝니다(서버 메모리). |
| 본인확인 | **모의** | 시민 앱은 데모 주민을 고르는 모의 본인확인입니다(화면에 항상 표시). 그래서 남의 증명을 멈추거나 지원금을 옮기는 일(분실 신고 접수·지갑 키가 바뀌는 재발급)은 서구청 담당자가 전화·방문 확인을 체크한 뒤에만 됩니다. 실서비스는 휴대폰 본인확인·모바일 신분증이 전제입니다. |
| 지갑 키 보관 | **시민 앱: 브라우저 · /demo: 서버(모의)** | 시민 앱(`/app`)의 보유자 키(P-256)와 결제 키(secp256k1)는 이 폰의 브라우저(WebCrypto · IndexedDB)에서 만들고 보관하며, 서버는 공개키와 서명만 받습니다 — 다만 웹 앱이라 지갑 코드를 서버가 내려주므로, **서버 코드가 정직하다는 전제** 위에서만 맞습니다(앱 배포·코드 서명은 실서비스 과제). 결제 키는 암호화해 두지만 브라우저가 해킹되면 지킬 수 없습니다. 기존 통합 화면(`/demo`)은 시연을 위해 서버 메모리에 둡니다. |
| 관리자 권한 | **화면·API 역할 검사 · 공용 비밀번호** | 서구청·iM뱅크·대구시·감사 역할을 서버가 경로마다 검사합니다(감사는 어떤 조치도 못 함). 비밀번호는 역할별 공용값이고 담당자 이름은 스스로 적는 값입니다. 체인에서는 여전히 iM뱅크 계정 혼자 지급·재연결·가맹점 관리를 할 수 있어, 감사가 체인과 기관 기록을 대조해 서버 절차 밖의 지급을 찾습니다. |
| 기관 기록 | **서버 메모리** | 발급 신청·발급 대장과 폐기 사유·지원 신청 기록·담당자 결정·관리 조치 기록은 서버를 다시 켜면 사라집니다. 잔액·폐기·정산·소각은 체인에 남고, 지급 내역·예산·이용 내역 화면은 체인에서 다시 만듭니다. |
| 마이데이터 연동 | **미구현** | 본인신용정보관리업 허가가 필요한 영역이라 이번 프로토타입 범위에서 제외했습니다. |
| 금액 | **시연용 설정값** | 월 150,000원, 1회 9,000원은 실제 지원 단가가 아닙니다. `.env` 에서 바꿀 수 있습니다(`app/config.py`). |

## 구조

```
 서구청(발급기관) ──SD-JWT 발급──▶ 시민 지갑(/app) ──선택 공개 + KB-JWT──▶ iM뱅크(집행기관)
                                    │ EIP-712 결제 의사 서명                │ 대신 제출
 ─ ─ ─ ─ ─ ─ ─ ─ ─ 해시 · 서명 · 상태만 체인으로 ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┼ ─ ─ ─ ─
 CredentialRegistry                ◀── isRevoked ──              PurposeVoucher
  발급기관 공개키 지문 · 폐기 비트맵                                수급자 잔액 · 가맹점 화이트리스트 · 정산 대기액
```

- **사람별 화면 세 개** — 시민 앱(`/app`, 폰), 관리자 콘솔(`/admin`, 서구청 · iM뱅크 · 대구시 · 감사), 가맹점 단말(`/pos`). 제출본의 한 화면 시연은 `/demo` 에 그대로 두었습니다.
- **서버** — FastAPI 한 프로세스(`app/main.py`). 라우터(`app/api/`)는 Host·Origin 검사와 역할 검사를 거쳐 서비스(`app/services/`)를 부르고, 서비스가 체인(`app/chain.py`)과 SD-JWT(`app/sdjwt.py`)를 씁니다. 로컬 모드에서는 EVM(eth-tester · py-evm)이 같은 프로세스 안에서 뜹니다.
- **검증 6단계** — 집행기관은 ① 발급기관 신뢰 목록(온체인) ② 발급기관 서명·유효기간 ③ 공개 항목의 disclosure 해시 ④ 보유자 키 바인딩(KB-JWT) ⑤ 폐기 여부(온체인) ⑥ 지원 요건을 차례로 확인하고, 실패한 단계에서 멈춥니다(`app/world.py` `World._verify`).

설계, 체인에 쓰는 것과 쓰지 않는 것, 위협 모델, 남는 한계는 [ARCHITECTURE.md](ARCHITECTURE.md)에 있습니다.

## 기술 스택

| 영역 | 사용한 것 |
|---|---|
| 서버 | Python 3.9 이상 · FastAPI · uvicorn · Pydantic |
| 블록체인 | Solidity 0.8.24(solc-js) · web3.py · eth-tester(py-evm) · Polygon Amoy 테스트넷 |
| 신원 | SD-JWT 직접 구현(PyJWT · cryptography, ES256) · KB-JWT · EIP-712 |
| AI | scikit-learn Isolation Forest(부정사용 탐지) · Anthropic API(복지 매칭, 선택) · scipy · pandas · matplotlib(평가) |
| 프런트 | 빌드 없는 JavaScript · WebCrypto · IndexedDB · ethers 6.17.0(저장소에 넣은 UMD 한 파일, SRI 고정) |
| 시험 · 배포 | pytest · Playwright(E2E) · GitHub Actions(3개 OS × Python 3.9 · 3.12) · Render |
| 발표 자료 | pptxgenjs 기반 덱 생성기(`docs/presentation/build_deck.js`) |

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

브라우저에서 **http://127.0.0.1:8700** 을 엽니다(입구 — 시민 앱 · 기관 담당자 로그인 · 가맹점 단말 · 기존 통합 시연 화면). 서버를 켤 때마다 컨트랙트를 새로 배포하고, 대구 서구 아동급식카드 가맹점 259곳을 온체인 화이트리스트에 등록합니다(약 3초). 8700 포트가 이미 쓰이고 있으면 서버가 한 줄로 알리고 종료합니다(`PORT=8701` 로 다시).

| 주소 | 누가 | 들어가는 법 |
|---|---|---|
| `http://127.0.0.1:8700/` | 입구 | 행선지 카드 세 장과 기존 통합 시연 화면 링크 |
| `/app` | 시민(박서연 등 데모 주민 4명) | 휴대폰 화면(폭 360–480px)에 맞춤. 지갑 열쇠는 이 브라우저에서 만들고 보관합니다. 본인확인은 **시연용 모의** — 데모 주민을 고릅니다 |
| `/admin` | 서구청 발급 · iM뱅크 집행 · 대구시 · 감사(읽기 전용) | 역할을 고르고 담당자 이름과 비밀번호. 개발용 기본 비밀번호: 서구청 `dev-seogu` · iM뱅크 `dev-imbank` · 대구시 `dev-daegu` · 감사 `dev-audit`(`.env` 의 `ADMIN_PASSWORD_*` 로 바꿈) |
| `/pos` | 가맹점 단말 | 가게 이름을 검색해 고르고 단말 PIN `0000`(`POS_PIN`). 태블릿 가로 1024×768 기준 |
| `/demo` | 기존 통합 시연 화면(8단계 · 녹화 모드) | 제출본 화면 그대로. 인증이 없는 화면이라 **서버를 켠 컴퓨터에서만** 동작합니다(`DEMO_API_ENABLED=0` 이면 닫힘) |
| `/demo?present=1` | 녹화 모드 | 옛 주소 `/?present=1` 도 이 주소로 옮겨 갑니다 |

공개 모드(`PUBLIC_DEMO=1`)에서는 기본 비밀번호·PIN 으로 서버가 켜지지 않습니다 — 역할마다 12자 이상의 서로 다른 비밀번호와 6자리 이상의 PIN 이 필요합니다(`app/__main__.py`).

**시험**

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                 # 전체 489개
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest tests/e2e -q       # 실제 브라우저 E2E 22개만(지갑 코어 · 세 화면 한 바퀴 · /demo)
```

- 표준 구현체 교차 검증 3개는 `requirements-dev.txt` 를 설치했을 때, 외부 벤치마크 실데이터 1개는 `EXTDATA_DIR` 가 있을 때만 돕니다.
- E2E 는 Playwright 와 Chromium 이 있을 때만 돌고, 없으면 건너뜁니다. 시험 모듈마다 빈 포트에 서버를 따로 켜고 끝나면 끕니다. WebKit 확인 7개는 WebKit 이 있을 때만 돕니다.
- CI 설정(`.github/workflows/tests.yml`)은 ubuntu · windows · macOS × Python 3.9 · 3.12(ubuntu 는 3.14 도)에서 같은 시험을, ubuntu 에서 브라우저 E2E 와 `contracts/build/` 재컴파일 비교를 돌립니다. 위 시험 수치는 로컬 전체 실행 결과입니다. 윈도우 작업은 앱·컨트랙트·API 시험은 통과하지만, 연구용 평가 도구의 시험 일부(`tests/test_llm_redteam_gen.py`·`tests/test_train_supervised.py`·`tests/test_eval_external.py`)가 실패합니다: 생성기 격리 실행(`scripts/llm_patterns.py`)이 하위 프로세스에 넘기는 최소 환경과 `scripts/eval_external.py` 의 경로 표기가 윈도우에 맞지 않는데, 두 파일은 평가 결과 JSON 이 sha256 으로 고정하고 있어 평가를 다시 돌릴 때 함께 고칩니다.
- 고치기 전에 읽을 규칙(sha256 으로 고정된 평가 소스, Python 3.9 호환, 생성 구역)은 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)에 있습니다.

---

## 시연 순서 — 시민 앱 · 관리자 콘솔 · 가맹점 단말 (3분)

사람마다 자기 화면이 있고, 첫 화면이 그 사람이 지금 할 일입니다. 시민은 "아동급식 지원 받기", 서구청은 "처리할 발급 신청", iM뱅크는 "검토할 가맹점·정산", 감사는 "확인할 예외"를 먼저 봅니다. 로컬 EVM(`CHAIN_MODE=local`)으로 합니다 — 테스트넷은 거래마다 수 초가 걸립니다.

| 시각 | 창 | 장면 | 보이는 말 |
|---|---|---|---|
| 0:00 | 시민 | 시작 → 지갑 만들기 → 본인 확인(모의, 박서연) → ① 서구청 자격 확인 신청 | "시연 주민 박서연 (데모)으로 진행합니다 — 실제 본인확인은 하지 않았습니다" |
| 0:20 | 서구청 | 처리할 일 → 발급 신청(모의 본인확인 배지) 열기 → 발급 승인 | "발급했습니다 · 증명 #…" |
| 0:30 | 시민 | (앱이 스스로 증명을 받아 저장) ② 보낼 정보 4가지 / 보내지 않는 정보 6가지 → 동의 → ③ | "지원금 150,000원이 들어왔습니다. iM뱅크에는 이름·소득을 보내지 않았습니다." |
| 1:05 | 단말 | 8,000원 → 결제 요청 | 결제 번호 "482 913" |
| 1:15 | 시민 | 결제 → 번호 입력 → "○○식당에 8,000원을 결제할까요?" → 결제 승인 | 시민: 승인번호 · 단말: "결제 승인 8,000원"(손님 정보 없음) |
| 1:40 | 서구청 | 발급 대장 → 폐기(자격 사유 · 대상자에게 보일 사유 · 내부 메모) | "폐기했습니다 · 이 증명의 지원금 사용이 멈췄습니다" |
| 1:55 | 시민 → 단말 | 홈의 막힘 띠(날짜·사유·[이의 신청 안내]) → 결제 시도 | 단말: "고객 쪽에서 결제가 되지 않았습니다"(폐기라는 말 없음) |
| 2:15 | iM뱅크 | 부정 의심 검토 → 지난 30일 결제 분석 → 1순위 → 결제 기록 탭 → 확인 항목 체크 → 이용 정지(가맹점에 보일 사유) | "이용을 정지했습니다 · 사건 번호 검토-…" |
| 2:45 | 감사 | 관리 조치 기록 → 확인할 일 | 폐기·정지 줄(담당자 이름·사유), 확인할 일 0건 |

질의응답용 2차 동선: 폰 분실 재발급과 남은 지원금 옮기기(새 폰에서 [폰을 바꿨거나 지갑이 지워졌어요] → 서구청이 본인 확인 체크 뒤 [분실 신고 접수] → [재발급 승인]), 일괄 정산과 단말의 정산 내역, 대구시 예산 숫자와 발급기관 정지·재개, 소명 접수·정지 해제, 사업 종료 소각(되돌릴 수 없으니 맨 끝), 그리고 아래 `/demo` 의 기존 시연. 같은 순서를 `tests/e2e/test_full_flow.py` 가 실제 브라우저로 끝까지 누릅니다.

### 시연 준비 체크리스트

- [ ] 서버를 새로 켠다(처음 상태) — `CHAIN_MODE=local`(기본값). `.env` 가 `rpc` 면 바꾼다.
- [ ] **브라우저 프로필 4개**: ① 시민(개발자 도구의 모바일 화면 390×844) ② 서구청 + 단말(같은 프로필의 두 탭 — 쿠키 경로가 달라 두 세션이 함께 산다) ③ iM뱅크 ④ 감사. 관리자 세션은 브라우저당 하나라 역할마다 프로필을 나눈다.
- [ ] 미리 로그인해 둔다(관리자 8시간, 단말 12시간). 단말은 서구 일반음식점 하나(가게 이름 검색 → PIN `0000`).
- [ ] 창 배치(1920×1080): 시민 390px 왼쪽 · 단말/서구청 탭 768px 가운데 · iM뱅크/감사 760px 오른쪽(콘솔은 960px 미만에서 메뉴를 [메뉴] 단추로 접는다).
- [ ] 시민 앱은 `http://127.0.0.1:8700/app` 처럼 **이 컴퓨터 주소**로 연다 — 지갑은 https 또는 이 컴퓨터 주소에서만 만들 수 있다.
- [ ] 실제 폰으로 할 때: mkcert 인증서로 `SSL_CERTFILE`·`SSL_KEYFILE`, `HOST=0.0.0.0`, `PUBLIC_HOST=<노트북 IP>`, 기본이 아닌 `ADMIN_PASSWORD_*`·`POS_PIN`(기본값이면 서버가 켜지지 않는다). `/demo` 는 노트북에서만 된다.
- [ ] 사업 종료 시각 이동은 2차 동선의 맨 끝에만 한다(되돌릴 수 없다 — 처음부터 하려면 서버를 다시 켠다). `/demo` 의 `처음부터 다시` 도 세 화면의 세션과 시민 증명을 모두 끝낸다(시민 앱은 "시연 환경이 새로 시작되어…"와 [처음부터 다시 신청]을 보인다).

## 기존 통합 시연 화면 (`/demo`)

제출본의 한 화면 시연입니다. 화면 위쪽의 8단계 표시가 순서를 안내합니다. 왼쪽은 시민 지갑, 가운데는 기관 세 곳, 오른쪽은 체인에 실제로 남은 기록입니다. 이 화면은 시연을 위해 **서버가 지갑 열쇠를 들고** 버튼 하나로 여러 기관의 일을 대신 누르므로, 서버를 켠 컴퓨터에서만 동작합니다.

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

**녹화 모드** — 화면 위 `녹화 모드` 버튼(또는 `http://127.0.0.1:8700/demo?present=1`, 옛 주소 `/?present=1` 도 이동)을 누르면 글씨가 커지고, 세 단이 각각 스크롤되며, 방금 실행한 동작의 결과가 나타난 카드에 테두리가 켜집니다. 아래 자막 막대에는 그 단계에서 말할 한 줄과 진행도가 표시되고, `다음 →` 버튼(→ 키 또는 Space)이 표준 순서를 대신 눌러 줍니다: 지원 찾기 → 증명 발급 → 제시·지급 → 결제 → 화이트리스트 밖 결제 시도 → 증명 폐기 → 재검증 → 폐기 후 결제 시도 → 30일 결제 분석 → 1순위 가맹점 온체인 정지 → 정지 가맹점 결제 시도 → 사업 종료·소각 (로컬 EVM 12단계 · 테스트넷은 마지막을 뺀 11단계). 설정은 브라우저에 저장되며 `처음부터 다시`로 진행도도 초기화됩니다.

---

## 선택 설정

`cp .env.example .env` 후 필요한 값만 채웁니다. 비워 두어도 시연은 전부 동작합니다.

**AI 매칭을 Claude로** — `DAEGU_ANTHROPIC_API_KEY` 를 넣고 서버를 다시 켭니다(예전 이름 `ANTHROPIC_API_KEY` 도 매칭에서는 읽습니다).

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

**화면 캡처** — 서버를 켠 채로 `TZ=Asia/Seoul CHROME=<크롬 경로> .venv/bin/python scripts/capture_demo.py` 를 실행하면 `/demo` 의 8단계를 자동 진행하며 `docs/screens/` 에 캡처하고, 마지막에 녹화 모드 화면도 한 장 남깁니다. 화면의 시계·결제 시각이 한국 시간으로 찍히도록 서버도 같은 `TZ` 로 켭니다. Chrome/Chromium 이 필요하고(`CHROME` 이 없으면 흔한 설치 경로를 찾음, 리눅스 root 세션에서는 `--no-sandbox` 를 알아서 붙임), 캡처와 제안요약서 PDF 빌드(`scripts/build_proposal.py`)는 `requirements-dev.txt` 의 `websockets`·`pypdf` 가 필요합니다. 사람별 화면 캡처(`docs/screens/apps`)는 `scripts/capture_app_screens.py`, 제품 클립은 `scripts/record_live_clip.py` 가 만듭니다(Playwright — 서버를 스스로 켜고 끕니다).

**제출 ZIP** — `sh scripts/package_submission.sh 팀명` 이 `dist/팀명_프로토타입.zip` 을 만듭니다(macOS · Linux, `zip` 필요 — 윈도우는 스크립트가 `git archive` 명령을 안내). `.env` · 서명키 · `extdata/` · `var/` · 가상환경 · `node_modules` 와 함께 `docs/proposal/*.pdf` · `docs/forms/` 는 뺍니다 — 제안요약서 PDF와 서식은 제출물로 따로 올리기 때문입니다.

**컨트랙트 수정 후 재컴파일** — `(cd tools/solcjs && npm ci) && node scripts/compile.js`(solc 0.8.24). 빌드 결과(`contracts/build/`)는 저장소에 포함돼 있어 실행만 할 때는 필요 없습니다.

---

## 팀과 역할

1인 팀입니다. 김수민([sumin9716](https://github.com/sumin9716))이 기획 · 설계 · 구현 · 평가 · 문서 · 발표를 맡았습니다. 개발에는 AI 코딩 도구를 썼고, 커밋 이력에도 도구 이름(Claude)으로 남은 커밋이 있습니다. 발표 질의응답 대본(Q23)에도 같은 내용을 밝혔습니다.

## 한계

- **AI 부정탐지 수치는 합성 데이터 기준**입니다. 부정 패턴을 만든 쪽이 탐지기도 만든 순환 평가가 포함되고, 실제 결제 데이터로는 검증하지 않았습니다. 블라인드 레드팀에서는 카드 맡기기·카드 대여 같은 수급자 단위 수법을 놓쳤습니다([docs/ai/AI_평가.md](docs/ai/AI_평가.md)).
- **체인에서는 iM뱅크 계정 하나로 지급·재연결·가맹점 관리를 끝낼 수 있습니다.** 고칠 설계(은행과 구청의 EIP-712 이중 서명 등)는 `docs/presentation/design_bank_hole.json` 에 있고, `tests/test_contracts.py` 가 이 구멍을 strict xfail 로 기록합니다.
- 본인확인은 모의이고, 기관 기록(발급 대장·결정·관리 조치)은 서버 메모리라 재시작하면 사라집니다. 구청·은행·대구시 역할의 키가 한 서버 프로세스에 있습니다.
- 웹 지갑은 서버가 내려준 코드로 동작하므로 서버 코드가 정직하다는 전제가 필요합니다.
- 공개 체인에는 가명 주소의 지급·결제·재연결이 남아, 가명 수준의 연결은 가능합니다.
- 마이데이터 연동은 범위에서 뺐습니다. 금액(월 150,000원 · 1회 9,000원)은 시연용 설정값입니다.

전체 목록(L1~L20)과 위협 모델은 [ARCHITECTURE.md](ARCHITECTURE.md)의 '남는 한계'와 '알려진 한계'에 있습니다.

## 폴더 구조

```
contracts/          CredentialRegistry.sol · PurposeVoucher.sol · build/(ABI·바이트코드)
app/
  sdjwt.py          SD-JWT 발급·제시·검증
  chain.py          EVM 연결(로컬 · Amoy · 대구체인 프로필), 거부 사유 해석, EIP-712 결제 서명
  adapters.py       체인 어댑터 경계(ChainAdapter) · 대구체인 구현 슬롯 · 설정 상태 요약
  dmile.py          D마일(대구체인 마일리지) 게이트웨이 — 모의 장부 + HTTP 뼈대 (시연 미연결)
  world.py          서구청 · 시민 지갑 · 집행기관 · 가맹점 시나리오
  matching.py       AI 복지 매칭 (Claude + 규칙 기반 대체) · llm_client.py(호출 · 사용량 원장 · 예산 상한)
  fraud.py          AI 부정사용 탐지 (모의 거래 생성 · 특징 · Isolation Forest · 판정 정책)
  realdata.py       실제 결제 파일(대구로 반출본) 적재 · 매핑 · HMAC 가명화
  evidence.py       온체인 이벤트 수집 → 트랜잭션별 표 (개인정보 검사 포함)
  main.py           앱 생성 · 예외 처리 · 보안 미들웨어 · 라우터 · 화면 경로(/ /app /admin /pos /demo)
  api/              guards.py(Host·Origin 검사 · 보안 헤더 · /demo 는 이 컴퓨터만) · deps.py(세션) · citizen.py · admin.py · pos.py · demo.py
  services/         sessions · ratelimit · residents(데모 주민) · issuance(발급) · enrollment(지원 신청) · payments(결제·정산)
                    · oversight(검토·예산·감사) · chain_index(체인 이벤트 색인) · public_demo(공개 시연 보호) · store · clock · codes
  web/              index.html(입구) · app/(시민 앱) · admin/(관리자 콘솔) · pos/(가맹점 단말) · demo/(기존 통합 시연)
                    · shared/(ui.js · wallet.js · sdjwt.js · base.css · 시험 전용 selftest) · vendor/(ethers 6.17.0, SRI 고정)
data/
  snapshots/        공공데이터 정규화본 (개인정보 컬럼 제거)
  samples/          복지서비스 샘플 · 실데이터 레이아웃 추정 샘플(real_payments.sample.csv · map.json)
deployments/        배포 기록(amoy.json) · 서구청 서명키(<network>.issuer.json, 비밀 — 저장소에 없음) · 대구체인 예시
scripts/            실행 · 배포: deploy_amoy.py · compile.js · fetch_public_data.py · testnet_evidence.py · amoy_reinforce.py
                    · trace_rebind_chain.py · package_submission.sh
                    AI 평가: eval_fraud.py · exp_children.py · eval_metrics.py · calibrate_synthetic.py · redteam_sim.py · eval_redteam.py
                    · eval_external.py · eval_if_ablation.py · eval_real_metrics.py · llm_patterns.py · llm_redteam_gen.py
                    · train_supervised.py · ai_metrics_common.py · render_ai_report.py(docs/ai/AI_평가.md 생성)
                    화면 · 발표 자료: capture_demo.py · capture_app_screens.py · record_live_clip.py · browser_harness.py(공통 서버·브라우저 도구)
                    · fix_demo_video.py · deck_figures.py · build_proposal.py · build_qa_card.py · fill_forms.py
docs/
  ai/               AI 부정탐지 평가 — AI_평가.md(보고서) · 평가_설계.md · 결과 JSON · fig/ · llm/(LLM 생성 수법과 지도학습 비교)
  presentation/     최종 10분 발표 PPTX·PDF · 대본 · 질의응답 카드 · 시연 영상 · 덱 생성기(build_deck.js) · 녹화 스크립트(record_demo.py)
  report/           최종보고서 PDF
  proposal/         제안요약서 HTML/PDF · 구조도 · 본문 텍스트
  business/         사업화 계획 · 수치(JSON) · 출처 — gen_사업화_수치.py 가 만든다
  deck/             본선 전 HTML 덱(12장, 서버 없이 열림) · testnet_evidence.js·.md(Amoy 기록)
  screens/          화면 캡처 — capture_demo.py(/demo 8단계) · apps/(사람별 화면, capture_app_screens.py)
  design/           APP_SPLIT.md(시민 앱 · 관리자 콘솔 · 단말 분리 설계) · CHANGE_REQUESTS.md
  forms/            대회 참가 서식(공식 원본과 빈 작성본만)
  ADAPTERS.md       어댑터 경계 · 세 프로필 · 대구체인 연결 절차
  REALDATA.md       실데이터 전환 절차 · 매핑 · 개인정보 정책
  DEVELOPMENT.md    유지 규칙 · 확인 명령
tests/              컨트랙트 · SD-JWT(교차 검증 포함) · 매칭 · 탐지 · AI 평가 · 공공데이터 수집 · 온체인 증거 · 실데이터 적재 · 어댑터
                    · rpc 경로 · API 시나리오 · 권한 표 · 출처 검사 · 화면 헤더 · 문구 사전 · ethers 고정 · 배포 설정 · 발표 자료
  e2e/              Playwright — 지갑 코어 · 세 화면 한 바퀴(test_full_flow) · /demo 보존과 시연 초기화(test_demo_and_reset)
tools/              deck/(덱 생성기의 npm 의존성) · solcjs/(solc 0.8.24)
.github/workflows/  tests.yml — 3개 OS × Python 3.9 · 3.12(+3.14) pytest, contracts/build 재현성 검사, 브라우저 E2E
```

`docs/` 아래에 생성기(`build_deck.js`, `gen_사업화_수치.py`, `record_demo.py`)를 산출물 옆에 둔 것은 덱 생성기가 그 경로를 직접 읽기 때문입니다([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)).

## 데이터 출처

- 대구광역시_아동급식카드가맹점정보 — 대구광역시 교육청소년과, 공공데이터포털 파일데이터(2022-11-01 기준), 이용허락범위 제한 없음. 스냅샷은 2026-09-16 에 받았고, 2026-09-30 에 다시 받은 파일도 4,659곳·같은 식별자로 내용이 동일했습니다.
- 대구광역시_아동급식카드가맹점정보조회서비스 — 대구광역시, 공공데이터포털 오픈API
- 한국사회보장정보원_지자체복지서비스 — 한국사회보장정보원(복지로), 공공데이터포털 오픈API
