import logging
import os
import warnings

import uvicorn

warnings.filterwarnings("ignore", module="urllib3")
logging.basicConfig(level=logging.INFO, format="%(message)s")

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8700"))
    print(f"\n  대구 증명지갑 시연 서버 → http://{host}:{port}\n")
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning")
