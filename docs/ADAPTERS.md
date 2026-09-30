# 체인 어댑터 — 로컬 EVM · Polygon Amoy · 대구체인

시연 세계(`app/world.py`)는 체인을 직접 알지 않는다. `app/adapters.py` 의 `ChainAdapter` 프로토콜이 World 가 체인에 기대는 전부이고, 구현체는 지금 하나 — `app/chain.py` 의 `Chain`(EVM) — 이다. 로컬 EVM, Polygon Amoy 테스트넷, 대구체인은 **코드가 아니라 설정 프로필**로 갈라진다.

```
 World ──▶ ChainAdapter(Protocol) ◀── Chain (EVM 하나로 구현)
                                        ├─ local      프로세스 안 eth-tester, 켤 때마다 새로 배포
                                        ├─ amoy       Polygon Amoy 테스트넷 (chain id 80002)
                                        └─ daeguchain 대구체인 — EVM 호환 가정, DAEGUCHAIN_* 로 채움 (API 확보 대기)
```

## World 가 체인에 요구하는 것 (`ChainAdapter`)

| 종류 | 이름 | 쓰임 |
|---|---|---|
| 속성 | `w3` | 읽기 전용 노드 접근 — `eth.chain_id`, `block_number`, `get_block`, `get_logs`, 컨트랙트 `call` |
| | `roles` | 역할 → 서명 주소 `{"governor", "issuer", "operator"}` |
| | `registry`, `voucher` | 컨트랙트 객체 (`.address`, `.functions`, `.events`, `.abi`) |
| | `network`, `explorer`, `log`, `deploy_block` | 프로필 이름 · 탐색기 URL · 보낸 트랜잭션 기록 · 이벤트를 읽기 시작할 블록 |
| 메서드 | `transact(label, fn, role) -> TxResult` | 먼저 `call` 로 시뮬레이션해 거부 사유를 **이름**(`ChainError.code`)으로 돌려준 뒤 보낸다 |
| | `payment_typed_data(...)` | EIP-712 결제 의사(가스비 대납 결제) |

컨트랙트 연산으로 보면: 발급기관 신뢰 목록(`registerIssuer` · `rotateKey` · `retireKey` · `isTrustedKey` · `revoke` · `isRevoked`), 지원금(`grant` · `rebind` · `payWithSig` · `burnExpired` · `balanceOf` · `spendableBalanceOf` · `nullifierOwner` · `grantRef` · `nonces` · `expiredTotal`), 가맹점(`setMerchant` · `setMerchants` · `merchants`), 이벤트(`Transfer` · `Paid`). 이 밖의 것은 쓰지 않는다. `tests/test_adapter.py` 가 `isinstance(chain, ChainAdapter)` 로 고정한다.

## 세 프로필 (`app/chain.py NETWORKS`)

| 프로필 | 이름 | chain id | RPC · 탐색기 | 종류 | 상태 |
|---|---|---|---|---|---|
| `local` | 로컬 EVM | eth-tester 기본값 | 없음 | in-process-evm | 기본. 설치·코인 없이 시연 |
| `amoy` | Polygon Amoy 테스트넷 | 80002 | `https://rpc-amoy.polygon.technology` · `https://amoy.polygonscan.com` (파우셋 `https://faucet.polygon.technology`, POL) | public-evm | 배포 스크립트 포함 |
| `daeguchain` | 대구체인 | `DAEGUCHAIN_CHAIN_ID` | `DAEGUCHAIN_RPC_URL` · `DAEGUCHAIN_EXPLORER_URL` | permissioned-evm | **API 확보 대기** |

선택은 `.env` 두 줄이다: `CHAIN_MODE=local|rpc`, `NETWORK=amoy|daeguchain`. `RPC_URL`·`EXPLORER_URL` 을 비우면 프로필 값을 쓰고, 채우면 그 값이 우선한다. `Chain.connect(settings)` 가 프로필·키·배포 파일을 확인하고, 노드의 chain id 가 배포 기록과 다르면 `WRONG_NETWORK`, 노드에 닿지 않으면 `RPC_UNREACHABLE` 로 이유를 말한다. `GET /api/adapters` 와 화면 상태(`state.adapters`)가 지금 어떤 프로필이 어떤 상태인지 보여 준다(비밀값 없음).

## 대구체인 API 를 받으면 할 일

가정: **대구체인은 EVM 호환**(JSON-RPC + Solidity 컨트랙트 그대로 배포)이다. 그러면 코드는 바꾸지 않는다.

1. `.env` 에 채운다.
   ```
   DAEGUCHAIN_RPC_URL=<JSON-RPC 끝점>        # 허가형이면 접근 토큰이 든 URL 이거나 VPN 안 주소
   DAEGUCHAIN_CHAIN_ID=<정수>                # EIP-155 chain id — 결제 서명 도메인·트랜잭션 서명에 들어간다
   DAEGUCHAIN_EXPLORER_URL=<탐색기>          # 선택. 없으면 화면에 해시만 보인다
   OPERATOR_PRIVATE_KEY=<집행기관 계정 키>   # 그 체인에서 가스(또는 허가)를 가진 계정
   ```
2. 배포한다. `deployments/daeguchain.json`(주소·배포 블록·트랜잭션)과 `deployments/daeguchain.issuer.json`(서구청 서명키, 비밀)이 생긴다. 예시 모양은 `deployments/daeguchain.json.example`.
   ```bash
   .venv/bin/python scripts/deploy_amoy.py --network daeguchain
   ```
