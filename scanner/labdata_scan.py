"""小型スキャナー（仕様書第3節、決定012）。HDDの中のファイルの一覧を作り、自分のPCに保存する。

- 読むのは、場所（選んだフォルダから数えたもの）、サイズ、更新日時だけ。ファイルの中身は開かない。
- HDDには何も書き込まない。通信もしない。Python付属の部品だけを使う。
- Edgeでは読めない、長いパスのフォルダも読める。

起動：リポジトリの最上位の scanner.cmd をダブルクリックする。
画面を使わない場合：uv run --locked python scanner/labdata_scan.py <フォルダ> [--out 保存先]
"""

import argparse
import json
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, ttk
except ImportError:  # 画面の部品がない環境では、コマンドだけを使う
    tk = None

DEFAULT_OUT = Path.home() / "labdata-lists"  # 同期されることが多い「ドキュメント」は避ける
PROBE_SECONDS = 0.5
# OSの管理ファイル（仕様書第3節）。app/catalog/static/catalog/scan-core.js と同じ
EXCLUDED = {"system volume information", "$recycle.bin", "recycler", "thumbs.db", "ehthumbs.db", "desktop.ini",
            ".ds_store", ".spotlight-v100", ".trashes", ".fseventsd", ".temporaryitems", ".documentrevisions-v100"}


class ScanError(Exception):
    """続けられない理由。文は利用者に見せる。"""


class Stopped(Exception):
    """利用者が中止した。"""


@dataclass
class Result:
    created: int  # 読み始めた日時（ミリ秒）
    files: list = field(default_factory=list)  # (場所, サイズ, 更新日時ミリ秒)
    unreadable: list = field(default_factory=list)  # (場所, folder か file, 理由)
    folders: int = 0
    bytes: int = 0
    excluded: int = 0
    links: int = 0


def _long(path) -> str:
    """260文字を超えるパスを読めるように、Windowsの決まりの印を先頭に付ける。"""
    s = os.path.abspath(path)
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    return "\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s


def _reason(e: OSError) -> str:
    if isinstance(e, PermissionError):
        return "NotAllowedError"
    return "NotFoundError" if isinstance(e, FileNotFoundError) else "NotReadableError"


def _ms(ns: int) -> int:
    """小数点以下を捨てる（ブラウザでの読み取りと同じ）。"""
    return ns // 1_000_000 if ns >= 0 else -(-ns // 1_000_000)


def _bad_name(name: str) -> bool:
    return any(c < " " or "\ud800" <= c <= "\udfff" for c in name)


def scan(folder, on_progress=lambda r: None, should_stop=lambda: False) -> Result:
    root = _long(folder)
    r = Result(created=int(time.time() * 1000))
    probed = float("-inf")

    def check_root() -> None:
        try:
            os.scandir(root).close()
        except OSError:
            raise ScanError("選んだフォルダを読めません。HDDの接続を確かめて、もう一度読み取ってください。"
                            "一覧は保存していません。") from None

    def failed(rel: str, kind: str, reason: str) -> None:
        nonlocal probed
        r.unreadable.append((rel, kind, reason))
        if time.monotonic() - probed >= PROBE_SECONDS:
            check_root()
            probed = time.monotonic()

    check_root()
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            with os.scandir(os.path.join(root, rel.replace("/", os.sep)) if rel else root) as entries:
                for entry in entries:
                    if should_stop():
                        raise Stopped
                    if entry.name.lower() in EXCLUDED:
                        r.excluded += 1
                        continue
                    path = f"{rel}/{entry.name}" if rel else entry.name
                    if entry.is_symlink() or entry.is_junction():  # リンクの先はたどらない
                        r.links += 1
                        continue
                    is_folder = entry.is_dir(follow_symlinks=False)
                    if _bad_name(entry.name):  # 文字として正しくない名前は、登録できない
                        shown = "".join("\ufffd" if _bad_name(c) else c for c in path)
                        failed(shown, "folder" if is_folder else "file", "InvalidName")
                        continue
                    if is_folder:
                        r.folders += 1
                        stack.append(path)
                    else:
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError as e:
                            failed(path, "file", _reason(e))
                            continue
                        r.files.append((path, st.st_size, _ms(st.st_mtime_ns)))
                        r.bytes += st.st_size
                    on_progress(r)
        except OSError as e:
            failed(rel, "folder", _reason(e))
    if r.unreadable:
        check_root()
    return r


def check_output(folder, out) -> None:
    """保存先が、読み取るフォルダの中でないことを確かめる。原本に書き込まないため。"""
    source, target = (os.path.normcase(os.path.realpath(p)) for p in (folder, out))
    if target == source or target.startswith(source.rstrip(os.sep) + os.sep):
        raise ScanError("保存先が、読み取るフォルダの中にあります。HDDに書き込まないよう、保存していません。")


def lines(r: Result, name: str):
    """一覧の中身。1行に1件。最後の行の件数で、途中で切れていないかを確かめられる。"""
    def text(row) -> str:
        return json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"

    yield text({"format": "labdata-list", "version": 1, "created": r.created, "name": name})
    for f in r.files:
        yield text(f)
    for path, kind, error in r.unreadable:
        yield text({"path": path, "kind": kind, "error": error})
    yield text({"end": True, "files": len(r.files), "folders": r.folders, "bytes": r.bytes, "excluded": r.excluded,
                "links": r.links, "unreadable": len(r.unreadable)})


