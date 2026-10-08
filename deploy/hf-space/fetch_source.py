"""빌드 때 비공개 GitHub 저장소에서 실행에 필요한 파일만 꺼낸다 — Hugging Face Space 의 Dockerfile 이 부른다.

    python fetch_source.py --out /opt/src        (토큰: /run/secrets/GITHUB_TOKEN)

- 저장소·커밋: 환경 변수 GIT_REPO(소유자/이름) · GIT_REF(가지·태그) · SOURCE_SHA(있으면 이 커밋, GIT_REF 보다 우선).
  Dockerfile 의 ARG 가 RUN 에 환경 변수로 들어온다. Space 변수도 같은 이름이면 빌드 인자로 들어온다.
- 토큰: Space 비밀값 GITHUB_TOKEN 을 `RUN --mount=type=secret,id=GITHUB_TOKEN` 으로 붙인 파일에서 한 번 읽어 이 프로세스
  메모리에서만 쓴다. 파일·환경 변수·명령줄·출력에 남기지 않는다.
- GitHub API 의 tarball 주소로 받는다. 토큰은 그 요청에만 싣고(add_unredirected_header), 넘겨받는 codeload 주소
  (서명된 임시 주소)에는 싣지 않는다. 압축본이라 .git 이 없다.
- 꺼내는 것은 KEEP 아래의 보통 파일뿐이다(app/ · contracts/build/ · data/ · requirements.txt). tests · docs · scripts ·
  발표 자료 · deployments(서명키 파일 포함) · .env · 숨김 파일 · __pycache__ 는 꺼내지 않는다. 링크·장치 파일이나 저장소 밖을
  가리키는 경로가 KEEP 안에 있으면 멈춘다.
- 끝나면 OUT/REVISION 에 "저장소@참조 커밋" 한 줄을 남긴다(시작 로그에 찍힌다).

Python 3.9 이상, 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Optional

KEEP_DIRS = ("app/", "contracts/build/", "data/")
KEEP_FILES = ("requirements.txt",)
REQUIRED = (
    "app/__main__.py", "app/main.py", "requirements.txt",
    "contracts/build/CredentialRegistry.json", "contracts/build/PurposeVoucher.json",
    "data/snapshots/daegu_mealcard_merchants.json", "data/samples/daegu_welfare_services.sample.json",
)
MAX_TOTAL_BYTES = 200 * 1024 * 1024     # 꺼낸 파일 합계 상한 — 실행에 필요한 부분은 몇 MB 다
DEFAULT_API = "https://api.github.com"
DEFAULT_TOKEN_FILE = "/run/secrets/GITHUB_TOKEN"
LOCAL_API_HOSTS = ("127.0.0.1", "localhost")   # 시험용 가짜 API 만 http 를 허용한다

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REF_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TOKEN_RE = re.compile(r"^[\x21-\x7e]{8,512}$")   # 공백·줄바꿈 없는 인쇄 가능 ASCII(헤더에 그대로 실린다)


class FetchError(RuntimeError):
    """빌드를 멈추는 오류. 메시지에 토큰·서명된 주소를 넣지 않는다."""


def wanted(rel: str) -> bool:
    """실행 이미지에 넣을 경로인가(저장소 기준 상대 경로, '/' 구분)."""
    parts = rel.split("/")
    if any(p.startswith(".") or p == "__pycache__" for p in parts):
        return False                                    # .git · .env · .DS_Store · 바이트코드
    if rel.endswith((".issuer.json", ".pyc")):
        return False                                    # 서명키 파일 · 바이트코드(KEEP 밖이지만 한 번 더)
    return rel in KEEP_FILES or rel.startswith(KEEP_DIRS)


def _safe_rel(name: str) -> Optional[str]:
    """압축본 안 이름(최상위 폴더 포함)을 저장소 기준 상대 경로로. 최상위 폴더 자체면 None. 위험한 이름이면 오류."""
    if "\\" in name or name.startswith("/") or "\x00" in name:
        raise FetchError(f"압축본에 허용하지 않는 경로가 있습니다: {name!r}")
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise FetchError(f"압축본에 저장소 밖을 가리키는 경로가 있습니다: {name!r}")
    if len(parts) <= 1:
        return None
    return "/".join(parts[1:])


def _tarball_url(api: str, repo: str, ref: str) -> str:
    return f"{api.rstrip('/')}/repos/{repo}/tarball/{urllib.parse.quote(ref, safe='/')}"


def _shown(url: str) -> str:
    """오류 메시지용 주소 — 쿼리(서명된 임시 토큰)는 뺀다."""
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path}"


def check_inputs(repo: str, ref: str, api: str) -> None:
    if not REPO_RE.match(repo or ""):
        raise FetchError(f"GIT_REPO 는 '소유자/저장소' 형식이어야 합니다: {repo!r}")
    if not REF_RE.match(ref or "") or ".." in ref or ref.endswith("/"):
        raise FetchError(f"GIT_REF/SOURCE_SHA 형식이 올바르지 않습니다: {ref!r}")
    p = urllib.parse.urlsplit(api)
    if p.scheme != "https" and not (p.scheme == "http" and p.hostname in LOCAL_API_HOSTS):
        raise FetchError("GITHUB_API 는 https 주소여야 합니다(토큰을 평문으로 보내지 않습니다).")


def read_token(path: str) -> str:
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise FetchError("빌드 비밀값 GITHUB_TOKEN 이 없습니다 — Space 설정(Settings → Variables and secrets)에 "
                         "비밀값 GITHUB_TOKEN 을 넣어 주세요.") from None
    except OSError as exc:
        raise FetchError(f"빌드 비밀값 파일을 읽지 못했습니다: {type(exc).__name__}") from None
    if not TOKEN_RE.match(token):
        raise FetchError("빌드 비밀값 GITHUB_TOKEN 이 비어 있거나 형식이 이상합니다(공백·줄바꿈 없이 토큰 한 줄).")
    return token


def open_tarball(api: str, repo: str, ref: str, token: str, timeout: float = 120.0):
    url = _tarball_url(api, repo, ref)
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "daegu-wallet-hf-space-build",
    })
    req.add_unredirected_header("Authorization", f"Bearer {token}")   # codeload 로 넘겨질 때는 싣지 않는다
    try:
        return urllib.request.urlopen(req, timeout=timeout)   # noqa: S310 - https(또는 시험용 로컬 http)만 check_inputs 가 허용
    except urllib.error.HTTPError as exc:
        hint = ""
        if exc.code in (401, 403, 404):
            hint = (" GITHUB_TOKEN 이 이 저장소의 Contents 읽기 권한을 가진 토큰인지(만료 여부 포함), "
                    "GIT_REPO·GIT_REF(또는 SOURCE_SHA)가 맞는지 확인해 주세요.")
        raise FetchError(f"GitHub 에서 압축본을 받지 못했습니다: HTTP {exc.code} {_shown(exc.geturl() or url)}.{hint}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise FetchError(f"GitHub 에 연결하지 못했습니다: {type(reason).__name__}") from None


def extract(stream, out: Path) -> dict:
    """압축본 스트림에서 KEEP 아래 보통 파일만 out 에 쓴다. {"files": 개수, "bytes": 합계, "sha": 커밋 또는 None}."""
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FetchError(f"꺼낼 폴더가 비어 있지 않습니다: {out}")
    files = total = 0
    top = None
    try:
        with tarfile.open(fileobj=stream, mode="r|gz") as tar:
            for member in tar:
                rel = _safe_rel(member.name)
                if top is None:
                    top = PurePosixPath(member.name).parts[0] if PurePosixPath(member.name).parts else None
                if rel is None or not wanted(rel):
                    continue
                if member.isdir():
                    continue
                if not member.isfile():
                    raise FetchError(f"실행에 필요한 경로에 링크·특수 파일이 있습니다: {rel}")
                total += member.size
                if total > MAX_TOTAL_BYTES:
                    raise FetchError("꺼낸 파일이 상한(200MB)을 넘었습니다.")
                dest = out.joinpath(*rel.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(member)
                if src is None:
                    raise FetchError(f"압축본에서 파일을 읽지 못했습니다: {rel}")
                with open(dest, "wb") as fh:
                    while True:
                        chunk = src.read(1 << 16)
                        if not chunk:
                            break
                        fh.write(chunk)
                os.chmod(dest, 0o644)
                files += 1
            sha = (tar.pax_headers or {}).get("comment")   # git archive(GitHub 압축본)가 전역 머리에 남기는 커밋
    except tarfile.TarError as exc:
        raise FetchError(f"압축본을 풀지 못했습니다: {type(exc).__name__}") from None
    if not sha and top and "-" in top:
        sha = top.rsplit("-", 1)[1]                     # 최상위 폴더 이름의 끝(짧은 커밋)
    missing = [p for p in REQUIRED if not out.joinpath(*p.split("/")).is_file()]
    if missing:
        raise FetchError("실행에 필요한 파일이 압축본에 없습니다: " + ", ".join(missing))
    return {"files": files, "bytes": total, "sha": sha if sha and re.fullmatch(r"[0-9a-f]{7,40}", sha) else None}


def main(argv: Optional[list] = None, environ: Optional[dict] = None) -> int:
    env = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(description="비공개 GitHub 저장소에서 실행에 필요한 파일만 꺼낸다(HF Space 빌드).")
    ap.add_argument("--out", required=True, help="꺼낼 폴더(비어 있어야 한다)")
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    args = ap.parse_args(argv)

    repo = (env.get("GIT_REPO") or "").strip()
    sha = (env.get("SOURCE_SHA") or "").strip().lower()
    ref = sha or (env.get("GIT_REF") or "").strip()
    api = (env.get("GITHUB_API") or DEFAULT_API).strip()
    try:
        if sha and not SHA_RE.match(sha):
            raise FetchError("SOURCE_SHA 는 40자리 커밋 해시여야 합니다.")
        check_inputs(repo, ref, api)
        token = read_token(args.token_file)
        with open_tarball(api, repo, ref, token) as stream:
            del token
            info = extract(stream, Path(args.out))
    except FetchError as exc:
        print(f"[fetch_source] {exc}", file=sys.stderr)
        return 1
    revision = f"{repo}@{ref}" if info["sha"] == ref else f"{repo}@{ref} {info['sha'] or '(커밋 알 수 없음)'}"
    Path(args.out, "REVISION").write_text(revision + "\n", encoding="utf-8")
    print(f"[fetch_source] {revision} — 파일 {info['files']}개, {info['bytes'] / 1e6:.1f}MB 를 꺼냈습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
