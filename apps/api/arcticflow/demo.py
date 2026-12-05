import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from threading import Thread

import uvicorn
from fastapi.staticfiles import StaticFiles

from arcticflow.api.main import app
from arcticflow.db import engine
from arcticflow.monitoring.catalog import scenarios
from arcticflow.monitoring.seed import main as seed

ROOT = Path(__file__).resolve().parents[3]
app.mount("/", StaticFiles(directory=ROOT / "apps/web/dist", html=True), name="web")


def initialize_demo() -> None:
    if engine.dialect.name != "sqlite":
        raise RuntimeError("Запустите локальный режим через Запустить-ArcticFlow.command")
    scenarios.metadata.create_all(engine)
    seed(ROOT / "data/synthetic/catalog.json")


def open_when_ready(server: uvicorn.Server, url: str) -> None:
    for _ in range(150):
        if server.started:
            if sys.platform == "darwin":
                subprocess.run(["/usr/bin/open", url], check=False)
            else:
                webbrowser.open(url)
            return
        time.sleep(0.1)


def main() -> None:
    try:
        port = int(os.environ.get("ARCTICFLOW_PORT", "8080"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SystemExit("ARCTICFLOW_PORT должен быть целым числом от 1 до 65535") from None

    initialize_demo()
    host = "127.0.0.1"
    url = f"http://{host}:{port}/"
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
    print(f"ArcticFlow — {url}", flush=True)
    if os.environ.get("ARCTICFLOW_NO_BROWSER") != "1":
        Thread(target=open_when_ready, args=(server, url), daemon=True).start()
    server.run()
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
