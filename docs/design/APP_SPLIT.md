# 시민 앱 · 관리자 콘솔 · 가맹점 단말 분리 설계

- 기준: `main` 의 `e80e1a7`(제출본), 작업 브랜치 `claude/citizen-admin-split`, 작성 2026-10-06
- 대상 독자: 이 설계를 나눠 구현할 다섯 작업 꾸러미(9장)와 검토자
- 이 문서의 코드 위치 인용(`파일:줄`)은 기준 커밋의 줄 번호다. 구현 중 API 계약(5장)을 바꾸면 그 꾸러미가 이 문서도 함께 고친다.

## 0. 한 장 요약

지금 화면(`app/web/index.html`, `app/web/app.js` 754줄)은 시민 지갑·서구청·iM뱅크·가맹점 단말·AI 탐지·체인 기록을 한 화면에 나란히 놓은 시연용 대시보드다. 버튼 하나가 여러 기관의 일을 대신 누르고, 시민 키는 서버 메모리에 있다(`app/world.py:3-4`, `:168-169`, `:552`). 이번 작업은 이 화면을 `/demo` 로 옮겨 보존하고, 기본 구성을 **사람별 앱 세 개**로 바꾼다.

```
 시민 폰  /app                         관리자 콘솔  /admin                         가맹점 단말  /pos
 ┌──────────────────────────────┐     ┌──────────────────────────────────┐     ┌──────────────────────┐
 │ 보유자 키 P-256 (WebCrypto)    │     │ 역할 로그인 4개                    │     │ 금액 입력 → 결제 번호    │
 │ 결제 키 secp256k1 (ethers v6)  │     │ 서구청 발급 · iM뱅크 집행           │     │ 승인 확인 · 오늘 매출    │
 │ 증명 원본 (IndexedDB, 암호화)   │     │ 대구시 신뢰목록·예산 · 감사(읽기)    │     │ 정산 대기액            │
 └──────┬───────────────┬───────┘     └──────────────┬───────────────────┘     └──────────┬───────────┘
        │               │                            │                                    │
        │ /api/citizen/office/*  (모의 본인확인 세션 — 구청 창구)                              │
        │               │ /api/citizen/{applications,pay,wallet}/*  (세션 없음 — 서명으로 증명)  │
        ▼               ▼                            ▼ /api/admin/* (역할 검사)              ▼ /api/pos/* (단말 세션)
 ┌───────────────────────────────── FastAPI 한 프로세스 (app/main.py) ──────────────────────────────────┐
 │ api/citizen.py · api/admin.py · api/pos.py · api/demo.py(기존 /api/* 그대로)                            │
 │ services/ sessions · residents · issuance · enrollment · payments · oversight · chain_index            │
 │ world.py  체인 연결 · 서구청 서명키 · 집행기관 계정 · 가맹점 목록 · /demo 내장 지갑(서버 보관, 시연 전용)      │
 └───────────────────────────────────────────────┬──────────────────────────────────────────────────────┘
                                                 ▼
                          CredentialRegistry · PurposeVoucher  (로컬 EVM | Polygon Amoy) — ABI 변경 없음
```

핵심 결정 세 가지:

1. **시민 개인키는 서버에 없다.** 보유자 키와 결제 키를 브라우저가 만들고 보관하며, KB-JWT 와 EIP-712 서명도 브라우저가 만든다. 서버는 공개키와 서명만 받는다(6장).
2. **지원 신청(iM뱅크 창구)은 본인확인 세션을 받지 않는다.** 시민 세션 쿠키의 `Path` 를 구청 창구(`/api/citizen/office`)로 한정해, 은행 창구 API 에는 쿠키가 아예 실려 가지 않는다. 은행 창구는 제시물·지갑 주소·서명만 본다.
3. **요청 번호(nonce)를 지갑 주소에 묶는다.** 가로챈 제시물에 자기 주소를 붙여 먼저 내는 공격(한계 T2)을 서버가 막는다(6.3).

---

## 1. 목표와 비목표

### 1.1 목표

| # | 목표 | 확인 방법 |
|---|---|---|
| G1 | 화면을 사람별로 나눈다: 시민 앱(모바일 우선), 관리자 콘솔(역할 4개), 가맹점 단말. 화면마다 그 사람이 실제로 할 일(신청·승인·확인·결제·검토·정산·감사)이 첫 화면이다. 시스템 구성 그림은 넣지 않는다. | 3장 화면 목록, E2E(8.3) |
| G2 | 시민 키를 시민 브라우저로 옮긴다. 서버 어떤 메모리·로그에도 시민 개인키가 없다. | `test_server_never_holds_citizen_private_keys` |
| G3 | 지급 주소를 제시에 묶는다(T2 해소). | 6.3, `test_intercepted_presentation_cannot_be_redirected` |
| G4 | 백엔드 API 를 고객용(`/api/citizen`)·단말용(`/api/pos`)·관리자용(`/api/admin`)으로 나누고, 관리자 API 는 역할을 서버에서 검사한다. | 5.6 권한 표, `test_every_admin_route_checks_role` |
| G5 | 컨트랙트에 있지만 앱이 쓰지 않던 기능을 업무에 연결한다: `settle`(정산, `PurposeVoucher.sol:253-258`), `setIssuerActive`(발급기관 정지·재개, `CredentialRegistry.sol:80-84`), 여러 수급자 대상 `burnExpired`(`PurposeVoucher.sol:264-276`, 지금은 내장 지갑 하나만 소각 — `app/world.py:808`), 예산 대조. | 2.3·2.4 여정, 8.2 |
| G6 | 기존 통합 화면은 `/demo` 로 옮겨 그대로 동작한다. 기존 `/api/*` 17개 경로와 녹화 모드(`?present=1`)도 그대로다. 기존 테스트 126개가 바뀌지 않고 통과한다. | 7장, `pytest` |
| G7 | "Python 3.9 이상만 있으면 실행"을 지킨다. Node·빌드 단계가 없다. ethers 는 저장소에 넣은 UMD 파일 하나다. | README 실행 절차 그대로 |
| G8 | 함께 고치는 작은 한계: 상태 인덱스 겹침 확인(T4), 재연결 전 이전 증명 폐기 확인(B4 의 앱 계층 대응), 요청 번호 만료(지금은 만료가 없다 — `app/world.py:189-202`), 담당자 결정에 사유·이름 기록(A7 일부), 정지 가맹점 정산 보류(T6 일부), 단말에 수급자 쪽 거절 사유를 보이지 않기(지금은 "폐기된 자격증명" 사유가 단말에 뜬다 — `app/world.py:558`, `app/web/app.js:555`). | 8.2 |

### 1.2 비목표 — 이번에 하지 않는 것

| # | 하지 않는 것 | 이유 | 대신 하는 것 |
|---|---|---|---|
| N1 | 실제 본인인증(휴대폰 본인확인·모바일 신분증·공동인증서) | 인증 사업자 계약과 심사가 필요하고, 시연 서버에 실명 확인을 붙이면 개인정보 처리 범위가 커진다. | 데모 주민 4명 중 한 명을 고르는 **모의 본인확인**. 화면에 "시연용 모의 본인확인"을 항상 표시한다. |
| N2 | 영구 DB(SQLite 등) | "Python 만으로 실행" 원칙. 그리고 개인정보 저장소를 새로 만들면 보관·파기 설계(B5 법률 검토 전)가 먼저다. | 기관 기록은 메모리. 대신 재시작 뒤에도 틀리면 안 되는 판단(잔액, 재연결 전 이전 증명 폐기 여부, 소각 대상 주소, 정산 대기액, 예산 합계, 시민 이용 내역)은 **체인에서 다시 읽는다**(4.4 `chain_index`). |
| N3 | 컨트랙트 수정·재배포 | B1(은행 단독 `grant`·`rebind`)·B2·B3 는 ch5 5.2 의 3단계 과제이고, 운영 지갑 테스트 POL 이 재배포 하한(1.2 POL)보다 적다(ch5 "테스트넷 재배포 비용"). | 현재 ABI 그대로. 앱 계층에서 막을 수 있는 것만 막는다(G8). |
| N4 | 네이티브 앱·보안 칩(Secure Enclave/StrongBox) 키 보관 | 웹 앱 범위. 결제 키(secp256k1)는 폰 보안 칩이 지원하지 않는다(학습자료 체크리스트 8). | WebCrypto non-extractable 키 + 결제 키 암호화 보관(6.1·6.2). |
| N5 | OpenID4VCI/VP 완전 구현, DID, 표준 Status List | 메타데이터·발급 엔드포인트 규격까지 가면 범위가 두 배다. T3·T5 는 그대로 남는다. | 형식만 닮게: 키 소유 증명 JWT(`openid4vci-proof+jwt`), 서버 발급 nonce. |
| N6 | QR 코드 생성·카메라 스캔 | 별도 라이브러리(생성기·디코더)와 카메라 권한이 필요하고, iOS Safari 에는 `BarcodeDetector` 가 없다. | 단말에 뜬 **6자리 결제 번호**를 시민이 입력. |
| N7 | 실제 원화 정산·은행 이체 | 은행 내부 시스템 연동 영역. | `settle` 은 체인 기록만 남기고, 원화 이체 번호는 "모의이체-…"로 표시. |
| N8 | 여러 발급기관(다른 구청) | `World._verify` 가 발급기관 하나만 해석한다(`app/world.py:477-487`). | 신뢰 목록 화면은 목록 구조로 만들되 등록 기관은 서구청 하나. |
| N9 | 사용자별 관리자 계정·2단계 인증 | 시연 서버. | 역할별 공용 비밀번호(.env) + 로그인 때 담당자 이름 기록. |
| N10 | 결제 비밀번호(PIN)·생체 인증 | 6자리 PIN 을 브라우저 안에서 키 암호화에 쓰면 오프라인 대입으로 바로 풀린다. 서버 검증형 PIN 은 서버 계정 체계가 필요하다. | 결제마다 가게 이름·금액을 보여 주는 승인 화면에서 직접 누른다. |
| N11 | 지갑 백업(복구 문구 12단어) | 복지 수급 가구에 복구 문구 보관을 요구하지 않는다. | **재발급 + 재연결(rebind)** 로 남은 잔액을 새 지갑으로 옮긴다(2.1 S11, 6.4). |
| N12 | 다국어, 접근성 인증 심사 | 범위 밖. | 라벨·명도 대비·키보드 조작·`prefers-reduced-motion` 등 기본 접근성. |

---

## 2. 사용자와 여정

등장인물은 모두 데모 값이다. 데모 주민은 `/demo` 의 내장 지갑("김보호 (데모)", `DEMO_SUBJECT` — `app/world.py:38`)과 가구 번호가 겹치지 않게 따로 둔다. 겹치면 같은 가명 번호가 나와 `/demo` 와 시민 앱이 서로의 지급을 `AlreadyGranted`·`rebind` 로 건드린다.

| 주민 번호 | 표시 이름 | 사는 곳 | 가구 | 모의 판정 결과 | 가구 식별자(구청 내부) |
|---|---|---|---|---|---|
| R-101 | 박서연 (데모) | 서구 | 아이 1명(2016년생) · 한부모 · 소득 하위 | 대상 · 아동 1명 | `household-app-0101` |
| R-102 | 이도윤 (데모) | 서구 | 아이 3명 · 다자녀 · 소득 하위 | 대상 · 아동 3명 | `household-app-0102` |
| R-103 | 정민준 (데모) | 서구 | 아이 1명 · 소득 기준 초과 | 대상 아님 — 소득 기준 초과 | `household-app-0103` |
| R-104 | 최지아 (데모) | 수성구 | 아이 2명 · 저소득 | 대상 아님 — 서구청 관할 아님 | `household-app-0104` |

### 2.1 시민 (박서연 — 시민 앱 `/app`)

화면 문구는 시민이 보는 그대로 적는다. 오류 코드별 문구는 부록 A 에 모았다.

| 단계 | 화면 | 시민이 하는 일 | 화면 문구(요지) | 뒤에서 일어나는 일 |
|---|---|---|---|---|
| S1 지원 찾기 (선택) | `#/find` | 사는 곳·아이 나이·가구 상황·이야기를 적고 [받을 수 있는 지원 찾기] | "받을 수 있는 지원 3가지를 찾았습니다." 카드마다 이유와 "신청할 때 보여줄 사실". 아동급식 카드에만 [이 앱으로 신청하기], 나머지는 "복지로에서 신청할 수 있습니다. 이 앱에서는 아직 신청할 수 없습니다." | `POST /api/citizen/match` → `matching.match` (기존, 키 없으면 규칙 기반). 로그인 필요 없음. |
| S2 지갑 만들기 | `#/setup` | 첫 실행에서 [지갑 만들기] | "지갑 열쇠 두 개를 이 폰 안에서 만듭니다. 열쇠는 폰 밖으로 나가지 않고, 구청·은행도 볼 수 없습니다." 완료: "지갑을 만들었습니다." 아래 작게 "브라우저 데이터를 지우면 지갑도 지워집니다. 지워져도 구청에서 증명을 다시 받으면 남은 지원금을 되찾을 수 있습니다." | 브라우저가 P-256 보유자 키(non-extractable)·secp256k1 결제 키·감싸기 키를 만들어 IndexedDB 에 저장(6.1·6.2). 서버 호출 없음. |
| S3 본인 확인 (모의) | `#/verify-id` | 데모 주민 카드 중 하나를 고른다 | 띠: "시연용 모의 본인확인입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증으로 확인합니다." 완료: "박서연 님, 확인되었습니다." | `POST /api/citizen/office/session` → 세션 쿠키(구청 창구 경로 한정). |
| S4 증명 발급 신청 | `#/credential/request` | [신청하기] | "서구청이 가구 정보를 확인해 아동급식 지원 대상인지 판단합니다. 승인되면 증명이 이 폰에 저장됩니다." "지갑 확인 번호 3F9A 1C2E — 구청 담당자 화면에도 같은 번호가 보입니다." | 브라우저가 공개키 JWK + 키 소유 증명 JWT 를 보낸다(6.1). 서버는 신청을 대기열에 넣고 모의 판정 결과를 붙인다. |
| S5 구청 확인 대기 | `#/credential/request` | 기다린다(앱이 3초마다 확인) | 단계 표시 "신청함 → 서구청 확인 중 → 결과". 승인: "서구청이 증명을 발급했습니다. [증명 받기]". 반려: "서구청이 신청을 반려했습니다." + 담당자가 적은 사유 | `GET /api/citizen/office/me` |
| S6 증명 보관 | `#/credential` | [증명 받기] | "증명을 이 폰에 저장했습니다." 카드: "아동급식 지원 자격 증명 · 대구광역시 서구청 · 12월 30일까지". 담긴 정보 10가지는 이 폰에서만 펼쳐 볼 수 있다. | 증명을 받아 `cnf.jwk` 가 내 보유자 키인지 확인 → 암호화 저장 → 수령 확인(`ack`) → 서버 사본 삭제. |
| S7 지원 신청 (동의·제시) | `#/apply` | 지원 내용 확인 → 보낼 정보 확인 → 동의 체크 → [동의하고 신청] | 1) "대구 아동급식 지원 · 아동 1명당 월 150,000원 · 서구 급식카드 가맹점에서 · 1회 9,000원까지" 2) "iM뱅크에 보낼 정보 4가지" — 항목마다 이유(아래 표). "보내지 않는 정보 6가지(이 폰에만 남습니다): 보호자 이름, 아이 이름, 아이 출생연도, 사는 구·군, 가구 소득 구간, 한부모 가구" 3) 체크 "위 4가지를 iM뱅크에 보내는 데 동의합니다." 진행: "iM뱅크가 증명이 진짜인지, 폐기되지 않았는지 확인하고 있습니다." 결과: "지원금 150,000원이 들어왔습니다. iM뱅크는 이름이나 소득을 모른 채 자격만 확인했습니다." | 요청 번호 받기(주소에 묶임) → 브라우저가 제시물(KB-JWT)과 주소 증명 서명을 만든다 → 서버가 6단계 검증(기존 `World._verify`) → `grant`. 브라우저는 "제시 기록"(항목 이름만)을 남긴다. |
| S8 잔액 확인 | `#/home` | 앱을 연다 | "쓸 수 있는 지원금 150,000원" · "서구 아동급식카드 가맹점 259곳 · 1회 9,000원까지 · 12월 30일까지" | `GET /api/citizen/wallet/{주소}` → `spendableBalanceOf`, `grantRef` 상태 |
| S9 가맹점 결제 | `#/pay` | 가게 단말의 6자리 번호 입력 → 확인 화면 → [결제 승인] | "가게 단말에 뜬 결제 번호 6자리를 입력하세요" → "○○식당에 8,000원을 결제할까요? 결제 후 남는 금액 142,000원" → "결제했습니다 · 승인번호 A9C1E2F0" | 서버가 만든 EIP-712 결제 의사를 브라우저가 확인(금액·가게 주소·수급자 주소)한 뒤 서명 → 서버가 `payWithSig` 대납 제출(6.2). |
| S10 이용 내역 | `#/history` | 목록을 본다 | "+150,000원 지원금 지급", "−8,000원 ○○식당 · 승인 A9C1E2F0", 별도 탭 "보낸 정보 기록: 10월 6일 iM뱅크에 4가지" | 체인 이벤트에서 다시 만든 내역(4.4) + 브라우저의 제시 기록 |
| S11 폰 분실·브라우저 초기화 | `#/recover` | 새 폰(또는 지워진 브라우저)에서 [폰을 바꿨거나 지갑이 지워졌어요] → 새 지갑 → 본인 확인 → 사유 선택 → [예전 증명 멈추고 다시 받기] → 구청 승인 → 증명 받기 → 지원 신청 | "예전 폰에 남은 증명을 바로 멈춥니다. 예전 폰으로는 결제할 수 없게 됩니다. 남은 지원금은 새 증명을 받은 뒤 이 폰으로 옮겨집니다." 결과: "남은 지원금 142,000원을 이 폰으로 옮겼습니다. 새로 지급된 돈은 없습니다." | 재발급 신청(`revoke_now`) 순간 구청이 이전 증명을 폐기 → 결제가 체인에서 멈춤 → 승인 후 새 증명으로 신청 → 서버가 이전 증명 폐기를 체인에서 확인하고 `rebind`(6.4). |

지원 신청 때 보내는 4가지와 시민에게 보이는 이유(지금 `/demo` 의 설명 `app/web/app.js:430` 을 그대로 쓴다):

| 항목 | 이유(화면 문구) |
|---|---|
| 아동급식 지원 대상 | "지원 대상인지 확인합니다. '예/아니오'만 보냅니다." |
| 사는 시·도 | "대구 시민 대상 사업입니다. 구·군은 보내지 않습니다." |
| 사업 전용 가명 번호 | "같은 가구가 이번 기간에 두 번 받지 않게 확인하는 번호입니다. 이름이나 주민번호와 연결되지 않습니다." |
| 지원 대상 아동 수 | "지원금은 아동 1인 기준이라 액수 계산에 필요합니다. 3명 이상은 '3'으로 묶어 가구가 드러나지 않게 합니다." |

시민 앱은 필요 없는 항목을 보내는 선택지를 두지 않는다. 필요 이상 공개 경고는 다른 지갑이 보낼 경우를 위해 은행 쪽 검증에 그대로 남기고(`app/world.py:512`, `:528` 의 `over_disclosed`), 그 시연은 `/demo` 에 있다.

**상태 띠(홈 화면 위)** — 결제가 막히는 이유를 시민이 결제를 시도하기 전에 알 수 있게 한다. `GET /api/citizen/wallet/{주소}` 의 `blocked_reason` 으로 고른다.

| 상태 | 문구 | 버튼 |
|---|---|---|
| 증명 폐기됨 (`CredentialRevoked`) | "서구청이 증명을 폐기해 지원금 사용이 멈췄습니다. 가구 상황이 바뀌었다면 서구청에 문의해 주세요." | [서구청 문의 안내] |
| 서명키 폐기 (`UntrustedIssuerKey`) | "서구청 서명이 바뀌어 증명을 새로 받아야 합니다. 새 증명을 받으면 남은 지원금을 다시 쓸 수 있습니다." | [증명 다시 받기] |
| 발급기관 정지 (`IssuerInactive`) | "지금은 지원금을 쓸 수 없습니다. 대구시가 발급기관을 확인하고 있습니다." | — |
| 사업 종료 | "지원 기간이 끝났습니다. 남은 금액 ○원은 반납되었습니다." (소각 전이면 "반납 처리 중입니다.") | — |
| 시연 초기화 감지 | "시연 환경이 새로 시작되어 이 증명은 더 이상 쓸 수 없습니다. 증명을 다시 신청해 주세요." | [증명 다시 신청] |

**실패 경우**

