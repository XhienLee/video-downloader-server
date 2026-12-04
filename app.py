"""Start Stashd:  python app.py   (options: --host 0.0.0.0 --port 8000)
Reads settings from a .env file in this folder if present, then from real environment variables."""
import argparse
import os
from pathlib import Path


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()  # allow trailing comments
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))  # real env vars win


if __name__ == "__main__":
    load_env(Path(__file__).parent / ".env")  # must run before stashd is imported
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.getenv("STASHD_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("STASHD_PORT", "8000")))
    a = ap.parse_args()
    import uvicorn
    from stashd.main import app

    print(f"Stashd on http://{a.host}:{a.port}")
    uvicorn.run(app, host=a.host, port=a.port)  # single process on purpose
