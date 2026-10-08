# 대구 증명지갑 — Hugging Face Space(Docker SDK) 이미지
#
# 이 Space 저장소에는 실행 설정(이 파일 · README.md · start.sh · fetch_source.py)만 있다. 앱 코드는 비공개 GitHub 저장소에
# 있고, 빌드 때 Space 비밀값 GITHUB_TOKEN 으로 그 저장소의 압축본을 받아 실행에 필요한 파일만 꺼낸다(fetch_source.py).
# - 토큰은 빌드 비밀값 마운트(/run/secrets/GITHUB_TOKEN)로만 읽는다 — 이미지 층 · 명령줄 · 환경 변수 · 빌드 로그에 남지 않는다.
# - 받는 단계(source)를 따로 두고, 실행 이미지에는 꺼낸 파일(app/ · contracts/build/ · data/ · requirements.txt)만 옮긴다.
#   .git · tests · docs · scripts · 발표 자료 · deployments(서명키 파일) · .env 는 들어가지 않는다.
# - 블록체인은 프로세스 안 로컬 장부(CHAIN_MODE=local), AI 매칭은 규칙 기반(MATCHING_ENGINE=rule) — 외부 키가 필요 없다.
# 문서: https://huggingface.co/docs/hub/spaces-sdks-docker (uid 1000 사용자 · 빌드 비밀값 · 포트 7860)

# 기반 이미지. 앱은 Python 3.9 이상이면 돈다. 로컬 시험에서 프록시 인증서를 넣은 이미지로 바꿔 끼울 때만 다른 값을 준다.
ARG BASE_IMAGE=python:3.11-slim-bookworm

# ── 1. 코드 받기 ──────────────────────────────────────────────
# hadolint ignore=DL3006
FROM ${BASE_IMAGE} AS source
# Space 변수로 같은 이름을 넣으면 빌드 인자로 들어와 바꿀 수 있다. SOURCE_SHA 가 있으면 그 커밋을 받는다(GIT_REF 보다 우선).
ARG GIT_REPO=sumin9716/AI-Blockchain-Challenge-in-Daegu
ARG GIT_REF=claude/deploy-hf
ARG SOURCE_SHA=
ARG GITHUB_API=https://api.github.com
COPY fetch_source.py /opt/fetch_source.py
RUN --mount=type=secret,id=GITHUB_TOKEN,mode=0444,required=true \
    python /opt/fetch_source.py --out /opt/src

# ── 2. 실행 이미지 ────────────────────────────────────────────
# hadolint ignore=DL3006
FROM ${BASE_IMAGE}
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR $HOME/app

COPY --chown=user --from=source /opt/src/requirements.txt ./requirements.txt
RUN pip install --user -r requirements.txt
COPY --chown=user --from=source /opt/src/ ./
COPY --chown=user start.sh $HOME/start.sh
RUN python -m compileall -q app

# 실행 설정 — Space 변수로 바꿀 수 있다. 관리자 비밀번호 · 단말 PIN 은 Space 비밀값으로 넣는다(기본값이면 켜지지 않는다).
# 쓰기는 /tmp 와 홈 폴더에만 한다(규칙 매칭이라 앱이 파일을 쓰지 않는다. Claude 사용량 원장 경로만 /tmp 로 옮겨 둔다).
ENV HOST=0.0.0.0 \
    PORT=7860 \
    CHAIN_MODE=local \
    MATCHING_ENGINE=rule \
    LLM_APP_USAGE_LEDGER=/tmp/llm_usage_app.jsonl
EXPOSE 7860
CMD ["sh", "/home/user/start.sh"]