| 상황 | 시민이 보는 것 | 처리 |
|---|---|---|
| 보안 연결이 아닌 주소(예: 같은 와이파이의 `http://192.168.0.5:8700`) | "이 주소에서는 지갑을 만들 수 없습니다. https 주소나 이 컴퓨터(127.0.0.1)에서 열어 주세요." | `crypto.subtle` 은 보안 컨텍스트에서만 있다(6.5). |
| IndexedDB 를 못 씀(사생활 보호 모드 등) | "이 브라우저에서는 지갑을 저장할 수 없습니다. 사생활 보호 모드를 끄고 다시 열어 주세요." | 지갑 만들기 중단. |
| 저장 공간 보존 요청 거절 | "브라우저가 저장 공간을 정리하면 지갑이 지워질 수 있습니다. 지워져도 재발급으로 잔액을 되찾을 수 있습니다." | `navigator.storage.persist()` 결과로 판단, 진행은 허용. |
| 이미 확인 중인 신청이 있음 | "이미 서구청이 확인 중인 신청이 있습니다." | `REQUEST_PENDING` |
| 구청 반려 | "서구청이 신청을 반려했습니다: 서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요." | 담당자 사유를 그대로 보인다. |
| 증명 받기 중 저장 실패 | "증명을 저장하지 못했습니다. [다시 받기]를 눌러 주세요." | 수령 확인(ack)을 보내지 않아 서버 사본이 24시간 남는다. |
| 받은 증명이 내 키에 묶여 있지 않음 | "이 증명은 이 지갑 것이 아닙니다. 서구청에 문의해 주세요." | 저장하지 않는다(서버 오류·변조 방어). |
| 지원 신청 시간 초과·서명 문제 | "신청 확인 시간이 지났습니다. 다시 눌러 주세요." | 새 요청 번호로 한 번 자동 재시도 후 안내. |
| 이미 받은 가구 | "이번 기간 지원금은 이미 받으셨습니다. 남은 금액 ○원" | `already_granted` |
| 이전 증명이 아직 폐기되지 않음 | "예전 증명이 아직 정리되지 않아 지원금을 옮기지 못했습니다. 서구청에 '예전 증명 폐기'를 요청해 주세요." | `PREVIOUS_NOT_REVOKED` (6.4) |
| 결제 번호 없음 / 만료 | "결제 번호를 찾을 수 없습니다. 가게 단말의 번호를 다시 확인해 주세요." / "결제 시간이 지났습니다. 가게에 다시 요청해 주세요." | `PAYMENT_CODE_UNKNOWN` / `PAYMENT_EXPIRED` |
| 서명 직전 다른 결제가 먼저 됨(결제 nonce 바뀜) | 시민에게는 보이지 않음 | `STALE_NONCE` → 같은 가게·같은 금액인지 확인 후 한 번 자동 재서명 |
| 결제 거절 | 부록 A (예: "잔액이 부족합니다. 남은 금액 5,000원") | `ok:false` |

### 2.2 서구청 발급 담당자 (관리자 콘솔 `/admin`, 역할 `issuer`)

| 단계 | 화면 | 하는 일 | 화면 문구·표시 | 뒤에서 |
|---|---|---|---|---|
| I1 로그인 | `#/login` | 역할 "서구청 발급 담당" 선택, 담당자 이름, 비밀번호 | 첫 화면: "처리할 발급 신청 2건" | `POST /api/admin/session` |
| I2 발급 신청 대기열 | `#/issuer/requests` | 목록에서 신청을 연다 | 표: 신청 시각 · 신청인 · 종류(신규 / 재발급·분실) · 모의 판정 · 지갑 확인 번호 | `GET /api/admin/issuer/requests?status=pending` |
| I3 신청 검토 | 같은 화면 오른쪽 상세 | 가구 정보와 판정을 확인 | "모의 판정: 대상 · 아동 1명 (실서비스: 사회보장정보시스템 판정 결과)". 재발급이면 "현재 유효 증명 #2876543210 — 분실 신고로 이미 폐기됨" 또는 "승인하면 자동 폐기됩니다". "지갑 확인 번호 3F9A 1C2E — 신청인 화면의 번호와 같은지 확인하세요." | — |
| I4 발급 / 반려 | 상세의 [발급 승인] / [반려…] | 승인하거나, 사유를 골라 반려 | 승인: "발급했습니다. 증명 #2876543210 · 체인 기록 없음(발급은 체인에 쓰지 않습니다)". 재발급이면 "이전 증명 #… 폐기 · 체인 기록 1건". 반려: 사유 목록(서구 주민 아님 / 소득 기준 초과 / 서류 확인 필요 — 구청 방문 / 직접 입력) | `POST …/approve` · `…/reject` |
| I5 발급 대장 | `#/issuer/ledger` | 상태별로 찾는다 | 표: 증명 번호 · 발급일 · 가구(이름 가운데 가림) · 기간 · 상태(유효/폐기) · 서명키 | `GET /api/admin/issuer/ledger` |
| I6 폐기 | 대장 행의 [폐기…] | 사유를 고르고 확인 | 확인창: "폐기는 되돌릴 수 없습니다. 이 증명으로 받은 지원금 사용도 바로 멈춥니다." 결과: "폐기했습니다 · 체인에는 폐기 비트 하나만 켜졌습니다." 대장에 없는 번호(서버 재시작 뒤)는 [번호로 폐기]에서 따로 입력 | `POST /api/admin/issuer/ledger/{idx}/revoke` |
| I7 서명키 관리 | `#/issuer/keys` | 정기 교체 / 유출 대응 교체 / 과거 키 폐기 | 키마다 "이 키로 발급한 유효 증명 N건". 정기 교체: "이전 키로 발급한 증명은 계속 쓸 수 있습니다." 유출 대응: "이전 키로 발급한 증명 N건과 그 지원금 사용이 바로 멈춥니다. 해당 가구는 재발급을 받아야 합니다." | 기존 `World.rotate_issuer_key`·`retire_issuer_key` (`app/world.py:572-593`) |

실패 경우: 판정 "대상 아님"인데 승인 → "판정 결과가 '대상 아님'이라 발급할 수 없습니다."(`NOT_ELIGIBLE`). 다른 담당자가 먼저 처리 → "이미 처리된 신청입니다."(`REQUEST_CLOSED`). 대구시가 서구청을 정지한 상태에서 폐기 → "대구시가 서구청을 신뢰 목록에서 정지해 폐기할 수 없습니다."(`IssuerInactive` — `CredentialRegistry.sol:120`). 이미 폐기된 증명 → "이미 폐기된 증명입니다."(`AlreadyRevoked`).

### 2.3 iM뱅크 집행 담당자 (역할 `operator`)

| 단계 | 화면 | 하는 일 | 화면 문구·표시 | 뒤에서 |
|---|---|---|---|---|
| O1 지원 신청 결과 | `#/operator/applications` | 오늘 들어온 신청과 거절 사유를 본다 | 표: 시각 · 가명 주소 · 결과(지급 / 재연결 / 이미 받음 / 거절 / 보류) · 금액 · 실패 단계. 상세: 6단계 확인 결과(기존 `VERIFY_STEPS`, `app/world.py:56-63`), 받은 값(필요 항목만), "필요 이상 받은 항목: 보호자 이름 — 요건 확인에 쓰지 않으며 값은 저장하지 않았습니다." | `GET /api/admin/operator/applications` |
| O2 지급 내역 | `#/operator/grants` | 지급·잔액·근거 증명 상태 확인 | 표: 가명 주소 · 지급액 · 현재 잔액 · 근거 증명(유효/폐기) · 서명키 신뢰 · 지급 시각 | `GET /api/admin/operator/grants` (체인 기준) |
| O3 가맹점 허용 목록 | `#/operator/merchants` | 가맹점 검색·상태 확인 | 표: 가맹점 · 업종 · 주소 · 출처(공공데이터 / 모의 / 실데이터) · 상태(정상/정지) · 정산 대기액 | `GET /api/admin/operator/merchants` |
| O4 부정 의심 검토 | `#/operator/review` | [지난 30일 결제 분석] → 대기열에서 하나씩 열어 결정 | 안내: "모의 가맹점 120곳의 한 달치 모의 거래와 실제 결제를 함께 분석합니다(시연)." 카드: 등급(정지 권고 / 확인 필요), 이유(값·기대값), 이전 결정. 버튼 [이용 정지…] [이상 없음…] [정지 해제…] — 모두 사유 필수, 정지는 "결제 기록을 직접 확인했습니다" 체크 필수. 결과: "정지를 체인에 반영했습니다. 이 가맹점 단말에서 결제가 거절됩니다." | `POST /api/admin/operator/fraud/scan`, `…/merchants/{id}/suspend` 등 — AI 는 권고만, 정지는 사람(기존 원칙 `app/world.py:758-759`) |
| O5 정산 | `#/operator/settlement` | 정산 대기 가맹점을 골라 [정산…] | 표: 가맹점 · 대기액 · 결제 건수 · 상태(정지 가맹점은 "보류"). 확인창: "8,000원을 원화로 이체했다고 기록합니다(모의 이체 번호). 체인에 정산 기록이 남고 대기액이 0이 됩니다." | `POST /api/admin/operator/settlements/{shop_id}` → `settle` |
| O6 사업 종료 처리 | `#/operator/program` | 종료일·남은 일수·유통 잔액 확인 → (로컬) [시연: 체인 시각을 종료일 뒤로] → [미사용 잔액 소각] | "사업 종료일 12월 30일 · 85일 남음 · 유통 잔액 584,000원 · 수급 주소 3곳". 소각 결과: "미사용 잔액 576,000원을 소각(반납)했습니다 · 주소 3곳". 테스트넷: "테스트넷에서는 체인 시각을 옮길 수 없습니다. 종료일이 지난 뒤 [미사용 잔액 소각]을 누르세요." | `POST …/program/advance-to-end`(로컬 전용), `…/program/burn` → `burnExpired(모든 수급 주소)` |

실패 경우: 정지 가맹점 정산 → "정지된 가맹점은 정산을 보류합니다. 검토를 마치고 정지를 해제한 뒤 정산하세요."(`SETTLE_HELD` — 컨트랙트는 막지 않는다, 10장). 그사이 결제가 더 들어옴 → "그사이 결제가 더 들어와 금액이 바뀌었습니다. 새 금액을 확인해 주세요."(`AMOUNT_CHANGED`). 대기액 0 → "정산할 금액이 없습니다."(`NothingToSettle`). 종료 전 소각 → 버튼 비활성 + "사업 기간이 아직 끝나지 않아 소각할 수 없습니다."(`ProgramNotEnded`). 사유 5자 미만 → "사유를 5자 이상 적어 주세요."(`NOTE_REQUIRED`).

### 2.4 대구시 담당자 (역할 `city`)

| 단계 | 화면 | 하는 일 | 화면 문구·표시 | 뒤에서 |
|---|---|---|---|---|
| C1 발급기관 신뢰 목록 | `#/city/issuers` | 기관 상태 확인, [정지…] / [재개…] | 표: 기관 · 상태 · 현재 서명키 지문 · 관리 계정. 정지 확인창: "정지하면 서구청 증명으로 하는 지원 신청·결제가 모두 멈추고, 서구청의 폐기도 막힙니다." 사유 필수 | `setIssuerActive` (governor) — 정지 효과는 `isTrustedKey` 가 `active` 를 함께 보기 때문(`CredentialRegistry.sol:134-136`) |
| C2 예산 현황 | `#/city/budget` | 지급·결제·정산·소각 합계와 대조식 확인 | 숫자 6개: 지급 합계 · 결제 합계 · 정산 합계 · 소각(반납) 합계 · 유통 잔액 · 정산 대기 합계. 대조식(✓/✕): ① 지급 − 결제 − 소각 = 유통 잔액(`totalSupply`) ② 소각 이벤트 합계 = `expiredTotal` ③ 결제 − 정산 = 가맹점별 정산 대기액 합계 ④ (설정 시) 지급 합계 ≤ 사업 예산 — "컨트랙트에는 발행 상한이 없어 이 비교는 화면 계산입니다(B1)" | `GET /api/admin/budget` (체인 이벤트 기준) |

실패 경우: 이미 정지된 기관을 정지 → "이미 정지된 발급기관입니다."(`ALREADY_SUSPENDED`). 대조식이 ✕ 이면 차이 금액과 "감사 메뉴에서 이벤트를 확인하세요"를 함께 보인다.

### 2.5 감사 (역할 `auditor`, 읽기 전용)

| 단계 | 화면 | 하는 일 | 표시 |
|---|---|---|---|
| A1 예산 대조 | `#/audit/budget` | 대구시와 같은 대조식을 본다 | 같은 숫자와 ✓/✕, 기준 블록 번호 |
| A2 체인 기록 조회 | `#/audit/chain` | 종류·가명 주소·블록으로 걸러 본다 | 표: 블록 · 시각 · 이벤트 · 인자 · 트랜잭션(테스트넷이면 Polygonscan 링크) · 형식 검사(인자가 주소·bytes·정수·불리언뿐인가 — `app/evidence.py` `privacy_check`) |
| A3 관리 조치 기록 | `#/audit/actions` | 누가 언제 무엇을 했는지 본다 | 표: 시각 · 기관 · 담당자 이름 · 조치(발급 승인, 반려, 폐기, 키 교체, 가맹점 정지·해제, 이상 없음, 정산, 발급기관 정지·재개, 소각) · 대상 · 사유 · 트랜잭션 |

감사 역할은 로그인·로그아웃 말고 어떤 POST 도 할 수 없다(5.6, `test_auditor_cannot_change_anything`).

### 2.6 가맹점 (가맹점 단말 `/pos`)

| 단계 | 화면 | 하는 일 | 화면 문구·표시 | 뒤에서 |
|---|---|---|---|---|
| P1 단말 로그인 | `#/login` | 가게 이름 검색 → 선택 → 단말 PIN | "○○식당 단말" | `POST /api/pos/session` |
| P2 결제 요청 | `#/sale` | 금액 입력(키패드, 빠른 금액 버튼) → [결제 요청] | "1회 9,000원까지" 안내. 한도 초과 입력이면 버튼 비활성 | `POST /api/pos/payment-requests` |
| P3 시민 승인 대기 | `#/waiting/{id}` | 손님에게 번호를 보여 준다 | 큰 글씨 "482 913", "손님 휴대폰의 대구 증명지갑 › 결제하기에 이 번호를 입력해 주세요", 남은 시간 2:59, [취소] | 1초마다 `GET /api/pos/payment-requests/{id}` |
| P4 승인 확인 | 같은 화면 | 결과를 보고 [새 결제] | 승인: "결제 승인 8,000원 · 승인번호 A9C1E2F0" (손님 정보 없음). 거절: "결제되지 않았습니다. 고객 쪽 사유입니다 — 고객 화면을 확인해 주세요." 만료: "시간이 지나 결제 요청을 닫았습니다." 손님 취소: "고객이 결제를 취소했습니다." | — |
| P5 오늘 매출·정산 | `#/today` | 하루 마감 때 본다 | "오늘 3건 · 24,000원", 승인 목록(승인번호·금액·시각), "정산 대기 24,000원", "정산 완료 0원 · 마지막 정산 —" | `GET /api/pos/me`, `/api/pos/sales` (체인 기준) |

**단말에 보이는 거절 사유는 가맹점 쪽 사유만 구체적으로 적는다.** 수급자 쪽 사유(증명 폐기, 서명키 폐기, 발급기관 정지, 서명 오류)는 "고객 쪽 사유"로만 보인다 — 가게가 "이 손님의 자격이 폐기됐다"는 사실을 알게 되면 낙인이 된다. 잔액 부족은 일반 카드 단말처럼 "잔액 부족"으로 보인다. 지금 `/demo` 는 사유를 그대로 보여 준다(`app/world.py:558`, `app/web/app.js:555`) — `/demo` 는 그대로 둔다.

정지된 가맹점: 단말 위에 "이용 정지 중 — iM뱅크 부정사용 검토로 결제를 받을 수 없습니다. 문의: iM뱅크(시연)" 띠, [결제 요청] 비활성(`SHOP_SUSPENDED`). 요청을 만든 뒤 승인 전에 정지되면 체인이 `MerchantNotAllowed` 로 거절하고 단말에 "이 단말은 지금 결제를 받을 수 없습니다. iM뱅크에 문의해 주세요."가 뜬다.

---

## 3. 화면 목록

### 3.1 공통 원칙

- **할 일이 첫 화면이다.** 시민 홈은 잔액과 "다음에 할 일" 버튼 하나, 관리자 콘솔은 역할별 "처리할 일 n건", 단말은 금액 키패드다. 시스템 구성도·체인 단 같은 설명 그림은 넣지 않는다.
- **체인 기록은 근거로만** 보인다: 관리자 조치 결과 줄의 "체인 기록 0xab12…(블록 312)", 감사 화면, 시민 이용 내역 상세의 [기록 보기](테스트넷에서만 Polygonscan 링크). 트랜잭션 수·가스·"개인정보 0" 같은 카운터는 `/demo` 에만 있다.
- **세 앱은 같은 공용 모듈을 쓴다** — `app/web/shared/ui.js`(`h()`·`fill()`·`api()`·`toast()`·`confirmDialog()`·해시 라우터, 지금 `app/web/app.js:74-116` 의 도우미를 옮겨 다듬은 것), `shared/base.css`(색·글꼴·버튼·표).
- **CSP 를 지키는 마크업**: 인라인 `<script>`·`onclick=""`·`style=""` 속성을 쓰지 않는다. 동적 스타일은 클래스나 `el.style.x = …`(CSSOM, CSP 허용)로. DOM 은 `textContent` 로만 채운다(`innerHTML` 금지) — 지금 `h()` 가 이미 그렇다(`app/web/app.js:84`).
- **글꼴**: 시스템 글꼴(`-apple-system, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif`). 외부 글꼴을 부르지 않아 CSP 를 `'self'` 로 닫을 수 있고 오프라인에서도 같다. `/demo` 는 지금처럼 Google Fonts 를 쓴다.
- **접근성**: 모든 입력에 `<label>`, 대비 4.5:1 이상, 터치 영역 44px 이상, 키보드로 전부 조작, `aria-live` 로 결과 알림, `prefers-reduced-motion` 존중.
- **시험용 선택자**: 3.7 의 `data-testid` 는 꾸러미 사이의 계약이다. 이름을 바꾸면 E2E(WP5)가 깨진다.

### 3.2 시민 앱 `/app` (모바일 우선, 폭 360–480px, 아래 탭: 홈 · 결제 · 내역 · 내 증명)

| 경로 | 화면 | 구성 요소 | 상태 |
|---|---|---|---|
| `#/welcome` | 첫 화면(지갑 없음) | 소개 한 줄("서류 대신 필요한 사실만 보여 주고 지원을 받습니다"), [시작하기], [폰을 바꿨거나 지갑이 지워졌어요] | 지갑 없음 |
| `#/setup` | 지갑 만들기 | 진행 표시, 결과, 저장 경고 | 만드는 중 / 완료 / 보안 연결 아님 / 저장 불가 |
| `#/home` | 홈 | 잔액 카드, 상태 띠, "다음에 할 일" 버튼, 최근 내역 3줄 | 3.2.1 상태 기계 |
| `#/find` | 지원 찾기 | 입력 폼(구·군 선택, 아이 나이, 상황 태그, 이야기), 결과 카드, 엔진 칩("AI" / "규칙 기반"), 샘플 데이터 표시 | 입력 / 찾는 중 / 결과 / 실패 |
| `#/verify-id` | 본인 확인(모의) | 모의 안내 띠, 데모 주민 카드 4개 | 선택 전 / 확인됨 |
| `#/credential/request` | 증명 신청·대기 | 확인 항목 설명, 지갑 확인 번호, [신청하기], 진행 단계 표시, 반려 사유 | 신청 전 / 확인 중 / 승인(받기 대기) / 반려 |
| `#/credential` | 내 증명 | 증명 카드(발급기관·유효기간·상태 칩), 담긴 정보 펼치기, [증명 다시 받기], 보낸 정보 기록 | 유효 / 폐기됨 / 만료 / 서명키 교체 / 시연 초기화 |
| `#/apply` | 지원 신청 | 1단계 지원 내용, 2단계 보낼 정보·보내지 않는 정보·동의 체크, 3단계 진행, 결과 카드, [자세히](6단계 확인을 쉬운 말로) | 안내 / 동의 / 확인 중 / 지급 / 이미 받음 / 재연결 / 거절 / 보류 |
| `#/pay` | 결제 | 6자리 번호 입력(`inputmode="numeric"`, `autocomplete="one-time-code"`), 확인 화면(가게·금액·결제 후 잔액), [결제 승인]/[취소], 결과 | 입력 / 조회 중 / 확인 / 서명·제출 중 / 승인 / 거절 / 만료 |
| `#/history` | 이용 내역 | 탭: 돈(지급·결제·연결·반납) / 보낸 정보 기록, 행 상세 | 비어 있음 / 목록 |
| `#/settings` | 설정·도움 | 지갑 번호(짧게), 지갑 확인 번호, 저장 상태, [이 기기 지갑 지우기](두 번 확인), 구청 창구 로그아웃, 도움말 | — |
| `#/recover` | 폰 분실·초기화 | 4단계 안내(새 지갑 → 본인 확인 → 예전 증명 멈추고 다시 받기 → 지원 신청), 사유 선택 | 단계별 |

#### 3.2.1 시민 앱 상태 기계 (홈의 "다음에 할 일")

