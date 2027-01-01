"""試験用：とても長い場所にファイルを作り、消す。Windowsは印（\\\\?\\）を付け、ほかは1段ずつ開いて作る。"""

import os
import shutil
from pathlib import Path


def long(path) -> str:
    return "\\\\?\\" + str(path) if os.name == "nt" else str(path)


def write(root: Path, rel: str, data: bytes = b"abc", mtime_ns: int | None = None) -> None:
    times = None if mtime_ns is None else (mtime_ns, mtime_ns)
    if os.name == "nt":
        p = long(root) + "\\" + rel.replace("/", "\\")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        if times:
            os.utime(p, ns=times)
        return
    os.makedirs(root, exist_ok=True)
    *folders, name = rel.split("/")
    at = os.open(root, os.O_RDONLY)
    try:
        for folder in folders:
            try:
                os.mkdir(folder, dir_fd=at)
            except FileExistsError:
                pass
            inner = os.open(folder, os.O_RDONLY, dir_fd=at)
            os.close(at)
            at = inner
        f = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600, dir_fd=at)
        os.write(f, data)
        os.close(f)
        if times:
            os.utime(name, ns=times, dir_fd=at)
    finally:
        os.close(at)


def remove(root: Path, ignore_errors: bool = False) -> None:
    shutil.rmtree(long(root), ignore_errors=ignore_errors)
