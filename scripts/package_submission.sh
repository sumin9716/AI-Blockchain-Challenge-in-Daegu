#!/bin/sh
# 제출용 ZIP을 dist/ 에 만든다. 가상환경·node_modules·.env·발급키는 넣지 않는다.
set -eu
cd "$(dirname "$0")/.."
TEAM="${1:-팀명}"
OUT="dist/${TEAM}_프로토타입.zip"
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