```
NO_WALLET ──지갑 만들기──▶ READY ──본인확인·신청──▶ REQUEST_PENDING ──승인──▶ CREDENTIAL_READY ──받기──▶ HAS_CREDENTIAL
                                                    └──반려──▶ READY(사유 표시)                                │
                                                                                         지원 신청 ◀──────────┘
                                                                                             ▼
                                                                                         ENROLLED (잔액·결제)
 덧씌우는 상태(ENROLLED·HAS_CREDENTIAL 위): REVOKED · KEY_UNTRUSTED · ISSUER_SUSPENDED · PROGRAM_ENDED · WORLD_RESET
```

| 상태 | 홈의 버튼 |
|---|---|
| READY | [서구청에 증명 신청하기] (본인 확인으로 이어짐) |
| REQUEST_PENDING | [신청 상태 보기] |
| CREDENTIAL_READY | [증명 받기] |
| HAS_CREDENTIAL | [아동급식 지원 신청하기] |
| ENROLLED | [결제하기] |
| REVOKED·KEY_UNTRUSTED | [증명 다시 받기] / 안내 |

`WORLD_RESET` 판정: 증명의 `status.status_list.uri`(`evm:{chain_id}:{registry}#{kid}` — `app/world.py:398`)가 `GET /api/citizen/program` 의 `chain.chain_id`·`chain.registry` 와 다르면 이전 시연 환경의 증명이다.

### 3.3 관리자 콘솔 `/admin` (데스크톱 우선, 태블릿 가로까지)

공통 틀: 위 띠(역할 배지 · 담당자 이름 · 로그아웃 · 개발용 비밀번호 경고), 왼쪽 메뉴(**로그인 응답의 `menus` 에 있는 것만** 그린다), 본문은 "목록 표 + 오른쪽 상세 + 확인창". 상태를 바꾸는 버튼은 모두 확인창을 거치고, 사유가 필요한 조치는 사유 칸이 비면 확인 버튼이 꺼진다. 401 이면 로그인 화면으로("로그인 시간이 지났거나 시연 환경이 초기화됐습니다"), 403 이면 "이 기능은 ○○ 권한이 필요합니다".

| 역할 | 메뉴(경로) | 화면 구성 |
|---|---|---|
| 공통 | `#/login` | 역할 카드 4개, 담당자 이름, 비밀번호, 실패 메시지, 잠금 남은 시간 |
| issuer | `#/issuer/requests` 발급 신청 | 상태 필터(대기/처리됨), 표, 상세(가구 정보·모의 판정·재발급 정보·지갑 확인 번호), [발급 승인] [반려…] |
| issuer | `#/issuer/ledger` 발급 대장 | 상태 필터, 검색(증명 번호·주민 번호), 표, [폐기…], [번호로 폐기] |
| issuer | `#/issuer/keys` 서명키 | 현재 키 카드, 키 목록(지문·사용 중·체인 신뢰·유효 증명 수), [정기 교체] [유출 대응 교체] [과거 키 폐기] |
| operator | `#/operator/applications` 지원 신청 결과 | 결과 필터, 표, 상세(6단계·받은 값·필요 이상 항목) |
| operator | `#/operator/grants` 지급 내역 | 표, 합계 |
| operator | `#/operator/review` 부정 의심 검토 | [지난 30일 결제 분석], 등급별 개수, 대기열 카드, 상세(이유 표·결정 이력), [이용 정지…] [이상 없음…] [정지 해제…] |
| operator | `#/operator/merchants` 가맹점 | 검색, 상태·출처 필터, 표 |
| operator | `#/operator/settlement` 정산 | 정산 대기 표(보류 표시), [정산…], 정산 내역 표 |
| operator | `#/operator/program` 사업 종료 | 종료일·남은 일수·유통 잔액·수급 주소 수, [시연: 체인 시각을 종료일 뒤로](로컬만), [미사용 잔액 소각] |
| city | `#/city/issuers` 발급기관 신뢰 목록 | 표, [정지…] [재개…] |
| city | `#/city/budget` 예산 현황 | 숫자 6개, 대조식 표 |
| auditor | `#/audit/budget` 예산 대조 | 같은 대조식(읽기 전용) |
| auditor | `#/audit/chain` 체인 기록 | 필터(이벤트 종류·주소·블록 범위), 표, 형식 검사 요약 |
| auditor | `#/audit/actions` 관리 조치 기록 | 필터(기관·조치), 표 |

### 3.4 가맹점 단말 `/pos` (태블릿 가로 1024×768 기준, 폰에서도 동작)

| 경로 | 화면 | 구성 요소 | 상태 |
|---|---|---|---|
| `#/login` | 단말 로그인 | 가게 검색, 결과 목록, PIN 입력, 개발용 PIN 안내 | — |
| `#/sale` | 결제 | 금액 표시, 숫자 키패드, 빠른 금액(5,000 · 8,000 · 9,000), [결제 요청], 정지 띠 | 입력 / 한도 초과 / 정지 |
| `#/waiting/{id}` | 승인 대기·결과 | 6자리 번호(3자리씩 띄움), 남은 시간, [취소], 결과 카드, [새 결제] | 대기 / 승인 / 거절 / 만료 / 취소됨 |
| `#/today` | 오늘 매출 | 건수·합계, 승인 목록, 정산 대기액, 정산 완료 합계 | — |

### 3.5 기존 통합 화면 `/demo`

화면·동작은 바꾸지 않는다(7장). 파일만 `app/web/demo/` 로 옮긴다. 8단계 표시, 녹화 모드(`?present=1`, `localStorage` 의 `present`), `처음부터 다시`, 자막·스포트라이트 모두 그대로다.

### 3.6 입구 `/`

카드 세 장(시민 앱 열기 · 기관 담당자 로그인 · 가맹점 단말)과 아래 작은 링크 "기존 통합 시연 화면(/demo)". 대시보드가 아니라 행선지 고르기다. `/?present=…` 처럼 녹화 모드 쿼리가 붙어 오면 `/demo?present=…` 로 307 이동한다 — 발표 대본(`docs/presentation/발표대본.md:105`)·`docs/presentation/build_deck.js:470,772`·`docs/presentation/README.md:37` 에 적힌 `http://127.0.0.1:8700/?present=1` 이 계속 맞게 하려는 것이다. 발표 덱(`docs/deck/index.html:249`)의 쿼리 없는 `http://127.0.0.1:8700` 은 입구로 열린다.

### 3.7 `data-testid` 계약

| 앱 | 선택자 |
|---|---|
| 시민 | `start`, `recover-start`, `wallet-create`, `wallet-ready`, `resident-R-101`(주민 번호별), `request-credential`, `request-status`, `pickup-credential`, `credential-card`, `credential-status`, `apply-start`, `apply-consent`, `apply-submit`, `apply-result`, `balance`, `blocked-reason`, `pay-code-input`, `pay-lookup`, `pay-confirm`, `pay-cancel`, `pay-result`, `history-item`, `reissue-reason`, `reissue-submit`, `wallet-wipe` |
| 관리자 | `login-role-issuer`·`-operator`·`-city`·`-auditor`, `login-staff`, `login-password`, `login-submit`, `nav-<메뉴 키>`(예: `nav-issuer.requests`), `row-<식별자>`(신청 번호·증명 번호·가맹점 ID·기관 kid), `action-approve`, `action-reject`, `action-revoke`, `action-rotate`, `action-retire`, `action-scan`, `action-suspend`, `action-restore`, `action-dismiss`, `action-settle`, `action-advance`, `action-burn`, `action-issuer-suspend`, `action-issuer-resume`, `reason-input`, `confirm-ok`, `confirm-cancel`, `result-line`, `budget-check-<id>`, `event-row`, `action-log-row` |
| 단말 | `pos-shop-search`, `pos-shop-<shop_id>`, `pos-pin`, `pos-login`, `amount-input`, `amount-key-<0-9>`, `request-pay`, `pay-code`, `pay-status`, `pay-cancel`, `new-sale`, `today-total`, `receivable`, `suspended-banner` |

---

## 4. 백엔드 구조

### 4.1 지금 구조에서 풀어야 할 가정

| 가정 | 위치 | 이번에 바꾸는 것 |
|---|---|---|
| 시민 지갑이 하나이고 키를 서버가 든다 | `World.reset` 의 `self.wallet = HolderWallet()` (`app/world.py:270`), `HolderWallet` (`:166-180`) | 그대로 두되 **`/demo` 내장 지갑**으로만 쓴다. 새 흐름은 주소·공개키를 인자로 받는다. |
| 발급 대상이 내장 지갑 보유자 키 · 고정 가구 | `issue()` 의 `holder_jwk=sdjwt.public_jwk(self.wallet.holder_key)` (`:399`), `DEMO_SUBJECT` (`:372`, `:395`, `:412-413`) | `issue_credential(subject, claims, holder_jwk)` 로 일반화. |
| 지급 주소가 내장 지갑 | `enroll()` 의 `self.wallet.address` (`:441-452`) | `grant_for(address, verified)` 로 일반화 + 재연결 전 이전 증명 폐기 확인. |
| 결제 서명을 서버가 한다 | `pay()` 의 `sign_payment(self.wallet.account.key, typed)` (`:552`) | 서명은 받고, 제출만 하는 `submit_payment(…, v, r, s)` 로 분리. |
| 요청 번호가 주소·만료 없는 집합 | `ProgramOperator.nonces: set` (`:189-202`) | `dict` — 주소·만료·용도를 함께 저장. |
| 소각 대상이 내장 지갑 하나 | `burnExpired([self.wallet.address])` (`:808`) | 체인의 `Granted`·`Rebound` 이벤트에서 모은 모든 수급 주소. |
| 상태 인덱스 겹침 확인 없음(T4) | `idx = secrets.randbelow(2**32)` (`:378`) | 발급대장·체인 폐기 비트와 겹치면 다시 뽑는다. |
| 모든 오류가 400 | `demo_error` 처리기 (`app/main.py:41-43`) | `DemoError(code, message, status=400)` — 401·403·404·409·410·429 를 낸다. 기존 호출은 그대로 400. |
| 라우터가 `main.py` 한 파일 | `app/main.py:76-190` | `app/api/` 로 나눈다. 기존 경로는 `api/demo.py` 로 옮기되 경로·응답은 그대로. |

### 4.2 모듈 배치

```
app/
  main.py              앱 생성 · 예외 처리기 · 보안 헤더 미들웨어 · 라우터 등록 · 화면 경로(/ /app /admin /pos /demo)
  config.py            + 관리자 역할별 비밀번호 · 단말 PIN · KB 시각 허용 오차 · DEMO_API_ENABLED · PROGRAM_BUDGET · SSL_*
  world.py             체인 준비 · 기관 객체 · 지갑과 무관한 핵심 동작(4.3) · /demo 내장 지갑 시나리오(얇은 포장)
  api/
    __init__.py
    deps.py            get_world(request) · 세션 의존성(citizen_session · admin_role(*roles) · pos_session) · Origin 검사
    demo.py            기존 /api/* 17개 — main.py 에서 옮김, 경로·요청·응답 그대로
    citizen.py         /api/citizen/*  (구청 창구 /office/* 는 세션 필요, 나머지는 세션 없음)
    admin.py           /api/admin/*    (역할 검사)
    pos.py             /api/pos/*      (단말 세션)
  services/
    __init__.py
    store.py           메모리 상태 저장 구조(4.4) · 만료 정리(sweep)
    sessions.py        토큰 발급·조회·만료, 비밀번호·PIN 비교(hmac.compare_digest), 실패 잠금
    residents.py       데모 주민 4명 · 모의 판정
    issuance.py        키 소유 증명 확인 · 발급 신청 대기열 · 승인/반려 · 수령/수령 확인 · 발급 대장 보기 · 번호로 폐기 · 서명키 보기
    enrollment.py      지원 신청 요청 번호(주소 묶음) · 주소 증명 확인 · 검증 → 지급/재연결 · 지원 신청 기록 · 지급 내역
    payments.py        결제 요청(단말) · 결제 번호 · 결제 의사 데이터 · 서명 확인 · 대납 제출 · 단말 공개 사유 · 매출 · 정산
    oversight.py       부정 의심 검토 대기열·결정 기록 · 발급기관 정지/재개 · 예산 대조 · 감사 이벤트 · 관리 조치 기록
    chain_index.py     체인 이벤트 증분 색인(배포 블록부터, 마지막 읽은 블록 기억) — 재시작 뒤에도 맞아야 하는 화면의 근거
  web/
    index.html         입구(새로 만듦)
    demo/              index.html · app.js · style.css  (지금 app/web/ 의 세 파일을 git mv)
    app/               시민 앱  index.html · app.js · style.css
    admin/             관리자 콘솔  index.html · admin.js · style.css
    pos/               가맹점 단말  index.html · pos.js · style.css
    shared/            ui.js · sdjwt.js · wallet.js · base.css · selftest.html
    vendor/            ethers.umd.min.js (6.17.0) · ETHERS_LICENSE.md · README.md(버전·sha256·받는 명령)
```

`api/*` 는 HTTP 모양(경로·입력 검사·상태 코드)만, `services/*` 는 업무 규칙만, `world.py` 는 체인·기관 키에 닿는 일만 한다. 서비스 함수는 첫 인자로 `world` 를 받고 `with world.lock:` 안에서 일한다(4.5).

`app/main.py` 는 `lifespan` 에서 `app.state.world = world` 를 함께 넣고, 라우터는 `deps.get_world(request)` 로 꺼낸다. 기존 테스트가 `main.world` 객체의 속성을 바꿔 끼우므로(`tests/test_api.py:197`, `:214`) 전역 `world` 도 같은 객체로 유지한다.

### 4.3 World 리팩터링 — 지갑과 무관한 핵심 동작

| 새 메서드(world.py) | 하는 일 | 지금 코드의 출처 | `/demo` 포장 |
|---|---|---|---|
| `now() -> int` | 컨트랙트가 보는 시각. 서비스의 만료 판단은 모두 이것을 쓴다(테스트가 바꿔 끼운다) | `_chain_now` (`:816-820`)의 공개 이름 | — |
| `issue_credential(*, subject, claims, holder_jwk, meta=None) -> dict` | 같은 가구의 유효 증명 자동 폐기 → 겹치지 않는 상태 인덱스 → SD-JWT 서명 → 발급 대장 기록. `{cred, revoked_previous}` | `issue()` (`:369-417`) | `issue()` = 이 메서드 + 내장 지갑에 넣기 + 시연 타임라인 |
| `revoke_index(idx, *, reason, staff=None) -> dict` | 체인 폐기 + 대장 표시 | `revoke()` (`:783-789`) | `revoke()` = 내장 지갑 현재 증명 번호로 호출 |
| `operator.new_nonce(address=None, ttl=300)` · `operator.peek(nonce)` · `operator.consume(nonce)` | 요청 번호를 주소·만료와 함께 저장. 만료면 `STALE`, 없으면 `REPLAY` | `ProgramOperator` (`:187-202`) | `enroll()`·`reverify()` 는 내장 지갑 주소로 묶어 발급 |
| `_verify(presentation, nonce)` | 6단계 검증. 바뀌는 것은 KB 시각 허용 오차(`kb_leeway`) 전달뿐 | `:470-533` | 그대로(`tests/test_rpc_paths.py:142-150` 이 직접 부른다) |
| `grant_for(address, verified) -> dict` | 가명 번호 주인 확인 → `grant` / 이미 받음 / (이전 증명 폐기 확인 후) `rebind` | `enroll()` 의 `:434-456` | `enroll()` = 내장 지갑 주소로 호출 |
| `submit_payment(*, beneficiary, shop_id, amount, deadline, receipt_ref, v, r, s) -> dict` | `payWithSig` 대납 제출, 거절은 `DemoError(체인 코드)` | `pay()` 의 `:553-556` | `pay()` = 서버 서명 + 이 메서드 + 단말 기록·영수증 |
| `beneficiaries() -> list` | 체인의 `Granted`·`Rebound` 로 모은 현재 수급 주소 | 새로 | — |
| `burn_expired() -> dict` | `burnExpired(beneficiaries())`, 소각액은 그 트랜잭션의 `Expired` 합 | `end_program()` 의 `:806-812` | `end_program()` = 시각 이동 + 이 메서드. 응답 `burned` 의미는 그대로(내장 지갑만 있을 때 같은 값) |
| `advance_to_end()` | 로컬 EVM 시각을 종료일 뒤로 | `end_program()` 의 `:800-805` | 위와 같음 |
| `settle(shop_id) -> dict` | `settle(merchant)` | 새로(컨트랙트 `:253-258`) | — |
| `set_issuer_active(kid, active) -> dict` | governor 로 `setIssuerActive` | 새로(`CredentialRegistry.sol:80-84`) | — |
| `balance_of(address)` · `ledger_balance_of(address)` · `spend_block(address)` | 잔액과 결제 막힘 사유(`grantRef` → `isRevoked`·`isTrustedKey`·`isActiveIssuer`) | `balance()` (`:822-828`) 일반화 | `balance()` = 내장 지갑 주소로 호출 |
| `set_merchant_suspended(shop_id, suspended, note, staff=None)` | 그대로 + 결정 기록에 담당자 | `:758-779` | 그대로 |

`issue_credential` 의 상태 인덱스(T4):

```python
idx = secrets.randbelow(2**32)
while idx in self.issuer.ledger or reg.isRevoked(self.issuer.issuer_id, idx).call():
    idx = secrets.randbelow(2**32)   # 같은 번호를 두 가구가 쓰면 한 번의 폐기가 두 가구를 멈춘다(ch5 T4)
```

`grant_for` 의 재연결 조건(B4 의 앱 계층 대응, 6.4):

```python
owner = v.nullifierOwner(nullifier).call()
if int(owner, 16) == 0:                                   → grant  (기존 :442-448)
elif owner == address and v.grantRef(owner).call()[1] == idx:   → 이미 받음 (기존 :449-450)
else:
    prev = v.grantRef(owner).call()[1]                    # 체인에 남은 이전 근거 증명
    if not reg.isRevoked(issuer_id, prev).call():
        → 보류 PREVIOUS_NOT_REVOKED (rebind 하지 않는다)
    → rebind (기존 :451-455)
```

기존 시연 흐름은 재발급 때 구청이 이전 증명을 먼저 폐기하므로(`:372-377`) 이 조건을 늘 통과한다. 서버를 다시 켜 `issuer.active` 가 비어 자동 폐기가 빠진 경우(B4 — Amoy 15번 사례)에만 보류된다. 판단 근거가 체인이라 재시작과 무관하다.

`sdjwt.verify` 의 바뀌는 것은 인자 하나다: `kb_leeway: int = 0` 을 KB-JWT 의 `jwt.decode(..., leeway=kb_leeway)` 에만 넘긴다(발급자 JWT 의 `exp` 판단은 그대로 0). 기본값이 0 이라 `tests/test_sdjwt*.py` 는 영향이 없고, `World._verify` 가 `KB_LEEWAY_SECONDS`(기본 60)를 넘긴다(6.1).

`chain.py` 에 더하는 것: `payment_typed_data_json(...)`(바이트를 0x 문자열로, `types` 에 `EIP712Domain` 을 넣지 않은 ethers 용 모양 — 6.2), `recover_payment_signer(typed, signature) -> address`(eth_account `encode_typed_data` + `recover_message`). `evidence.collect` 에 `keep_events=False` 인자 하나(감사 화면이 이벤트 인자를 보려고, 기본값이라 기존 테스트 영향 없음). `_get_logs_batched` 에 `from_block=None` 인자 하나(증분 색인용).

### 4.4 메모리 상태 저장 구조

`World.reset()` 이 `self.store = Store()` 와 `self.index = ChainIndex(self)` 를 새로 만든다. `World.reset()` 은 `/api/demo/reset` 이 부르므로 **`/demo` 의 "처음부터 다시"는 새 앱의 세션·신청·기록도 모두 지운다**(10장). `store.world_id` 가 바뀌어 화면이 알아챈다.

```python
@dataclass
class Store:
    world_id: str = field(default_factory=lambda: secrets.token_hex(4))   # reset 마다 새 값

    # 세션 (sessions.py)
    citizen_sessions: dict = ...   # token → {resident_id, created_at, expires_at}
    admin_sessions: dict = ...     # token → {role, staff_name, created_at, expires_at}
    pos_sessions: dict = ...       # token → {shop_id, created_at, expires_at}
    login_failures: dict = ...     # ("admin", role) | ("pos", shop_id) → [실패 시각…] (60초 창, 5회면 60초 잠금)

    # 구청 창구 (issuance.py)
    office_nonces: dict = ...      # nonce → {resident_id, expires_at}   키 소유 증명용, 1회용, 300초
    requests: dict = ...           # request_id → CredentialRequest
    deliveries: dict = ...         # request_id → {"sd_jwt", "expires_at"}  수령 확인(ack) 또는 24시간 뒤 삭제

    # iM뱅크 창구 (enrollment.py) — 요청 번호는 world.operator.nonces 에 둔다(4.3)
    applications: list = ...       # Application (지원 신청 기록, 최근 1,000건)

    # 결제 (payments.py)
    payment_requests: dict = ...   # request_id → PaymentRequest
    codes: dict = ...              # 6자리 결제 번호 → request_id  (대기 중인 것만)
    settlements: list = ...        # Settlement (원화 모의 이체 번호 포함)

    # 감독 (oversight.py)
    decisions: list = ...          # ReviewDecision (부정 의심 검토 결정)
    actions: list = ...            # AuditAction  (모든 관리 조치 — 개인정보 없음)
```

