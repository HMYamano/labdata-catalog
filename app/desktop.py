"""デスクトップアプリ（決定013）。labdata.cmd から起動する。

このPCの中だけで使えるサーバーを動かし、Edgeの「アプリ用の窓」で開く。窓を閉じると、このサーバーも終わる。
Macでは、EdgeかGoogle Chromeの窓で開く。窓を閉じてもブラウザが終わらないため、小さな窓の「終了」で終わる（決定022）。
ほかの人への共有は、別のプロセス（share_server.py）が受け持ち、窓を閉じても続く（決定014）。
HDDの読み取りは、この中でだけ使える。DBは、いつもの data/ を使う。
"""

import ctypes
import os
import queue
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

from filelock import lock

ROOT = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"


def _japanese() -> bool:
    """パソコンの表示の言語が日本語か。"""
    if os.name == "nt":
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x11
    if MAC:
        r = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True)
        return r.returncode != 0 or r.stdout.split("(", 1)[-1].strip().strip('"').startswith("ja")
    return True


JAPANESE = _japanese()


def say(ja: str, en: str) -> str:
    """画面（Django）の外で出す知らせ。画面の言語とは別に、パソコンの言語に合わせる（決定021）。"""
    return ja if JAPANESE else en


TITLE = say("ラボのデータ管理システム", "Lab Data Catalog")
CLOSE_SECONDS = 1.5  # Edgeがいない状態がこれだけ続いたら、窓が閉じたとみなす
EDGE = [Path(os.environ.get(v, "C:/none")) / "Microsoft/Edge/Application/msedge.exe"
        for v in ("ProgramFiles(x86)", "ProgramFiles")]
if MAC:
    EDGE = [place / f"{name}.app/Contents/MacOS/{name}" for name in ("Microsoft Edge", "Google Chrome")
            for place in (Path("/Applications"), Path.home() / "Applications")]


def prepare() -> None:
    """Djangoを、デスクトップアプリの設定で使えるようにし、DBを最新の形にする。"""
    os.environ["LABDATA_DESKTOP"] = "1"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")  # 手作業の確認では、記録係を足した設定を使う
    if sys.stdout is None or sys.stderr is None:  # 黒い画面なしで起動したとき
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    import django

    django.setup()
    update_database()


def update_database() -> Path | None:
    """DBの形を変える前に、今のDBをそのまま残す。残した場所を返す。"""
    from catalog import share
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    kept = None
    source = Path(settings.DATABASES["default"]["NAME"])
    if source.exists() and source.stat().st_size:
        executor = MigrationExecutor(connection)
        if not executor.migration_plan(executor.loader.graph.leaf_nodes()):
            return None
        if not share.stop():
            raise RuntimeError("共有を止められない")
        import sqlite3

        kept = source.parent / "before-update" / time.strftime("labdata-%Y%m%d-%H%M%S.sqlite3")
        kept.parent.mkdir(exist_ok=True)
        old, new = sqlite3.connect(source), sqlite3.connect(kept)
        try:
            old.backup(new)
        finally:
            old.close()
            new.close()
    call_command("migrate", verbosity=0)
    return kept


def start_server():
    """空いている番号で、このPCの中だけに開く。"""
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
    from django.core.wsgi import get_wsgi_application

    class Server(ThreadedWSGIServer):
        def server_bind(self):
            """もとの処理は、自分の番号の名前をネットワークに問い合わせる。要らないので行わない。"""
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]
            self.setup_environ()

    server = Server(("127.0.0.1", 0), WSGIRequestHandler)
    server.daemon_threads = True
    server.set_app(get_wsgi_application())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class Picker:
    """フォルダを選ぶ窓。窓は主スレッドでしか開けないため、サーバーからの頼みをここで受け渡す。"""

    def __init__(self, root, ask):
        self.root, self.ask, self.requests = root, ask, queue.Queue()
        self.watch()

    def __call__(self):
        answer = queue.Queue()
        self.requests.put(answer)
        return answer.get()

    def watch(self) -> None:
        while not self.requests.empty():
            answer = self.requests.get()
            try:
                answer.put(self.ask() or None)
            except Exception:
                answer.put(None)
        self.root.after(50, self.watch)


def open_window(edge: Path, url: str, profile: Path) -> subprocess.Popen:
    """Edgeの、住所欄やタブのない窓。普段のEdgeとは設定を分ける。"""
    # インストーラーから開いたときの目印が残っていると、Edgeは自分を起動し直す
    env = {k: v for k, v in os.environ.items() if k.upper() != "__COMPAT_LAYER"}
    return subprocess.Popen([
        str(edge), f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--disable-sync",
        "--disable-extensions", "--disable-background-mode", "--disable-background-networking", "--disable-component-update",
        # Macでは、ブラウザが周りの機器（テレビなど）を探すと、このアプリへの許可を求める窓が出る。使わないので止める
        *(["--disable-features=MediaRouter,DialMediaRouteProvider"] if MAC else []),
        "--window-size=1280,900"], env=env)


