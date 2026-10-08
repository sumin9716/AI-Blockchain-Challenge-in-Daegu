"""deploy/hf-space 의 실행 설정을 Hugging Face Space 로 올리고, 빌드 · 접속을 확인한다 — .github/workflows/deploy-hf.yml 이 부른다.

    HF_TOKEN=… HF_SPACE=사용자명/daegu-wallet GITHUB_SHA=… python deploy/hf-space/publish.py           # 올리기
    HF_TOKEN=… HF_SPACE=사용자명/daegu-wallet SPACE_COMMIT=… python deploy/hf-space/publish.py --check # 빌드 · 접속 확인

- HF_TOKEN(그 Space 에 쓰기 권한이 있는 토큰)과 HF_SPACE(<사용자 또는 조직>/<Space 이름>)가 모두 있어야 한다. 하나라도
  없으면 아무것도 하지 않고 0 으로 끝낸다(선택 자동화).
- Docker Space 는 유료 요금제(개인 계정은 PRO)가 있어야 만들 수 있다(https://huggingface.co/docs/hub/spaces-overview).
- 공개 범위: Space 가 없으면 Protected 로 만든다 — 소스(이 Space 저장소)는 소유자만 보고, 앱은 https://<소유자>-<이름>.hf.space
  로 누구나 연다. 공개(Public) Space 는 빌드한 Docker 이미지를 누구나 받을 수 있어(registry.hf.space) 이미지에 든 앱
  코드가 드러난다. 그래서 올리기 전에 로그인 없이 Space 파일 목록을 읽어 보고, 읽히면(공개) 올리지 않는다.
  이미 있는 Space 의 공개 범위 · 하드웨어 · 설정은 바꾸지 않는다.
- 올리는 파일은 SPACE_FILES 넷뿐이다(이 파일은 올리지 않는다). Dockerfile 의 `ARG SOURCE_SHA=` 에 GITHUB_SHA 를 박아
  올리므로 Space 는 그 커밋을 받아 빌드한다 — 파일이 바뀌어 새 커밋이 생기고, 빌드 캐시도 그 커밋 기준으로 갈린다.
- --check: Space 가 RUNNING 이 될 때까지 기다린 뒤 공개 주소의 입구 화면이 열리는지, 로그인 없이 이미지를 받을 수
  없는지 확인한다. 빌드 · 실행이 실패하면 흔한 원인(Space 비밀값)을 알린다.
- Space 비밀값(GITHUB_TOKEN)과 관리자 비밀번호 · 단말 PIN 은 다루지 않는다. Space 설정 화면에서 직접 넣는다.
- 토큰 · 비밀값은 출력하지 않는다. 오류는 종류와 HTTP 상태만 알린다.

필요: huggingface_hub(워크플로가 설치한다). Python 3.9 이상.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

HERE = Path(__file__).resolve().parent
SPACE_FILES = ("README.md", "Dockerfile", "start.sh", "fetch_source.py")
VISIBILITY = "protected"
SPACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SOURCE_SHA_LINE = re.compile(r"^ARG SOURCE_SHA=.*$", re.M)

REGISTRY = "https://registry.hf.space"
WAIT_SECONDS = 25 * 60          # 빌드(패키지 설치 포함)와 시작을 기다리는 최대 시간
POLL_SECONDS = 20
SETTLE_SECONDS = 180            # 런타임에 커밋 정보가 없을 때, 올린 뒤 이만큼 지나면 지금 단계를 새 빌드의 것으로 본다
BUSY_STAGES = {"BUILDING", "APP_STARTING", "RUNNING_BUILDING", "RUNNING_APP_STARTING"}
ERROR_HINTS = {
    "BUILD_ERROR": "빌드가 실패했습니다. Space 페이지 → Logs → Build 를 보세요. 흔한 원인: Space 비밀값 GITHUB_TOKEN 이 없거나, "
                   "이 저장소의 Contents 읽기 권한이 없거나, 만료됐습니다.",
    "RUNTIME_ERROR": "앱이 켜지지 않았습니다. Space 페이지 → Logs → Container 를 보세요. 흔한 원인: Space 비밀값 "
                     "ADMIN_PASSWORD_ISSUER · ADMIN_PASSWORD_OPERATOR · ADMIN_PASSWORD_CITY · ADMIN_PASSWORD_AUDITOR · POS_PIN 이 "
                     "없거나 약합니다(비밀번호는 12자 이상 · 서로 다르게, PIN 은 6자리 이상).",
    "CONFIG_ERROR": "Space 설정(README.md 머리말)을 읽지 못했습니다. Space 페이지의 안내를 확인해 주세요.",
    "NO_APP_FILE": "Space 에 Dockerfile 이 없습니다. 이 자동화를 다시 실행해 주세요.",
    "PAUSED": "Space 가 일시 정지돼 있습니다. Space 페이지 → Settings → Restart this Space 로 다시 켜 주세요.",
    "STOPPED": "Space 가 멈춰 있습니다. Space 페이지 → Settings → Restart this Space 로 다시 켜 주세요.",
}


def pin_dockerfile(text: str, sha: str) -> str:
    """Dockerfile 의 `ARG SOURCE_SHA=` 줄 하나에 커밋을 넣는다."""
    if not SHA_RE.match(sha):
        raise ValueError("GITHUB_SHA 는 40자리 커밋 해시여야 합니다.")
    new, count = SOURCE_SHA_LINE.subn(f"ARG SOURCE_SHA={sha}", text)
    if count != 1:
        raise ValueError("Dockerfile 에 `ARG SOURCE_SHA=` 줄이 정확히 하나 있어야 합니다.")
    return new


def stage(folder: Path, sha: str) -> None:
    """올릴 파일을 folder 에 모은다."""
    for name in SPACE_FILES:
        src = HERE / name
        if name == "Dockerfile":
            text = src.read_text(encoding="utf-8")
            (folder / name).write_text(pin_dockerfile(text, sha) if sha else text, encoding="utf-8", newline="\n")
        else:
            shutil.copyfile(src, folder / name)


def _status(exc: BaseException) -> Optional[int]:
    return getattr(getattr(exc, "response", None), "status_code", None)


def _fail(message: str) -> int:
    print(f"::error title=Hugging Face 배포::{message}")
    print(message, file=sys.stderr)
    return 1


def source_is_public(api, space: str) -> Optional[bool]:
    """로그인 없이 Space 파일 목록이 읽히면 True(공개), 401 · 403 · 404 면 False(Protected · Private), 그 밖이면 None(모름)."""
    try:
        api.list_repo_files(space, repo_type="space", token=False)
    except Exception as exc:   # noqa: BLE001 - huggingface_hub 의 HTTP 오류 종류는 판마다 다르다
        return False if _status(exc) in (401, 403, 404) else None
    return True


def _explain(exc: BaseException) -> str:
    status = _status(exc)
    hint = ""
    if status in (401, 403):
        hint = " HF_TOKEN 이 그 Space 에 쓰기(write) 권한이 있는 토큰인지 확인해 주세요."
    elif status == 402:
        hint = " Docker Space 는 유료 요금제(개인 계정은 PRO)가 있어야 만들 수 있습니다."
    elif status == 404:
        hint = " HF_SPACE 의 사용자명/Space 이름이 맞는지 확인해 주세요."
    return f"{type(exc).__name__}{f' (HTTP {status})' if status else ''}.{hint}"


def _settings(env) -> tuple:
    token = (env.get("HF_TOKEN") or "").strip()
    space = (env.get("HF_SPACE") or "").strip()
    return token, space


def publish(env, api_factory) -> int:
    token, space = _settings(env)
    sha = (env.get("GITHUB_SHA") or "").strip().lower()
    if sha and not SHA_RE.match(sha):
        return _fail("GITHUB_SHA 가 40자리 커밋 해시가 아닙니다.")
    api = api_factory(token=token)
    try:
        api.create_repo(space, repo_type="space", space_sdk="docker", visibility=VISIBILITY, exist_ok=True)
    except Exception as exc:   # noqa: BLE001 - 토큰이 섞일 수 있는 원문 대신 종류만 알린다
        return _fail(f"Space 를 만들거나 찾지 못했습니다: {_explain(exc)}")
    public = source_is_public(api, space)
    if public is True:
        return _fail(f"Space {space} 가 공개(Public)라 올리지 않았습니다 — 공개 Space 는 빌드한 이미지를 누구나 받을 수 있어 "
                     "앱 코드가 드러납니다. Space 페이지 → Settings → Change Space visibility 에서 Protected 로 바꾼 뒤 "
                     "이 실행을 다시 돌려 주세요(Protected 는 PRO 요금제 기능).")
    if public is None:
        return _fail("Space 의 공개 범위를 확인하지 못해 올리지 않았습니다(Hugging Face 응답 오류). 잠시 뒤 다시 돌려 주세요.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            stage(Path(tmp), sha)
            info = api.upload_folder(repo_id=space, repo_type="space", folder_path=tmp,
                                     commit_message=f"배포 설정 갱신 — 코드 {sha[:7] or '(가지 최신)'}")
    except Exception as exc:   # noqa: BLE001
        return _fail(f"Space 에 올리지 못했습니다: {_explain(exc)}")
    commit = str(getattr(info, "oid", None) or "")
    print(f"올렸습니다: https://huggingface.co/spaces/{space} (Space 커밋 {commit[:12] or '-'}, 코드 {sha[:12] or '가지 최신'})")
    print("Space 가 이 설정으로 다시 빌드합니다. 진행은 Space 페이지 → Logs 에서 봅니다.")
    out = env.get("GITHUB_OUTPUT")
    if out and commit:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"commit={commit}\n")
    return 0


# 빌드 · 접속 확인 -------------------------------------------------------------


def http_get(url: str, headers: Optional[dict] = None, timeout: float = 30.0) -> tuple:
    """(상태, 본문 앞부분 문자열). 연결 실패면 (0, 오류 종류)."""
    req = urllib.request.Request(url, headers={"User-Agent": "daegu-wallet-deploy-check", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:   # noqa: S310 - https 고정 주소
            return res.status, res.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4000).decode("utf-8", "replace") if exc.fp else ""
    except (urllib.error.URLError, OSError) as exc:
        return 0, type(getattr(exc, "reason", exc)).__name__


def image_is_public(subdomain: str, get: Callable = http_get) -> Optional[bool]:
    """로그인 없이 registry.hf.space 에서 이 Space 이미지의 manifest 를 받을 수 있으면 True, 막히면 False, 모르면 None."""
    repo = urllib.parse.quote(subdomain, safe="-_.")
    status, body = get(f"{REGISTRY}/v2/auth?service=registry.hf.space&scope=repository:{repo}:pull")
    if status in (401, 403, 404):
        return False
    if status != 200:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    token = data.get("token") or data.get("access_token") if isinstance(data, dict) else None
    headers = {"Accept": ", ".join((
        "application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json", "application/vnd.docker.distribution.manifest.v2+json"))}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    status, _ = get(f"{REGISTRY}/v2/{repo}/manifests/latest", headers)
    if status == 200:
        return True
    if status in (401, 403, 404):
        return False
    return None


def check(env, api_factory, sleep: Callable = time.sleep, clock: Callable = time.monotonic, get: Callable = http_get,
          wait_seconds: int = WAIT_SECONDS, poll_seconds: int = POLL_SECONDS) -> int:
    token, space = _settings(env)
    commit = (env.get("SPACE_COMMIT") or "").strip()
    api = api_factory(token=token)
    try:
        info = api.space_info(space)
    except Exception as exc:   # noqa: BLE001
        return _fail(f"Space 정보를 읽지 못했습니다: {_explain(exc)}")
    subdomain = (getattr(info, "subdomain", None) or "").strip().lower()
    host = (getattr(info, "host", None) or (f"https://{subdomain}.hf.space" if subdomain else "")).rstrip("/")
    if not host.startswith("https://"):
        return _fail("Space 의 공개 주소를 알 수 없습니다(Space 가 아직 만들어지는 중일 수 있습니다). 잠시 뒤 다시 돌려 주세요.")

    print(f"빌드를 기다립니다(최대 {wait_seconds // 60}분): {host}")
    start, last, seen_busy = clock(), None, False
    while True:
        try:
            runtime = api.get_space_runtime(space)
            stage_now = str(getattr(runtime.stage, "value", runtime.stage))
            raw = getattr(runtime, "raw", None) or {}
        except Exception as exc:   # noqa: BLE001 - 잠깐의 오류는 다음 확인에서 다시 본다
            stage_now, raw = f"(확인 실패: {_explain(exc)})", {}
        elapsed = clock() - start
        if stage_now != last:
            print(f"  {int(elapsed):4d}초  {stage_now}")
            last = stage_now
        seen_busy = seen_busy or stage_now in BUSY_STAGES
        sha = str(raw.get("sha") or "") if isinstance(raw, dict) else ""
        current = (bool(commit) and sha == commit) or seen_busy or elapsed >= SETTLE_SECONDS
        if current and stage_now == "RUNNING":
            break
        if current and stage_now in ERROR_HINTS:
            return _fail(f"Space 단계 {stage_now}: {ERROR_HINTS[stage_now]}")
        if elapsed >= wait_seconds:
            return _fail(f"{wait_seconds // 60}분 안에 Space 가 RUNNING 이 되지 않았습니다(마지막 단계 {stage_now}). "
                         "Space 페이지 → Logs 를 확인해 주세요.")
        sleep(poll_seconds)

    status, body = 0, ""
    for _ in range(6):                     # RUNNING 직후에는 앞단이 잠깐 502 를 줄 수 있다
        status, body = get(host + "/")
        if status == 200:
            break
        sleep(10)
    if status == 400 and "BAD_HOST" in body:
        return _fail("앱이 공개 주소의 Host 를 막았습니다(400 BAD_HOST). Space 페이지 → Logs → Container 의 '허용하지 않는 "
                     "Host' 줄에 찍힌 값을 Space 변수 PUBLIC_HOST 로 넣어 주세요.")
    if status != 200 or 'data-testid="entry-app"' not in body:
        return _fail(f"공개 주소 {host}/ 에서 입구 화면이 열리지 않았습니다(HTTP {status}). Space 가 Private 이면 Protected 로 "
                     "바꾸고, Logs → Container 를 확인해 주세요.")
    print(f"입구 화면 확인: {host}/ (HTTP 200)")

    exposed = image_is_public(subdomain, get) if subdomain else None
    if exposed is True:
        return _fail("로그인 없이 이 Space 의 Docker 이미지를 받을 수 있습니다 — 앱 코드가 드러납니다. Space 페이지 → Settings → "
                     "Change Space visibility 에서 Protected 로 바꿔 주세요.")
    if exposed is None:
        print("::warning title=이미지 공개 여부::registry.hf.space 응답을 해석하지 못해 이미지 공개 여부를 확인하지 못했습니다.")
    else:
        print("이미지 확인: 로그인 없이 받을 수 없습니다(코드 비공개).")
    print(f"배포 완료 — 시민 앱 {host}/app · 관리자 콘솔 {host}/admin · 가맹점 단말 {host}/pos")
    return 0


def main(environ: Optional[dict] = None, api_factory=None, argv: Optional[list] = None, **check_options) -> int:
    env = os.environ if environ is None else environ
    args = sys.argv[1:] if argv is None else argv
    token, space = _settings(env)
    if not token or not space:
        print("HF_TOKEN 비밀값 또는 HF_SPACE 변수가 없어 Hugging Face 배포를 건너뜁니다.")
        return 0
    if not SPACE_RE.match(space):
        return _fail(f"HF_SPACE 는 '사용자명/Space이름' 형식이어야 합니다: {space!r}")
    if api_factory is None:
        from huggingface_hub import HfApi as api_factory   # noqa: N813 - 시험이 바꿔 끼운다
    if "--check" in args:
        return check(env, api_factory, **check_options)
    return publish(env, api_factory)


if __name__ == "__main__":
    sys.exit(main())