| 레코드 | 필드 | 비고 |
|---|---|---|
| `CredentialRequest` | `request_id`("REQ-" + 6자리 16진), `resident_id`, `subject`, `kind`(new / reissue), `reason`(phone_lost / phone_changed / browser_reset / expired / key_rotated / null), `holder_jwk`(kty·crv·x·y 만), `holder_thumbprint`(hex), `status`(pending / approved / rejected / delivered), `assessment`({eligible, reasons, source}), `created_at`, `decided_at`, `decided_by`(담당자 이름), `reject_reason`, `status_idx`, `revoked_previous` | 시민당 대기 중 1건 |
| 발급 대장 항목 (`IssuerOffice.ledger[idx]` 확장) | 기존 `issued_at`·`subject`·`period`(`app/world.py:412`) + `resident_id`, `request_id`, `holder_thumbprint`, `key_thumbprint`(서명키 지문), `revoked_at`, `revoke_reason`, `revoke_tx` | `/api/state` 의 `issued_count`(`:900`)는 그대로 길이 |
| 요청 번호 (`ProgramOperator.nonces[nonce]`) | `address`(EIP-55, 내장 지갑이면 그 주소, 직접 검증 테스트면 None), `purpose`("application"), `expires_at` | 300초, 1회용 |
| `Application` | `app_id`, `at`, `address`, `result`(granted / rebound / already_granted / rejected / held), `amount`, `moved`, `children`, `error`({code, message}), `steps`(상태만), `received`(필요 항목의 라벨·값 — 가명 번호는 앞뒤만), `over_disclosed`(라벨만, 값 저장 안 함), `presentation_sha256`, `address_signature`, `tx` | 제시물 원문은 저장하지 않는다 |
| `PaymentRequest` | `request_id`("PAY-…"), `code`, `shop_id`, `merchant_address`, `amount`, `receipt_ref`(bytes32), `deadline`(`now()+180`), `created_at`, `status`(waiting / approved / declined / failed / expired / cancelled), `approval_no`, `beneficiary`(승인 뒤에만, 단말 응답에는 넣지 않는다), `public_reason`, `error_code`, `tx` | 끝난 요청은 1시간 뒤 정리 |
| `Settlement` | `shop_id`, `amount`, `at`, `tx`, `staff`, `krw_ref`("모의이체-YYYYMMDD-NNNN") | |
| `ReviewDecision` | `shop_id`, `action`(suspend / restore / dismiss), `level_seen`, `reasons`(그 시점 이유 사본), `note`(필수), `staff`, `at`, `tx` | 해제해도 정지 근거가 지워지지 않는다(지금은 `merchants.suspended.pop` 으로 지워짐 — `app/world.py:776`, A7) |
| `AuditAction` | `at`, `role`, `staff`, `action`(점 표기: `issuer.approve`, `issuer.revoke`, `operator.settle` …), `target`, `note`, `tx` | 감사 화면 A3 |

**`ChainIndex`(services/chain_index.py)** — 배포 블록(`World.deploy_block`)부터 최신 블록까지 `Granted`·`Rebound`·`Transfer`·`Paid`·`Settled`·`Expired`·`MerchantUpdated`·`CredentialRevoked`·`IssuerActiveChanged` 를 읽어 두고, 다음 호출에는 마지막 블록 뒤만 더 읽는다(기존 `_get_logs_batched` 재사용, rpc 에서는 5초에 한 번만 새로 읽음, 블록 시각은 블록 번호로 캐시). 결제의 수급자는 같은 트랜잭션의 `Transfer(수급자→0)` 로 잇는다(지금 `_onchain_payments` 방식, `app/world.py:676-695`). 이 색인이 다음 화면의 근거다 — 지급 내역, 예산 대조, 소각 대상 주소, 정산 대기 가맹점 목록, 단말 오늘 매출, 시민 이용 내역. 그래서 rpc 모드에서 서버를 다시 켜도 이 화면들은 맞다.

메모리에만 있어 재시작하면 사라지는 것: 세션, 발급 신청 대기열, 발급 대장, 수령 대기 증명, 지원 신청 기록, 진행 중 결제 요청, 정산의 원화 모의 이체 번호, 검토 결정, 관리 조치 기록(10장).

### 4.5 잠금·시계·정리

- **잠금**: 서비스 함수는 모두 `with world.lock:`(RLock, `app/world.py:262`). 결제 nonce·잔액 어긋남을 막는 지금 방식 그대로다(`tests/test_api.py:220-254`).
- **시계**: 만료(세션 제외)는 `world.now()` 로 판단한다. 로컬 EVM 에서 사업 종료 시연으로 체인 시각을 옮긴 뒤에도 결제 요청의 `deadline` 이 체인 시각 기준으로 맞는다(지금 `pay()` 의 주석 `:549` 과 같은 이유). 세션 만료는 벽시계(`time.time()`).
- **정리**: 각 서비스 진입 때 `store.sweep(now)` — 만료된 세션·요청 번호·결제 번호·수령 대기 증명을 지운다. 대기 중 요청 번호는 용도별 최대 1,000개(넘치면 오래된 것부터).

### 4.6 설정값 (`app/config.py`, `.env.example`)

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `ADMIN_PASSWORD_ISSUER` · `ADMIN_PASSWORD_OPERATOR` · `ADMIN_PASSWORD_CITY` · `ADMIN_PASSWORD_AUDITOR` | `dev-seogu` · `dev-imbank` · `dev-daegu` · `dev-audit` | 역할별 비밀번호. 기본값이면 로그인 응답에 `dev_password: true`, 콘솔 위에 "개발용 기본 비밀번호 사용 중" |
| `POS_PIN` | `0000` | 모든 단말 공용 PIN(시연) |
| `KB_LEEWAY_SECONDS` | `60` | KB-JWT `iat` 가 서버 시각보다 앞서도 받아 주는 폭(6.1) |
| `DEMO_API_ENABLED` | `1` | `0` 이면 `/demo` 와 기존 `/api/*` 중 상태를 바꾸는 것(발급·폐기·키 교체·정지·초기화 등)을 404 로 닫는다 |
| `PROGRAM_BUDGET` | 비움 | 사업 예산(원). 채우면 예산 대조 ④를 보인다 |
| `SSL_CERTFILE` · `SSL_KEYFILE` | 비움 | 채우면 `uvicorn.run(ssl_certfile=…, ssl_keyfile=…)` — 실제 폰으로 같은 네트워크에서 시연할 때(6.5) |

`app/__main__.py` 시작 검사: `HOST` 가 `127.0.0.1`·`localhost`·`::1` 이 아닌데 관리자 비밀번호 중 하나라도 기본값이면 "외부에 열 때는 ADMIN_PASSWORD_* 를 바꿔 주세요" 한 줄을 내고 끝낸다. `DEMO_API_ENABLED=1` 이면서 외부에 열면 경고 한 줄(누구나 시연 초기화·키 교체를 누를 수 있다).

---

## 5. API 계약

### 5.1 공통 규칙

- **형식**: 요청·응답 모두 JSON(`Content-Type: application/json`). 시각은 Unix 초(정수), 금액은 원(정수), 주소는 EIP-55, 해시·서명은 `0x` 16진.
- **성공**: 2xx 와 객체. 지금 `/api/*` 처럼 봉투를 씌우지 않는다.
- **업무상 거절은 200 + `"ok": false`**: 지원 신청 거절·보류, 결제 거절. 화면이 6단계 결과나 잔액을 함께 보여야 하기 때문이다(지금 `enroll`·`pay` 와 같은 방식 — `app/world.py:430-432`, `:557-561`).
- **오류**: 4xx/5xx 와 `{"ok": false, "error": {"code": "...", "message": "..."}}` — 지금 처리기(`app/main.py:41-64`) 그대로. 상태 코드는 `DemoError.status` 로 정한다. 체인 거절 코드(컨트랙트 custom error 이름, `app/chain.py:90-116`)는 그대로 400.
- **쿠키**: `HttpOnly; SameSite=Strict; Path=<아래>`, HTTPS 요청일 때만 `Secure`(로컬 http 와 TestClient 에서도 쿠키가 실리게).

  | 쿠키 | Path | 받는 경로 |
  |---|---|---|
  | `dg_citizen` | `/api/citizen/office` | 구청 창구만. 지원 신청·결제·지갑 조회에는 **실리지 않는다** |
  | `dg_admin` | `/api/admin` | 관리자 API |
  | `dg_pos` | `/api/pos` | 단말 API |

- **CSRF**: 쿠키가 `SameSite=Strict` 이고, `/api/citizen`·`/api/admin`·`/api/pos` 의 POST·DELETE 는 `Origin` 헤더가 있으면 서버 자신의 origin 과 같아야 한다(다르면 403 `BAD_ORIGIN`). 본문 없는 POST 도 `{}` 를 보낸다.
- **캐시**: `/api/citizen/office/*`·`/api/admin/*` 응답은 `Cache-Control: no-store`.
- **로그**: 요청 본문(제시물·서명·증명)은 로그에 남기지 않는다. uvicorn 은 지금처럼 `log_level="warning"`(`app/__main__.py:32`).
- **보안 헤더**(`/`·`/app`·`/admin`·`/pos` 화면과 새 API): 6.5 의 CSP 와 `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`. `/demo` 와 `/static/demo/*` 에는 붙이지 않는다(지금 화면이 Google Fonts·`style` 속성을 쓴다).

### 5.2 세션 방식

| 대상 | 로그인 | 토큰 | 유효 시간 | 비고 |
|---|---|---|---|---|
| 시민(구청 창구) | **모의 본인확인** — 데모 주민 번호 선택(`POST /api/citizen/office/session`) | `secrets.token_urlsafe(32)`, 서버 메모리 | 60분 | 응답에 `demo_identity: true`. 실서비스에서는 이 자리에 본인확인 결과(CI 등)가 들어온다 |
| 시민(은행 창구·결제·지갑 조회) | 없음 | — | — | 요청 번호(주소에 묶임) + 결제 키 서명 + 보유자 키 서명으로 증명 |
| 관리자 | 역할 + 비밀번호(.env) + 담당자 이름(2–20자) | 위와 같음 | 8시간 | 비밀번호 비교는 `hmac.compare_digest`. 역할별 5회/60초 실패면 60초 잠금(429). 한 브라우저에 관리자 세션 하나(역할을 바꾸려면 로그아웃) |
| 가맹점 단말 | 가맹점 ID + `POS_PIN` | 위와 같음 | 12시간 | 허용 목록(공공데이터 + 시연 중 등록된 모의·실데이터 가맹점)에 있는 가게만. 가맹점별 5회/60초 실패 잠금 |

세션이 없으면 401 `AUTH_REQUIRED`, 만료됐거나 `World.reset()` 으로 사라졌으면 401 `SESSION_EXPIRED`, 역할이 다르면 403 `FORBIDDEN_ROLE`.

### 5.3 시민 API `/api/citizen`

#### 공개(세션 없음)

**`GET /api/citizen/program`** — 사업·동의 화면·체인 정보
```json
{
  "world_id": "3fa2c91e",
  "program": {"id": "daegu-child-meal", "name": "대구 아동급식 지원", "audience": "urn:daegu:program:daegu-child-meal",
              "operator": "iM뱅크 (대구시 지원금 집행)", "issuer": "대구광역시 서구청",
              "monthly_amount": 150000, "max_per_payment": 9000, "valid_until": 1798082880, "ended": false,
              "gungu": "서구", "merchant_count": 259},
  "claims": [
    {"claim": "child_meal_eligible", "label": "아동급식 지원 대상", "need": "required", "why": "지원 대상인지 확인합니다. '예/아니오'만 보냅니다."},
    {"claim": "resident_of", "label": "사는 시·도", "need": "required", "why": "대구 시민 대상 사업입니다. 구·군은 보내지 않습니다."},
    {"claim": "program_pseudonym", "label": "사업 전용 가명 번호", "need": "required", "why": "같은 가구가 이번 기간에 두 번 받지 않게 확인하는 번호입니다. 이름이나 주민번호와 연결되지 않습니다."},
    {"claim": "eligible_children", "label": "지원 대상 아동 수", "need": "required", "why": "지원금은 아동 1인 기준이라 액수 계산에 필요합니다. 3명 이상은 '3'으로 묶습니다."},
    {"claim": "guardian_name", "label": "보호자 이름", "need": "not_needed"}
  ],
  "chain": {"network": "local", "network_name": "로컬 EVM", "chain_id": 131277322940537,
            "registry": "0x5FbD…0aa3", "voucher": "0xe7f1…0512", "explorer": null}
}
```

**`POST /api/citizen/match`** — 기존 `/api/match` 와 같은 입력·출력(`matching.Situation` → `matching.match`, `app/matching.py:35-40`).

**`GET /api/citizen/residents`** — 모의 본인확인 대상(시연 전용)
```json
{"demo": true, "notice": "시연용 모의 본인확인입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증으로 확인합니다.",
 "items": [{"resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구", "hint": "아이 1명 · 한부모 가구"}]}
```

**`GET /api/citizen/credential-status?kid=daegu-seogu%23ab12cd34ef56ab78&idx=2876543210`** — 내 증명의 체인 상태(공개 정보)
```json
{"revoked": false, "issuer_active": true, "key_trusted": true, "block": 318}
```
오류: 알 수 없는 kid 404 `UNKNOWN_ISSUER`.

**`GET /api/citizen/wallet/{address}`** — 잔액·막힘 사유·이용 내역(체인 색인 기준)
```json
{"address": "0x12aB…9f3C", "balance": 142000, "ledger_balance": 142000,
 "blocked_reason": null,
 "grant": {"issuer_kid": "daegu-seogu", "status_idx": 2876543210},
 "program": {"valid_until": 1798082880, "ended": false, "expired_total": 0},
 "history": [
   {"kind": "pay", "amount": -8000, "merchant_name": "○○식당", "approval_no": "A9C1E2F0", "at": 1791283412, "tx": "0x…", "explorer": null},
   {"kind": "grant", "amount": 150000, "at": 1791283300, "tx": "0x…", "explorer": null}
 ]}
```
`blocked_reason`: `null` · `CredentialRevoked` · `UntrustedIssuerKey` · `IssuerInactive` · `ProgramEnded`. `kind`: `grant` · `rebind_in` · `rebind_out` · `pay` · `burn`. 주소 형식 오류 422.

#### 구청 창구 `/api/citizen/office` (쿠키 `dg_citizen`)

**`POST /api/citizen/office/session`** — 모의 본인확인
```json
요청 {"resident_id": "R-101"}
응답 {"resident": {"resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구"},
      "expires_at": 1791286800, "demo_identity": true}
```
`Set-Cookie: dg_citizen=…; HttpOnly; SameSite=Strict; Path=/api/citizen/office; Max-Age=3600`. 오류: 404 `UNKNOWN_RESIDENT`.

**`DELETE /api/citizen/office/session`** → `{"ok": true}`

**`GET /api/citizen/office/me`**
```json
{"resident": {"resident_id": "R-101", "display_name": "박서연 (데모)", "district": "서구"},
 "requests": [{"request_id": "REQ-7F3A2C", "kind": "new", "status": "approved", "created_at": 1791283210,
               "decided_at": 1791283255, "reject_reason": null, "credential_ready": true}],
 "active_credential": {"status_idx": 2876543210, "issued_at": 1791283255}}
```

**`POST /api/citizen/office/challenge`** — 키 소유 증명용 요청 번호(세션에 묶임)
```json
응답 {"nonce": "Qm9fZ1x8…", "aud": "https://daegu-seogu.daegu.example/issuer", "server_time": 1791283200, "expires_at": 1791283500}
```

**`POST /api/citizen/office/credential-requests`** — 발급(재발급) 신청
```json
요청 {"kind": "new",
      "holder_jwk": {"kty": "EC", "crv": "P-256", "x": "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU", "y": "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0"},
      "proof_jwt": "eyJhbGciOiJFUzI1NiIsInR5cCI6Im9wZW5pZDR2Y2ktcHJvb2Yrand0In0.eyJhdWQiOi…",
      "reason": null, "revoke_now": false}
응답 201 {"request": {"request_id": "REQ-7F3A2C", "kind": "new", "status": "pending", "created_at": 1791283210,
                      "holder_thumbprint": "3f9a1c2e…"}}
```
재발급(폰 분실): `{"kind": "reissue", "reason": "phone_lost", "revoke_now": true, …}` → 응답에 `"revoked": {"status_idx": 2876543210, "tx": {"hash": "0x…"}}` 가 붙는다(유효 증명이 없으면 `null`). 오류: 400 `BAD_KEY`(P-256 이 아님·곡선 밖의 점·`d` 포함), 400 `BAD_PROOF`, 400 `CHALLENGE_UNKNOWN`·`CHALLENGE_EXPIRED`, 409 `REQUEST_PENDING`, 체인 `IssuerInactive`(폐기 시).

**`GET /api/citizen/office/credential-requests/{request_id}`** → `{"request_id": …, "status": "pending|approved|rejected|delivered", "reject_reason": …, "decided_at": …}`. 남의 신청이면 404.

**`GET /api/citizen/office/credential-requests/{request_id}/credential`** — 승인된 증명 받기(`no-store`)
```json
{"credential": {"sd_jwt": "eyJhbGciOiJFUzI1NiIsImtpZCI6ImRhZWd1LXNlb2d1I2FiMTJjZDM0ZWY1NmFiNzgiLCJ0eXAiOiJkYytzZC1qd3QifQ.…~WyJ…~",
                "status_idx": 2876543210, "issuer_name": "대구광역시 서구청", "issuer_kid": "daegu-seogu",
                "vct": "urn:daegu:credential:child-meal-eligibility:1", "issued_at": 1791283255, "expires_at": 1799059255}}
```
오류: 409 `NOT_READY`(아직 승인 전), 410 `ALREADY_PICKED_UP`.

**`POST /api/citizen/office/credential-requests/{request_id}/ack`** — 저장했음 → 서버 사본 삭제. `{"ok": true, "deleted": true}`

#### iM뱅크 창구 — 지원 신청(세션 없음)

**`POST /api/citizen/applications/challenge`**
```json
요청 {"program_id": "daegu-child-meal", "wallet_address": "0x12aB…9f3C"}
응답 {"nonce": "kq3V…", "aud": "urn:daegu:program:daegu-child-meal", "server_time": 1791283290, "expires_at": 1791283590,
      "address_message": "대구 증명지갑 지원 신청\n받는 주소: 0x12aB…9f3C\n요청 번호: kq3V…\n받는 곳: urn:daegu:program:daegu-child-meal",
      "required": ["child_meal_eligible", "resident_of", "program_pseudonym", "eligible_children"]}
```
`address_message` 는 확인용이다. 지갑은 같은 문장을 스스로 만들어 같을 때만 서명한다(6.3). 오류: 404 `UNKNOWN_PROGRAM`, 422 주소 형식.

**`POST /api/citizen/applications`**
```json
요청 {"nonce": "kq3V…", "wallet_address": "0x12aB…9f3C",
      "address_signature": "0x…(65바이트)",
      "presentation": "eyJ…(발급자 JWT)~WyJ…~WyJ…~WyJ…~WyJ…~eyJhbGciOiJFUzI1NiIsInR5cCI6ImtiK2p3dCJ9.…"}
응답 지급   {"ok": true, "result": "granted", "amount": 150000, "children": 1, "balance": 150000,
             "verification": {"steps": [{"key": "trust", "label": "발급기관이 신뢰 목록에 있는가", "where": "온체인", "state": "ok"}, "… 6개"]},
             "tx": {"hash": "0x…", "block": 312, "explorer": null}}
응답 재연결 {"ok": true, "result": "rebound", "amount": 0, "moved": 142000, "balance": 142000,
             "message": "남은 지원금 142,000원을 이 지갑으로 옮겼습니다. 새로 지급된 돈은 없습니다.", "tx": {…}}
응답 이미   {"ok": true, "result": "already_granted", "balance": 142000}
응답 거절   {"ok": false, "result": "rejected", "error": {"code": "REVOKED", "message": "발급기관이 폐기한 증명입니다."},
             "verification": {"steps": […]}}
응답 보류   {"ok": false, "result": "held", "error": {"code": "PREVIOUS_NOT_REVOKED",
             "message": "이전 증명 #1234567 이 아직 폐기되지 않아 지원금을 옮길 수 없습니다. 서구청에 이전 증명 폐기를 요청해 주세요."}}
```
4xx(요청 번호 단계): 400 `CHALLENGE_UNKNOWN`, 400 `CHALLENGE_EXPIRED`, 400 `ADDRESS_MISMATCH`, 400 `BAD_ADDRESS_PROOF`. 앞의 두 경우와 달리 주소 불일치·주소 증명 실패는 **요청 번호를 소비하지 않는다**(가로챈 사람이 진짜 신청자의 번호를 태워 없애지 못하게). 그 뒤 단계(검증·지급)에 들어가면 성공·실패와 관계없이 소비한다. 거절 코드는 기존 검증 코드 전부(`app/world.py:64-72`)와 체인 코드(`ProgramEnded`·`IssuerInactive`·`UntrustedIssuerKey`·`CredentialRevoked`·`BeneficiaryInUse`·`AlreadyGranted`).

