"""Start a foreground, loopback-only drawing preview with its own local database."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import sys
from threading import Thread
import time
import webbrowser

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--edit", action="store_true", help="直接打开识图改图工作区")
    args = parser.parse_args()
    os.environ["QUBITATLAS_PREVIEW_COPY"] = "1"
    from app.v2.api import create_v2_app
    from app.v2.seed import seed_golden_cases

    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    db = data / "drawing-preview.sqlite3"
    fresh = not db.exists()
    app = create_v2_app("sqlite:///" + db.as_posix(), data_dir=data)
    if fresh:
        with app.state.sessions() as session:
            seed_golden_cases(session)
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 8788))
        except OSError:
            # Leave any existing workbench untouched.
            sock.bind(("127.0.0.1", 0))
        entry = "edit/rabi" if args.edit else "new"
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/ui/#drawings/{entry}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False))
        print("QubitAtlas 辅助绘图 · 本机预览数据库", db, flush=True)
        print("请在浏览器打开", url, flush=True)
        print("保持本窗口运行，按 Ctrl+C 退出。", flush=True)

        def open_when_ready():
            for _ in range(200):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(.05)

        if not args.no_browser:
            Thread(target=open_when_ready, daemon=True).start()
        try:
            server.run(sockets=[sock])
        finally:
            app.state.engine.dispose()


if __name__ == "__main__":
    main()
