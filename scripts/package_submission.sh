#!/bin/sh
# 제출용 ZIP을 dist/ 에 만든다 (macOS · Linux, zip 필요).
#
# 넣는 것: 코드 · 컨트랙트 빌드 · 공공데이터 스냅샷 · 테스트 · docs/deck(발표 덱) · docs/screens(캡처) ·
#          docs/presentation(최종 발표 15분판·10분판 pptx·pdf · 발표대본_15분.md·_10분.md · 시연 영상) ·
#          docs/proposal 의 HTML·PNG·본문 텍스트 · deployments/<network>.json(공개 배포 기록)
# 빼는 것과 이유:
#   .env, deployments/*.issuer.json   비밀값(API 키 · 운영 키 · 서구청 서명키)
#   .venv, node_modules, __pycache__  받는 쪽에서 다시 만드는 것
#   docs/proposal/*.pdf, docs/forms/  제안요약서 PDF와 참가 서식은 제출물로 따로 올린다 (서식 사본에는 인적사항이 있다)
#   docs/proposal/preview, .render.html, dist  빌드 중간물
# 윈도우에서는 zip 이 없으므로 아래 안내대로 PowerShell Compress-Archive 를 쓴다.
set -eu
cd "$(dirname "$0")/.."
TEAM="${1:-팀명}"
OUT="dist/${TEAM}_프로토타입.zip"
if ! command -v zip >/dev/null 2>&1; then
  cat >&2 <<HINT
zip 명령이 없습니다. 윈도우(PowerShell)에서는 다음처럼 만듭니다 — 같은 제외 규칙을 손으로 적용해야 합니다:
  \$src = Get-ChildItem -Force | Where-Object { \$_.Name -notin '.venv','.git','dist','.env','.pytest_cache' }
  Compress-Archive -Path \$src -DestinationPath "dist\\${TEAM}_프로토타입.zip" -Force
  # 그 뒤 ZIP 안의 deployments\\*.issuer.json · docs\\proposal\\*.pdf · docs\\forms\\ · __pycache__ · tools\\solcjs\\node_modules 를 지웁니다.
macOS · Linux 라면 zip 을 설치하세요 (apt install zip / brew install zip).
HINT
  exit 1
fi
mkdir -p dist
rm -f "$OUT"
zip -rq "$OUT" . \
  -x ".venv/*" -x "*/__pycache__/*" -x "__pycache__/*" -x ".pytest_cache/*" \
  -x "tools/solcjs/node_modules/*" -x ".env" -x "deployments/*.issuer.json" \
  -x "dist/*" -x ".DS_Store" -x "*/.DS_Store" -x ".git/*" \
  -x "docs/proposal/preview/*" -x "docs/proposal/*.pdf" -x "docs/proposal/.render.html" \
  -x "docs/forms/*"
echo "만들었습니다: $OUT ($(du -h "$OUT" | cut -f1))"
unzip -l "$OUT" | tail -1
if unzip -l "$OUT" | grep -qE '\.env$|issuer\.json|\.venv/|docs/forms/|\.hwpx$'; then
  echo "경고: 비밀 파일이 포함됐습니다. 확인하세요." >&2
  exit 1
fi