#### 결제(세션 없음)

**`GET /api/citizen/pay/{code}?address=0x12aB…9f3C`**
```json
{"request_id": "PAY-5D2E9A", "code": "482913", "status": "waiting", "expires_at": 1791283590,
 "merchant": {"shop_id": "DG-SEO-00123", "name": "○○식당", "type": "일반음식점", "gungu": "서구"},
 "amount": 8000, "balance": 150000,
 "typed_data": {
   "domain": {"name": "DaeguPurposeVoucher", "version": "1", "chainId": 131277322940537, "verifyingContract": "0xe7f1…0512"},
   "types": {"Payment": [{"name": "beneficiary", "type": "address"}, {"name": "merchant", "type": "address"},
                         {"name": "amount", "type": "uint256"}, {"name": "nonce", "type": "uint256"},
                         {"name": "deadline", "type": "uint256"}, {"name": "receiptRef", "type": "bytes32"}]},
   "primaryType": "Payment",
   "message": {"beneficiary": "0x12aB…9f3C", "merchant": "0x9c4E…71Ad", "amount": 8000, "nonce": 0,
               "deadline": 1791283590, "receiptRef": "0x3b6f…(32바이트)"}}}
```
오류: 404 `PAYMENT_CODE_UNKNOWN`, 410 `PAYMENT_EXPIRED`, 409 `PAYMENT_CLOSED`(이미 승인·취소·거절).

**`POST /api/citizen/pay/{code}/approve`**
```json
요청 {"address": "0x12aB…9f3C", "nonce": 0, "signature": "0x…(65바이트)"}
응답 승인 {"ok": true, "approval_no": "A3B6F0C1", "amount": 8000, "merchant_name": "○○식당", "balance": 142000,
           "tx": {"hash": "0x…", "block": 315, "explorer": null}}
응답 거절 {"ok": false, "error": {"code": "InsufficientBalance", "message": "지원금 잔액이 부족합니다."}, "balance": 5000}
```
4xx: 404 `PAYMENT_CODE_UNKNOWN`, 410 `PAYMENT_EXPIRED`, 409 `PAYMENT_CLOSED`, 409 `STALE_NONCE`(보낸 `nonce` 가 체인 `nonces(주소)` 와 다름 — 다시 조회해 서명), 400 `BAD_SIGNATURE`(복원한 서명자가 주소와 다름). 거절 코드: `MerchantNotAllowed`·`ExceedsPerPaymentLimit`·`InsufficientBalance`·`CredentialRevoked`·`UntrustedIssuerKey`·`ProgramEnded`·`SignatureExpired`·`BadSignature`.

**`POST /api/citizen/pay/{code}/decline`** → `{"ok": true, "status": "declined"}`

### 5.4 가맹점 단말 API `/api/pos`

| 메서드·경로 | 세션 | 요청 | 응답 | 오류 |
|---|---|---|---|---|
| `GET /api/pos/shops?q=○○&limit=20` | 없음 | — | `{"count": 3, "items": [{"shop_id": "DG-SEO-00123", "name": "○○식당", "type": "일반음식점", "road_address": "…", "source": "공공데이터"}]}` | — |
| `POST /api/pos/session` | 없음 | `{"shop_id": "DG-SEO-00123", "pin": "0000"}` | `{"shop": {…}, "suspended": false, "dev_pin": true, "expires_at": …}` + 쿠키 `dg_pos` | 404 `UNKNOWN_SHOP`, 401 `BAD_PIN`, 429 `LOGIN_LOCKED` |
| `DELETE /api/pos/session` | 단말 | — | `{"ok": true}` | — |
| `GET /api/pos/me` | 단말 | — | `{"shop": {…}, "suspended": false, "today": {"date": "2026-10-06", "count": 3, "total": 24000}, "receivable": 24000, "settled_total": 0, "last_settlement": null}` | 401 |
| `POST /api/pos/payment-requests` | 단말 | `{"amount": 8000}` | 201 `{"request_id": "PAY-5D2E9A", "code": "482913", "amount": 8000, "expires_at": 1791283590, "status": "waiting"}` | 400 `AMOUNT_OVER_LIMIT`(0 이하·1회 한도 초과), 409 `SHOP_SUSPENDED`, 409 `PROGRAM_ENDED` |
| `GET /api/pos/payment-requests/{id}` | 단말(자기 가게) | — | `{"request_id": …, "status": "approved", "amount": 8000, "approval_no": "A3B6F0C1", "at": 1791283412}` / `{"status": "failed", "reason": "결제되지 않았습니다. 고객 쪽 사유입니다 — 고객 화면을 확인해 주세요."}` | 404(남의 가게) |
| `POST /api/pos/payment-requests/{id}/cancel` | 단말 | `{}` | `{"status": "cancelled"}` | 409 `PAYMENT_CLOSED` |
| `GET /api/pos/sales?date=2026-10-06` | 단말 | — | `{"date": "2026-10-06", "items": [{"approval_no": "A3B6F0C1", "amount": 8000, "at": 1791283412}], "total": 24000}` | — |

단말 응답에는 수급자 주소·잔액·자격 상태가 없다. 공개 사유 표(단말에 보이는 말):

| 체인·서버 코드 | 단말 문구 |
|---|---|
| `MerchantNotAllowed` | "이 단말은 지금 결제를 받을 수 없습니다. iM뱅크에 문의해 주세요." |
| `ExceedsPerPaymentLimit` | "1회 한도 9,000원을 넘었습니다." |
| `InsufficientBalance` | "잔액 부족" |
| `ProgramEnded` | "지원 사업 기간이 끝났습니다." |
| `SignatureExpired`·`PAYMENT_EXPIRED` | "시간이 지나 결제 요청을 닫았습니다." |
| `CredentialRevoked`·`UntrustedIssuerKey`·`IssuerInactive`·`BadSignature`·기타 | "결제되지 않았습니다. 고객 쪽 사유입니다 — 고객 화면을 확인해 주세요." |
| 고객 취소 | "고객이 결제를 취소했습니다." |

### 5.5 관리자 API `/api/admin`

#### 세션

| 메서드·경로 | 요청 | 응답 | 오류 |
|---|---|---|---|
| `POST /api/admin/session` | `{"role": "issuer", "password": "dev-seogu", "staff_name": "서구청 김담당"}` | `{"role": "issuer", "role_label": "대구광역시 서구청 · 발급 담당", "staff_name": "서구청 김담당", "menus": ["issuer.requests", "issuer.ledger", "issuer.keys"], "dev_password": true, "expires_at": …}` + 쿠키 `dg_admin` | 401 `BAD_LOGIN`, 429 `LOGIN_LOCKED`, 422(이름 길이) |
| `DELETE /api/admin/session` | — | `{"ok": true}` | — |
| `GET /api/admin/me` | — | 위 응답과 같음 + `"program": {"name": …, "ended": false}`, `"world_id"` | 401 |

역할별 `menus`: issuer `issuer.requests`·`issuer.ledger`·`issuer.keys` / operator `operator.applications`·`operator.grants`·`operator.review`·`operator.merchants`·`operator.settlement`·`operator.program` / city `city.issuers`·`city.budget` / auditor `audit.budget`·`audit.chain`·`audit.actions`.

#### 서구청 (issuer)

**`GET /api/admin/issuer/requests?status=pending`**
```json
{"items": [{"request_id": "REQ-7F3A2C", "kind": "new", "reason": null, "created_at": 1791283210,
            "resident": {"resident_id": "R-101", "name": "박서연 (데모)", "district": "서구",
                         "household": "한부모 · 아동 1명(2016년생)", "income_band": "소득 하위 구간 (데모 값)"},
            "assessment": {"eligible": true, "children": 1, "reasons": [], "source": "모의 판정 (실서비스: 사회보장정보시스템)"},
            "holder_thumbprint": "3f9a1c2e…", "active_credential": null}],
 "counts": {"pending": 2, "approved": 5, "rejected": 1}}
```

**`POST /api/admin/issuer/requests/{id}/approve`** `{}` →
```json
{"request_id": "REQ-7F3A2C", "status": "approved", "status_idx": 2876543210, "onchain_writes": 0, "revoked_previous": null}
```
재발급이면 `"onchain_writes": 1, "revoked_previous": {"status_idx": 1234567, "tx": {…}}`(이미 `revoke_now` 로 폐기됐으면 `onchain_writes: 0` 에 `"already_revoked": true`). 오류: 404, 409 `REQUEST_CLOSED`, 409 `NOT_ELIGIBLE`.

**`POST /api/admin/issuer/requests/{id}/reject`** `{"reason": "서구 주민이 아닙니다 — 사는 곳의 구청에 신청해 주세요."}` → `{"request_id": …, "status": "rejected"}`. 오류: 409 `REQUEST_CLOSED`, 422 `NOTE_REQUIRED`.

**`GET /api/admin/issuer/ledger?status=valid`**
```json
{"items": [{"status_idx": 2876543210, "issued_at": 1791283255, "resident_id": "R-101", "name_masked": "박*연",
            "period": "2026-10", "status": "valid", "key_thumbprint": "0x6a1f…", "holder_thumbprint": "3f9a1c2e…",
            "revoked_at": null, "revoke_reason": null}],
 "counts": {"valid": 2, "revoked": 1}}
```
상태는 볼 때마다 체인 `isRevoked` 로 확인한다.

**`POST /api/admin/issuer/ledger/{idx}/revoke`** `{"reason": "가구 상황 변경(소득 기준 초과)", "unlisted": false}` → `{"status_idx": 2876543210, "tx": {"hash": "0x…", "block": 320, "explorer": null}}`. 대장에 없는 번호는 `"unlisted": true` 일 때만 받는다(서버 재시작 뒤 — 확인창이 한 번 더 묻는다). 오류: 404 `NO_LEDGER_ENTRY`, 422 `NOTE_REQUIRED`, 체인 `AlreadyRevoked`·`IssuerInactive`.

**`GET /api/admin/issuer/keys`** → `{"current": "0x6a1f…", "items": [{"thumbprint": "0x6a1f…", "current": true, "trusted_onchain": true, "valid_credentials": 2}]}`

**`POST /api/admin/issuer/keys/rotate`** `{"compromised": false, "note": "정기 교체"}` → `{"old": "0x6a1f…", "new": "0x9b02…", "old_retired": false, "affected_credentials": 0, "tx": {…}}` (기존 `rotate_issuer_key` 응답 + 영향 수)

**`POST /api/admin/issuer/keys/{thumbprint}/retire`** `{"note": "유출 확인"}` → `{"retired": "0x6a1f…", "affected_credentials": 2, "tx": {…}}`. 오류: 400 `NO_KEY`(기존), 체인 `KeyNotTrusted`.

#### iM뱅크 (operator)

| 메서드·경로 | 요청 | 응답(요지) | 오류 |
|---|---|---|---|
| `GET /api/admin/operator/applications?result=rejected` | — | `{"items": [{"app_id": "APP-91C0", "at": …, "address": "0x12aB…9f3C", "result": "granted", "amount": 150000, "children": 1, "error": null, "steps": ["ok","ok","ok","ok","ok","ok"], "received": [{"label": "아동급식 지원 대상", "value": true}, …], "over_disclosed": [], "tx": "0x…"}], "counts": {"granted": 2, "rebound": 1, "rejected": 1, "held": 0}}` | — |
| `GET /api/admin/operator/grants` | — | `{"items": [{"address": "0x12aB…", "granted": 150000, "balance": 142000, "status_idx": 2876543210, "credential": "valid", "key_trusted": true, "at": …, "tx": "0x…"}], "totals": {"granted": 600000, "outstanding": 584000}}` | — |
| `GET /api/admin/operator/merchants?q=&status=suspended&limit=50` | — | `{"count": 1, "items": [{"shop_id": "SIM-R-031", "name": "[모의] …", "type": "일반음식점", "source": "모의", "active_onchain": false, "suspended": {"at": …, "staff": "…", "note": "…"}, "receivable": 0}]}` | — |
| `POST /api/admin/operator/fraud/scan` | `{}` | `{"scanned_at": …, "source": "simulated", "model": "IsolationForest…", "counts": {"정지 권고": 3, "확인 필요": 4}, "queue": [{"shop_id": "SIM-R-031", "name": "…", "level": "정지 권고", "reasons": [{"label": "…", "value": 0.42, "expected": null}], "decision": null}]}` | 체인(모의 가맹점 등록) 오류 |
| `GET /api/admin/operator/fraud/queue` | — | 마지막 분석 결과(다시 분석하지 않음). 분석 전이면 `{"scanned_at": null, "queue": []}` | — |
| `POST /api/admin/operator/merchants/{shop_id}/suspend` | `{"note": "한도 결제 몰림 확인, 소명 요청", "level_seen": "정지 권고", "checked_records": true}` | `{"shop_id": …, "suspended": true, "tx": {…}, "decision": {"action": "suspend", "staff": "iM뱅크 이담당", "at": …}}` | 422 `NOTE_REQUIRED`(5자 미만·`checked_records` 아님), 409 `ALREADY_SUSPENDED`, 400 `NO_MERCHANT` |
| `POST /api/admin/operator/merchants/{shop_id}/restore` | `{"note": "소명 자료 확인"}` | `{"suspended": false, "tx": {…}, "decision": {…}}` | 409 `NOT_SUSPENDED` |
| `POST /api/admin/operator/merchants/{shop_id}/dismiss` | `{"note": "다자녀 가구 밀집 — 정상"}` | `{"decision": {"action": "dismiss", …}}` (체인 기록 없음) | 422 |
| `GET /api/admin/operator/settlements` | — | `{"pending": [{"shop_id": …, "name": …, "receivable": 8000, "payments": 1, "suspended": false, "held": false}], "history": [{"shop_id": …, "amount": 8000, "at": …, "tx": "0x…", "staff": …, "krw_ref": "모의이체-20261006-0001"}], "totals": {"pending": 8000, "settled": 0}}` | — |
| `POST /api/admin/operator/settlements/{shop_id}` | `{"expected_amount": 8000}` | `{"shop_id": …, "amount": 8000, "krw_ref": "모의이체-20261006-0001", "tx": {…}}` | 409 `SETTLE_HELD`, 409 `AMOUNT_CHANGED`, 체인 `NothingToSettle` |
| `GET /api/admin/operator/program` | — | `{"valid_until": 1798082880, "chain_now": 1791283500, "ended": false, "days_left": 85, "beneficiaries": 3, "outstanding": 584000, "expired_total": 0, "local": true}` | — |
| `POST /api/admin/operator/program/advance-to-end` | `{}` | `{"chain_now": 1798082881, "ended": true}` | 400 `NOT_LOCAL` |
| `POST /api/admin/operator/program/burn` | `{}` | `{"burned": 576000, "addresses": 3, "expired_total": 576000, "tx": {…}}` | 체인 `ProgramNotEnded` |

#### 대구시 (city)

| 메서드·경로 | 요청 | 응답 | 오류 |
|---|---|---|---|
| `GET /api/admin/city/issuers` | — | `{"items": [{"kid": "daegu-seogu", "name": "대구광역시 서구청", "active": true, "controller": "0x2B5A…", "current_key": "0x6a1f…", "registered_block": 3}]}` (체인 `issuers(id)` + `IssuerRegistered`) | — |
| `POST /api/admin/city/issuers/{kid}/suspend` | `{"note": "발급 절차 점검"}` | `{"kid": "daegu-seogu", "active": false, "tx": {…}}` | 404 `UNKNOWN_ISSUER`, 409 `ALREADY_SUSPENDED`, 422 |
| `POST /api/admin/city/issuers/{kid}/resume` | `{"note": "점검 완료"}` | `{"kid": …, "active": true, "tx": {…}}` | 409 `ALREADY_ACTIVE` |

#### 공용 — 예산 (city · operator · auditor)

**`GET /api/admin/budget`**
```json
{"as_of_block": 330,
 "totals": {"granted": 600000, "paid": 16000, "settled": 8000, "expired": 0, "outstanding": 584000, "receivable": 8000},
 "checks": [
   {"id": "supply", "label": "지급 − 결제 − 소각 = 유통 잔액", "left": 584000, "right": 584000, "ok": true, "source": "이벤트 합계 · totalSupply()"},
   {"id": "expired", "label": "소각 이벤트 합계 = expiredTotal", "left": 0, "right": 0, "ok": true, "source": "Expired · expiredTotal()"},
   {"id": "receivable", "label": "결제 − 정산 = 정산 대기 합계", "left": 8000, "right": 8000, "ok": true, "source": "Paid·Settled · receivable(가맹점)"},
   {"id": "budget", "label": "지급 합계 ≤ 사업 예산", "left": 600000, "right": null, "ok": null, "note": "PROGRAM_BUDGET 미설정. 컨트랙트에는 발행 상한이 없어 이 비교는 화면 계산입니다(B1)."}
 ],
 "counts": {"grants": 3, "rebinds": 1, "payments": 2, "settlements": 1, "burns": 0}}
```
`receivable` 는 `Paid` 이벤트에 나온 모든 가맹점 주소의 `receivable(주소)` 합이다.

#### 감사 (auditor)

| 메서드·경로 | 응답(요지) |
|---|---|
| `GET /api/admin/audit/events?event=Paid&address=0x…&from_block=0&to_block=` | `{"summary": {"tx_count": 21, "privacy_passed": 21, "from_block": 0, "to_block": 330}, "items": [{"block": 315, "at": …, "tx": "0x…", "event": "Paid", "contract": "PurposeVoucher", "args": {"merchant": "0x9c4E…", "amount": 8000, "receiptRef": "0x3b6f…"}, "label": "결제", "privacy_check": true, "explorer": null}]}` (`evidence.collect(..., keep_events=True)`) |
| `GET /api/admin/audit/actions?role=operator` | `{"items": [{"at": …, "role": "operator", "staff": "iM뱅크 이담당", "action": "operator.suspend", "target": "SIM-R-031", "note": "…", "tx": "0x…"}]}` |

### 5.6 권한 표 (서버 검사, ✓ = 허용, 나머지 403)

| 경로 | issuer | operator | city | auditor |
|---|---|---|---|---|
| `GET /api/admin/me`, `DELETE /api/admin/session` | ✓ | ✓ | ✓ | ✓ |
| `/api/admin/issuer/*` (GET·POST) | ✓ | | | |
| `/api/admin/operator/*` (GET·POST) | | ✓ | | |
| `/api/admin/city/*` (GET·POST) | | | ✓ | |
| `GET /api/admin/budget` | | ✓ | ✓ | ✓ |
| `GET /api/admin/audit/*` | | | | ✓ |

구현 규칙: 관리자 라우터의 모든 경로는 `Depends(admin_role(...))` 를 **경로 데코레이터에** 단다. `test_every_admin_route_checks_role` 이 `app.routes` 를 훑어 `/api/admin/` 로 시작하는 모든 경로(세션 만들기 제외)에 역할 의존성이 있는지, 위 표와 같은지 확인한다 — 새 경로를 만들고 검사를 빠뜨리면 테스트가 깨진다.

### 5.7 오류 코드 전체

