"""Start ImageForge Studio:  python backend/run.py   (or scripts\\start.bat)"""
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402

from app import config  # noqa: E402


def open_browser() -> None:
    time.sleep(1.5)
    webbrowser.open(f"http://{config.HOST}:{config.PORT}")


if __name__ == "__main__":
    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_level="info")
