"""二重の起動を防ぐための、ファイルの鍵。動いている間だけ有効で、異常終了しても残らない。"""

import msvcrt
from pathlib import Path


def lock(path: Path):
    """先に動いていれば None。返したものを閉じると、鍵も外れる。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    return f