| 코드 | HTTP | 뜻 / 메시지(요지) |
|---|---|---|
| `AUTH_REQUIRED` | 401 | 로그인이 필요합니다. |
| `SESSION_EXPIRED` | 401 | 로그인 시간이 지났거나 시연 환경이 초기화됐습니다. 다시 로그인해 주세요. |
| `BAD_LOGIN` | 401 | 역할 또는 비밀번호가 맞지 않습니다. |
| `BAD_PIN` | 401 | 단말 PIN 이 맞지 않습니다. |
| `LOGIN_LOCKED` | 429 | 여러 번 틀려 1분 동안 로그인할 수 없습니다. |
| `FORBIDDEN_ROLE` | 403 | 이 기능은 ○○ 권한이 필요합니다. |
| `BAD_ORIGIN` | 403 | 다른 사이트에서 보낸 요청은 받지 않습니다. |
| `BAD_REQUEST` | 422 | 입력값이 올바르지 않습니다(기존 처리기, `app/main.py:51-55`). |
| `NOTE_REQUIRED` | 422 | 사유를 5자 이상 적어 주세요. |
| `UNKNOWN_RESIDENT` · `UNKNOWN_SHOP` · `UNKNOWN_ISSUER` · `UNKNOWN_PROGRAM` · `NO_LEDGER_ENTRY` · `NOT_FOUND` | 404 | 대상을 찾을 수 없습니다. |
| `BAD_KEY` | 400 | P-256 공개키가 아니거나 개인키가 들어 있습니다(공개키만 보내야 합니다). |
| `BAD_PROOF` | 400 | 지갑 키 소유 확인에 실패했습니다. |
| `CHALLENGE_UNKNOWN` · `CHALLENGE_EXPIRED` | 400 | 요청 번호가 없거나 시간이 지났습니다. 다시 시작해 주세요. |
| `ADDRESS_MISMATCH` | 400 | 요청 번호를 받은 지갑 주소와 다릅니다. |
| `BAD_ADDRESS_PROOF` | 400 | 지갑 주소의 주인 서명이 맞지 않습니다. |
| `REQUEST_PENDING` | 409 | 이미 확인 중인 신청이 있습니다. |
| `REQUEST_CLOSED` | 409 | 이미 처리된 신청입니다. |
| `NOT_ELIGIBLE` | 409 | 판정 결과가 '대상 아님'이라 발급할 수 없습니다. |
| `NOT_READY` | 409 | 아직 승인되지 않았습니다. |
| `ALREADY_PICKED_UP` | 410 | 이미 받아 간 증명입니다(서버 사본 삭제됨). |
| `PREVIOUS_NOT_REVOKED` | 200 `ok:false` | 이전 증명이 폐기되지 않아 재연결을 보류합니다. |
| `PAYMENT_CODE_UNKNOWN` | 404 | 결제 번호를 찾을 수 없습니다. |
| `PAYMENT_EXPIRED` | 410 | 결제 요청 시간이 지났습니다. |
| `PAYMENT_CLOSED` | 409 | 이미 끝난 결제 요청입니다. |
| `STALE_NONCE` | 409 | 그사이 다른 결제가 처리됐습니다. 다시 확인해 주세요. |
| `BAD_SIGNATURE` | 400 | 결제 서명이 이 지갑 것이 아닙니다. |
| `AMOUNT_OVER_LIMIT` | 400 | 1회 9,000원까지 결제할 수 있습니다. |
| `SHOP_SUSPENDED` | 409 | 이용이 정지된 가맹점입니다. |
| `PROGRAM_ENDED` | 409 | 지원 사업 기간이 끝났습니다(서버 사전 확인). |
| `SETTLE_HELD` | 409 | 정지된 가맹점은 정산을 보류합니다. |
| `AMOUNT_CHANGED` | 409 | 정산 대기액이 바뀌었습니다. |
| `ALREADY_SUSPENDED` · `NOT_SUSPENDED` · `ALREADY_ACTIVE` | 409 | 이미 그 상태입니다. |
| `NOT_LOCAL` · `NO_KEY` · `NO_MERCHANT` · `NO_CREDENTIAL` | 400 | 기존 코드 그대로(`app/world.py`) |
| 검증 코드 `UNTRUSTED_ISSUER` … `REQUIREMENTS_NOT_MET` | 200 `ok:false` | 기존 `CODE_TO_STEP` (`app/world.py:64-72`) |
| 체인 코드 `MerchantNotAllowed` 등(두 컨트랙트 custom error, 중복 제외 25개) | 400 또는 200 `ok:false` | 기존 `ERROR_MESSAGES` (`app/chain.py:90-116`). 지원 신청·결제에서는 200 `ok:false`, 관리자 조치에서는 400 |
| `INTERNAL` | 500 | 기존 처리기(`app/main.py:58-64`) |

### 5.8 그대로 두는 기존 `/api/*` (`/demo` 전용, 인증 없음)

`GET /api/state` · `POST /api/demo/reset` · `POST /api/match` · `POST /api/issuer/issue` · `POST /api/program/enroll` · `POST /api/program/reverify` · `POST /api/wallet/pay` · `POST /api/issuer/revoke` · `POST /api/program/end` · `POST /api/issuer/rotate-key` · `POST /api/issuer/retire-key` · `POST /api/monitor/simulate` · `POST /api/monitor/scan` · `POST /api/monitor/suspend` · `POST /api/monitor/restore` · `GET /api/merchants` · `GET /api/adapters` — 17개. `app/main.py:81-190` 에서 `app/api/demo.py` 로 옮기고 경로·요청 모델(`EnrollBody`·`PayBody`·`RotateBody`·`RetireBody`·`SimulateBody`·`MerchantBody`)·응답을 바꾸지 않는다. `tests/test_api.py` 전체가 이것의 회귀 시험이다. 새 앱과 같은 `World` 를 쓰므로, 여기서 키를 교체·폐기하거나 초기화하면 새 앱에도 그대로 반영된다(`DEMO_API_ENABLED`, 10장).

---

## 6. 암호 설계

### 6.1 보유자 키(P-256)와 KB-JWT — 브라우저

**만들기와 보관**

```js
// shared/wallet.js
const kp = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
// kp.privateKey.extractable === false — exportKey 를 부르면 InvalidAccessError. 공개키는 규격상 늘 내보낼 수 있다.
const { kty, crv, x, y } = await crypto.subtle.exportKey("jwk", kp.publicKey);   // ext·key_ops 는 버린다
await idbPut("holderKey", { privateKey: kp.privateKey, publicJwk: { kty, crv, x, y }, createdAt: Date.now() });
```

`CryptoKey` 는 구조화 복제가 되므로 IndexedDB 에 객체째 넣고 꺼낸다(Chrome·Safari·Firefox). 꺼낸 키로 서명은 되지만 키 값은 페이지 스크립트도 읽을 수 없다.

**지갑 확인 번호**: RFC 7638 지문 — `{"crv":"P-256","kty":"EC","x":"…","y":"…"}`(사전순, 공백 없음)의 SHA-256. 서버 `sdjwt.jwk_thumbprint` (`app/sdjwt.py:92-95`)와 같은 값이고, 화면에는 16진 앞 8자리를 4자리씩 끊어 보인다("3F9A 1C2E"). 구청 담당자 화면(I3)에도 같은 번호가 떠서, 창구에서 서로 확인할 수 있다.

**발급 신청의 키 소유 증명** — 공개키만 보내면 남의 공개키로 신청할 수 있으므로, 그 키로 서명한 짧은 JWT 를 함께 보낸다.

```
헤더    {"alg":"ES256","typ":"openid4vci-proof+jwt","jwk":{kty,crv,x,y}}
페이로드 {"aud":"https://daegu-seogu.daegu.example/issuer","nonce":"<office challenge>","iat":<서버 시각 기준>}
```

서버(`services/issuance.py`): 헤더 `typ` 확인 → 헤더 `jwk` 와 본문 `holder_jwk` 가 같은지 → `jwt.decode(proof, sdjwt.jwk_to_public_key(holder_jwk), algorithms=["ES256"], audience=issuer_iss, options={"require": ["aud","nonce","iat"]}, leeway=KB_LEEWAY_SECONDS)` → `nonce` 가 이 세션의 요청 번호이고 만료 전인지 → 소비. `holder_jwk` 에 `d` 가 있으면 `BAD_KEY`(개인키를 실수로 보낸 경우 거절하고 저장하지 않는다). 점이 곡선 밖이면 `jwk_to_public_key` 가 실패하므로 `BAD_KEY`. 통과한 `holder_jwk`(kty·crv·x·y)가 발급 때 `cnf.jwk` 로 들어간다(`app/sdjwt.py:150`).

**받은 증명 확인**(저장 전): 발급자 JWT 페이로드를 열어 `cnf.jwk` 의 지문이 내 보유자 키 지문과 같은지 확인한다. 다르면 저장하지 않는다.

**제시물(KB-JWT) 만들기** — 서버 `sdjwt.present` (`app/sdjwt.py:167-182`)와 같은 결과를 브라우저에서 만든다.

```js
// shared/sdjwt.js
async function present(sdJwt, names, holderKey, { aud, nonce, serverTime, t0 }) {
  const [issuerJwt, ...rest] = sdJwt.split("~");
  const chosen = rest.filter((d) => d && names.has(decodeDisclosure(d)[1]));     // [salt, name, value] — UTF-8 로 디코드
  const sdPart = issuerJwt + "~" + chosen.map((d) => d + "~").join("");
  const sdHash = b64u(await crypto.subtle.digest("SHA-256", ascii(sdPart)));      // sd_hash: 끝의 ~ 까지 포함한 ASCII
  const iat = serverTime + Math.floor((performance.now() - t0) / 1000);           // 서버 시각 기준(아래)
  const head = b64u(utf8(JSON.stringify({ alg: "ES256", typ: "kb+jwt" })));
  const body = b64u(utf8(JSON.stringify({ iat, aud, nonce, sd_hash: sdHash })));
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, holderKey, ascii(head + "." + body));
  return sdPart + head + "." + body + "." + b64u(sig);                             // sig 는 64바이트 r||s
}
```

`b64u` 는 패딩 없는 base64url. 서버 `sdjwt.verify` 와 맞춰야 하는 점:

| 서버 검사 | 위치 | 브라우저가 맞추는 것 |
|---|---|---|
| KB 헤더 `typ == "kb+jwt"` | `app/sdjwt.py:240` | 헤더 그대로 |
| `alg` ES256 | `:243-245` (`algorithms=["ES256"]`) | WebCrypto ECDSA P-256 + SHA-256 |
| 서명 형식 | PyJWT 가 64바이트 r‖s 를 DER 로 바꿔 검증 | WebCrypto ECDSA 의 출력이 IEEE P1363 r‖s 64바이트 = JWS ES256 형식(RFC 7518 3.4) 그대로. 변환하지 않는다 |
| `aud` 일치 | `:246` | 요청 번호 응답의 `aud` |
| `iat`·`aud`·`nonce`·`sd_hash` 필수 | `:247` | 네 개 모두. `iat` 는 정수 |
| `nonce` 일치 | `:254` | 요청 번호 응답의 `nonce` |
| `|now − iat| ≤ 300` | `:256` | 서버 시각 기준 `iat` |
| `sd_hash` 일치 | `:258-260` | 고른 disclosure 순서 그대로, 끝의 `~` 포함 |
| **PyJWT 의 `iat` 미래 검사** | PyJWT 2.14 `_validate_iat`: `iat > now + leeway` 면 `ImmatureSignatureError` → 지금 코드에서는 `BAD_KB` | 폰 시계가 1초만 빨라도 거절된다. 그래서 (1) 브라우저는 자기 시계 대신 요청 번호 응답의 `server_time` + 경과 시간을 쓰고, (2) 서버는 KB-JWT 에만 `leeway=KB_LEEWAY_SECONDS`(60)를 준다(4.3 의 `kb_leeway`) |

호환은 두 겹으로 확인한다: pytest 의 "브라우저 역할" 도우미가 PyJWT 를 쓰지 않고 `cryptography` 로 r‖s 를 직접 붙여 KB-JWT 를 만든다(8.1). Playwright 시험이 실제 Chromium 의 `shared/sdjwt.js` 로 만든 제시물을 파이썬 `sdjwt.verify` 로 검증한다(8.3 `test_wallet_core`).

### 6.2 결제 키(secp256k1)와 EIP-712 — 브라우저 서명, 서버 대납

**라이브러리**: ethers 6.17.0 의 `dist/ethers.umd.min.js`(526,551바이트, MIT, sha256 `532950515fd29ae9f7a21ceb2b68100815024d7944c3d5a92246d5b900bd703b`)를 `app/web/vendor/` 에 넣는다. 전역 `ethers` 를 만든다. 받는 명령은 `vendor/README.md` 에 적는다(`npm pack ethers@6.17.0` → `package/dist/ethers.umd.min.js`). 화면은 SRI 로 불러 실수로 바뀐 파일을 막는다:

```html
<script src="/static/vendor/ethers.umd.min.js"
        integrity="sha384-lApM4ELRuFNT7NgNqnXB2zFWgSDdhVvmnOHov2DPJz/2zuNpZImXBeklFr18ilvi"></script>
```

이 파일에는 `eval`·`new Function` 호출이 없어(2026-10-06 확인, 문자열 `new Function` 은 `new FunctionFragment` 뿐) `script-src 'self'` CSP 아래에서 돈다. pytest 하나가 파일 sha256 을 고정한다(`test_vendored_ethers_is_pinned`).

**만들기와 보관** — 결제 키는 ethers 가 쓰는 원시 개인키라 WebCrypto 키로 둘 수 없다. 그래서 non-extractable AES-GCM "감싸기 키"로 암호화해 둔다.

```js
const wrapKey = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
const w = ethers.Wallet.createRandom();                       // crypto.getRandomValues
const iv = crypto.getRandomValues(new Uint8Array(12));
const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, wrapKey, ethers.getBytes(w.privateKey));
await idbPut("wrapKey", wrapKey);
await idbPut("paymentKey", { address: w.address, iv, ct, createdAt: Date.now() });
```

서명할 때만 복호화해 `new ethers.Wallet(hex)` 를 만들고 서명 뒤 참조를 버린다(자바스크립트 문자열은 지울 수 없다 — 10장).

**서명 전 지갑이 확인하는 것** (`wallet.signPayment(typed, expect)`):

1. `typed.domain.name == "DaeguPurposeVoucher"`, `version == "1"`, `chainId`·`verifyingContract` 가 `GET /api/citizen/program` 의 `chain.chain_id`·`chain.voucher` 와 같다.
2. `typed.message.beneficiary == 내 주소`, `amount == 확인 화면에 보인 금액`.
3. `typed.message.merchant == ethers.getAddress(ethers.dataSlice(ethers.keccak256(ethers.toUtf8Bytes("merchant:mealcard:" + shop_id)), 12))` — 서버의 가맹점 주소 규칙(`app/chain.py:160-162`, `MerchantDirectory.address` `app/world.py:251-253`)을 지갑이 다시 계산해, 화면에 보인 가게 이름과 서명할 주소가 같은 가게인지 확인한다.
4. `types` 는 `Payment` 하나뿐(서버는 `EIP712Domain` 을 넣지 않는다 — ethers 는 쓰지 않는 타입이 있으면 거부한다).

그다음 `const sig = await wallet.signTypedData(typed.domain, typed.types, typed.message)` → 65바이트 `0x…`. ethers(내부 noble-secp256k1)는 low-s 서명과 `v ∈ {27, 28}` 을 낸다 — 컨트랙트의 high-s·`v` 검사(`PurposeVoucher.sol:231`)를 통과한다.

**서버**(`services/payments.py`):

1. 결제 번호로 요청을 찾고 상태·만료(`world.now() > deadline` 이면 `PAYMENT_EXPIRED`)를 본다.
2. 본문 `nonce` 가 체인 `nonces(주소)` (`PurposeVoucher.sol:56`)와 다르면 `STALE_NONCE`.
3. 저장해 둔 요청(가맹점 주소·금액·`deadline`·`receiptRef`)과 본문 주소로 결제 의사 데이터를 **서버가 다시 만든다**(`chain.payment_typed_data`, `app/chain.py:367-388`). 시민이 보낸 데이터를 믿지 않으므로 금액을 바꿔 서명하면 서명자 복원이 어긋난다.
4. `Account.recover_message(encode_typed_data(domain, types, message), signature=sig)` 가 주소와 다르면 `BAD_SIGNATURE`(가스 없이 거절). `receiptRef` 를 0x 문자열로 넣어도 bytes 와 같은 서명·복원이 나온다(2026-10-06 eth-account 0.13.7 로 확인).
5. 서명을 `r = sig[0:32]`, `s = sig[32:64]`, `v = sig[64]`(0·1 이면 +27)로 나눠 `World.submit_payment` → `Chain.transact` 가 먼저 `call` 로 시뮬레이션해 거부 사유를 받고(`app/chain.py:290`), 통과하면 집행기관 계정으로 `payWithSig` 를 보낸다. 시민은 코인·가스비가 없다. 수수료는 지금 `_fee_fields`(`app/chain.py:322-333`, Amoy 30 gwei 고정) 그대로.
6. 승인번호는 지금과 같은 규칙 `"A" + receiptRef 앞 8자리`(`app/world.py:563`).

`receiptRef = keccak(f"{shop_id}:{request_id}:{token_hex(8)}")`, `deadline = world.now() + 180`. 단말이 요청을 만든 순간 정해지고, 시민 서명에 그대로 들어간다.

**pytest 의 브라우저 역할**: `Account.create()` 로 결제 키를 만들고, API 가 준 `typed_data` JSON 을 그대로 `Account.sign_typed_data(key, domain, types, message)` 에 넣는다 — ethers 가 받는 것과 같은 JSON 이다.

### 6.3 지급 주소와 증명 묶기 (T2 해소)

지금은 요청 번호가 주소와 상관없는 집합(`app/world.py:189-202`)이고 지급 주소는 서버의 내장 지갑이라(`:443-444`), 시민 키를 브라우저로 옮기면 "가로챈 제시물에 자기 주소를 붙여 먼저 내기"가 열린다(ch5 T2). 이렇게 막는다.

1. **요청 번호를 주소에 묶어 발급한다.** `POST /api/citizen/applications/challenge` 가 받은 `wallet_address` 를 `operator.nonces[nonce].address` 에 저장한다. 만료 300초, 1회용.
2. **제출 때 주소 일치를 검사한다.** 본문 `wallet_address` 가 그 번호의 주소와 다르면 `ADDRESS_MISMATCH`.
3. **주소 주인 서명**: 결제 키로 EIP-191 `personal_sign` 한 아래 문장을 함께 낸다. 서버는 `Account.recover_message(encode_defunct(text=…), signature=…)` 로 주소를 복원해 비교한다(`BAD_ADDRESS_PROOF`).

   ```
   대구 증명지갑 지원 신청
   받는 주소: 0x12aB…9f3C
   요청 번호: kq3V…
   받는 곳: urn:daegu:program:daegu-child-meal
   ```

   지갑은 서버가 준 `address_message` 를 그대로 서명하지 않고, 자기가 같은 틀로 만든 문장과 같을 때만 서명한다(서버가 다른 문장에 서명을 받아 가지 못하게).
4. **KB-JWT 의 nonce 가 같은 번호다.** 보유자 키(증명 주인)와 결제 키(지급 주소 주인)가 **같은 요청 번호에 각각 서명**하므로, 지원 신청 기록(`presentation_sha256`, `address_signature`, `nonce`)만으로 "이 증명의 주인이 이 주소로 받겠다고 했다"를 나중에 제3자가 확인할 수 있다.

| 공격 | 결과 |
|---|---|
| 가로챈 제시물 P(번호 N_A, 주소 A 에 묶임)를 공격자가 주소 B 로 낸다 | `ADDRESS_MISMATCH`. N_A 는 소비되지 않아 진짜 신청은 그대로 통과 |
| 공격자가 B 로 새 번호 N_B 를 받아 P 를 N_B 로 낸다 | 주소 검사·주소 서명은 통과(공격자 B 키)하지만 KB-JWT 안의 nonce 가 N_A 라 `REPLAY` (검증 4단계) |
| 공격자가 P 를 N_A·주소 A 로 먼저 낸다 | 주소 A 의 주인 서명이 없어 `BAD_ADDRESS_PROOF`. 본문 전체를 가로채 그대로 내도 지급은 A(피해자)에게 간다 |
| 공격자가 피해자 지갑을 속여 공격자 번호(N_B, B 에 묶임)로 제시하게 한다(피싱) | 앱은 막지 못한다 — 시민 앱은 **자기 주소로 자기가 받은 번호로만** 제시하고 외부에서 받은 번호를 쓰지 않는다. 다른 앱·악성 페이지는 범위 밖(10장) |

KB-JWT 페이로드에 주소를 직접 넣는 방법(ch5 T2 의 개선안)도 검토했지만 택하지 않았다: `sdjwt.verify` 가 KB 클레임을 돌려주지 않아 검증 코드를 넓혀야 하고, 표준 검증기는 낯선 클레임을 무시한다. 위 3·4 가 같은 효과(두 키가 같은 번호에 서명)를 낸다. **체인은 이 묶음을 확인하지 않는다** — `grant` 는 집행기관이 넘긴 주소를 그대로 쓴다(T1·B1, 10장).

### 6.4 키 분실·브라우저 초기화 — 재발급과 재연결

```
 새 폰                         서구청 창구 API                   서구청 담당자            iM뱅크 창구 API                 체인
  │ 지갑 만들기(새 키 두 개)          │                               │                       │                          │
  │ 모의 본인확인 ────────────────▶ 세션                              │                       │                          │
  │ 재발급 신청(revoke_now, 새 공개키, 키 소유 증명) ─▶ 이전 유효 증명 폐기 ──────────────────────────────────────────▶ revoke(idx_old)
  │                                │ 대기열(kind=reissue)  ─────────▶ 승인                     │                          │  ← 예전 폰 결제는 여기서 멈춤(CredentialRevoked)
  │ 증명 받기 ◀───────────────────── 새 증명(cnf=새 보유자 키, 같은 가명 번호)                  │                          │
  │ 지원 신청(새 주소에 묶인 번호 · 제시 · 주소 서명) ──────────────────────────────────────▶ 검증 6단계                 │
  │                                │                               │                       │ nullifierOwner = 예전 주소 │
  │                                │                               │                       │ isRevoked(grantRef.idx_old)? ── 예 ─▶ rebind(nullifier, 새 주소)
  │ "남은 지원금 142,000원을 이 폰으로 옮겼습니다" ◀─────────────────────────────────────── moved = 예전 잔액 ◀── Rebound / Transfer
```

