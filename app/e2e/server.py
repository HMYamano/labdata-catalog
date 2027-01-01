"""試験用に、本物のサーバーを別のDBで動かす。DBは generated/<名前>/ に作り、終わったら消す。"""

import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from .edge import Edge

APP = Path(__file__).resolve().parent.parent
GENERATED = APP.parent / "generated"


class Server:
    def __init__(self, label: str):
        self.dir = GENERATED / f"_unittest-{os.getpid()}-{label}"
        self.dir.mkdir(parents=True)
        self.env = {**os.environ, "LABDATA_DATA_DIR": str(self.dir / "data"), "PYTHONUTF8": "1", "LABDATA_WEB_SCAN": "1"}
        (self.dir / "data").mkdir()
        self.manage("migrate", "-v0")
        out = self.manage("create_operator", "ope", "--display-name", "担当者A")
        self.temporary_password = re.search(r"仮パスワード: (\S+)", out)[1]
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.log = open(self.dir / "server.log", "w+", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(APP / "manage.py"), "runserver", f"127.0.0.1:{self.port}", "--noreload"],
            env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        Edge.wait_for(self._answers, "サーバーの起動")

    def _answers(self) -> bool:
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
            c.request("GET", "/login")
            return c.getresponse().status == 200
        except OSError:
            return False

    def manage(self, *args) -> str:
        r = subprocess.run([sys.executable, "-B", str(APP / "manage.py"), *args], env=self.env,
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            raise AssertionError(r.stderr[-1000:])
        return r.stdout

    def log_text(self) -> str:
        self.log.flush()
        return (self.dir / "server.log").read_text(encoding="utf-8")

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(15)
        self.log.close()
        if self.dir.parent == GENERATED and self.dir.name.startswith("_unittest-"):
            Edge.wait_for(self._removed, "一時フォルダの片付け", 15)

    def _removed(self) -> bool:
        """終了した直後は、ファイルがまだ使用中のことがある。消えるまで繰り返す。"""
        shutil.rmtree(self.dir, ignore_errors=True)
        return not self.dir.exists()
