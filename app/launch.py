"""Container entry point: start the newest usable release (see app.update)."""

import os
import sys

from .update import pick_root

if __name__ == "__main__":
    image = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.environ["DROPQUEUE_IMAGE"] = image
    root = pick_root(os.getenv("DATA_DIR", "/app/data"), image)
    os.chdir(root)
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "6210", "--no-access-log"]
    os.execv(sys.executable, cmd)
