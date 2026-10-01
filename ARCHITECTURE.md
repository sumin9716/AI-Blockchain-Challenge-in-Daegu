# 설계

## 한 바퀴: 증명이 들어가고, 자금이 나온다

```
 ┌──────────── OFF-CHAIN · 원본은 전부 여기 ─────────────────────────────────────┐
 │                                                                              │
 │   서구청(발급기관) ──SD-JWT 발급──▶ 시민 지갑 ──선택 공개 + KB-JWT──▶ iM뱅크(집행기관) │
 │        │                            │  원본 증명                     │         │
 │        │                            │  보유자 키 · 결제 키            │         │
 │        │                            └──EIP-712 결제 의사 서명──────▶ │ (대신 제출) │
 └────────┼──────────────────────────────────────────────────────────────┼─────────┘
 ─ ─ ─ ─ ─│─ ─ ─ ─ ─ 해시 · 서명 · 상태만 통과 ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─│─ ─ ─ ─ ─
 ┌────────┼─────────────── ON-CHAIN ─────────────────────────────────────┼─────────┐
 │        ▼                                                              ▼         │
 │  CredentialRegistry                                           PurposeVoucher    │
 │   · 발급기관 공개키 지문 (RFC 7638)      ◀── isRevoked ──        · 수급자 잔액     │
 │   · 폐기 비트맵 (256비트 워드)                                   · 가맹점 화이트리스트 │
 │   · 개인정보 0바이트                                            · 가맹점 정산 대기액 │
 └─────────────────────────────────────────────────────────────────────────────────┘
```

세 층은 서로 없으면 성립하지 않습니다.

- **신원** — 지원금이 목적성을 가지려면 수급 자격이 검증돼 있어야 합니다.
- **데이터 주권** — 그 검증이 개인정보를 통째로 넘기지 않으려면 선택적 공개가 필요합니다.
- **토큰화** — 집행 이력이 다시 증명의 근거가 되면서 루프가 닫힙니다.

## 체인에 무엇을 쓰고, 무엇을 쓰지 않는가

| 사건 | 온체인 기록 | 기록하지 않는 것 |
|---|---|---|
| 발급 | **없음** | 증명 내용, 수급자 |
| 발급기관 등록 | 발급기관 ID 해시, 키 지문, 관리 계정 | — |
| 가맹점 등록·정지 | 가맹점 정산 주소, 공공데이터 식별자 해시, 업종 해시, 활성 여부 | 가맹점 대표자·전화·사업자번호 |
| 지급 | 수급자 가명 주소, 금액(아동 수 × 1인 지원액), 발급기관 ID, 사업·기간 전용 가명 번호, 근거 증명의 서명키 지문 | 이름, 소득, 공개한 항목 |
| 결제 | 가맹점 주소, 금액, 영수증 참조 해시 | 수급자 이름, 지원 대상 여부 |
| 폐기 | 발급기관 ID, 상태 인덱스(무작위 32비트) | 이름·개인정보. 다만 지급 기록의 `grantRef` 와 폐기 인덱스는 공개돼 있어 가명 수준의 연결(같은 증명의 지급·폐기)은 체인 분석으로 가능하다 — 아래 알려진 한계 |
| 사업 종료 소각 | 수급자 가명 주소, 소각 금액, 소각 총액(`expiredTotal`) | 누구의 잔액이었는지(가명 주소 이상의 것) |

개인정보를 체인에 올리지 않는 이유: 블록체인은 지울 수 없어 개인정보보호법의 파기 의무·삭제 요구권과 충돌합니다.