- **가명 번호가 같다**: 같은 가구·사업·기간이면 재발급해도 같은 값(`IssuerOffice.pseudonym`, `app/world.py:146-148`). 그래서 새 지급이 아니라 재연결이 된다(`AlreadyGranted` 로 이중 수령이 막힌다 — `PurposeVoucher.sol:162`).
- **재연결 전 이전 증명 폐기 확인**: 4.3 의 조건. 판단 근거가 체인의 `grantRef(예전 주소).statusIndex` 와 폐기 비트라서 서버를 다시 켜도 같다. 폐기되지 않았으면 보류(`PREVIOUS_NOT_REVOKED`)하고, 서구청은 [번호로 폐기](대장에 없는 번호)로 정리한다.
- **예전 폰이 남아 있으면**: 그 지갑의 증명 상태가 "폐기됨"으로 바뀌고, 잔액은 0 이 된다(재연결 뒤). 예전 폰을 훔친 사람이 재발급 전에 쓰는 것은 `revoke_now` 로 신청 순간 막는다.
- **같은 폰에서 브라우저 데이터만 지워진 경우**도 같은 흐름이다. 앱은 첫 화면에서 IndexedDB 에 지갑이 없으면 `#/welcome` 의 [폰을 바꿨거나 지갑이 지워졌어요]를 크게 보인다.
- **증명이 유출 대응 키 교체로 무효가 된 경우**(KEY_UNTRUSTED): 시민 키는 그대로이므로 지갑을 새로 만들 필요 없이 재발급(`kind: "reissue"`, `reason: "key_rotated"`, `revoke_now: false`)만 받고 지원 신청하면 같은 주소로 재연결된다(기존 `test_issuer_key_rotation_and_leak_response` 와 같은 동작).
- 재연결은 체인에 예전 주소 → 새 주소 연결(`Rebound(from, to)`)을 남긴다(B5, 10장).

### 6.5 저장 위치별 위험과 이번 대응

| 저장 위치 | 무엇 | 위험 | 이번 대응 | 남는 위험 |
|---|---|---|---|---|
| IndexedDB `holderKey` | P-256 개인키(CryptoKey, non-extractable) | XSS 가 페이지 안에서 **서명**은 할 수 있다(키 값은 못 빼냄). 브라우저 프로필 파일을 통째로 복사하면 키 재료도 따라간다(보안 칩 아님) | CSP, `innerHTML` 금지, 외부 스크립트 없음, `frame-ancestors 'none'` | XSS 면 그 순간 제시 가능 |
| IndexedDB `wrapKey` · `paymentKey` | AES-GCM 감싸기 키(non-extractable) + 결제 개인키 암호문 | XSS 는 복호화해 결제 서명·키 유출까지 가능. 감싸기 키도 같은 프로필에 있어 기기 탈취에는 약함 | 위와 같음, 서명 순간에만 복호화. 결제마다 금액·가게 확인 화면을 거침 | **결제 키는 XSS·기기 탈취에 무력**. 이번 대응은 "IndexedDB 내보내기·백업 파일만으로는 못 씀" 수준 |
| IndexedDB `credentials` | SD-JWT 원본(이름·소득 구간 등) — `wrapKey` 로 암호화 | 공용 기기에서 다른 사람이 앱을 열면 증명 내용을 본다 | 암호화 + [이 기기 지갑 지우기] | 앱을 여는 사람은 볼 수 있다(잠금 없음, N10) |
| IndexedDB `presentationLog` | 보낸 정보 기록(기관·시각·항목 이름) | 값은 없음 | — | — |
| `localStorage` | 화면 설정(마지막 탭)만 | — | 민감 정보 금지 | — |
| HttpOnly 쿠키 | 세션 토큰 | CSRF, 공용 기기 | `SameSite=Strict`, `Origin` 검사, JSON 본문만, 경로 한정 | 브라우저를 닫아도 만료 전까지 유효 |
| 서버 메모리 | 수령 대기 증명, 세션, 요청 번호 | 서버 운영자는 볼 수 있다 | 수령 확인 즉시·24시간 뒤 삭제, 본문 로그 금지 | 4.4 |
| 브라우저 저장소 정리 | 지갑 전체 | Safari 는 7일 동안 그 사이트를 쓰지 않으면 스크립트 저장소를 지운다(홈 화면에 추가한 웹 앱은 예외). 저장 공간이 모자라면 다른 브라우저도 지울 수 있다 | `navigator.storage.persist()` 요청, 거절 시 경고, 재발급+재연결 흐름 | 지워지면 재발급까지 결제 불가 |

**보안 컨텍스트**: `crypto.subtle` 은 https 또는 `localhost`·`127.0.0.1` 에서만 있다. 같은 와이파이의 폰으로 `http://192.168.x.x:8700` 을 열면 지갑을 만들 수 없다(2.1 실패 경우). 실제 폰 시연은 `SSL_CERTFILE`·`SSL_KEYFILE`(예: mkcert 로 만든 로컬 인증서)로 서버를 https 로 켜거나, 같은 컴퓨터 브라우저의 모바일 화면 흉내로 한다.

**CSP**(`/`, `/app`, `/admin`, `/pos` 와 그 정적 파일):

```
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self';
connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
```

E2E 는 페이지마다 콘솔의 CSP 위반("Refused to …")이 0건인지 확인한다.

---

## 7. `/demo` 이전 계획

시연 영상(`docs/presentation/시연영상_초안.mp4`)·발표 덱·보고서가 지금 화면 기준이므로 화면과 동작은 한 글자도 바꾸지 않고 경로만 옮긴다.

| 항목 | 지금 | 바뀐 뒤 |
|---|---|---|
| 화면 파일 | `app/web/index.html` · `app.js` · `style.css` | `git mv` 로 `app/web/demo/` 아래로(이력 유지) |
| 화면이 부르는 정적 경로 | `/static/style.css`, `/static/app.js` (`app/web/index.html:10`, `:52`) | `/static/demo/style.css`, `/static/demo/app.js` — 이 두 줄만 고친다 |
| 화면 경로 | `GET /` (`app/main.py:76-78`) | `GET /demo`. `GET /` 는 입구(3.6), `/?present=…` 는 `/demo?present=…` 로 307 |
| 정적 마운트 | `/static` → `app/web` (`app/main.py:38`) | 그대로(`/static/demo/…`, `/static/app/…`, `/static/vendor/…` 가 모두 여기로) |
| API | `app/main.py:81-190` | `app/api/demo.py` 로 옮김, 경로·응답 그대로(5.8) |
| `app.js` 안의 호출 | 절대 경로 `/api/...`, `localStorage` 키 `present` | 바꿀 것 없음(같은 origin) |
| `scripts/capture_demo.py` | `BASE + "/"` (`:135`), `BASE + "/?present=1"` (`:177`) | `BASE + "/demo"`, `BASE + "/demo?present=1"`. 머리 설명(`:1-9`)의 경로도 |
| `docs/presentation/record_demo.py` | `base + "/?present=1"` (`:115`), 설명 `:1-4` | `base + "/demo?present=1"` |
| `docs/presentation/README.md:37` | `http://127.0.0.1:8700/?present=1` | `/demo?present=1` 로 고치고 "옛 주소도 이동됩니다" 한 줄 |
| README | 실행하기(`:29`), 시연 순서 표, 녹화 모드(`:54`), "무엇이 실제이고 무엇이 모의인가"의 지갑 키 줄(`:72`), 테스트 개수(`:31` 의 124 — 실제 126), 폴더 구조 | 입구 주소 안내, "새 구성: 시민 앱·관리자 콘솔·가맹점 단말" 절과 데모 로그인 정보, 기존 시연은 `/demo`, 지갑 키 줄을 "시민 앱: 브라우저(WebCrypto·IndexedDB) / `/demo`: 서버 메모리(시연)"로, 테스트 개수 갱신, 폴더 구조에 `app/api`·`app/services`·`app/web/{app,admin,pos,shared,vendor,demo}` |
| ARCHITECTURE | 한 바퀴 그림, 위협 모델 | "앱 구성과 신뢰 경계" 절 추가(0장 그림 요약), 위협 모델에 줄 추가: 가로챈 제시물 주소 바꿔치기 → `test_intercepted_presentation_cannot_be_redirected`, 관리자 권한 → `test_every_admin_route_checks_role`, 서버의 시민 키 보관 → `test_server_never_holds_citizen_private_keys`, 단말 사유 노출 → `test_pos_never_sees_beneficiary_reasons` |
| 그대로 두는 것 | — | 발표 덱·대본·`build_deck.js`·제안요약서·보고서(제출본). 그 안의 `http://127.0.0.1:8700/?present=1` 은 이동으로 계속 맞고, `http://127.0.0.1:8700` 은 입구에서 `/demo` 로 한 번 더 누르면 된다 |

보고서(ch5)의 `app/web/app.js:228` 같은 인용은 제출본 커밋 기준이다. 옮기기 전에 `e80e1a7` 에 제출본 태그(예: `submit-v1`)를 붙이자는 ch5 5.3 의 권고를 먼저 처리하면 인용이 계속 가리킬 곳이 생긴다(태그 붙이기는 팀장 확인 사항 — 이 작업이 대신 하지 않는다).

---

## 8. 테스트 계획

### 8.1 브라우저 역할 도우미 (`tests/_browser_role.py`)

pytest 가 브라우저를 흉내 낸다. **PyJWT 로 KB-JWT 를 만들지 않는다** — WebCrypto 와 같은 방식(서명 입력 직접 조립, `cryptography` 로 서명해 DER → r‖s 64바이트로 바꿔 붙임)으로 만들어, 서버가 "브라우저가 만든 것"을 받아들이는지 시험한다.

```python
class BrowserWallet:
    holder: ec.EllipticCurvePrivateKey      # P-256 — 서버로 보내지 않는다
    pay: LocalAccount                       # eth_account.Account.create()
    def public_jwk(self) -> dict            # {kty, crv, x, y}
    def proof_jwt(self, aud, nonce, iat) -> str
    def present(self, sd_jwt, names, aud, nonce, iat) -> str      # 수동 조립 KB-JWT
    def address_proof(self, nonce, aud) -> str                    # EIP-191 (6.3 의 문장 틀)
    def sign_payment(self, typed_data: dict) -> str               # API 가 준 JSON 그대로 sign_typed_data
```

여러 행위자는 `TestClient(app)` 를 따로 연다(쿠키가 섞이지 않게): 시민 A·B, 서구청·iM뱅크·대구시·감사, 단말. 시계는 `monkeypatch.setattr(main.world, "now", lambda: t)` 로 옮긴다.

### 8.2 pytest — 새 API (기존 126개는 그대로 통과해야 한다)

| 파일 | 시험 | 확인하는 것 |
|---|---|---|
| `tests/test_citizen_api.py` | `test_full_citizen_journey_over_http` | 본인확인 → 키 소유 증명 → 신청 → 서구청 승인 → 받기·ack(서버 사본 삭제) → 요청 번호 → 제시 → 지급 150,000원 → 단말 요청 → 결제 승인 → 이용 내역(체인 색인)에 지급·결제 |
| | `test_three_children_household_gets_three_shares` | R-102 지급액 = 150,000 × 3 |
| | `test_ineligible_resident_cannot_be_issued` | R-103·R-104 승인 시 `NOT_ELIGIBLE`, 반려 사유가 시민 `me` 에 보임 |
| | `test_server_never_holds_citizen_private_keys` | 전 흐름 뒤 `World`·`Store` 를 `repr`·JSON 으로 훑어 보유자 키 `d` 값과 결제 개인키 16진이 어디에도 없음. `holder_jwk` 에 `d` 를 넣으면 `BAD_KEY` |
| | `test_issuance_proof_must_match_holder_key` | 다른 키로 서명한 proof → `BAD_PROOF`, 남의 세션 번호·만료 번호 → `CHALLENGE_*` |
| | `test_credential_is_bound_to_submitted_key` | 받은 SD-JWT 의 `cnf.jwk` = 신청한 공개키, 다른 키로 KB 서명 시 `BAD_KB` |
| | `test_intercepted_presentation_cannot_be_redirected` | 6.3 표의 첫 세 줄: `ADDRESS_MISMATCH`(번호 미소비 → 진짜 신청 통과), `REPLAY`, `BAD_ADDRESS_PROOF` |
| | `test_application_challenge_expires_and_is_single_use` | 300초 뒤 `CHALLENGE_EXPIRED`, 두 번째 제출 `CHALLENGE_UNKNOWN` |
| | `test_kb_iat_clock_skew` | `iat` 가 +30초면 통과, +120초면 `BAD_KB`, −400초면 `STALE` |
| | `test_office_cookie_is_not_sent_to_bank_window` | 로그인 응답의 쿠키 `Path=/api/citizen/office`, 지원 신청 API 는 세션 없이 동작하고 세션 쿠키를 읽지 않음(서비스 함수 서명에 세션이 없음) |
| | `test_lost_phone_reissue_rebinds_without_new_money` | 결제 1회 → 새 지갑 → `revoke_now` 재발급(예전 주소 결제 즉시 `CredentialRevoked`) → 승인 → 신청 → `rebound`, `moved` = 남은 잔액, `totalSupply` 불변, 예전 주소 잔액 0 |
| | `test_rebind_is_held_until_previous_credential_is_revoked` | `issuer.active` 를 비워 재시작을 흉내 → 재발급(자동 폐기 없음) → 신청 → `held`/`PREVIOUS_NOT_REVOKED` → 서구청 "번호로 폐기" → 재신청 `rebound` |
| | `test_status_index_never_collides` | `secrets.randbelow` 를 대장에 있는 번호·폐기된 번호를 먼저 내도록 바꿔 끼워도 새 번호가 나옴(T4) |
| | `test_wallet_view_reports_blocked_reason` | 폐기 → `CredentialRevoked`, 키 폐기 → `UntrustedIssuerKey`, 발급기관 정지 → `IssuerInactive`, 종료 → `ProgramEnded` |
| | `test_world_reset_invalidates_sessions` | `/api/demo/reset` 뒤 세 종류 세션 모두 `SESSION_EXPIRED`, `world_id` 바뀜 |
| `tests/test_pos_api.py` | `test_payment_request_lifecycle` | 대기 → 승인, 단말 응답 키 = `{request_id, status, amount, approval_no, at}`(수급자 정보 없음) |
| | `test_payment_request_expires` | 시계 +181초 → 시민 승인 `PAYMENT_EXPIRED`, 단말 상태 `expired` |
| | `test_payment_cannot_be_approved_twice` | 두 번째 승인 `PAYMENT_CLOSED`, 결제 1건 |
| | `test_tampered_amount_fails_signature` | 시민이 금액을 바꾼 데이터에 서명 → `BAD_SIGNATURE`(서버가 데이터를 다시 만들기 때문) |
| | `test_stale_nonce_is_reported` | 같은 주소로 다른 결제를 먼저 처리 → 옛 nonce 서명 `STALE_NONCE` |
| | `test_pos_never_sees_beneficiary_reasons` | 증명 폐기 후 결제 거절 → 단말 사유 = "고객 쪽 사유"(폐기라는 말 없음), 시민 응답에는 `CredentialRevoked` |
| | `test_suspended_shop_cannot_request_and_inflight_request_fails` | 정지 가맹점 요청 생성 `SHOP_SUSPENDED`; 요청 뒤 정지 → 승인 `MerchantNotAllowed` |
| | `test_amount_limits` | 0원·9,001원 `AMOUNT_OVER_LIMIT` |
| | `test_pos_today_and_receivable_follow_chain` | 매출 합계·정산 대기액 = 체인 `Paid`·`receivable` |
| `tests/test_admin_api.py` | `test_issuer_queue_approve_reject_and_ledger` | 대기열·승인·반려·대장 상태(체인 확인) |
| | `test_revoke_requires_reason_and_stops_spending` | 사유 없음 `NOTE_REQUIRED`, 폐기 뒤 결제 `CredentialRevoked`, 조치 기록에 담당자 이름 |
| | `test_key_rotation_reports_affected_credentials` | 유출 대응 교체 `affected_credentials` = 그 키로 발급한 유효 증명 수, 그 지원금 결제 `UntrustedIssuerKey` |
| | `test_fraud_review_decisions_are_recorded` | 분석 → 정지(사유·확인 필수) → 해제 → 결정 기록 3건 남고 정지 근거가 지워지지 않음 |
| | `test_settlement_full_cycle` | 결제 2건 → 정산 대기 → `AMOUNT_CHANGED`(그사이 결제) → 정산 → `Settled` 이벤트·대기액 0 → 재정산 `NothingToSettle` |
| | `test_suspended_merchant_settlement_is_held` | 정지 가맹점 `SETTLE_HELD` |
| | `test_program_end_burns_every_beneficiary` | 시민 2명 + 내장 지갑 잔액 → 종료 이동 → 소각 `addresses` = 3, `burned` = 합, `expiredTotal` 일치 |
| | `test_city_can_suspend_and_resume_issuer` | 정지 → 지원 신청 `UNTRUSTED_ISSUER`(검증 1단계), 결제 `UntrustedIssuerKey`, 서구청 폐기 `IssuerInactive` → 재개 → 정상 |
| | `test_budget_reconciliation_holds_after_full_flow` | 지급·결제·정산·소각 뒤 대조식 ①②③ 모두 `ok` |
| `tests/test_permissions.py` | `test_every_admin_route_checks_role` | `app.routes` 를 훑어 5.6 표와 같은지 |
| | `test_wrong_role_gets_403_and_no_session_gets_401` | 역할 × 경로 전부(매개변수화) |
| | `test_auditor_cannot_change_anything` | 감사 역할로 모든 POST → 403 |
| | `test_login_lockout` | 5회 실패 → `LOGIN_LOCKED`, 60초 뒤 풀림 |
| | `test_cross_origin_post_is_refused` | `Origin: https://evil.example` → `BAD_ORIGIN` |
| | `test_security_headers` | `/app`·`/admin`·`/pos` 에 CSP 등, `/demo` 에는 없음 |
| | `test_demo_page_and_legacy_paths` | `/demo` 200(옛 화면 제목), `/?present=1` → 307 `/demo?present=1`, `/static/demo/app.js` 200 |
| | `test_vendored_ethers_is_pinned` | `app/web/vendor/ethers.umd.min.js` sha256 고정 |
| | `test_default_passwords_refuse_public_host` | `HOST=0.0.0.0` + 기본 비밀번호면 `__main__` 이 시작하지 않음 |

새 시험은 기존 스타일대로 한국어 docstring, 시나리오는 한 함수에 단계 주석. Python 3.9 에서도 돌아야 한다(CI 행렬, `.github/workflows/tests.yml`) — `match` 문, 런타임 `X | Y` 타입 표기 금지.

### 8.3 Playwright E2E (`tests/e2e/`)

- **서버**: `tests/e2e/conftest.py` 가 빈 포트를 골라 `subprocess.Popen([sys.executable, "-m", "app"], env={…, "CHAIN_MODE": "local", "MATCHING_ENGINE": "rule", "PORT": …, "ADMIN_PASSWORD_*": "e2e-…"})` 로 켜고 `/api/citizen/program` 이 응답할 때까지 기다린다(같은 프로세스의 TestClient 시험과 전역 `world` 가 섞이지 않게 별도 프로세스).
- **브라우저**: Playwright Chromium(이 환경은 `/opt/pw-browsers/chromium`, 없으면 `PLAYWRIGHT_CHROMIUM` 환경변수). `playwright` 모듈이나 브라우저가 없으면 모듈 전체를 건너뛴다(`pytest.importorskip`) — 기존 CI 는 그대로 초록. 마커 `e2e` 는 `conftest.py` 의 `pytest_configure` 에서 등록.
- **문맥(context)**: 시민 A·B(모바일 390×844, `locale="ko-KR"`, `timezone_id="Asia/Seoul"`), 서구청·iM뱅크·대구시·감사(1440×900, 역할마다 별도 context), 단말(1024×768). 시민 B 의 "폰 분실"은 새 context(빈 IndexedDB)로.
- **모든 페이지 공통 확인**: 콘솔 오류 0, CSP 위반 0, 요청 실패(5xx) 0.

`test_wallet_core.py` (WP2) — `/static/shared/selftest.html` 을 열고 `page.evaluate` 로:

1. 지갑 만들기 → 새로고침 → 같은 주소·같은 지문(IndexedDB 유지).
2. `crypto.subtle.exportKey("jwk", holderPrivateKey)` 가 실패(non-extractable).
3. 파이썬이 페이지의 공개키로 SD-JWT 를 발급 → 페이지가 4개 항목으로 제시 → 파이썬 `sdjwt.verify` 통과, 공개 항목 = 4개.
4. 페이지가 서명한 EIP-712 결제 의사 → `recover_payment_signer` = 페이지 주소 → 로컬 EVM `payWithSig` 통과.
5. 지갑 지우기 → IndexedDB 비어 있음.

`test_full_flow.py` (WP5) — 실제 화면을 눌러 한 바퀴:

