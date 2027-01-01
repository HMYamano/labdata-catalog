"""導入一式を作る（仕様書第12節のv1.0）。Python本体、承認済みの部品、アプリ、手順書、ライセンスを1つのフォルダにまとめる。

    uv run --locked python -B tools/make_kit.py

- できるものは generated/kit/labdata-<版>/ 。このフォルダごとUSBメモリなどで運ぶ。導入先では、ネット接続もuvも要らない。
- Python本体は、いま動いているPython（uvが取得した配布版）のフォルダから写す。読むだけで、変えない。
- 終わりに、できた一式のPythonだけで、部品の読み込みとDBの作成ができるかを確かめる。
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERATED = ROOT / "generated"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "e2e")
SKIP_PYTHON = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", "test", "idlelib", "ensurepip", "turtledemo", "include", "libs",
                                     "Scripts")
START = """@echo off
rem データは、アプリとは別の場所に置く。アプリのフォルダを入れ替えても消えない
if not defined LABDATA_DATA_DIR set "LABDATA_DATA_DIR=%LOCALAPPDATA%\\labdata"
start "" "%~dp0python\\pythonw.exe" -B "%~dp0app\\desktop.py"
"""
CHECK = """
import ssl, sqlite3, tkinter, sys
sys.path.insert(0, "app")
import desktop
desktop.prepare()
from catalog import VERSION, local_scan
from django.conf import settings
assert settings.DESKTOP and (settings.DATA_DIR / "labdata.sqlite3").exists()
import http.client
from catalog import window
server, url = desktop.start_server()
def get(path, **headers):
    c = http.client.HTTPConnection(url.split("/")[2], timeout=20)
    c.request("GET", path, headers=headers)
    return c.getresponse()
cookie = get(window.ticket_url(url)[len(url):]).getheader("Set-Cookie").split(";")[0]
assert get("/").status == 403
page = get("/setup", Cookie=cookie)
assert page.status == 200 and "最初の設定" in page.read().decode()
assert get("/static/catalog/style.css", Cookie=cookie).status == 200
page = get("/setup", **{"Cookie": cookie, "Accept-Language": "en-US"})  # 訳も入っているか
assert "First-time setup" in page.read().decode()
server.shutdown()
import io
import share_server
from cheroot import wsgi
from catalog import backup
secret, public = backup.new_key()
locked, opened = io.BytesIO(), io.BytesIO()
backup.encrypt(io.BytesIO(b"abc"), locked, [public])
backup.decrypt(io.BytesIO(locked.getvalue()), opened, secret)
assert opened.getvalue() == b"abc"
print("ok", VERSION)
"""


def app_version() -> str:
    text = (ROOT / "app" / "catalog" / "__init__.py").read_text(encoding="utf-8")
    return text.split('"')[1]


def packages() -> list:
    """uv.lock に書かれた部品。承認していない部品は、ここに出ないので入らない。"""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    skip = {"labdata"} if os.name == "nt" else {"labdata", "tzdata"}  # 時差の一覧は、Windows以外ではOSにある
    return sorted((p["name"], p["version"]) for p in lock["package"] if p["name"] not in skip)


def copy_packages(target: Path, site: Path, licenses: Path) -> list:
    rows = []
    for name, version in packages():
        info = next(p for p in site.iterdir() if p.name.lower().replace("_", "-") == f"{name}-{version}.dist-info")
        for top in sorted({line.split("/")[0].split(",")[0] for line in (info / "RECORD").read_text(encoding="utf-8").splitlines()}):
            if top in ("..", "") or not (site / top).exists():
                continue
            if (site / top).is_dir():
                shutil.copytree(site / top, target / top, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
            else:
                shutil.copy2(site / top, target / top)
        place = licenses / f"{name}-{version}"
        if (info / "licenses").exists():
            shutil.copytree(info / "licenses", place)
        else:  # 古い形の部品は、すぐ下に置いてある
            place.mkdir()
            for p in info.glob("LICENSE*"):
                shutil.copy2(p, place / p.name)
        if not any(place.rglob("LICENSE*")):
            raise SystemExit(f"{name} のライセンスの文書が見つかりません。")
        meta = (info / "METADATA").read_text(encoding="utf-8").splitlines()
        found = next((x.split(": ", 1)[1].removeprefix("License :: OSI Approved :: ") for x in meta
                      if x.startswith(("License-Expression: ", "License: ", "Classifier: License :: OSI"))), "同梱の文書を参照")
        rows.append((name, version, found))
    return rows


def make(python: Path, site: Path, out: Path) -> Path:
    """一式を out/labdata-<版>/ に作る。同じ名前があれば、上書きせずに止まる。"""
    kit = out / f"labdata-{app_version()}"
    if kit.exists():
        raise SystemExit(f"{kit} がもうあります。名前を変えるか、中を確かめて消してから、やり直してください。")
    kit.mkdir(parents=True)
    shutil.copytree(ROOT / "app", kit / "app", ignore=SKIP)
    shutil.copytree(ROOT / "scanner", kit / "scanner", ignore=SKIP)
    shutil.copytree(python, kit / "python", ignore=SKIP_PYTHON)
    licenses = kit / "licenses"
    licenses.mkdir()
    (kit / "python" / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    rows = copy_packages(kit / "python" / "Lib" / "site-packages", site, licenses)
    shutil.copy2(python / "LICENSE.txt", licenses / "Python-LICENSE.txt")
    lines = ["# 同梱しているソフトとライセンス", "", "| 名前 | 版 | ライセンス | 文書 |", "| --- | --- | --- | --- |",
             f"| Python | {sys.version.split()[0]} | PSF-2.0 ほか | Python-LICENSE.txt |",
             *(f"| {n} | {v} | {t} | {n}-{v}/ |" for n, v, t in rows)]
    (licenses / "一覧.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, kit / name)
    (kit / "docs").mkdir()
    for name in ("manual.md", "manual.en.md", "labcat.md"):
        shutil.copy2(ROOT / "docs" / name, kit / "docs" / name)
    (kit / "ラボのデータ管理.cmd").write_bytes(START.replace("\n", "\r\n").encode("cp932"))
    files = {p.relative_to(kit).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(kit.rglob("*")) if p.is_file()}
    (kit / "version.json").write_text(json.dumps({"version": app_version(), "made": date.today().isoformat(), "files": files},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    return kit


def check(kit: Path) -> str:
    """できた一式のPythonだけで動かす。データは generated の中の一時フォルダに作り、終わったら消す。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "LABDATA", "DJANGO"))}
    with tempfile.TemporaryDirectory(dir=GENERATED, prefix="_kit-check-") as data:
        r = subprocess.run([str(kit / "python" / "python.exe"), "-B", "-I", "-X", "utf8", "-c", CHECK], cwd=kit,
                           env={**env, "LABDATA_DATA_DIR": data}, capture_output=True, text=True, encoding="utf-8")
    if r.returncode or not r.stdout.startswith("ok"):
        raise SystemExit("一式のPythonでは動きませんでした。\n" + r.stderr[-1500:])
    return r.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=GENERATED / "kit")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(GENERATED):
        parser.error("--out は generated の中を指定してください")
    kit = make(Path(sys.base_prefix), ROOT / ".venv" / "Lib" / "site-packages", out)
    print(check(kit))
    size = sum(p.stat().st_size for p in kit.rglob("*") if p.is_file())
    print(f"できました: {kit}（{size / 1e6:.0f} MB）")


if __name__ == "__main__":
    main()
