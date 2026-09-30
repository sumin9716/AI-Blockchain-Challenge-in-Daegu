import logging
import os
import socket
import sys
import warnings

import uvicorn

warnings.filterwarnings("ignore", module="urllib3")
logging.basicConfig(level=logging.INFO, format="%(message)s")


def _port_free(host: str, port: int) -> bool:
    """켜기 전에 포트를 한 번 잡아 본다 — 이미 쓰는 중이면 긴 추적 대신 한 줄로 알린다."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):   # 윈도우는 SO_REUSEADDR 이면 쓰는 중인 포트도 bind 가 성공해 검사가 무의미하다
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8700"))
    if not _port_free(host, port):
        print(f"포트 {port} 이 이미 사용 중입니다. PORT={port + 1} 로 다시 켜 주세요.")
        sys.exit(1)
    print(f"\n  대구 증명지갑 시연 서버 → http://{host}:{port}\n")
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning")