**알려진 한계 (공개 체인)** — 수급자 주소와 결제 이벤트는 같은 트랜잭션에 있으므로, 체인을 분석하면 "어떤 가명 주소가 이 가맹점에서 결제했다"는 연결은 가능합니다. 가맹점 단말과 정산 내역에는 드러나지 않지만, 체인 분석까지 막으려면 (1) 지급 주기마다 수급자 주소 교체, (2) 일반 지역화폐 결제와 섞은 일괄 정산, (3) 허가형 체인 또는 영지식 증명 기반 결제가 필요합니다. 본선 로드맵에 포함합니다. 또한 `grantRef` 는 공개 상태이므로 폐기 이벤트의 상태 인덱스와 가명 주소를 체인 분석으로 연결할 수는 있습니다. 실명·개인정보와의 연결은 여전히 불가능합니다.

## 검증 6단계

집행기관(`world.py` `World._verify`)이 차례로 확인하고, 실패한 단계에서 멈춥니다.

| # | 확인 | 위치 | 구현 |
|---|---|---|---|
| 1 | 발급기관이 신뢰 목록에 있는가 | 온체인 | 헤더 `kid`(발급기관#키)로 키를 고르고 `CredentialRegistry.isTrustedKey(issuerId, jwk 지문)` |
| 2 | 발급기관 서명이 맞고 유효기간 안인가 | 오프체인 | ES256 JWS, `exp` |
| 3 | 공개한 항목이 서명된 원본에 들어 있는가 | 오프체인 | disclosure SHA-256 ∈ `_sd` |
| 4 | 제시한 사람이 증명의 주인인가 | 오프체인 | KB-JWT: `cnf.jwk` 서명, `aud`, `nonce`, `sd_hash` |
| 5 | 발급기관이 폐기하지 않았는가 | 온체인 | `CredentialRegistry.isRevoked(issuerId, idx)` |
| 6 | 지원 요건을 충족하는가 | 오프체인 | `child_meal_eligible = true`, `resident_of = 대구광역시`, 사업 전용 가명 번호·지원 대상 아동 수(1~3) 공개 |

컨트랙트도 같은 폐기 비트와 서명키 신뢰 여부를 직접 확인합니다 — `grant`, `rebind`, `payWithSig` 모두 폐기된 증명이거나 신뢰 목록에서 빠진 키에 기반하면 거부합니다. 오프체인 검증을 건너뛰어도 체인에서 막힙니다.

모든 거부는 이름 있는 custom error 로 돌아오고(`app/chain.py` 가 한국어 사유로 바꿔 단말·화면에 그대로 띄운다), 거부 사유 목록이 곧 컨트랙트가 강제하는 규칙입니다.

- CredentialRegistry (9): `NotGovernor` · `NotIssuerController` · `IssuerAlreadyRegistered` · `UnknownIssuer` · `ZeroAddress` · `IssuerInactive` · `AlreadyRevoked` · `SameKey` · `KeyNotTrusted`
- PurposeVoucher (18): `NotOperator` · `LengthMismatch` · `ZeroAddress` · `ZeroAmount` · `AlreadyGranted` · `UnknownGrant` · `BeneficiaryInUse` · `UntrustedIssuerKey` · `IssuerInactive` · `CredentialRevoked` · `MerchantNotAllowed` · `ExceedsPerPaymentLimit` · `InsufficientBalance` · `ProgramEnded` · `ProgramNotEnded` · `SignatureExpired` · `BadSignature` · `NothingToSettle`

결제 서명은 EIP-712 입니다. `PurposeVoucher.eip712Domain()`(EIP-5267)이 서명 도메인(name · version · chainId · verifyingContract)을 그대로 돌려주므로 외부 지갑도 우리 서버 없이 결제 의사에 서명할 수 있고, 이 네 필드로 계산한 해시가 컨트랙트의 `domainSeparator()` 와 같음을 테스트로 고정했습니다(`test_eip712_domain_matches_domain_separator`).

## 위협 모델

| 위협 | 방어 | 테스트 |
|---|---|---|
| 없는 항목을 지어내 공개 | disclosure 해시가 서명된 `_sd`에 없으면 거부 | `test_forged_disclosure_is_rejected` |
| 남의 증명을 훔쳐 제시 | 보유자 키 서명(KB-JWT) 필요 | `test_stolen_credential_without_holder_key_fails` |
| 받은 제시물을 다른 기관에 재사용 | `aud` 불일치 거부, `nonce` 1회용 | `test_replay_to_other_verifier_or_nonce_fails` |
| 제시 후 항목 삭제·추가 | `sd_hash` 불일치 | `test_dropping_a_disclosure_after_signing_is_detected` |
| 가짜 발급기관 | 온체인 신뢰 목록의 키 지문과 대조 | `test_untrusted_issuer_and_expired` |
| 폐기 후 계속 사용 | 검증·지급·결제 세 곳에서 폐기 비트 확인 | `test_revocation_blocks_spending_immediately`, `test_full_scenario_over_http` |
| 폐기 되돌리기 | 폐기는 비가역, 재발급으로만 복구 | `test_registry_trust_and_one_way_revocation` |
| 지원금 현금화·양도 | 이전 함수 없음, 화이트리스트 가맹점만 결제 | `test_payment_restrictions` |
| 결제 서명 위조·재전송 | EIP-712 + ecrecover(low-s) + nonce | `test_nobody_else_can_spend_or_replay` |
| 같은 가구의 중복 수령 (재발급·새 지갑 포함) | 구청이 증명에 `HMAC(구청 비밀키, 가구·사업·기간)` 가명 번호를 넣고, 컨트랙트가 같은 번호의 두 번째 지급을 `AlreadyGranted`로 거부. 재발급은 `rebind`로 잔액만 연결 | `test_same_household_cannot_receive_twice`, `test_reissue_does_not_pay_twice`, `test_rebind_to_new_wallet_after_phone_loss` |
| 구청 서명키 유출 (공격자가 가짜 증명을 만든 경우 포함) | 키를 여러 개 신뢰 목록에 두고 유출된 키만 폐기 → 그 키로 서명한 증명은 검증 1단계에서 거부되고, **그 증명으로 이미 지급된 잔액의 결제도 컨트랙트가 즉시 멈춤**(지급 때 서명키 지문을 함께 기록하므로 발급대장에 없는 가짜 증명에도 적용). 정상 수급자는 새 키로 재발급받아 연결하면 사용 재개(추가 지급 없음). 정기 교체는 기존 증명·잔액 유지 | `test_retired_key_freezes_spending_until_rebound_with_new_key`, `test_routine_rotation_keeps_existing_grants_spendable`, `test_issuer_key_rotation_and_leak_response` |
| 발급기관 자체가 신뢰를 잃음 | 대구시(governor)가 발급기관 정지 → 신뢰 확인·지급·폐기 중단, 그 발급기관 증명에 기반한 잔액 결제도 중지 | `test_deactivated_issuer_blocks_trust_grant_and_revocation`, `test_deactivated_issuer_freezes_its_grants` |
| 사업 기간이 끝난 뒤 사용·잔액 보관·이월 | 컨트랙트가 `validUntil` 이후 지급·연결(`rebind`)·결제를 `ProgramEnded` 로 거부. 남은 잔액은 누구나 `burnExpired` 로 소각(반납, 멱등)할 수 있고 `expiredTotal` 로 대조. `spendableBalanceOf` 는 소각 전이라도 0. 가맹점 정산(`settle`)은 종료 후에도 가능 | `test_program_end_blocks_grant_and_payment`, `test_burn_expired_after_program_end_is_permissionless_and_idempotent`, `test_program_end_blocks_rebind_but_settlement_still_works` |
| 빈 주소·0원 입력, 등록되지 않은 발급기관 조작 | 이름 있는 거부 사유(`ZeroAddress` · `ZeroAmount` · `UnknownIssuer`)로 즉시 거부되어 단말·화면에 사유가 그대로 뜬다 | `test_explicit_revert_reasons_for_zero_inputs` |
| 구청이 관리 계정 키를 잃어버림 | 대구시(governor)가 `setIssuerController` 로 관리 계정만 교체 — 신뢰 목록·폐기 비트·기존 지급은 그대로. 정지 후 재등록처럼 잔액이 멈추지 않는다 | `test_governor_can_replace_lost_issuer_controller` |
| 잘못된 배포 인자로 컨트랙트가 굳음 | 생성자가 집행기관·레지스트리 주소 0(`ZeroAddress`), 1회 한도 0(`ZeroAmount`), 이미 지난 종료 시각(`ProgramEnded`)을 거부 — immutable 이라 배포 후에는 고칠 수 없다 | `test_constructor_refuses_arguments_that_would_freeze_the_program` |
| 아무 일도 안 하는 조치가 기록으로 남음 | 같은 키로 교체(`SameKey`), 신뢰 목록에 없는 키 폐기(`KeyNotTrusted`), 정산액 0인 정산(`NothingToSettle`)을 거부 — 증거 표에 빈 이벤트가 남지 않는다 | `test_key_management_refuses_no_op_actions`, `test_settle_refuses_when_nothing_is_owed` |
| 동시 요청으로 결제 nonce·잔액이 어긋남 | 집행기관 계층이 잠금으로 한 번에 하나씩 처리 — 조회·결제·재검증 24건 동시 요청에서 잔액·영수증·트랜잭션 수가 정확히 맞는다 | `test_concurrent_requests_are_serialized` |
| 다른 체인에 붙거나 공개 RPC 가 넓은 조회를 거부 | rpc 모드는 노드의 chain id 를 배포 기록과 대조해 다르면 `WRONG_NETWORK` 로 켜지지 않고, 온체인 결제 이벤트는 배포 블록부터 2,000블록씩 나눠 읽되 범위 거부일 때만 절반으로 줄인다(다른 오류는 그대로 올림) | `tests/test_adapter.py`, `test_onchain_payments_are_read_in_batches_from_deploy_block`, `test_non_range_errors_propagate_after_one_call` |
| 공공데이터 API 오류로 데이터 유실 | 게이트웨이 오류 감지 시 중단, 0건이면 기존 스냅샷을 덮어쓰지 않음 | `tests/test_fetch.py` |
| 자체 구현 SD-JWT의 표준 이탈 | 표준 공저자 구현체와 양방향 교차 검증 | `tests/test_sdjwt_interop.py` |
| AI가 없는 서비스를 지어냄 | 후보 목록 밖 결과는 버림 | `test_claude_mode_drops_services_not_in_candidates` |
| AI가 필요 이상 정보를 요구 | 공개 항목을 고정 목록(enum)으로 제한 | `matching.DisclosableClaim` |
| 필요 이상 공개 | 집행기관 화면에 경고, 요건 확인에 쓰지 않음 | `test_over_and_under_disclosure` |
| 가맹점 카드깡·한도 쪼개기·월말 잔액 소진 | AI가 결제 패턴으로 정지를 권고 → 담당자 확인 → 컨트랙트가 결제 거부 | `tests/test_fraud.py` |
| AI 오판으로 멀쩡한 가맹점 정지 | AI는 온체인 권한 없음. 정지 권고에는 서로 다른 증거 2개 이상, 규모 보정, 사람 확인 필수 | `test_injected_fraud_recommended_and_normal_merchants_never_suspended` |

## 체인 어댑터

시연 세계는 체인을 `app/adapters.py` 의 `ChainAdapter` 프로토콜로만 봅니다(w3 읽기, roles, registry·voucher 컨트랙트, transact, payment_typed_data). 구현체는 `app/chain.py` 의 `Chain`(EVM) 하나이고, 로컬 EVM · Polygon Amoy · 대구체인은 `NETWORK` 프로필과 `deployments/<network>.json` 으로 갈라집니다. 대구체인은 EVM 호환을 가정해 `DAEGUCHAIN_RPC_URL` · `DAEGUCHAIN_CHAIN_ID` 만 채우면 되고, 가정이 틀리면 프로토콜을 새 클래스로 구현합니다. rpc 모드에서는 노드의 chain id 를 배포 기록과 대조하고(`WRONG_NETWORK`), 온체인 결제 이벤트는 배포 블록부터 2,000블록씩 나눠 읽으며, 서명키 교체는 서명키 파일에 현재 키 + 모든 키로 남깁니다. D마일 게이트웨이(`app/dmile.py`)는 모의 장부와 HTTP 뼈대만 있고 시연 흐름에는 연결하지 않았습니다. 절차와 운영 메모는 [docs/ADAPTERS.md](docs/ADAPTERS.md).

## 온체인 기록 증거

`app/evidence.py` 가 두 컨트랙트의 이벤트를 블록 범위(2,000블록, 범위 거부 시 절반씩 축소)로 읽어 트랜잭션 단위로 묶고, 영수증(status · gasUsed)과 블록 시각을 붙여 표를 만듭니다. 행마다 ABI 기준으로 이벤트 인자가 주소·bytes·정수·불리언뿐인지 검사하며(`privacy_check`), 문자열은 발급기관 등록의 기관명만 허용합니다. `scripts/testnet_evidence.py` 가 이 표를 `docs/deck/testnet_evidence.js`(발표 덱 10번 슬라이드)와 `.md` 로 씁니다. 로컬 EVM 과 Polygon Amoy 에서 같은 구조를 내며, 저장소에 든 파일은 2026-10-01 Polygon Amoy 실배포·시연 기록(15건 — 배포 2·발급기관 등록·화이트리스트 3·지급·결제·폐기·모의 가맹점 등록 3·정지·재바인딩 2; 사업 종료 소각은 체인 시각을 옮겨야 해서 로컬 EVM 전용)입니다.

## AI의 역할

`matching.py` — 보호자의 자연어 상황 설명과 복지로 서비스 목록을 읽고:

1. 받을 수 있는 서비스를 고르고, 보호자가 이해할 수 있는 말로 이유를 씁니다.
2. 서비스마다 **공개해야 할 최소한의 사실**을 정합니다. 이 결과가 지갑의 기본 공개 선택이 됩니다.

지원 금액·선정 기준은 추측하지 않고, 후보 목록 밖의 서비스는 결과에서 버립니다. 모델은 `claude-opus-5`, 구조화 출력(Pydantic), 서버측 폴백(`fallbacks="default"`)을 씁니다. 키가 없거나 호출이 실패하면 규칙 기반으로 계속 진행합니다.

## AI 부정사용 탐지

`fraud.py` — 목적성 지원금이 지정 가맹점에서 목적대로 쓰이는지 가맹점 단위로 살피고, **정지를 권고**합니다.

### 원칙

1. **개인정보를 더 모으지 않습니다.** 입력은 집행기관이 원래 보는 가명 주소·가맹점·금액·시각뿐입니다. 수급자의 집 위치, 이름, 가구 정보는 쓰지 않습니다.
2. **대상은 가맹점입니다.** 수급자 개인을 부정수급자로 판정하지 않습니다. 낙인을 없애려는 서비스가 AI로 낙인을 다시 만들지 않기 위해서입니다.
3. **AI는 권고만 합니다.** 온체인 정지(`setMerchant(false)`)는 담당자가 확인하고 누릅니다. 소명되면 해제합니다.
4. **실존 가맹점에 의심 딱지를 붙이지 않습니다.** 시연용 한 달치 거래는 가상의 모의 가맹점 120곳으로 만듭니다. `REAL_PAYMENTS_CSV` 가 설정되면 탐지 카드가 "실데이터" 모드로 바뀝니다 — 모의 거래 대신 실제 결제 파일을 분석하고, 심어 둔 패턴이 없으므로 "정답 확인" 표는 표시하지 않으며, 실데이터 가맹점에는 "실데이터" 표시가 붙습니다.

### 모델

| 단계 | 내용 |
|---|---|
| 특징 (비율) | 한도 금액 결제 비율, 식사 시간 외 결제, 심야 결제, 15분 내 재결제, 한도 결제 몰림, 지원금 집중도, 월말 매출 비중 |
| 특징 (건수) | 한도 결제 직후 재결제 건수, 식사 시간 외 한도 결제 연속 건수, 월말 한도 반복 결제 건수 |
| 정규화 | 비율은 **업종 안** 강건 z-점수(중앙값·MAD). 건수는 같은 업종 발생률로 **규모 대비 기대 건수**를 구하고 과산포를 반영한 초과 z |
| 순위 | Isolation Forest (비지도 — 사업 초기에는 부정사용 레이블이 없다) |
| 판정 | **정지 권고**: 상위 10% 이상치 + 서로 다른 증거 2개 이상(또는 초과 z ≥ 8인 패턴 증거 1개) · **확인 필요**: 사람이 읽을 이유 1개 이상 · **참고**: 이상치지만 뚜렷한 이유 없음(검토 대기열 제외) |

### 합성 데이터 평가 (`scripts/eval_fraud.py`, 시드 30개, 운영 설정)

> 부정 패턴을 우리가 직접 심은 합성 데이터라 **실제 성능이 아닙니다.** "알려진 패턴을 잡는가", "정상인데 특이한 가맹점을 정지 권고하지 않는가", "어디서부터 놓치는가"를 확인하는 용도입니다. 정상 거래에는 부정과 겉보기가 비슷한 행동(다자녀 가구의 연속 결제, 편의점 추가 결제, 식사 뒤 디저트 결제)을 섞었습니다.

기본 조건: 부정 가맹점 **120/120 정지 권고**, 정상 가맹점 평가 3,193건 중 **오탐 0**, 학교 앞 인기 분식집(결제 3배) 정지 권고 0/30, 24시 편의점은 30/30 확인 필요. 정상 가맹점의 검토 부담은 월 1.7곳(판정 대상 약 110곳 중).

부정 가맹점을 **손님 많은 곳으로 위장**하고 부정 거래량을 줄였을 때:

| 부정 거래량 | 정지 권고 | 확인 필요 이상 | 참고 포함 | 오탐(정지 권고) |
|---|---|---|---|---|
| 100% | 120/120 | 120/120 | 120/120 | 0 |
| 50% | 103/120 | 115/120 | 120/120 | 0 |
| 30% | 89/120 | 93/120 | 117/120 | 0 |
| 10% | 28/120 | 54/120 | 111/120 | 0 |

### 실험: 증명에서 아동 수를 공개하면 (`scripts/exp_children.py`)

급식 지원은 아동 1인 기준이라 지급액을 계산하려면 집행기관이 아동 수를 알아야 합니다. 이 값(1명 / 2명 / 3명 이상)을 탐지에도 쓰면, 결제를 "한 자리"(15분 안에 이어진 결제)로 묶어 **아동 수보다 많이 결제된 한도 금액**과 **아동 수 × 한도를 넘는 자리**를 셀 수 있습니다. 아이 셋이 9,000원씩 세 번 결제한 것은 정상으로, 아이 하나가 연달아 결제한 것만 초과로 남습니다.

**A. 탐지 — 채택.** 같은 모의 거래에서 한도 쪼개기 가맹점 30곳의 결과:

| 조건 | 기존 탐지기 | 아동 수 사용 |
|---|---|---|
| 한도 금액으로 쪼개기, 위장 100% | 정지 권고 17/30 | **30/30** |
| 한도 금액으로 쪼개기, 위장 50% | 정지 권고 0 · 확인 필요 이상 20 | **13 · 25** |
| 8,000~8,900원으로 회피, 위장 없음 | **0 · 0 (전혀 못 잡음)** | 11 · **30** |
| 8,000~8,900원으로 회피, 위장 100% | 0 · 0 | 4 · **25** |
| 위장 30% 이하 | 거의 못 잡음 | 거의 못 잡음 |

모든 조건에서 오탐·인기 분식집 오판·검토 부담은 그대로였습니다. 기존 "한도 결제 직후 재결제" 특징을 아동 수 특징으로 **교체**하면 위장 50% 조건이 오히려 나빠져(확인 필요 이상 20 → 17), 두 특징을 **함께** 씁니다.

**B. 컨트랙트 차단 — 기각.** "30분 안에 아동 수 × 한도를 넘는 결제는 거부"를 컨트랙트에 넣는 경우를 같은 데이터로 재 봤습니다.

| 허용치 | 정상 결제 거절 | 한 달에 한 번이라도 거절당하는 가구 | 막은 한도 쪼개기 금액 | 막은 카드깡·월말 소진 |
|---|---|---|---|---|
| 1.0배 | 4.5% | 56% | 39% | 1% 미만 |
| 1.5배 | 1.5% | 26% | 32% | 1% 미만 |

아이가 밥을 먹고 음료를 따로 사기만 해도 걸려서 **가구 4곳 중 1곳이 매달 억울하게 거절**당하는데, 부정 금액은 3분의 1밖에 못 막습니다. 아이들에게 피해를 주는 차단 대신 탐지와 사람의 확인으로 대응합니다.

### 개발 중 발견하고 고친 것

- 비율 특징만 쓰면 부정 가맹점이 손님 많은 곳에 섞일 때 희석돼 **35/120**만 잡았다 → 패턴 건수 특징 추가.
- 건수를 그대로 쓰면 **다자녀 가구가 몰리는 인기 분식집이 30번 중 12번 정지 권고**됐다 → 규모 대비 기대 건수로 정규화, 정지 권고에 증거 2개 이상 요구.
- 이유 없는 이상치까지 검토 대기열에 올리면 정상 가맹점 검토 부담이 월 7.5곳이었다 → "참고" 등급으로 분리.
- 한도 금액을 딱 맞춘 결제만 세서, **8,900원으로 쪼개면 전혀 못 잡았다** → 아동 수 기준 "자리" 특징 추가.
- 시뮬레이터가 '점심 12시'를 자정이 아니라 **실행 시각 기준**으로 계산해, 정상 결제의 14~18%만 식사 시간대에 찍히고 시연 시각에 따라 결과가 달라졌다 → 한국 시간 자정 기준으로 고치고 모든 평가를 다시 측정(위 수치는 수정 후 값). 실행 시각과 무관함을 테스트로 고정.

### 알려진 한계

- **부정 거래가 30% 이하로 섞인 위장 한도 쪼개기**는 여전히 거의 못 잡습니다. 부정업자가 아동 수만큼만 쪼개면(아이 셋 가구와 결탁) 정상과 구분할 수 없습니다.
- 24시 편의점은 심야 결제 때문에 늘 확인 필요로 뜹니다. 업종 세분화(24시 여부)로 줄일 수 있습니다.
- 정상 행동의 비율(추가 결제 10%, 디저트 4% 등)은 우리가 정한 가정입니다. 차단 정책의 거절률은 이 가정에 크게 좌우됩니다.
- 실제 결제 데이터로 검증하지 않았습니다. DIP 빅데이터활용센터의 대구로 거래 데이터(`CHILD_GBN` 포함)로 정상 행동 분포를 확인하는 것이 본선 과제입니다. 적재 경로(`app/realdata.py`, `scripts/eval_fraud.py --real 파일.csv --map 매핑.json`)는 준비돼 있어 파일과 매핑 JSON만 바꾸면 됩니다: 매핑에 없는 컬럼은 읽지 않고, 회원 식별값은 HMAC-SHA256 가명으로만 남기며, 결과 JSON은 집계만 담습니다. 실데이터에는 정답이 없으므로 그 결과는 탐지율이 아니라 검토 대기열 규모입니다.
