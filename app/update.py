"""Self-update: download app/ from GitHub into DATA/update/current; app.launch runs it on the next start.

The launcher and this module's state file belong to the image, so a broken release can always be rolled back.
"""

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile

import aiohttp

# Plain downloads of the public repo: the GitHub API allows only 60 anonymous calls per hour and address.
VERSION_URL = "https://raw.githubusercontent.com/vagabond111vn/TwitchDropAuto/main/app/version.json"
ZIP_URL = "https://codeload.github.com/vagabond111vn/TwitchDropAuto/zip/refs/heads/main"
MAX_TRIES = 3  # starts without reaching healthy() before a release is given up


class UpdateError(Exception):
    pass


def vparse(v):
    return tuple(int(x) for x in v.split("."))


def read_version(root):
    with open(os.path.join(root, "app", "version.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


VERSION = read_version(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _path(data, name):
    return os.path.join(data, "update", name)


def _state(data):
    try:
        with open(_path(data, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"version": None, "tries": 0}


def _save(data, version, tries):
    with open(_path(data, "state.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version, "tries": tries}, f)


def failed(data, version):
    st = _state(data)
    return st["version"] == version and st["tries"] >= MAX_TRIES


def pick_root(data, image):
    """Folder to start from: the downloaded release if it is newer than the image and not crashing."""
    cur = _path(data, "current")
    try:
        v = read_version(cur)
        if vparse(v) <= vparse(read_version(image)) or failed(data, v):
            return image
    except (OSError, ValueError, KeyError):
        return image
    st = _state(data)
    _save(data, v, st["tries"] + 1 if st["version"] == v else 1)
    return cur


def healthy(data, version=VERSION):
    """The running release survived its start: forget earlier crashes."""
    if _state(data)["version"] == version:
        _save(data, version, 0)


def _lines(raw):
    return raw.decode("utf-8").split()


def install(blob, data, image, running):
    """Unpack and smoke-test a GitHub zipball, then make it the current release. Returns its version."""
    new, cur = _path(data, "new"), _path(data, "current")
    shutil.rmtree(new, ignore_errors=True)
    os.makedirs(new)
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            files = {n.partition("/")[2]: n for n in z.namelist() if not n.endswith("/")}
            with open(os.path.join(image, "requirements.txt"), "rb") as f:
                if _lines(z.read(files["requirements.txt"])) != _lines(f.read()):
                    raise UpdateError("Bản mới cần thư viện khác, hãy chạy: docker compose up -d --build")
            for name, member in files.items():
                if not name.startswith("app/"):
                    continue
                if ".." in name.split("/") or "\\" in name:
                    raise UpdateError(f"Gói cập nhật có đường dẫn lạ: {name}")
                dst = os.path.join(new, *name.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(z.read(member))
        version = read_version(new)
        if vparse(version) <= vparse(running):
            raise UpdateError(f"Gói tải về là bản {version}, không mới hơn bản đang chạy")
        r = subprocess.run(
            [sys.executable, "-c", "import app.main"], cwd=new, capture_output=True, text=True, timeout=60
        )
        if r.returncode:
            raise UpdateError(f"Bản {version} không chạy được: {(r.stderr.strip().splitlines() or ['?'])[-1]}")
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise UpdateError(f"Gói cập nhật hỏng: {type(e).__name__}: {e}") from e
    shutil.rmtree(cur, ignore_errors=True)
    os.replace(new, cur)
    _save(data, version, 0)
    return version


async def _get(http, url):
    async with http.get(url, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status != 200:
            raise UpdateError(f"Không tải được bản mới, GitHub trả lỗi {r.status}")
        return await r.read()


async def check(http, data, image):
    """Install a newer release if there is one. Returns its version, or None when up to date."""
    latest = json.loads(await _get(http, VERSION_URL))["version"]
    if vparse(latest) <= vparse(VERSION):
        return None
    if failed(data, latest):
        raise UpdateError(f"Bản {latest} đã chạy lỗi nên được bỏ qua, đang chờ bản mới hơn")
    return await asyncio.to_thread(install, await _get(http, ZIP_URL), data, image, VERSION)
