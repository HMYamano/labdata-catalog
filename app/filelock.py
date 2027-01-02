"""二重の起動を防ぐための、ファイルの鍵。動いている間だけ有効で、異常終了しても残らない。"""

import os
import time
from pathlib import Path

TRIES = 20

if os.name == "nt":
    import msvcrt

    def _hold(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def _hold(f) -> None:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def lock(path: Path):
    """先に動いていれば None。返したものを閉じると、鍵も外れる。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        _hold(f)
    except OSError:
        f.close()
        return None
    return f


def patiently(action) -> None:
    """書いた直後のファイルは、ウイルス対策などが一瞬つかむことがある。少し待って、やり直す。"""
    for _ in range(TRIES):
        try:
            return action()
        except PermissionError:
            time.sleep(0.1)
    action()
