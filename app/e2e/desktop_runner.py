"""試験用：デスクトップアプリのサーバーを、窓を出さずに動かす。フォルダ選択の窓は、決めたフォルダを返す形に差し替える。

標準入力が閉じたら終わる。本物の起動は app/desktop.py。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import desktop  # noqa: E402

desktop.prepare()

from catalog import accounts, local_scan, window  # noqa: E402

if len(sys.argv) > 2 and accounts.needs_setup():  # パスワードを渡さなければ、最初の設定の画面から始まる
    accounts.create_first_operator("ope", "担当者A", sys.argv[2])
local_scan.picker = lambda: sys.argv[1]
server, url = desktop.start_server()
print(window.ticket_url(url), flush=True)
sys.stdin.read()
server.shutdown()
