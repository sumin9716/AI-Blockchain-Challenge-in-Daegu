# 발표 덱 (docs/deck)

본선 전에 만든 녹화·발표용 HTML 슬라이드 12장입니다(본선 최종 발표자료는 [docs/presentation](../presentation/README.md)의 10분판 PPTX). 서버 없이 `index.html` 을 브라우저에서 열면 됩니다(`file://` 그대로 동작, 외부 의존은 Google Fonts 뿐이고 없으면 시스템 글꼴로 대체).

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
| 9 | 시연 화면 3종 (`../screens/03_enroll_credential.png` · `03_enroll_operator.png` · `04_pay_pos.png`) | scripts/capture_demo.py 결과 |
| 10 | **온체인 기록** — `testnet_evidence.js` 에서 렌더링 | scripts/testnet_evidence.py |
| 11 | 정직한 범위 + 본선 로드맵 (테스트넷 배포 상태는 `deck.js` 가 채움) | README.md · 제안요약서 4) |
| 12 | 마무리 + 실행 명령 | README.md |

## 조작

- `→` `Space` `PageDown` 다음 · `←` `PageUp` 앞 · `Home` 첫 장 · `End` 마지막 장
- 주소창 `#10` 처럼 번호를 붙이면 그 슬라이드로 바로 엽니다 (`index.html#10`)
- 슬라이드는 1920×1080 으로 그리고 창 크기에 맞춰 통째로 축소됩니다. 녹화는 창을 16:9 로 맞추면 됩니다.

## 9번·10번 슬라이드 다시 만들기

9번은 `../screens/` 의 PNG 를 그대로 보여 주고, 10번은 `testnet_evidence.js` 의 `window.TESTNET_EVIDENCE` 를 읽어 그립니다. 둘 다 **파일이 먼저 있어야** 그려집니다 — 10번은 `testnet_evidence.js` 가 없으면 만드는 방법을 슬라이드에 표시하고, 인쇄·PDF 내보내기도 그 상태로 나갑니다. 따라서 **캡처와 기록을 다시 만든 뒤에 인쇄**해야 합니다.

```bash
# 서버를 켠 채로 (TZ 를 맞추면 화면의 시계·결제 시각이 한국 시간으로 찍힌다)
TZ=Asia/Seoul .venv/bin/python -m app
TZ=Asia/Seoul CHROME=<크롬 경로> .venv/bin/python scripts/capture_demo.py       # → docs/screens/ (9번 슬라이드)
.venv/bin/python scripts/testnet_evidence.py --from-results docs/screens/results.json   # → testnet_evidence.js/.md (10번)
```

저장소에 들어 있는 `testnet_evidence.js` 는 2026-10-01 Polygon Amoy 테스트넷 실배포·시연 기록(트랜잭션 15건, [testnet_evidence.md](testnet_evidence.md))입니다. `--from-results` 로 다시 만들면 로컬 EVM 기록으로 바뀌고 슬라이드에도 그렇게 표시됩니다. 배포 전에 다른 방법으로 미리 보려면 `scripts/testnet_evidence.py --local` (프로세스 안 EVM 에서 짧은 시나리오).

`capture_demo.py` 는 크롬을 다음 순서로 찾습니다(`CHROME` 환경변수가 우선, `CHROME_CANDIDATES`). 다른 곳에 있으면 실행 파일 경로를 직접 넣습니다.

| OS | 예 |
|---|---|
| macOS | `CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"` (`~/Desktop/…`, `~/Applications/…` 도 자동 탐색) |
| Windows | `CHROME="C:\Program Files\Google\Chrome\Application\chrome.exe"` (`Program Files (x86)`, `%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe`, Edge `msedge.exe` 도 자동 탐색) |
| Linux | `CHROME=/usr/bin/google-chrome` 또는 `chromium` (PATH 의 `google-chrome` · `chromium` · `chrome` 도 자동 탐색; root 면 `--no-sandbox` 를 알아서 붙임) |

8단계(사업 종료·소각)는 로컬 EVM 에서만 캡처됩니다 — 테스트넷에서는 체인 시각을 옮길 수 없어 건너뛰고 이유를 출력합니다.

## 테스트넷 기록 넣기 (Amoy 배포 뒤)

10번을 테스트넷 기록으로 바꾸려면 팀 PC에서 세 명령을 차례로 실행합니다.

