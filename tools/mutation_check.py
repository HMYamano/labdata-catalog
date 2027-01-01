"""試験が誤りを見つけられるかを確かめる。app のコピーをわざと壊し、試験が失敗することを見る。

コピーは generated/mutants-<番号>/ に作り、消さずに残す（gitの管理外）。
実行（リポジトリの最上位で）: uv run --locked python -B tools/mutation_check.py
"""

import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AT_ONCE = max(2, min(8, (os.cpu_count() or 4) // 2))  # パソコンの半分までを使う


def server(*names) -> list:
    """そのきまりを受け持つ試験だけを動かす。"""
    return ["app/manage.py", "test", *(f"catalog.tests.{n}" for n in names)]


def edge(name: str, file: str = "test_edge.py") -> list:
    return ["-m", "unittest", "discover", "-s", "app", "-p", file, "-t", "app", "-k", name]


MUTANTS = [  # (何を壊すか, catalogの中のファイル, 元, 壊した後, 試験)
    ("登録準備中のHDDを全員に見せる", "access.py", "Hdd.objects.filter(~Q(status=Hdd.PREPARING) | Q(owner=user))",
     "Hdd.objects.all()", server("test_p3_hdd", "test_v1_custody")),
    ("公開設定を見ない", "access.py", "Q(visibility=Scope.EVERYONE) | Q(hdd__owner=user if user.is_authenticated else None),", "",
     server("test_v1_search", "test_v1_export")),
    ("Web版でも代理登録できる", "access.py", "(settings.DESKTOP and user.is_operator)", "user.is_operator", server("test_v1_custody")),
    ("フォルダで見るとき、公開設定を見ない", "browse.py", "access.visible_scopes(user).filter(hdd=hdd)",
     "hdd.scopes.filter(current_scan__isnull=False)", server("test_browse")),
    ("操作の記録を、そのときの画面の言語で残す", "words.py", 'with override("ja"):', "if True:", server("test_language")),
    ("運用担当者だけの画面を全員に見せる", "access.py", "user.is_active and user.is_operator):", "user.is_active):",
     server("test_v1_export", "test_p2_auth")),
    ("一致率ちょうど50%を止める", "ingest.py", "same_size * 2 >= known", "same_size * 2 > known", server("test_p8_rescan")),
    ("取り消した読み取りも確定できる", "ingest.py",
     "scan.state != Scan.READY or scope.current_scan_id != scan.base_scan_id", "False", server("test_p5_ingest", "test_p8_rescan")),
    ("届いた件数を確かめない", "ingest.py", "or sum(c for _, c in got) != total", "", server("test_p5_ingest")),
    ("バックアップをいつもの結果に混ぜる", "search.py", "[k for k in by_scan if k not in set(backups)]", "list(by_scan)",
     server("test_v1_search")),
    ("復元のとき、今のDBを書き換える", "migrations/0003_v1.py", ".using(schema_editor.connection.alias)", "", server("test_v1_backup")),
    ("保存ファイルを目録と比べない", "catalogfile.py",
     'manifest.get("files") != seen or manifest.get("counts") != counts or manifest.get("created") != head.get("created")', "False",
     server("test_v1_backup")),
    ("復号の失敗を見過ごす", "backup.py", "        if self.error:\n            raise BadCatalog", "        if False:\n            raise BadCatalog",
     server("test_v1_backup")),
    ("パスワードを保存ファイルに入れる", "catalogfile.py", '{"password", "last_login"}', '{"last_login"}', server("test_v1_backup")),
    ("数式に見える名前をそのまま書き出す", "export.py", "isinstance(value, str) and value.startswith(FORMULA)", "False",
     server("test_v1_export")),
    ("デスクトップの窓の目印を確かめない", "window.py",
     'settings.DESKTOP_KEY and constant_time_compare(request.COOKIES.get(COOKIE, ""), settings.DESKTOP_KEY)', "True",
     server("test_p10_share")),
    ("証明書を確かめずに共有を始める", "share.py", "    return [problem] if problem else []", "    return []", server("test_p10_share")),
    ("許可した範囲の外からもつなげる", "../share_server.py", "if not any(ipaddress.ip_address(client) in n for n in networks):", "if False:",
     edge("*ServerLimitTest*", "test_edge_share.py")),
    ("黙った相手が、ほかの人を待たせる", "../share_server.py", "do_handshake_on_connect=False", "do_handshake_on_connect=True",
     edge("*ServerLimitTest*", "test_edge_share.py")),
    ("1台がつなげる数を制限しない", "../share_server.py", " or clients[client] >= MAX_PER_CLIENT", "",
     edge("*ServerLimitTest*", "test_edge_share.py")),
    ("ファイル名をHTMLとして表示する", "static/catalog/common.js", "e.textContent = text", "e.innerHTML = text", edge("*never_interpreted*")),
    ("確認の前に一覧を送る", "static/catalog/scan.js", "    confirm(root.name);", "    confirm(root.name); sendAll();", edge("*test_P6*")),
]


def copy(name: str) -> Path:
    folder = ROOT / "generated" / f"mutants-{os.getpid()}" / name
    shutil.copytree(ROOT / "app", folder / "app")
    shutil.copytree(ROOT / "scanner", folder / "scanner")
    return folder


def test(folder: Path, command: list) -> tuple:
    """(試験が動いて、すべて成功したか, 失敗した試験)"""
    r = subprocess.run([sys.executable, "-B", *command], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env={**os.environ, "PYTHONUTF8": "1"}, timeout=240)
    with open(folder / "log.txt", "a", encoding="utf-8") as f:
        f.write(" ".join(command) + "\n" + r.stderr + "\n")
    failed = re.findall(r"^(?:FAIL|ERROR): (\w+)", r.stderr, re.M)
    return r.returncode == 0 and re.search(r"Ran [1-9]", r.stderr) is not None, [f for f in failed if f.startswith("test_")]


def run(item) -> tuple:
    i, (label, file, old, new, command) = item
    folder = copy(str(i))
    path = folder / "app" / "catalog" / file
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        return label, False, "壊す場所が見つからない"
    path.write_text(text.replace(old, new), encoding="utf-8")
    _, failed = test(folder, command)
    return label, bool(failed), ", ".join(failed[:2])


if __name__ == "__main__":
    with ThreadPoolExecutor(AT_ONCE) as pool:
        # 壊す前は、すべて成功すること。初めから失敗する試験では、見つけたことにならない
        base, commands = copy("base"), [list(c) for c in sorted({tuple(m[4]) for m in MUTANTS})]
        before = list(pool.map(lambda c: test(base, c), commands))
        if not all(ok for ok, _ in before):
            print("壊す前から失敗している:", ", ".join(sorted({f for _, failed in before for f in failed})) or "試験が動いていない")
            sys.exit(2)
        results = list(pool.map(run, enumerate(MUTANTS)))
    for label, found, detail in results:
        print(f"{'見つけた' if found else '見逃した'}: {label}（{detail}）")
    sys.exit(0 if all(found for _, found, _ in results) else 1)