3. `CHAIN_MODE=rpc NETWORK=daeguchain .venv/bin/python -m app` 으로 켠다. 이후 `scripts/testnet_evidence.py` 가 같은 배포 파일에서 기록 표를 만든다.

값이 비어 있으면 서버는 `ADAPTER_NOT_CONFIGURED` 오류로 **무엇을 채울지**(환경변수 이름과 배포 명령)를 그대로 말한다 — `tests/test_adapter.py::test_daeguchain_without_config_says_what_to_fill`.

가정이 틀리면(비 EVM, 자체 SDK): `app/adapters.py` 의 `DaeguChainAdapter` 자리를 `ChainAdapter` 를 만족하는 실제 클래스로 채운다. `registry` · `voucher` 는 `.functions.<이름>(...).call()` 과 `.address` 를 흉내 내는 얇은 객체면 되고, `transact` 는 SDK 호출 뒤 `TxResult(hash, block, gas_used, events)` 를 돌려주며, `payment_typed_data` 는 그 체인의 서명 규격으로 바꾼다. 구현해야 할 연산 목록은 위 표가 전부다. 허가형 체인이라면 ARCHITECTURE.md 의 "알려진 한계(공개 체인)" — 체인 분석으로 가명 주소와 가맹점을 잇는 문제 — 가 그만큼 줄어든다.

## D마일 게이트웨이 (`app/dmile.py`)

제안서의 다음 단계(봉사·지역화폐 확장)는 봉사 증명을 대구체인 D마일로 적립하고 급식 지원금처럼 지정 가맹점에서 쓰는 것이다. 명세를 아직 받지 못했으므로:

- `DMileGateway` 프로토콜 — `credit(가명, 점수, 사유)` · `balance(가명)` · `redeem(가명, 점수, 가맹점 참조)`.
- `MockDMileGateway` — 메모리 장부. 잔액 부족·음수는 한국어 `ValueError`. 테스트용.
- `DaeguChainDMileGateway(base_url, api_key)` — httpx 뼈대. 경로·메서드는 `_ENDPOINTS` 한 곳, 응답 해석은 `_map_response` 한 곳에 있어 명세를 받으면 그 두 곳만 고친다. `DAEGUCHAIN_API_URL` · `DAEGUCHAIN_API_KEY` 가 비면 `ADAPTER_NOT_CONFIGURED`. INFO 로그에 가명과 점수를 함께 남기지 않는다.
- `make_gateway(settings)` — `DAEGUCHAIN_API_URL` 이 있으면 실제, 없으면 모의.

**아직 시연 흐름에는 연결하지 않았다.** `describe_adapters` 가 상태(`mock` / `daeguchain`, `wired: false`)만 보고한다.

## rpc 모드 운영 메모

- **코인** — Amoy 배포는 컨트랙트 2개 + 서구청 등록 + 가맹점 259곳(100곳씩 3회) ≈ 15.3M gas(로컬 EVM 실측). Amoy 의 우선순위 수수료 하한 때문에 30 gwei 로 잡으면 ≈ 0.46 POL, 시연 한 바퀴에 ≈ 0.2 POL 이 더 든다. 스크립트는 1 POL 이상을 요구한다(`MIN_BALANCE_POL`). 테스트넷 전용 새 지갑을 쓴다.
- **서명키 파일** — `deployments/<network>.issuer.json` 은 서구청의 SD-JWT 서명키다. `.gitignore` 에 있고 공유하지 않는다. 형식은 `{"kid", "private_jwk", "keys": [모든 키], "pseudonym_secret"}`; 옛 형식 `{"kid", "private_jwk"}` 도 읽는다.
- **키 교체의 지속성** — rpc 모드에서 정기 교체·유출 대응·과거 키 폐기가 성공하면 서버가 이 파일을 현재 키 + 모든 키로 다시 쓴다. 서버를 다시 켜도 이전 키로 서명한 증명이 검증되고(정기 교체), 같은 가구는 같은 가명 번호를 받는다(`pseudonym_secret`). `tests/test_rpc_paths.py::test_key_rotation_rewrites_issuer_file_and_survives_restart`.
- **이벤트 읽기** — 공개 RPC 는 넓은 블록 범위의 `get_logs` 를 거부한다. 부정사용 탐지의 온체인 결제 읽기는 배포 블록(`deploy_block`)부터 2,000블록씩 나눠 읽고, 노드가 범위 제한으로 거부하면(메시지에 range/limit 등이 있을 때만) 절반씩 줄인다.
- **사업 종료 시연** — 체인 시각을 옮길 수 없으므로 `POST /api/program/end` 는 `NOT_LOCAL` 로 거절한다. 종료일이 실제로 지난 뒤 `burnExpired` 를 호출하면 같은 동작이다.
- **기록 표** — `NETWORK=<프로필> .venv/bin/python scripts/testnet_evidence.py` 가 배포 파일의 주소로 이벤트를 읽어 `docs/deck/testnet_evidence.{js,md}` 를 만든다.
- **테스트** — 실제 RPC 없이 `tests/test_rpc_paths.py` 가 eth-tester 를 `Chain.rpc` 에 주입해 위 경로(배포 기록 읽기 · 배치 로그 · 키 파일 갱신 · 실데이터 연결)를 검증한다.
