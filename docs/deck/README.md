# 발표 덱 (docs/deck)

녹화·발표용 HTML 슬라이드 12장. 서버 없이 `index.html` 을 브라우저에서 열면 됩니다(`file://` 그대로 동작, 외부 의존은 Google Fonts 뿐이고 없으면 시스템 글꼴로 대체).

| # | 슬라이드 | 출처 |
|---|---|---|
| 1 | 표지 | 제안요약서 |
| 2 | 문제 4가지 | 제안요약서 1) |
| 3 | 한 바퀴: 증명이 들어가고 자금이 나온다 (`../proposal/순환구조.png`) | ARCHITECTURE.md |
| 4 | 구조도 + 체인에 무엇을 쓰고 무엇을 쓰지 않는가 | ARCHITECTURE.md |
| 5 | 검증 6단계 | ARCHITECTURE.md · 제안요약서 2) |
| 6 | 컨트랙트가 강제하는 것 (`CredentialRevoked` · `UntrustedIssuerKey` · `AlreadyGranted` · `MerchantNotAllowed` · 1회 한도 · `burnExpired`) | contracts/ · README.md |
| 7 | AI 복지 매칭 | ARCHITECTURE.md |
| 8 | AI 부정사용 탐지 (합성 데이터 표 — 실제 성능 아님) | ARCHITECTURE.md |
| 9 | 시연 화면 3종 (`../screens/`) | scripts/capture_demo.py 결과 |
| 10 | **온체인 기록** — `testnet_evidence.js` 에서 렌더링 | scripts/testnet_evidence.py |
| 11 | 정직한 범위 + 본선 로드맵 | README.md · 제안요약서 4) |
| 12 | 마무리 + 실행 명령 | README.md |

## 조작

- `→` `Space` `PageDown` 다음 · `←` `PageUp` 앞 · `Home` 첫 장 · `End` 마지막 장
- 주소창 `#10` 처럼 번호를 붙이면 그 슬라이드로 바로 엽니다 (`index.html#10`)
- 슬라이드는 1920×1080 으로 그리고 창 크기에 맞춰 통째로 축소됩니다. 녹화는 창을 16:9 로 맞추면 됩니다.

## 10번 슬라이드 다시 만들기 (테스트넷 기록 넣기)

10번은 `testnet_evidence.js` 의 `window.TESTNET_EVIDENCE` 를 읽어 그립니다. 파일이 없으면 만드는 방법을 슬라이드에 표시합니다. 저장소에 들어 있는 파일은 **마지막 캡처(docs/screens/results.json)의 로컬 EVM 기록**이라 슬라이드에도 그렇게 표시됩니다. 테스트넷 기록으로 바꾸려면 팀 PC에서 세 명령을 차례로 실행합니다.

```bash
# 1) 배포 — 테스트넷 전용 새 지갑에 파우셋 POL 을 받고 .env 에 OPERATOR_PRIVATE_KEY 를 넣은 뒤
.venv/bin/python scripts/deploy_amoy.py
#    → deployments/amoy.json (주소 · 배포 트랜잭션 해시)

# 2) CHAIN_MODE=rpc 로 서버를 켜고 시연을 한 바퀴 돈다 (지급·결제·폐기·정지가 테스트넷에 남는다)
CHAIN_MODE=rpc .venv/bin/python -m app        # 브라우저에서 직접, 또는 다른 터미널에서 scripts/capture_demo.py

# 3) 체인에서 이벤트를 읽어 슬라이드를 다시 만든다
.venv/bin/python scripts/testnet_evidence.py
#    → docs/deck/testnet_evidence.js (슬라이드), docs/deck/testnet_evidence.md (전체 표 · Polygonscan 링크)
```

`testnet_evidence.py` 는 `deployments/amoy.json` 의 배포 트랜잭션 영수증에서 시작 블록을 찾아 두 컨트랙트의 모든 이벤트를 2,000블록 단위로 읽고(공개 RPC 가 넓은 범위를 거부하면 절반씩 줄여 재시도), 트랜잭션마다 영수증(status·gasUsed)과 블록 시각을 확인해 표를 만듭니다. 이벤트 인자가 주소·해시·정수뿐인지도 행마다 검사합니다(`privacy_check`).

배포 전에 슬라이드 모양을 확인하려면:

```bash
.venv/bin/python scripts/testnet_evidence.py --from-results docs/screens/results.json   # 마지막 캡처의 체인 기록
.venv/bin/python scripts/testnet_evidence.py --local                                    # 프로세스 안 EVM 에서 짧은 시나리오
```

10번 슬라이드 아래 배지가 네트워크에 따라 바뀝니다 — `amoy` 이면 "Polygon Amoy 테스트넷 · Polygonscan에서 검증 가능", 그 외에는 "로컬 EVM 기록 — 테스트넷 배포 전".

## PDF 로 내보내기

Chrome 에서 `index.html` 을 열고 **인쇄(Ctrl/Cmd+P)** → 대상 "PDF로 저장" → 여백 "없음", "배경 그래픽" 켬. 인쇄 CSS 가 슬라이드 한 장을 한 쪽(1920×1080)으로 잡습니다. 미리보기에서 크기가 어긋나면 용지 크기를 "기본값"으로 두고 배율 100% 인지 확인합니다.

명령줄로는:

```bash
chrome --headless=new --print-to-pdf=deck.pdf --no-pdf-header-footer "file://$PWD/docs/deck/index.html"
```
