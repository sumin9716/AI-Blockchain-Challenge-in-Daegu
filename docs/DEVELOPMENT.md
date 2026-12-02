# 개발 메모

이 저장소를 고치는 사람이 알아야 할 규칙과 확인 명령입니다. 실행 방법과 기능 설명은 [README.md](../README.md), 설계와 위협 모델은 [ARCHITECTURE.md](../ARCHITECTURE.md)에 있습니다.

## 환경

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt      # requirements.txt(앱) + 시험·평가·캡처 도구
.venv/bin/python -m playwright install chromium     # 브라우저 E2E 와 캡처 스크립트용(선택, Python 3.10 이상)
```

- 앱만 돌릴 때는 `requirements.txt`, Render 배포는 `requirements-deploy.txt`(판 고정)를 씁니다. `tests/test_render_deploy.py` 가 배포 판이 `requirements.txt` 범위 안에 있는지 확인하므로 두 파일은 함께 고칩니다.
- 브라우저를 다른 곳에 두었다면 `PLAYWRIGHT_CHROMIUM=<실행 파일>` 로 알려 줍니다. 없으면 Playwright 가 설치한 Chromium 을 씁니다(`tests/e2e/conftest.py`, `scripts/browser_harness.py`).

## 확인 명령

| 명령 | 무엇을 보나 |
|---|---|
| `.venv/bin/python -m pytest -q` | 전체 시험 489개(E2E 22개 포함). 브라우저가 없으면 E2E 는 건너뜁니다. WebKit 확인 7개는 WebKit 이 있을 때만, 외부 벤치마크 1개는 `EXTDATA_DIR` 가 있을 때만 돕니다 |
| `.venv/bin/python -m pytest tests/e2e -q` | 실제 브라우저로 지갑 코어 · 세 화면 한 바퀴 · `/demo` 를 누르는 시험만 |
| `ruff check .` | 정적 검사(ruff 는 따로 설치). 설정은 `ruff.toml` — Python 3.9 기준, sha256 고정 소스 제외 |
| `.venv/bin/python scripts/render_ai_report.py --check` | `docs/ai/AI_평가.md` 와 README·ARCHITECTURE 의 생성 구역이 결과 JSON 과 같은지, 결과를 만든 소스의 sha256 이 지금 파일과 같은지 |

CI(`.github/workflows/tests.yml`)는 ubuntu · windows · macOS × Python 3.9 · 3.12(ubuntu 는 3.14 도)에서 pytest 를, ubuntu 에서 브라우저 E2E 와 컨트랙트 재컴파일 비교를 돌립니다. 밀어 넣기 전에는 위 명령을 로컬에서 돌려 확인합니다. 윈도우 작업은 앱·컨트랙트·API 시험은 통과하지만, 연구용 평가 도구의 시험 일부(`tests/test_llm_redteam_gen.py`·`tests/test_train_supervised.py`·`tests/test_eval_external.py`)가 실패합니다: 생성기 격리 실행(`scripts/llm_patterns.py`)이 하위 프로세스에 넘기는 최소 환경과 `scripts/eval_external.py` 의 경로 표기가 윈도우에 맞지 않는데, 두 파일은 평가 결과 JSON 이 sha256 으로 고정하고 있어 평가를 다시 돌릴 때 함께 고칩니다.

## 지킬 규칙

### Python 3.9 호환

CI 에 3.9 가 있습니다. `zip(..., strict=True)`, `match` 문, 실행 중에 평가되는 `X | None` 표기는 쓰지 않습니다(`X | None` 은 `from __future__ import annotations` 가 있는 파일의 주석에서만). ruff 의 B905(zip strict) 경고를 끈 이유도 이것입니다.

### sha256 으로 고정된 평가 소스

AI 평가 결과 JSON(`docs/ai/*.json`, `docs/ai/llm/*.json`)은 자기를 만든 소스 파일이나 프롬프트의 sha256 을 기록하고, 시험이 지금 파일과 같은지 확인합니다. 아래 파일은 공백 한 줄만 바뀌어도 `tests/test_ai_report.py` · `test_if_ablation.py` · `test_train_supervised.py` · `test_redteam.py` · `test_llm_redteam_gen.py` 가 실패합니다. 파이썬 파일은 일괄 포매터나 `ruff --fix` 가 닿지 않도록 `ruff.toml` 에서 제외해 두었습니다.

- `app/fraud.py`
- `scripts/ai_metrics_common.py` · `eval_metrics.py` · `eval_redteam.py` · `redteam_sim.py` · `calibrate_synthetic.py` · `eval_external.py` · `eval_if_ablation.py` · `train_supervised.py` · `llm_patterns.py`
- `docs/ai/llm/generation.json`, `docs/ai/llm/patterns/*.py`(48개 — `generation.json` 이 고정)
- `docs/ai/redteam_prompt.md`(블라인드 레드팀 지시문 — `redteam.json` 이 해시를 기록)와 `docs/ai/평가_설계.md` 의 부록 A(지시문과 같아야 하고, LLM 생성 프롬프트 해시에 들어감)

이 파일을 고쳐야 하면, 해당 평가 스크립트를 다시 돌려 결과 JSON 을 새로 만들고 `scripts/render_ai_report.py` 로 보고서와 생성 구역을 다시 쓴 뒤 pytest 를 돌립니다. 명령과 시드는 [docs/ai/AI_평가.md](ai/AI_평가.md) 8절 '재현 명령과 결과 파일'에 있습니다. IF 비교는 `scripts/eval_if_ablation.py`, 지도학습 비교는 `scripts/train_supervised.py` 의 머리말에 명령이 있습니다. 보정과 외부 벤치마크는 저장소 밖 데이터(`EXTDATA_DIR`)가 필요합니다.

### 손으로 고치지 않는 생성 구역

- README 의 `<!-- ai-readme -->…<!-- /ai-readme -->`, ARCHITECTURE 의 `<!-- ai-eval:begin -->…<!-- ai-eval:end -->`, `docs/presentation/심사기준_점검.md` · `docs/presentation/handout/기술요약_1장.html` 의 `ai-…` 구역은 `scripts/render_ai_report.py` 가 씁니다.
- `docs/presentation/발표대본*.md` · `질의응답_카드.md` · `.html` 과 덱 PPTX 는 `docs/presentation/build_deck.js` 가, `질의응답_카드.pdf` 는 `scripts/build_qa_card.py` 가 씁니다. `docs/business/사업화_수치.json` · `출처.md` 는 `docs/business/gen_사업화_수치.py` 가 씁니다.

### docs/ 아래 파일 위치

`docs/presentation/build_deck.js` 는 `docs/` 아래 여러 파일(평가 JSON, 시험망 기록, 사업화 수치, 화면 캡처, 영상)을 경로로 직접 읽고, 값이 어긋나면 빌드를 멈춥니다. `docs/` 아래 파일은 옮기거나 이름을 바꾸지 않습니다. 생성기를 산출물 옆(`docs/presentation/build_deck.js`, `docs/business/gen_사업화_수치.py`, `docs/presentation/record_demo.py`)에 둔 것도 이 때문입니다.

덱 다시 만들기: `(cd tools/deck && npm ci) && node docs/presentation/build_deck.js`. 자세한 내용은 [docs/presentation/README.md](presentation/README.md).

### 컨트랙트

`.sol` 을 고치면 `(cd tools/solcjs && npm ci) && node scripts/compile.js` 로 `contracts/build/*.json` 을 다시 만들어 함께 커밋합니다. CI 의 `contracts-rebuild` 작업이 저장소의 빌드 결과와 다시 컴파일한 결과를 `git diff` 로 비교합니다. Polygon Amoy 에 이미 배포한 주소와 기록(`deployments/amoy.json`, `docs/deck/testnet_evidence.*`)은 그대로 둡니다.

### 고정된 외부 파일

`app/web/vendor/ethers.umd.min.js` 는 sha256 과 화면의 SRI 값이 `tests/test_vendor.py` 에 고정돼 있습니다. 판을 바꾸는 절차는 `app/web/vendor/README.md` 에 있습니다.

### 개발용 기본 비밀번호

`app/config.py` 의 관리자 기본 비밀번호(`dev-…`)와 단말 PIN `0000` 은 로컬 시연과 시험이 씁니다. 지우지 않습니다. 공개 시연 모드(`PUBLIC_DEMO=1`)에서는 12자 미만·중복 비밀번호와 6자리 미만 PIN 이면 서버가 시작하지 않습니다(`app/__main__.py`).

### 비밀값과 비공개 파일

`.env`, `deployments/*.issuer.json`(서구청 서명키), `extdata/`(외부 라벨 데이터 — 일부 비상업 라이선스), `var/`(앱의 Claude 사용량 원장), 인적사항이 들어간 `docs/forms/` 사본은 커밋하지 않습니다(`.gitignore`). 제출 ZIP(`scripts/package_submission.sh`)도 이것들을 뺍니다.

### 파일 이름

새 코드 파일은 ASCII 이름으로 만들고 `scripts/` 에 둡니다. 한글 이름 파일이 있어 셸에서는 `git config core.quotepath false` 가 편합니다.

### 배포

`render.yaml` 은 자동 배포를 끕니다(`autoDeployTrigger: "off"`). 공개 시연 서버는 검토한 커밋을 Render 대시보드의 Manual Deploy 로만 올립니다.