| # | 행위자 | 동작 | 확인 |
|---|---|---|---|
| 1 | 시민 A | `/app` → 시작 → 지갑 만들기 → 본인확인 R-101 → 증명 신청 | "서구청이 확인하고 있습니다", 지갑 확인 번호 표시 |
| 2 | 서구청 | `/admin` 로그인 → 발급 신청 → 같은 확인 번호 → 발급 승인 | "체인 기록 없음" |
| 3 | 시민 A | 증명 받기 → 지원 신청 → 동의 → 신청 | `balance` = 150,000원, 보낸 정보 기록 4가지 |
| 4 | 단말 | `/pos` 로그인(서구 가맹점) → 8,000원 → 결제 요청 | 6자리 번호 |
| 5 | 시민 A | 결제 → 번호 입력 → 확인 화면의 가게 이름·금액 → 승인 | 승인번호, 잔액 142,000원 |
| 6 | 단말 | — | "결제 승인 8,000원", 오늘 1건, 정산 대기 8,000원 |
| 7 | 시민 B | R-102 로 1–3 반복, 9,000원 결제 1회 | 450,000원 지급 |
| 8 | 시민 B | 새 context → [폰을 바꿨거나 지갑이 지워졌어요] → 재발급(폰 분실) | 서구청 승인 뒤 지원 신청 → "441,000원을 이 폰으로 옮겼습니다" |
| 9 | 서구청 | 발급 대장 → 시민 A 증명 폐기(사유) | 결과 줄에 체인 기록 |
| 10 | 시민 A | 홈 | `blocked-reason` = 폐기 문구, 결제 시도 → 거절 문구; 단말에는 "고객 쪽 사유" |
| 11 | iM뱅크 | 부정 의심 검토 → 분석 → 정지 권고 1위 → 이용 정지(사유·확인) | 결정 기록 |
| 12 | 단말 | 정지된 모의 가맹점으로 로그인 | 정지 띠, 결제 요청 비활성 |
| 13 | iM뱅크 | 정산 → 4번 가맹점 8,000원 정산 | 단말 정산 대기 0 |
| 14 | 대구시 | 예산 현황 | 대조식 ①②③ ✓ / 발급기관 정지 → 시민 B 결제 거절 → 재개 → 결제 승인 |
| 15 | iM뱅크 | 사업 종료 → 시연 이동 → 소각 | 소각 주소 수·합계, 시민 B 홈 "지원 기간이 끝났습니다" |
| 16 | 감사 | 체인 기록 → `Paid`·`Settled`·`Expired` 행, 형식 검사 전부 통과 / 관리 조치 기록에 2·9·11·13·14·15 와 담당자 이름 | — |
| 17 | 공통 | `/demo` 열기 → 녹화 모드 `다음 →` 3번 | 기존 화면 동작(`flowItems().length` = 12) |

실행: `.venv/bin/python -m pytest tests/e2e -q`(약 2분 목표). CI 에는 ubuntu 한 줄만 따로 둔다(`python -m playwright install --with-deps chromium` 뒤 `pytest tests/e2e`) — 선택.

---

## 9. 작업 분해 — 다섯 꾸러미

파일 소유권이 겹치지 않는다. 다른 꾸러미 파일을 고쳐야 하면 그 꾸러미에 요청한다. **계약(5장·3.7)이 꾸러미 사이의 경계**다.

| 꾸러미 | 소유 파일 |
|---|---|
| WP1 백엔드 | `app/main.py`, `app/__main__.py`, `app/config.py`, `app/world.py`, `app/sdjwt.py`, `app/chain.py`, `app/evidence.py`, `app/api/**`, `app/services/**`, `.env.example`, `tests/_browser_role.py`, `tests/test_citizen_api.py`, `tests/test_pos_api.py`, `tests/test_admin_api.py`, `tests/test_permissions.py` |
| WP2 브라우저 지갑 코어 | `app/web/vendor/**`, `app/web/shared/**`(`ui.js`·`sdjwt.js`·`wallet.js`·`base.css`·`selftest.html`), `tests/e2e/conftest.py`, `tests/e2e/test_wallet_core.py` |
| WP3 시민 앱 | `app/web/app/**` |
| WP4 관리자 콘솔 | `app/web/admin/**` |
| WP5 가맹점 단말 · `/demo` 이전 · 문서 · 통합 E2E | `app/web/pos/**`, `app/web/demo/**`(옮겨 온 세 파일), `app/web/index.html`(새 입구), `scripts/capture_demo.py`, `docs/presentation/record_demo.py`, `docs/presentation/README.md`, `README.md`, `ARCHITECTURE.md`, `requirements-dev.txt`, `.github/workflows/tests.yml`, `tests/e2e/test_full_flow.py` |

순서: WP1·WP2 를 먼저 함께 시작한다. WP1 은 첫 단계로 **API 골격**(모든 경로·세션·권한·오류 형식, 응답은 계약 모양)을 먼저 올려 WP3·WP4·WP5 가 실제 서버로 화면을 만들 수 있게 한다. WP5 는 첫 단계로 `git mv` 와 경로 두 줄을 끝낸다(WP1 의 `/demo` 경로가 그 파일을 가리킨다). 마지막에 WP5 가 통합 E2E 를 돌린다.

### WP1 백엔드

- **입력**: 이 문서 4·5·6장, 기존 `app/*.py`, `tests/test_api.py`·`tests/test_rpc_paths.py`(바꾸지 않는 회귀 시험).
- **출력**: 4.2 의 `app/api`·`app/services`, 4.3 의 `World` 일반화, `sdjwt.verify(kb_leeway)`, `chain.payment_typed_data_json`·`recover_payment_signer`, `evidence.collect(keep_events)`, `DemoError.status`, 보안 헤더·Origin 미들웨어, 화면 경로(`/`·`/app`·`/admin`·`/pos`·`/demo`), 설정값(4.6)과 시작 검사, 8.2 의 시험 전부.
- **완료 기준**: 기존 126개 + 8.2 전부 통과(Python 3.9·3.12). 5장의 모든 경로·응답 키·오류 코드가 계약과 같다(다르면 이 문서를 같이 고친다). `/api/*` 17개의 응답이 바뀌지 않는다. 시민 개인키를 받거나 저장하는 경로가 없다. `.venv/bin/python -m app` 이 지금처럼 3초 안팎에 켜진다.

### WP2 브라우저 지갑 코어

- **입력**: 6.1·6.2·6.3·6.5, 5.3 의 요청·응답 모양, npm 의 ethers 6.17.0.
- **출력**: `vendor/ethers.umd.min.js`(+ 라이선스, 버전·sha256·받는 명령 README), `shared/ui.js`(지금 `app/web/app.js:74-116` 도우미 + `confirmDialog`·해시 라우터·`api()` 의 `credentials: "same-origin"`·오류 객체 규칙), `shared/sdjwt.js`(b64u·disclosure 디코드·클레임 펼치기·`present`·`proofJwt`·지문), `shared/wallet.js`(전역 `DaeguWallet`: `open`·`status`·`create`·`reset`·`holderPublicJwk`·`holderThumbprint`·`signProofJwt`·`present`·`address`·`signAddressProof`·`signPayment(typed, expect)`·`credentials.list/add/archive`·`log.add/list`), `shared/base.css`, `shared/selftest.html`, E2E 공용 `conftest.py`, `test_wallet_core.py`.
- **IndexedDB 스키마**: DB `daegu-wallet` 버전 1, 객체 저장소 `kv` 하나 — 키 `meta`(`{schema: 1, createdAt}`), `holderKey`, `wrapKey`, `paymentKey`, `credentials`(배열, 각 항목 `{id, iv, ct}` — 평문은 `{sdJwt, issuerName, issuerKid, statusIdx, vct, receivedAt, requestId, chain: {chainId, registry}}`), `presentationLog`.
- **완료 기준**: 8.3 `test_wallet_core` 다섯 가지 통과. 보안 컨텍스트가 아니거나 IndexedDB 를 못 쓰면 `DaeguWallet.status()` 가 이유를 돌려준다(`{secure: false}` 등). 세 앱이 같은 파일을 쓰고, 어떤 함수도 개인키를 반환하지 않는다.

### WP3 시민 앱

- **입력**: 2.1, 3.1·3.2·3.7, 부록 A, WP2 의 `DaeguWallet`·`ui.js`, WP1 의 `/api/citizen/*`.
- **출력**: `app/web/app/index.html`·`app.js`·`style.css`.
- **완료 기준**: S1–S11 과 상태 띠·실패 경우가 360×740·390×844 에서 손가락·키보드로 된다. 부록 A 의 모든 코드에 문구가 있다. 인라인 스크립트·`style` 속성 없음(CSP 위반 0). 홈의 "다음에 할 일"이 3.2.1 상태 기계대로 바뀐다. 3초 폴링은 화면이 보일 때만(`visibilitychange`).

### WP4 관리자 콘솔

- **입력**: 2.2–2.5, 3.1·3.3·3.7, WP2 의 `ui.js`, WP1 의 `/api/admin/*`.
- **출력**: `app/web/admin/index.html`·`admin.js`·`style.css`.
- **완료 기준**: 역할 네 개 각각 로그인 → 자기 메뉴만 보임 → 모든 조치가 확인창(사유 필수 조치는 빈 사유로 못 누름)을 거친다. 401·403·429 화면 처리. 조치 결과 줄에 체인 기록(해시·블록, 테스트넷이면 링크). 감사 역할에는 상태를 바꾸는 버튼이 하나도 없다. 1440×900 과 1024×768 에서 표가 넘치지 않는다.

### WP5 가맹점 단말 · `/demo` 이전 · 문서 · 통합 E2E

- **입력**: 2.6, 3.4·3.6·3.7, 7장, 8.3, WP1–WP4 결과.
- **출력**: `app/web/pos/*`, 입구 `app/web/index.html`, `git mv` 한 `/demo` 파일과 경로 두 줄, 녹화·캡처 스크립트 경로, README·ARCHITECTURE·`docs/presentation/README.md`, `requirements-dev.txt` 에 `playwright`, (선택) CI 의 E2E 작업, `test_full_flow.py`.
- **완료 기준**: P1–P5 와 공개 사유 표대로 동작. `/demo` 가 옮기기 전과 같다 — `scripts/capture_demo.py` 를 한 번 돌려 8단계가 끝까지 가고, `record_demo.py` 의 `flowItems().length` 가 12(로컬). `/?present=1` 이동 확인. 8.3 `test_full_flow` 17단계 통과. README 의 실행 절차는 여전히 Python 만 요구한다. 커밋 메시지·문서는 한국어.

---

## 10. 남는 한계와 정직한 문구

### 10.1 남는 한계

| # | 한계 | 영향 | 관련 |
|---|---|---|---|
| L1 | 본인확인은 모의다 | 누구나 데모 주민을 고를 수 있다. 실명 확인·대리 신청 방지 없음 | N1 |
| L2 | 기관 기록이 메모리다 | 서버를 다시 켜면 세션·발급 신청·발급 대장·수령 대기 증명·지원 신청 기록·진행 중 결제 요청·원화 모의 이체 번호·검토 결정·관리 조치 기록이 사라진다. 로컬 EVM 은 체인도 새로 배포되어 시민 증명이 쓸모없어진다(앱이 알아채 안내). rpc 모드에서는 잔액·폐기·정산·소각과 그것으로 만든 화면(지급 내역·예산·이용 내역·매출)은 체인에서 다시 맞는다 | N2, 4.4 |
| L3 | 체인 권한 구조는 그대로다 | 화면·API 에서는 역할을 나눴지만, 체인에서는 iM뱅크 계정 혼자 `grant`·`rebind`·가맹점 등록·정지·정산을 할 수 있다(B1·B2). 재연결 전 이전 증명 폐기 확인은 **앱 계층**이라 집행기관 계정을 가진 사람은 건너뛸 수 있다. 테스트넷은 세 역할이 한 계정이다(B3) | N3 |
| L4 | 기관 키가 한 서버 프로세스에 있다 | 서구청 서명키·서명키 파일·대구시·iM뱅크 계정 키를 같은 서버가 들고, 구청 기록과 은행 기록도 같은 메모리에 있다. 은행 창구 API 가 본인확인 세션을 받지 않는 것은 **코드 경계**이지 기관 분리가 아니다 — 서버 운영자는 이름과 가명 주소를 이을 수 있다 | 0장 |
| L5 | 결제 키는 XSS·기기 탈취에 무력하다 | 감싸기 키도 같은 브라우저 프로필에 있다. 보유자 키는 값이 빠져나가지 않지만 XSS 가 그 순간 서명할 수는 있다. 결제 PIN·생체 인증 없음 | 6.5, N10 |
| L6 | 브라우저 저장소가 지워질 수 있다 | Safari 7일 규칙, 저장 공간 정리, 사용자의 데이터 삭제 → 재발급까지 결제 불가 | 6.5 |
| L7 | 보안 컨텍스트가 필요하다 | 같은 와이파이의 폰으로 http 주소를 열면 지갑을 못 만든다. https 설정(`SSL_*`)이 필요 | 6.5 |
| L8 | `/demo` 와 새 앱이 한 `World` 를 쓴다 | `/demo` 의 "처음부터 다시"·키 교체·정지가 새 앱에도 반영되고, 인증 없이 누를 수 있다(`DEMO_API_ENABLED=0` 으로 닫음) | 5.8 |
| L9 | 공개 원장의 가명정보는 그대로 | 가명 주소의 지급·결제·정산이 이어지고, 재연결은 예전 주소→새 주소 연결을 남긴다. 아동 수는 지급액으로 드러난다 | B5 |
| L10 | 제시물 연결 가능·발급기관 노출 | 같은 증명을 두 번 내면 이어진다. `iss`·`kid` 로 서구가 드러난다 | T3 |
| L11 | 정산 보류는 앱 규칙이다 | 컨트랙트 `settle` 은 정지 가맹점도 받는다. 금액 일부 정산·결제 취소 경로도 없다 | T6 |
| L12 | 결제 확정 대기가 없다 | 영수증을 받으면 승인으로 본다. Amoy 의 블록 재편성 처리 없음 | T7 |
| L13 | 6자리 결제 번호는 추측할 수 있다 | 대기 3분 동안 100만 개 중 하나. 남의 번호를 맞혀 승인해도 자기 잔액이 나가 가게에 이득도 없지만, 원래 손님 결제가 "끝난 요청"이 된다 | N6 |
| L14 | 역할별 공용 비밀번호·공용 단말 PIN | 담당자 이름은 스스로 적는 값이다. 개인별 책임 추적이 약하다 | N9 |
| L15 | 발급기관 하나, 사업 하나 | 다른 구청·다른 사업 시나리오 없음 | N8 |
| L16 | 피싱 앱이 공격자 번호로 제시하게 하는 경우 | 다른 앱·페이지가 시민 지갑을 속이는 경우는 범위 밖 | 6.3 |

### 10.2 정직한 문구

| 쓰는 문장 | 쓰지 않는 문장 |
|---|---|
| "시민 앱의 지갑 열쇠는 브라우저 안에서 만들어지고 서버로 나가지 않습니다. 기존 통합 시연 화면(/demo)은 시연을 위해 서버가 열쇠를 들고 있습니다." | "지갑 열쇠는 안전하게 보관됩니다." |
| "보유자 키는 브라우저에서 꺼낼 수 없게 만들었습니다. 결제 키는 암호화해 두지만, 브라우저가 해킹되면 지킬 수 없습니다. 보안 칩 보관은 앱으로 갈 때의 과제입니다." | "보안 칩 수준으로 보호합니다." |
| "본인확인은 시연용 모의 절차입니다. 실제 서비스에서는 휴대폰 본인확인이나 모바일 신분증을 씁니다." | "본인확인을 거칩니다." |
| "기관 기록(발급 신청, 발급 대장, 지원 신청 기록, 담당자 결정)은 서버 메모리에 있어 서버를 다시 켜면 사라집니다. 잔액·폐기·정산·소각은 체인에 남습니다." | "모든 기록이 블록체인에 남습니다." |
| "관리자 권한은 화면과 API 에서 역할별로 나눴습니다. 체인에서는 여전히 iM뱅크 계정 혼자 지급·재연결·가맹점 관리를 할 수 있고, 테스트넷에서는 세 역할이 한 계정입니다." | "기관 간 권한이 블록체인으로 분리됩니다." |
| "가로챈 제시물을 다른 주소로 먼저 내는 공격은 서버가 막습니다(요청 번호를 지갑 주소에 묶고, 두 열쇠가 같은 번호에 서명). 체인은 이 묶음을 확인하지 않습니다." | "제시물 탈취는 불가능합니다." |
| "iM뱅크 창구는 본인확인 정보를 받지 않고 증명만 봅니다. 다만 시연 서버 한 대가 구청과 은행 역할을 함께 하므로, 서버 운영자 수준에서는 둘을 이을 수 있습니다." | "은행은 시민이 누구인지 절대 모릅니다." |
| "가맹점 단말에는 금액과 승인번호만 뜹니다. 고객 쪽 거절 사유(증명 폐기 등)는 '고객 쪽 사유'로만 보입니다." | "가맹점은 아무것도 모릅니다." (가명 주소의 결제는 공개 체인에서 이어진다 — L9) |
| "정산은 체인에 정산 기록을 남기는 것까지입니다. 원화 이체는 모의 번호입니다." | "정산까지 자동화했습니다." |
| "폰을 잃어버려도 재발급을 받으면 남은 지원금이 새 폰으로 옮겨집니다. 새로 지급되는 돈은 없습니다." | "지원금을 잃어버릴 일이 없습니다." (재발급 전까지는 쓸 수 없다) |

---

## 부록 A. 시민·단말 문구 사전

시민 앱은 서버 `message` 대신 이 표의 문구를 먼저 쓴다(없는 코드는 서버 `message`).

| 코드 | 시민 앱 문구 |
|---|---|
| `REVOKED` · `CredentialRevoked` | 서구청이 이 증명을 더 이상 쓸 수 없게 했습니다. 가구 상황이 바뀌었다면 서구청에 문의해 주세요. |
| `UNTRUSTED_ISSUER` (키 폐기) · `UntrustedIssuerKey` | 서구청 서명이 바뀌어 증명을 새로 받아야 합니다. 새 증명을 받으면 남은 지원금을 다시 쓸 수 있습니다. |
| `UNTRUSTED_ISSUER` (발급기관 정지) · `IssuerInactive` | 지금은 이 증명을 쓸 수 없습니다. 대구시가 발급기관을 확인하고 있습니다. |
| `EXPIRED` | 증명 유효기간이 지났습니다. 서구청에 다시 신청해 주세요. |
| `REQUIREMENTS_NOT_MET` | 꼭 필요한 정보가 빠졌습니다. 앱을 새로고침한 뒤 다시 신청해 주세요. |
| `BAD_KB` · `REPLAY` · `STALE` · `TAMPERED` · `KB_MISSING` · `WRONG_AUDIENCE` · `CHALLENGE_UNKNOWN` · `CHALLENGE_EXPIRED` | 신청 확인 시간이 지났습니다. 다시 눌러 주세요. |
| `MALFORMED` · `BAD_ISSUER_SIGNATURE` · `DISCLOSURE_NOT_SIGNED` · `BAD_DISCLOSURE` | 증명이 손상됐습니다. 서구청에 다시 신청해 주세요. |
| `ADDRESS_MISMATCH` · `BAD_ADDRESS_PROOF` | 이 폰의 지갑으로만 신청할 수 있습니다. 앱을 새로고침해 주세요. |
| `already_granted` · `AlreadyGranted` | 이번 기간 지원금은 이미 받으셨습니다. |
| `PREVIOUS_NOT_REVOKED` | 예전 증명이 아직 정리되지 않아 지원금을 옮기지 못했습니다. 서구청에 '예전 증명 폐기'를 요청해 주세요. |
| `BeneficiaryInUse` | 이 지갑은 이미 다른 지원금에 연결돼 있습니다. 서구청에 문의해 주세요. |
| `ProgramEnded` · `PROGRAM_ENDED` | 지원 기간이 끝났습니다. 남은 금액은 반납됩니다. |
| `MerchantNotAllowed` | 이 가게는 아동급식 가맹점이 아니거나 지금 결제를 받을 수 없습니다. |
| `ExceedsPerPaymentLimit` | 한 번에 9,000원까지 결제할 수 있습니다. |
| `InsufficientBalance` | 잔액이 부족합니다. 남은 금액 ○원 |
| `SignatureExpired` · `PAYMENT_EXPIRED` | 결제 시간이 지났습니다. 가게에 다시 요청해 주세요. |
| `PAYMENT_CODE_UNKNOWN` | 결제 번호를 찾을 수 없습니다. 가게 단말의 번호를 다시 확인해 주세요. |
| `PAYMENT_CLOSED` | 이미 끝난 결제입니다. 가게 단말을 확인해 주세요. |
| `BAD_SIGNATURE` · `BadSignature` | 결제 서명을 확인하지 못했습니다. 다시 승인해 주세요. |
| `REQUEST_PENDING` | 이미 서구청이 확인 중인 신청이 있습니다. |
| `BAD_PROOF` · `BAD_KEY` | 지갑 확인에 실패했습니다. 앱을 새로고침한 뒤 다시 신청해 주세요. |
| `ALREADY_PICKED_UP` | 이미 받은 증명입니다. 이 폰에 없다면 재발급을 신청해 주세요. |
| `SESSION_EXPIRED` · `AUTH_REQUIRED` | 본인 확인 시간이 지났습니다. 다시 확인해 주세요. |
| `INTERNAL` · 연결 실패 | 지금은 처리할 수 없습니다. 잠시 뒤 다시 해 주세요. |

단말 문구는 5.4 의 공개 사유 표를 따른다.
