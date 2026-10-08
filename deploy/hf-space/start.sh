#!/bin/sh
# 대구 증명지갑 — Hugging Face Space 시작 스크립트(Dockerfile 의 CMD). 공개 배포 기본값을 정한 뒤 `python -m app` 을 켠다.
# 앱의 시작 검사(app/__main__.py)는 그대로 돈다: 관리자 비밀번호(ADMIN_PASSWORD_* 넷)나 단말 PIN(POS_PIN)이 기본값이면
# 켜지지 않고 그 이유를 한 줄씩 남긴다. 값은 Space 설정(Settings → Variables and secrets)의 비밀값으로 넣는다.
set -eu

# 빌드에 쓴 GitHub 토큰은 Space 비밀값이라 실행 중에도 환경 변수로 들어온다. 앱 프로세스에는 물려주지 않는다.
unset GITHUB_TOKEN 2>/dev/null || true

# 손님이 여는 주소(Host 허용 목록 · 기대 Origin). Space 가 알려 주는 SPACE_HOST(<소유자>-<이름>.hf.space)로 정한다.
if [ -z "${PUBLIC_ORIGIN:-}" ] && [ -n "${SPACE_HOST:-}" ]; then
    PUBLIC_ORIGIN="https://${SPACE_HOST}"
    export PUBLIC_ORIGIN
fi

# Space 앞의 리버스 프록시는 사설망 주소에서 들어온다. 그 상대가 보낸 X-Forwarded-For · X-Forwarded-Proto 만 믿는다.
# uvicorn 은 X-Forwarded-For 를 오른쪽부터 읽어 믿는 망이 아닌 첫 주소를 손님으로 삼는다 — 손님이 지어 보낸 앞쪽 값은
# 쓰지 않는다. 프록시가 이 망 밖에서 들어오면 전달 헤더를 쓰지 않을 뿐이다(속도 제한이 손님을 하나로 셈).
if [ -n "${SPACE_HOST:-}" ] && [ -z "${TRUSTED_PROXY:-}" ]; then
    TRUSTED_PROXY="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
    export TRUSTED_PROXY
fi

# 기존 통합 시연 화면(/demo)과 그 인증 없는 API 17개(처음부터 다시 · 발급 · 폐기 · 가맹점 정지 …)는 공개 Space 에서 닫는다.
# 열어 두어도 그 API 는 프록시를 거친 요청을 403 으로 거절하므로(app/api/guards.py) 화면만 뜨고 버튼은 동작하지 않는다.
# 닫으면 /demo 는 404 이고, 공개 주소로는 아무도 상태 전체를 지울 수 없다(초기화는 Space 재시작뿐).
DEMO_API_ENABLED="${DEMO_API_ENABLED:-0}"
export DEMO_API_ENABLED

if [ -f REVISION ]; then
    echo "코드: $(cat REVISION)"
fi
echo "저장소는 메모리입니다 — Space 가 다시 시작되면(잠들었다 깨기 · 재빌드 · 설정 변경) 신청 · 지원금 · 결제 기록이 모두 처음 상태로 돌아갑니다."

exec python -m app