def save(r: Result, folder, out=DEFAULT_OUT) -> Path:
    """一覧を保存する。1行に1件で、メモ帳でも中を確かめられる。絶対パスは書かない。"""
    check_output(folder, out)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(r.created / 1000))
    path, n = out / f"HDD一覧-{stamp}.jsonl", 1
    while path.exists():
        n += 1
        path = out / f"HDD一覧-{stamp}-{n}.jsonl"
    partial = path.with_suffix(".writing")
    try:
        with open(partial, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(lines(r, Path(folder).name))
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    return path


class App(tk.Tk if tk else object):
    """フォルダを1回選ぶと、読み取りから保存まで進む画面。"""

    def __init__(self, out=DEFAULT_OUT, ask=None):
        super().__init__()
        self.out, self.saved, self.stop = Path(out), None, threading.Event()
        self.ask = ask or (lambda: filedialog.askdirectory(parent=self, mustexist=True, title="読み取るHDDかフォルダを選ぶ"))
        self.news = queue.Queue()
        self.title("HDD一覧スキャナー")
        scale = self.winfo_fpixels("1i") / 96  # Windowsの拡大表示の倍率
        self.minsize(int(760 * scale), int(480 * scale))
        ttk.Style(self).configure(".", font=("Yu Gothic UI", 11))
        box = ttk.Frame(self, padding=20)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="HDDのファイル一覧を作ります", font=("Yu Gothic UI", 15, "bold")).pack(anchor="w")
        ttk.Label(box, text="読み取るだけです。HDDには何も書き込みません。通信もしません。").pack(anchor="w", pady=(4, 14))
        row = ttk.Frame(box)
        row.pack(anchor="w")
        self.start = ttk.Button(row, text="HDDかフォルダを選ぶ", command=self.choose)
        self.start.pack(side="left")
        self.cancel = ttk.Button(row, text="中止", command=self.stop.set, state="disabled")
        self.cancel.pack(side="left", padx=8)
        self.message = tk.StringVar(self, "1. HDDをこのパソコンにつなぎます。\n"
                                          "2. 上のボタンを押して、HDD（またはその中のフォルダ）を選びます。")
        ttk.Label(box, textvariable=self.message, wraplength=int(710 * scale), justify="left").pack(anchor="w", pady=14)
        self.path = tk.StringVar(self)
        self.path_box = ttk.Entry(box, textvariable=self.path, state="readonly", width=80)
        self.copy = ttk.Button(box, text="一覧の場所をコピー", command=self.copy_path)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def choose(self) -> None:
        folder = self.ask()
        if not folder:
            return
        self.saved = None
        self.stop.clear()
        self.path_box.pack_forget()
        self.copy.pack_forget()
        self.start["state"], self.cancel["state"] = "disabled", "normal"
        self.message.set("読み取っています。")
        threading.Thread(target=self.work, args=(folder,), daemon=True).start()
        self.after(50, self.watch)

    def work(self, folder) -> None:
        last = 0.0

        def progress(r):
            nonlocal last
            if time.monotonic() - last > 0.25:
                last = time.monotonic()
                self.news.put(("progress", f"読み取っています：ファイル {len(r.files):,}件、フォルダ {r.folders:,}個"))

        try:
            check_output(folder, self.out)
            r = scan(folder, progress, self.stop.is_set)
            self.news.put(("done", r, save(r, folder, self.out)))
        except Stopped:
            self.news.put(("failed", "中止しました。一覧は保存していません。"))
        except ScanError as e:
            self.news.put(("failed", str(e)))
        except Exception as e:  # 画面を「読み取り中」のまま止めない
            self.news.put(("failed", f"思わぬエラーで止まりました（{type(e).__name__}）。一覧は保存していません。"))

    def watch(self) -> None:
        while not self.news.empty():
            kind, *rest = self.news.get()
            if kind == "progress":
                self.message.set(rest[0])
                continue
            self.start["state"], self.cancel["state"] = "normal", "disabled"
            if kind == "failed":
                self.message.set(rest[0])
                return
            r, self.saved = rest
            self.message.set(
                f"一覧を保存しました：ファイル {len(r.files):,}件、読めなかった場所 {len(r.unreadable):,}か所。\n\n"
                "次にすること\n1. HDDは、Windowsの「取り外し」をしてから外せます。\n"
                "2. アプリの「フォルダの一覧を登録」で、下の一覧ファイルを選びます。")
            self.path.set(str(self.saved))
            self.path_box.pack(anchor="w")
            self.copy.pack(anchor="w", pady=8)
            return
        self.after(50, self.watch)

    def copy_path(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(str(self.saved))
        self.copy["text"] = "コピーしました"
        self.after(1500, lambda: self.copy.configure(text="一覧の場所をコピー"))

    def close(self) -> None:
        self.stop.set()
        self.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="HDDのファイル一覧を作る")
    parser.add_argument("folder", nargs="?", help="読み取るフォルダ。省略すると画面を開く")
    parser.add_argument("--out", default=DEFAULT_OUT, help="保存先のフォルダ")
    args = parser.parse_args()
    if args.folder is None:
        if os.name == "nt":  # 高解像度の画面で、文字がぼやけないようにする
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        App(args.out).mainloop()
        return 0
    try:
        check_output(args.folder, args.out)
        r = scan(args.folder)
        path = save(r, args.folder, args.out)
    except ScanError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"ファイル {len(r.files):,}件、読めなかった場所 {len(r.unreadable):,}か所\n保存しました: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
