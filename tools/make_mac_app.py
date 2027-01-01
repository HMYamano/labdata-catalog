"""Mac版（Appleシリコン）のアプリを作る（決定022）。Macの上で動かす。

    uv run --locked python -B tools/make_mac_app.py

- できるもの：generated/mac/Lab Data Catalog.app と、配るための labdata-<版>-arm64.dmg 。
- Python本体と部品は、Windowsの導入一式（make_kit.py）と同じ所から写す。導入先では、ネット接続もuvも要らない。
- 起動の部品（packaging/mac/launcher.c）は、Macに付いてくる clang で作る。
- 署名は、作った人を証明しない仮のもの（ad-hoc）。このため、初めて開くときにMacの警告が出る。
"""

import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import make_kit

ROOT = make_kit.ROOT
NAME = "Lab Data Catalog"
IDENTIFIER = "io.github.hmyamano.labdata-catalog"
LAUNCHER = ROOT / "packaging" / "mac" / "launcher.c"
OLDEST = "13.0"  # このmacOSより古いと、開かない
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "*.a", "site-packages", "test", "idlelib", "ensurepip", "turtledemo", "pkgconfig", "config-*")
WHY = ("つないだHDDの、ファイルの名前、大きさ、更新日時だけを読むために使います。中身は読まず、何も書き込みません。",
       "Used to read only the names, sizes and modified dates of files on the HDD you connect. Contents are not read and nothing is written.")
CHECK = make_kit.CHECK + """
import os
assert sys.executable.endswith("/Contents/MacOS/labdata"), sys.executable
tkinter.Tcl().eval("info patchlevel")
"""


def run(*command) -> None:
    subprocess.run([str(c) for c in command], check=True)


def icns(ico: bytes) -> bytes:
    """Windowsのアイコンの中の絵（PNG）を、そのままMacの形に入れ替える。"""
    kinds = {16: [b"icp4"], 32: [b"icp5", b"ic11"], 64: [b"ic12"], 256: [b"ic08"]}
    body = b""
    for i in range(struct.unpack("<H", ico[4:6])[0]):
        width, *_, size, at = struct.unpack("<BBBBHHII", ico[6 + 16 * i:22 + 16 * i])
        for kind in kinds.get(width or 256, []):
            body += kind + struct.pack(">I", size + 8) + ico[at:at + size]
    return b"icns" + struct.pack(">I", len(body) + 8) + body


def info(version: str) -> dict:
    return {
        "CFBundleIdentifier": IDENTIFIER, "CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleExecutable": "labdata",
        "CFBundlePackageType": "APPL", "CFBundleIconFile": "labdata", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version.split("-")[0], "CFBundleVersion": version.split("-")[0],
        "CFBundleDevelopmentRegion": "ja", "CFBundleLocalizations": ["ja", "en"], "LSHasLocalizedDisplayName": True,
        "LSMinimumSystemVersion": OLDEST, "NSHighResolutionCapable": True, "NSRemovableVolumesUsageDescription": WHY[0],
    }


def make(python: Path, site: Path, out: Path) -> Path:
    """アプリを out に作る。同じ名前があれば、上書きせずに止まる。"""
    app = out / f"{NAME}.app"
    if app.exists():
        raise SystemExit(f"{app} がもうあります。中を確かめて片付けてから、やり直してください。")
    inside = app / "Contents"
    resources = inside / "Resources"
    (inside / "MacOS").mkdir(parents=True)
    resources.mkdir()
    shutil.copytree(ROOT / "app", resources / "app", ignore=make_kit.SKIP)
    shutil.copytree(ROOT / "scanner", resources / "scanner", ignore=make_kit.SKIP)
    shutil.copytree(python / "lib", resources / "python" / "lib", ignore=SKIP, symlinks=True)
    library = next((resources / "python" / "lib").glob("libpython3.*.dylib"))
    version = library.name.removeprefix("libpython").removesuffix(".dylib")
    inner = resources / "python" / "lib" / f"python{version}"
    (inner / "site-packages").mkdir(exist_ok=True)
    licenses = resources / "licenses"
    licenses.mkdir()
    rows = make_kit.copy_packages(inner / "site-packages", site, licenses)
    shutil.copy2(inner / "LICENSE.txt", licenses / "Python-LICENSE.txt")
    lines = ["# 同梱しているソフトとライセンス", "", "| 名前 | 版 | ライセンス | 文書 |", "| --- | --- | --- | --- |",
             f"| Python | {sys.version.split()[0]} | PSF-2.0 ほか | Python-LICENSE.txt |",
             *(f"| {n} | {v} | {t} | {n}-{v}/ |" for n, v, t in rows)]
    (licenses / "一覧.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, resources / name)
    (resources / "docs").mkdir()
    for name in ("manual.md", "manual.en.md", "labcat.md"):
        shutil.copy2(ROOT / "docs" / name, resources / "docs" / name)
    (resources / "labdata.icns").write_bytes(icns((ROOT / "packaging" / "icon.ico").read_bytes()))
    (inside / "Info.plist").write_bytes(plistlib.dumps(info(make_kit.app_version())))
    for folder, title, why in (("ja.lproj", "ラボのデータ管理", WHY[0]), ("en.lproj", NAME, WHY[1])):
        (resources / folder).mkdir()
        (resources / folder / "InfoPlist.strings").write_text(
            f'CFBundleDisplayName = "{title}";\nCFBundleName = "{title}";\nNSRemovableVolumesUsageDescription = "{why}";\n', encoding="utf-8")
    run("clang", "-O2", "-Wall", "-Werror", "-arch", "arm64", f"-mmacosx-version-min={OLDEST}", f'-DPYTHON_VERSION="{version}"',
        LAUNCHER, "-o", inside / "MacOS" / "labdata")
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    return app


def check(app: Path) -> str:
    """できたアプリのPythonだけで動かす。データは generated の中の一時フォルダに作り、終わったら消す。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "LABDATA", "DJANGO"))}
    with tempfile.TemporaryDirectory(dir=make_kit.GENERATED, prefix="_mac-check-") as data:
        r = subprocess.run([str(app / "Contents" / "MacOS" / "labdata"), "-s", "-B", "-X", "utf8", "-c", CHECK],
                           cwd=app / "Contents" / "Resources", env={**env, "LABDATA_DATA_DIR": data}, capture_output=True, text=True, encoding="utf-8")
    if r.returncode or not r.stdout.startswith("ok"):
        raise SystemExit("アプリのPythonでは動きませんでした。\n" + r.stderr[-1500:])
    return r.stdout.strip()


def image(app: Path) -> Path:
    """配る形（.dmg）にする。開くと、アプリと「アプリケーション」フォルダへの近道が並ぶ。"""
    target = app.parent / f"labdata-{make_kit.app_version()}-arm64.dmg"
    with tempfile.TemporaryDirectory(dir=app.parent) as place:
        run("ditto", app, Path(place) / app.name)
        os.symlink("/Applications", Path(place) / "Applications")
        run("hdiutil", "create", "-volname", NAME, "-srcfolder", place, "-format", "UDZO", target)
    return target


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("Macの上で動かしてください。")
    site = next((ROOT / ".venv" / "lib").glob("python3.*")) / "site-packages"
    app = make(Path(sys.base_prefix), site, make_kit.GENERATED / "mac")
    print(check(app))
    run("codesign", "--verify", "--deep", "--strict", app)  # 動かしても、アプリの中身が変わらない
    print(f"できました: {image(app)}")


if __name__ == "__main__":
    main()
