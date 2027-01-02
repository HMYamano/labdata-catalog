"""P10：共有用のサーバー（決定014）。デスクトップアプリの「共有」の画面から起動する。別のプロセスなので、窓を閉じても続く。

- HDDの読み取り、登録、フォルダ選択の機能を持たない（config/settings.py の SHARE）。
- HTTPSだけで、設定した1つのアドレスだけで待ち受け、許可した範囲の外からの接続は、話を始める前に切る。
- data/share/stop ができたら終わる。
"""

import ipaddress
import json
import os
import socket
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

MAX_CONNECTIONS = 64
MAX_PER_CLIENT = 16
SECONDS = 10  # 相手が黙ったときに待つ時間
MAX_HEADER, MAX_BODY = 64 * 1024, 1024 * 1024  # 共有では、一覧を受け取らない


def make_server(config: dict, context, application):
    """共有用のサーバー（cheroot）。prepare() で待ち受け、serve() で動かし、stop() で止める。"""
    from cheroot import errors, makefile, server, ssl, wsgi

    networks = [ipaddress.ip_network(n) for n in config["allow"]]
    clients, guard = Counter(), threading.Lock()

    class Adapter(ssl.Adapter):
        """接続を受けたときの確認とHTTPS。

        cherootに付いてくるものは、暗号化の手続きを受付の1本の処理で行うため、つないだまま黙る相手が
        1台いると、全員が待たされる。ここでは手続きを始めず、相手ごとの処理が最初に読むときに行わせる。
        """

        def __init__(self):
            self.context = context

        def bind(self, sock):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windowsで、ほかのプログラムに同じ番号を横取りさせない
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            return sock

        def wrap(self, sock):
            client = None
            try:
                client = sock.getpeername()[0]
                if not any(ipaddress.ip_address(client) in n for n in networks):
                    raise OSError("範囲の外")
                with guard:
                    if clients.total() >= MAX_CONNECTIONS or clients[client] >= MAX_PER_CLIENT:
                        raise OSError("多すぎる")
                secure = context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
            except (OSError, ValueError):
                sock.close()
                raise errors.FatalSSLAlert("断った") from None
            with guard:
                clients[client] += 1
            secure.client = client
            return secure, self.get_environ()

        def get_environ(self):
            return {"wsgi.url_scheme": "https", "HTTPS": "on"}

        def makefile(self, sock, mode="r", bufsize=-1):
            return makefile.MakeFile(sock, mode, bufsize)

    class Connection(server.HTTPConnection):
        def close(self):
            with guard:
                client, self.socket.client = getattr(self.socket, "client", None), None
                if client:
                    clients[client] -= 1
                    if not clients[client]:
                        del clients[client]
            super().close()

    class Headers(server.HeaderReader):
        """「_」を使った、別の見出しへのなりすましを防ぐ。cheroot 11.1.2 の同じ部品は、文字の種類を取り違えて動かない。"""

        def _allow_header(self, key_name):
            return b"_" not in key_name

    class Request(server.HTTPRequest):
        header_reader = Headers()

    Connection.RequestHandlerClass = Request

    class Server(wsgi.Server):
        ConnectionClass = Connection
        max_request_header_size, max_request_body_size = MAX_HEADER, MAX_BODY
        keep_alive_conn_limit = MAX_CONNECTIONS

        def error_log(self, msg="", level=20, traceback=False):
            pass  # 接続元や場所を、どこにも残さない

    # 受ける数と同じだけの処理を用意する。黙った相手がいくら並んでも、ほかの人の分が残る
    made = Server((config["address"], config["port"]), application, numthreads=MAX_CONNECTIONS, server_name=config["host"],
                  request_queue_size=32, timeout=SECONDS)
    made.ssl_adapter = Adapter()
    return made


def serve(folder: Path, report) -> int:
    config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    os.environ.update(LABDATA_SHARE="1", LABDATA_SHARE_HOST=config["host"], DJANGO_SETTINGS_MODULE="config.settings")
    import django

    django.setup()
    from catalog import backup, share
    from django.core.wsgi import get_wsgi_application

    found = share.problems(config)  # 画面を通さずに起動されても、条件を必ず確かめる
    if found:
        report(state="failed", error=" ".join(found))
        return 1
    try:
        server = make_server(config, share.server_context(), get_wsgi_application())
        server.prepare()
    except OSError:
        report(state="failed", error="そのアドレスと番号では始められません。アドレスがこのパソコンのものか、"
                                     "番号がほかで使われていないか確かめてください。")
        return 1
    working = threading.Thread(target=server.serve, daemon=True)
    working.start()
    backup.watch()
    report(state="running", url=f"https://{config['host']}:{config['port']}/", since=datetime.now().strftime("%Y-%m-%d %H:%M"))
    while working.is_alive() and not (folder / "stop").exists():  # サーバーが倒れたら「共有中」のまま残さない
        time.sleep(0.3)
    server.stop()
    for name in ("stop", "status.json"):
        (folder / name).unlink(missing_ok=True)
    return 0


def main() -> int:
    folder = Path(os.environ["LABDATA_DATA_DIR"]) / "share"
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    from filelock import lock, patiently

    def report(**status):
        partial = folder / "status.writing"
        partial.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
        patiently(lambda: os.replace(partial, folder / "status.json"))

    held = None
    for _ in range(20):  # 画面が「共有中か」を確かめている一瞬と、重なることがある
        held = lock(folder / "running.lock")
        if held:
            break
        time.sleep(0.1)
    if held is None:
        return 1
    try:
        return serve(folder, report)
    except Exception as error:
        report(state="failed", error=f"共有を始められませんでした（{type(error).__name__}）。")
        return 1
    finally:
        held.close()


if __name__ == "__main__":
    sys.exit(main())
