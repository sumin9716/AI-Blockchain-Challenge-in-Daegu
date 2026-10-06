# 10분 발표자료

| 파일 | 내용 |
|---|---|
| `대구증명지갑_발표_10분.pptx` | 발표용 덱 13장 + 숨김 보조 1장. 6번 슬라이드에 시연 영상이 들어 있습니다(약 19 MB). |
| `대구증명지갑_발표_10분.pdf` | 인쇄·배포용. 영상 대신 포스터 한 장이 들어가고 숨김 슬라이드는 빠집니다(약 1 MB). |
| `발표대본.md` | 슬라이드별 초 배분(합계 600초), 내레이션, 시연 영상 구간별 말할 것, 발표 전 체크리스트. |
| `build_deck.js` | 덱과 대본을 만드는 생성기(pptxgenjs). |
| `시연영상_초안.mp4` · `시연영상_포스터.png` · `timeline.json` · `시연영상_타임라인.md` | `record_demo.py` 가 녹화한 시연 영상 초안과 단계별 시작 시각. |

## 다시 만들기

```bash
node docs/presentation/build_deck.js
```

- `tools/deck/node_modules/pptxgenjs` 를 씁니다(별도 설치 불필요).
- 영상은 `docs/presentation/시연영상_초안.mp4` 가 있으면 6번 슬라이드에 넣고, 없으면 포스터(없으면 `docs/screens/09_present_mode.png`)에 "시연 영상 자리" 표시를 얹습니다. 다른 파일을 쓰려면 `VIDEO_PATH=경로/영상.mp4 node docs/presentation/build_deck.js`.
- `docs/presentation/timeline.json` 이 있으면 영상 길이와 단계별 시작 시각을 읽어 6번 슬라이드 제목, 노트, `발표대본.md` 의 구간 표를 채웁니다. 영상을 다시 녹화했으면 다시 빌드하세요.
- 숫자는 `docs/proposal/제안요약서_본문.txt`, `docs/fraud_eval.json`, `docs/deck/testnet_evidence.js` 에서 가져옵니다. 9번 슬라이드 표는 2026-10-01 Polygon Amoy 테스트넷 실배포·시연 기록(15건)입니다 — 기록을 다시 만들려면 `CHAIN_MODE=rpc` 로 시연한 뒤 `scripts/testnet_evidence.py` 를 실행하고 빌드합니다. 배지의 날짜는 `build_deck.js` 에서 고칩니다.
- `SHOW_HIDDEN=1` 을 주면 숨김 보조 슬라이드도 보이게 만들어 QA 렌더에 씁니다.

## PDF 만들기

LibreOffice(`libreoffice-impress` 필요)로 변환합니다. 영상이 든 pptx 를 그대로 변환하면 PDF 가 17 MB 가 넘으므로, 영상 대신 포스터를 넣은 변형을 따로 만들어 변환합니다:

```bash
PDF_VARIANT=1 OUT_PPTX=/tmp/print.pptx node docs/presentation/build_deck.js
soffice --headless --convert-to pdf --outdir /tmp /tmp/print.pptx      # 샌드박스에서는 pptx 스킬의 soffice.py 래퍼 사용
cp /tmp/print.pdf docs/presentation/대구증명지갑_발표_10분.pdf
```

QA 는 `pdftoppm -jpeg -r 110 print.pdf slide` 로 그림을 뽑아 슬라이드마다 눈으로 확인했습니다. 한글은 Malgun Gothic 으로 지정돼 있어(윈도우·Office 기본) LibreOffice 렌더는 Noto Sans CJK 로 대체됩니다 — 글자 폭이 조금 달라 약 10% 여유를 두고 배치했습니다.

## 시연 영상에 대해

`시연영상_초안.mp4` 는 **내레이션 없는 무음 초안**입니다(1920×1080, H.264, 약 3분 23초). 녹화 모드(`http://127.0.0.1:8700/demo?present=1` — 옛 주소 `/?present=1` 도 이 주소로 이동됩니다)의 "다음 →" 을 실제로 눌러 12단계를 담았고, 발표자는 `발표대본.md` 의 "시연 영상 구간" 표에 맞춰 직접 말합니다. 영상이 재생되지 않을 때는 숨김 슬라이드 "6-보조"(화면 3종) 또는 로컬 서버로 대체합니다.

발표 슬라이드 배정은 210초이며, 영상 길이(203초)와의 차이는 재생 전 "볼 것 네 가지" 한 문장과 재생 후 한 호흡에 씁니다.

## 새 구성(시민 앱 · 관리자 콘솔 · 가맹점 단말)과 이 발표자료

- 발표 덱·대본·시연 영상은 **제출본 화면**(지금의 기존 통합 시연 화면 `/demo`) 기준이라 그대로 둡니다. 덱·대본에 적힌 `http://127.0.0.1:8700/?present=1` 은 서버가 `/demo?present=1` 로 옮겨 주고, 쿼리 없는 `http://127.0.0.1:8700` 은 입구가 열리므로 [기존 통합 시연 화면(/demo)] 링크를 한 번 더 누릅니다.
- 영상을 다시 녹화하려면 서버를 켠 같은 컴퓨터에서 `.venv/bin/python docs/presentation/record_demo.py --base http://127.0.0.1:8700` — `/demo?present=1` 의 "다음 →" 12단계를 담습니다(`/api/*` 는 서버를 켠 컴퓨터에서만 응답합니다). `tests/e2e/test_demo_and_reset.py` 가 이 스크립트의 단계별 머무는 시간 표(`DWELL`)와 화면의 단계 목록(`flowItems()`, 12개)이 같은지, `scripts/capture_demo.py` 가 옮긴 화면에서 끝까지 가는지 확인합니다.
- 새 구성의 라이브 시연은 루트 [README.md](../../README.md) 의 "시연 순서 — 시민 앱 · 관리자 콘솔 · 가맹점 단말 (3분)"과 "시연 준비 체크리스트"를 따릅니다(브라우저 프로필 4개, 창 배치 1920×1080). 같은 동선을 `tests/e2e/test_full_flow.py` 가 실제 브라우저로 끝까지 누릅니다.
- 새 구성을 영상으로 담는 `record_split_demo.py`(시민 폰 프레임 + 관리자 창 합성, 설계 7장 — 선택)는 아직 만들지 않았습니다. 6번 슬라이드의 영상을 새 구성으로 바꿀지는 팀장 판단입니다.