def close_watcher(process, profile: Path):
    """窓が閉じたかを答える関数を返す。

    最初のプロセスが終わっても、起動し直したEdgeや、前から開いているEdgeが窓を受け持つことがある。
    Edgeは、動いている間だけ profile に lockfile を置くので、それも見る。
    """
    gone = None

    def closed() -> bool:
        nonlocal gone
        if process.poll() is None or (profile / "lockfile").exists():
            gone = None
            return False
        if gone is None:
            gone = time.monotonic()
        return time.monotonic() - gone >= CLOSE_SECONDS

    return closed


class Browser:
    """Macで、窓を開き、終わるときに閉じる。動いているブラウザがあれば、それが新しい窓を受け持つ。"""

    def __init__(self, start):
        self.start, self.process, self.extra = start, None, None

    def open(self) -> None:
        if self.process is None or self.process.poll() is not None:
            self.process = self.start()
        else:
            self.extra = self.start()  # 動いているブラウザに頼むと、すぐ終わる

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()


class Panel:
    """Macで出す小さな窓。アプリが動いていることを示し、画面の開き直しと終了を行う。"""

    def __init__(self, root, reopen, leave):
        from tkinter import ttk

        self.root = root
        root.title(TITLE)
        root.resizable(False, False)
        box = ttk.Frame(root, padding=20)
        box.pack()
        ttk.Label(box, text=say("アプリが動いています。画面を閉じても、ここから開き直せます。",
                                "The app is running. If you close its window, you can open it again here.")).pack(anchor="w", pady=(0, 14))
        self.again = ttk.Button(box, text=say("画面を開く", "Open the window"), command=reopen)
        self.end = ttk.Button(box, text=say("終了", "Quit"), command=leave)
        self.again.pack(side="left")
        self.end.pack(side="left", padx=8)
        root.protocol("WM_DELETE_WINDOW", leave)
        if MAC:  # メニューの「終了」と、Dockのアイコンを押したとき
            root.createcommand("::tk::mac::Quit", leave)
            root.createcommand("::tk::mac::ReopenApplication", self.show)

    def show(self) -> None:
        """小さな窓を出す。いつも手前には置かない（ブラウザの画面を隠さないため）。"""
        self.root.attributes("-topmost", False)
        self.root.deiconify()
        self.root.lift()


def main() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox

    if os.name == "nt":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    else:
        os.umask(0o077)  # データを、このパソコンのほかの利用者に読ませない
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # 知らせやフォルダ選択の窓が、ほかの窓の後ろに隠れないようにする
    held = None
    try:
        edge = next((p for p in EDGE if p.exists()), None)
        if edge is None:
            messagebox.showerror(TITLE, say("Google ChromeかMicrosoft Edgeを入れてください。", "Install Google Chrome or Microsoft Edge.") if MAC
                                 else say("Microsoft Edgeが見つかりません。", "Microsoft Edge was not found."))
            return 1
        data = Path(os.environ.get("LABDATA_DATA_DIR") or ROOT / "data")
        held = lock(data / "desktop.lock")
        if held is None:
            messagebox.showinfo(TITLE, say("もう開いています。開いている窓を使ってください。", "The app is already open. Use the open window."))
            return 0
        prepare()
        from catalog import backup, local_scan
        from catalog.window import ticket_url

        backup.watch()

        def ask():
            if MAC:  # ブラウザの後ろに隠れないように、前に出す
                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
                root.after(1000, lambda: root.attributes("-topmost", False))
            return filedialog.askdirectory(parent=root, mustexist=True, title=say("読み取るHDDかフォルダを選ぶ", "Choose the HDD or folder to read"))

        local_scan.picker = Picker(root, ask)
        server, url = start_server()
        if MAC:
            browser = Browser(lambda: open_window(edge, ticket_url(url), data / "edge"))
            Panel(root, browser.open, root.quit).show()
            browser.open()
            root.mainloop()
            browser.close()
            server.shutdown()
            return 0
        closed = close_watcher(open_window(edge, ticket_url(url), data / "edge"), data / "edge")

        def watch():
            if closed():
                root.quit()
            else:
                root.after(300, watch)

        watch()
        root.mainloop()
        server.shutdown()
        return 0
    except Exception as error:
        # 中身にはファイル名が入ることがあるため、種類だけを出す
        messagebox.showerror(TITLE, say("起動できませんでした（{}）。", "Could not start ({}).").format(type(error).__name__))
        return 1
    finally:
        if held:
            held.close()
        root.destroy()


if __name__ == "__main__":
    sys.exit(main())