```bash
# 1) 배포 — 테스트넷 전용 새 지갑에 파우셋 POL 을 받고 .env 에 OPERATOR_PRIVATE_KEY 를 넣은 뒤
.venv/bin/python scripts/deploy_amoy.py
#    → deployments/amoy.json (주소 · 배포 트랜잭션 해시)

# 2) CHAIN_MODE=rpc 로 서버를 켜고 시연을 한 바퀴 돈다 (지급·결제·폐기·정지가 테스트넷에 남는다)
CHAIN_MODE=rpc TZ=Asia/Seoul .venv/bin/python -m app        # 브라우저에서 직접, 또는 다른 터미널에서 scripts/capture_demo.py

# 3) 체인에서 이벤트를 읽어 슬라이드를 다시 만든다
.venv/bin/python scripts/testnet_evidence.py
#    → docs/deck/testnet_evidence.js (슬라이드), docs/deck/testnet_evidence.md (전체 표 · Polygonscan 링크)
```

`testnet_evidence.py` 는 `deployments/amoy.json` 의 배포 트랜잭션 영수증에서 시작 블록을 찾아 두 컨트랙트의 모든 이벤트를 2,000블록 단위로 읽고(공개 RPC 가 넓은 범위를 거부하면 절반씩 줄여 재시도, `--to-block` 으로 끝 블록 지정 가능), 트랜잭션마다 영수증(status·gasUsed)과 블록 시각을 확인해 표를 만듭니다. 이벤트 인자가 주소·해시·정수뿐인지도 행마다 검사합니다(`privacy_check`).

10번 슬라이드 아래 배지가 네트워크에 따라 바뀝니다 — `amoy` 이면 "Polygon Amoy 테스트넷 · Polygonscan에서 검증 가능", 그 외에는 "로컬 EVM 기록 — 테스트넷 배포 전".

### 배포 뒤 점검표

실제 Amoy 배포와 시연이 끝나면 아래를 확인합니다. 슬라이드 쪽은 대부분 저절로 바뀝니다.

- [ ] `scripts/testnet_evidence.py` 를 다시 실행해 `testnet_evidence.js/.md` 를 교체했다 (10번: 배지 "Polygonscan에서 검증 가능", 해시에 링크).
- [ ] **11번 "미구현" 열의 "테스트넷 실배포 — 스크립트만 준비"** 와 **로드맵 ④ "Polygon Amoy 테스트넷 배포"** 가 "완료 (Amoy, 컨트랙트 주소)" 로 바뀌었다. `deck.js` 의 `TESTNET_STATUS = 'auto'` 가 `testnet_evidence.js` 의 네트워크가 `amoy` 이면 자동으로 뒤집고, 그 항목을 "실제" 열로 옮깁니다. 기록을 다시 만들기 전에 먼저 뒤집어야 하면 `deck.js` 의 그 한 줄을 `{ done: true, network: 'Polygon Amoy', registry: '0x…', voucher: '0x…' }` 로 바꿉니다.
- [ ] 제안요약서(`../proposal/`)의 로드맵 ④ 도 같은 문구("완료 (Amoy, 컨트랙트 주소)")로 고쳤다 — 이쪽은 손으로 고쳐야 합니다.
- [ ] 저장소 README 의 "무엇이 실제이고 무엇이 모의인가" 표에서 스마트컨트랙트 행에 Amoy 주소를 적었다.
- [ ] 위를 마친 뒤에 PDF 를 다시 내보냈다.

## PDF 로 내보내기

**먼저 위의 캡처·기록 재생성을 끝낸 뒤** 내보냅니다 — 10번은 `testnet_evidence.js` 가 로드된 뒤에야 그려지고, 11번의 배포 상태도 그 파일을 읽어 정합니다.

Chrome 에서 `index.html` 을 열고 **인쇄(Ctrl/Cmd+P)** → 대상 "PDF로 저장" → 여백 "없음", "배경 그래픽" 켬. 인쇄 CSS 가 슬라이드 한 장을 한 쪽(1920×1080)으로 잡습니다. 미리보기에서 크기가 어긋나면 용지 크기를 "기본값"으로 두고 배율 100% 인지 확인합니다.

명령줄로는 (크롬 경로는 위 표 참고):

```bash
"$CHROME" --headless=new --print-to-pdf=deck.pdf --no-pdf-header-footer "file://$PWD/docs/deck/index.html"
```

한 장만 확인하려면 `--screenshot=slide10.png --window-size=1920,1080 "file://$PWD/docs/deck/index.html#10"`.
