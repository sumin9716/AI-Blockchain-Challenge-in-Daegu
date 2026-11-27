#!/bin/sh
# 제출용 ZIP을 dist/ 에 만든다 (macOS · Linux, zip 필요).
#
# 넣는 것: 코드 · 컨트랙트 빌드 · 공공데이터 스냅샷 · 테스트 · docs/deck(HTML 덱) · docs/screens(캡처) ·
#          docs/presentation(10분판 pptx·pdf · 발표대본 · 시연 영상) · docs/ai(평가 보고서·결과 JSON) ·
#          docs/proposal 의 HTML·PNG·본문 텍스트 · deployments/<network>.json(공개 배포 기록)
# 빼는 것과 이유:
#   .env, deployments/*.issuer.json   비밀값(API 키 · 운영 키 · 서구청 서명키)
#   docs/forms/                       참가 서식은 제출물로 따로 올린다(작성한 사본에는 인적사항이 있다)
#   docs/proposal/*.pdf               제안요약서 PDF도 제출물로 따로 올린다
#   extdata/                          외부 라벨 벤치마크 원본 — 일부는 비상업 라이선스라 재배포하지 않는다
#   var/                              앱의 Claude 사용량 원장(로컬 실행 기록)
#   .venv, node_modules, __pycache__, 도구 캐시, IDE 폴더   받는 쪽에서 다시 만드는 것
#   docs/proposal/preview, .render.html, docs/ai/llm/patterns/_cand_*, 15분판 덱·대본, dist, *.log   빌드 중간물(.gitignore 와 같음)
# 윈도우에서는 zip 이 없으므로 아래 안내대로 git archive 를 쓴다(커밋된 파일만 들어가 위 비밀·중간물은 자연히 빠진다).
set -eu
cd "$(dirname "$0")/.."
TEAM="${1:-팀명}"
OUT="dist/${TEAM}_프로토타입.zip"
if ! command -v zip >/dev/null 2>&1; then
  cat >&2 <<HINT
zip 명령이 없습니다. 윈도우(PowerShell)에서는 저장소 폴더에서 다음처럼 만듭니다(커밋된 파일만 묶음):
  New-Item -ItemType Directory -Force dist | Out-Null
  git archive --format=zip -o "dist/${TEAM}_프로토타입.zip" HEAD -- . ":(exclude)docs/proposal/*.pdf" ":(exclude)docs/forms"
macOS · Linux 라면 zip 을 설치하세요 (apt install zip / brew install zip).
HINT
  exit 1
fi
mkdir -p dist
rm -f "$OUT"
zip -rq "$OUT" . \
  -x ".git/*" -x ".venv/*" -x "dist/*" -x "var/*" -x "extdata/*" \
  -x "*/__pycache__/*" -x "__pycache__/*" -x ".pytest_cache/*" -x ".ruff_cache/*" -x ".mypy_cache/*" \
  -x "*/node_modules/*" -x ".env" -x "deployments/*.issuer.json" \
  -x ".coverage" -x "htmlcov/*" -x "*.egg-info/*" -x ".idea/*" -x ".vscode/*" \
  -x ".DS_Store" -x "*/.DS_Store" -x "Thumbs.db" -x "*/Thumbs.db" -x "*.log" \
  -x "docs/proposal/preview/*" -x "docs/proposal/*.pdf" -x "docs/proposal/.render.html" \
  -x "docs/presentation/*_15분.*" -x "docs/ai/llm/patterns/_cand_*" -x "docs/forms/*"
echo "만들었습니다: $OUT ($(du -h "$OUT" | cut -f1))"
unzip -l "$OUT" | tail -1
if unzip -l "$OUT" | grep -qE '\.env$|issuer\.json|\.venv/|docs/forms/|\.hwpx$| extdata/| var/|node_modules/'; then
  echo "경고: 비밀 파일이나 재배포하지 않는 파일이 포함됐습니다. 확인하세요." >&2
  exit 1
fi
