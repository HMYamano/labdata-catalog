"""架空のファイルツリーを作る（作業V2の測定用）。

- 標準ライブラリだけを使う。乱数の種を固定しているので、同じ引数なら同じツリーになる。
- 名前はすべて架空。日本語、全角英数字、半角カナ、NFD（macOS由来の濁点分解）、
  半角と全角の空白、大文字と小文字、260文字を超える相対パスを含める。
  件数が少なくても、これらは先頭の見本で必ず含める。
- 出力先は、リポジトリ内の generated/<名前>/ に限る（generated/ はgitの管理外）。
  中身のあるフォルダには書き込まない。上書きや削除の機能はない。
- ファイル名やパスは画面に出さず、件数などの数値だけを表示する。

使い方（リポジトリの最上位で実行）:
    python3.12 -B tools/make_fake_tree.py --count 100              # generated/tree-100 に作る
    python3.12 -B tools/make_fake_tree.py --count 100000 --dry-run  # 作らずに見込みだけ表示
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERATED_ROOT = REPO_ROOT / "generated"
DEFAULT_SEED = 20261229
LONG_PATH_THRESHOLD = 260  # Windowsの従来のパス長の上限（MAX_PATH）
MAX_COUNT = 2_000_000
MAX_FILE_SIZE = 16384
MTIME_MIN = int(datetime(2015, 1, 1, tzinfo=timezone.utc).timestamp())
MTIME_MAX = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())

_CONTENT = (b"LabData fake file for measurement. Not research data.\n" * 400)[:MAX_FILE_SIZE]
_WINDOWS_BAD_CHARS = set('<>:"/\\|?*') | {chr(c) for c in range(32)}
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


class Entry(NamedTuple):
    parts: tuple  # 相対パスを区切った名前の並び。最後がファイル名
    size: int  # バイト数
    mtime: int  # 更新日時（UNIX時刻、秒）

    @property
    def rel_path(self) -> str:
        return "/".join(self.parts)


class OutputError(Exception):
    """出力先が条件に合わないときの例外。"""


# ---------------------------------------------------------------- 表記の変換


def _build_halfwidth_kana_table() -> dict:
    """全角カタカナ（濁点・半濁点付きを含む）から半角カナへの対応表。"""
    table = {}
    for code in range(0xFF61, 0xFFA0):
        hw = chr(code)
        fw = unicodedata.normalize("NFKC", hw)
        if len(fw) == 1 and "゠" <= fw <= "ヿ":
            table.setdefault(fw, hw)
    for hw in list(table.values()):
        for mark in ("ﾞ", "ﾟ"):  # ﾞ ﾟ
            fw = unicodedata.normalize("NFKC", hw + mark)
            if len(fw) == 1:
                table.setdefault(fw, hw + mark)
    return table


_HALFWIDTH_KANA = _build_halfwidth_kana_table()


def to_fullwidth_alnum(s: str) -> str:
    return "".join(chr(ord(c) + 0xFEE0) if c.isascii() and c.isalnum() else c for c in s)


def to_halfwidth_kana(s: str) -> str:
    return "".join(_HALFWIDTH_KANA.get(c, c) for c in s)


def to_nfd(s: str) -> str:
    return unicodedata.normalize("NFD", s)


def _utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _same_name_key(name: str) -> str:
    """同じフォルダに置くと紛らわしい名前を同一とみなすための鍵。

    Windowsは大文字小文字を区別しない。さらに、全角と半角、NFDとNFCだけが違う名前も
    同じフォルダには置かない（Windowsより厳しい条件）。
    """
    return unicodedata.normalize("NFKC", name).casefold()


# ---------------------------------------------------------------- 名前の材料（すべて架空）

TOP_FOLDERS = [
    "撮像データ", "解析結果", "Raw_Data", "測定 2025", "論文用 図表", "ガラス基板の試験",
    "ばね定数の実験", "Backup_old", "ＪＯ観測", "ﾃﾞｰﾀ整理", "パラメータ探索", "共同研究　資料",
    "シミュレーション", "Microscope Images", "ポスター発表", "グループ会議", "プログラム",
]
YEAR_FOLDERS = ["2023", "2024", "2025", "2026", "２０２６年度", "2026-12 予備実験", "H31_旧データ"]
EXPERIMENT_FOLDERS = [
    lambda n: f"JO{n:02d}",
    lambda n: f"試料{n:03d}",
    lambda n: f"Sample {n}",
    lambda n: f"ｻﾝﾌﾟﾙ{n}",
    lambda n: f"条件{'ABCDEFGH'[n % 8]}_{n}",
    lambda n: f"ジョブ_{n}",
    lambda n: f"測定日 12月{n % 28 + 1}日",
]
SUB_FOLDERS = ["生データ", "処理済み", "グラフ", "ログ", "raw", "processed", "ﾒﾓ", "ばらつき確認"]
EXTRA_FOLDERS = [lambda n: f"再測定{n}", lambda n: f"Run Set {n}", lambda n: f"ブロック　{n}"]
FILE_STEMS = [
    lambda n: f"run{n:02d}",
    lambda n: f"測定結果_{n}",
    lambda n: f"画像 {n:03d}",
    lambda n: f"グラフ（{n}）",
    lambda n: f"ﾌﾟﾛｯﾄ{n}",
    lambda n: f"Scan {n}",
    lambda n: f"結果　{n}",
    lambda n: f"ばね_{n}",
    lambda n: f"データ{n}",
    lambda n: f"Image_{n:04d}",
]
EXTENSIONS = [".tif", ".TIF", ".csv", ".png", ".txt", ".dat", ".xlsx", ".pdf", ".json", ".JPG"]
LONG_FILLER = "測定条件と試料番号と日付をつなげた長いフォルダ名"

# 件数が少なくても必ず含める見本（日本語、全角、半角カナ、NFD、空白、大文字小文字、長いパス）
SHOWCASE = [
    ("撮像データ", "2026", "JO15", "run03.tif"),
    ("解析結果", "ＪＯ１５", "ＲＵＮ０３.TIF"),
    ("ﾃﾞｰﾀ整理", "ｻﾝﾌﾟﾙ01", "ﾌﾟﾛｯﾄ1.png"),
    tuple(to_nfd(p) for p in ("Macから移したデータ", "ガラス基板", "グラフ_ぱらめーた.pdf")),
    ("論文用 図表", "図 1　結果.png"),
    ("Raw_Data", "Sample A", "README.TXT"),
    ("Raw_Data", "Sample A", "notes.txt"),
    ("長いパスの例",)
    + tuple(f"{i:02d}_{LONG_FILLER * 2}" for i in range(1, 6))
    + ("とても長い名前のファイル_" + "測定結果の一覧" * 20 + ".csv",),
]


# ---------------------------------------------------------------- 生成


class _Namer:
    """同じフォルダに紛らわしい同名が並ばないように、名前を調整する。"""

    def __init__(self) -> None:
        self._children: dict = {}  # 親（実際の名前の並び） -> {鍵: (名前, フォルダか)}
        self._dir_alias: dict = {}  # (親, 鍵) -> ファイル名と重なったため付け直したフォルダ名

    def place(self, parts: tuple) -> tuple:
        actual: tuple = ()
        for i, name in enumerate(parts):
            is_dir = i < len(parts) - 1
            siblings = self._children.setdefault(actual, {})
            key = _same_name_key(name)
            if is_dir:
                alias = self._dir_alias.get((actual, key))
                existing = siblings.get(key)
                if alias is not None:
                    name = alias
                elif existing is None:
                    siblings[key] = (name, True)
                elif existing[1]:
                    name = existing[0]  # 既にあるフォルダにまとめる
                else:
                    name = self._unique(siblings, name, True)
                    self._dir_alias[(actual, key)] = name
            elif key in siblings:
                name = self._unique(siblings, name, False)
            else:
                siblings[key] = (name, False)
            actual += (name,)
        return actual

    @staticmethod
    def _unique(siblings: dict, name: str, is_dir: bool) -> str:
        stem, ext = (name, "") if is_dir else os.path.splitext(name)
        k = 2
        while True:
            candidate = f"{stem}_{k}{ext}"
            key = _same_name_key(candidate)
            if key not in siblings:
                siblings[key] = (candidate, is_dir)
                return candidate
            k += 1


def _vary(rng: random.Random, s: str) -> str:
    r = rng.random()
    if r < 0.06:
        return to_fullwidth_alnum(s)
    if r < 0.12:
        return to_halfwidth_kana(s)
    if r < 0.16:
        return s.upper()
    return s


def _random_folder(rng: random.Random) -> tuple:
    parts = [rng.choice(TOP_FOLDERS)]
    if rng.random() < 0.85:
        parts.append(rng.choice(YEAR_FOLDERS))
    parts.append(rng.choice(EXPERIMENT_FOLDERS)(rng.randint(1, 60)))
    if rng.random() < 0.5:
        parts.append(rng.choice(SUB_FOLDERS))
    if rng.random() < 0.15:
        parts.append(rng.choice(EXTRA_FOLDERS)(rng.randint(1, 9)))
    if rng.random() < 0.01:
        parts.extend(f"{i:02d}_{LONG_FILLER * 2}" for i in range(1, rng.randint(5, 6) + 1))
    parts = [_vary(rng, p) for p in parts]
    mac_origin = rng.random() < 0.08  # macOSから移したフォルダは、配下の名前をすべてNFDにする
    if mac_origin:
        parts = [to_nfd(p) for p in parts]
    return tuple(parts), mac_origin


def _random_file_name(rng: random.Random, mac_origin: bool) -> str:
    name = _vary(rng, rng.choice(FILE_STEMS)(rng.randint(1, 99))) + rng.choice(EXTENSIONS)
    return to_nfd(name) if mac_origin else name


def _random_size(rng: random.Random) -> int:
    r = rng.random()
    if r < 0.1:
        return 0
    if r < 0.9:
        return rng.randint(1, 2000)
    return rng.randint(2001, MAX_FILE_SIZE)


def generate_entries(count: int, seed: int = DEFAULT_SEED) -> list:
    """count件の架空ファイルを、決まった順で作る。ファイルは書き込まない。"""
    if count < 0:
        raise ValueError("count must be >= 0")
    rng = random.Random(seed)
    namer = _Namer()
    entries: list = []

    def add(parts: tuple) -> None:
        entries.append(Entry(namer.place(parts), _random_size(rng), rng.randint(MTIME_MIN, MTIME_MAX)))

    for parts in SHOWCASE[:count]:
        add(parts)
    while len(entries) < count:
        folder, mac_origin = _random_folder(rng)
        for _ in range(rng.randint(1, 15)):
            if len(entries) >= count:
                break
            add(folder + (_random_file_name(rng, mac_origin),))
    return entries


def summarize(entries: list) -> dict:
    folders = {e.parts[:i] for e in entries for i in range(1, len(e.parts))}
    return {
        "files": len(entries),
        "folders": len(folders),
        "total_bytes": sum(e.size for e in entries),
        "disk_estimate_bytes": sum(-(-e.size // 4096) * 4096 for e in entries),
        "longest_rel_path": max((_utf16_len(e.rel_path) for e in entries), default=0),
        "max_depth": max((len(e.parts) for e in entries), default=0),
        "long_paths": sum(1 for e in entries if _utf16_len(e.rel_path) > LONG_PATH_THRESHOLD),
        "nfd_paths": sum(1 for e in entries if e.rel_path != unicodedata.normalize("NFC", e.rel_path)),
        "min_mtime": min((e.mtime for e in entries), default=0),
        "max_mtime": max((e.mtime for e in entries), default=0),
    }


# ---------------------------------------------------------------- 出力先の確認と書き込み


def _name_problem(name: str) -> str | None:
    if not name or name in (".", ".."):
        return "空、または . と .. は使えません"
    if any(c in _WINDOWS_BAD_CHARS for c in name):
        return "区切り文字や、Windowsで使えない文字を含んでいます"
    if name.endswith((" ", ".")):
        return "末尾に空白や点は使えません"
    if name.split(".")[0].strip().upper() in _WINDOWS_RESERVED:
        return "Windowsの予約された名前です"
    if len(name) > 100:
        return "長すぎます（100文字まで）"
    return None


def _check_inside_generated(out: Path, generated_root: Path) -> Path:
    repo = REPO_ROOT.resolve()
    gen = Path(generated_root).resolve()
    if gen == repo or not gen.is_relative_to(repo):
        raise OutputError("generated フォルダがリポジトリの中にありません（リンクで外を指している可能性があります）")
    out = Path(out).resolve()
    if out.parent != gen:
        raise OutputError("出力先は generated/ の直下のフォルダに限ります")
    if out.exists():
        if not out.is_dir():
            raise OutputError("出力先と同じ名前のファイルがあります")
        if any(out.iterdir()):
            raise OutputError("出力先のフォルダが空ではありません。別の --name を指定してください")
    return out


def resolve_output_dir(name: str, generated_root: Path | None = None) -> Path:
    """出力先 generated/<name> を確かめて返す。条件に合わなければ OutputError。何も作らない。"""
    problem = _name_problem(name)
    if problem:
        raise OutputError(f"--name が不正です（{problem}）")
    gen = GENERATED_ROOT if generated_root is None else Path(generated_root)
    return _check_inside_generated(gen / name, gen)


def _os_path(p: Path) -> str:
    """Windowsで260文字を超えるパスを扱えるよう、\\\\?\\ を付ける。"""
    s = str(p)
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def write_tree(entries: list, out_dir: Path, progress: bool = False) -> None:
    """entries を out_dir に書き込む。out_dir は generated/ の直下で、空か未作成であること。"""
    out = _check_inside_generated(Path(out_dir), GENERATED_ROOT)
    os.makedirs(_os_path(out), exist_ok=True)
    made_dirs: set = set()
    for i, e in enumerate(entries, start=1):
        folder = e.parts[:-1]
        if folder not in made_dirs:
            os.makedirs(_os_path(out.joinpath(*folder)), exist_ok=True)
            made_dirs.add(folder)
        target = _os_path(out.joinpath(*e.parts))
        with open(target, "xb") as f:  # "x"：既にあるファイルは上書きしない
            f.write(_CONTENT[: e.size])
        os.utime(target, (e.mtime, e.mtime))
        if progress and i % 10000 == 0:
            print(f"  書き込み中: {i:,} / {len(entries):,}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- コマンド


def _format_bytes(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return f"{v:,.0f} {unit}" if unit == "B" else f"{v:,.1f} {unit}"
        v /= 1024
    return f"{n} B"


def _print_summary(s: dict) -> None:
    fmt_date = lambda t: datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")  # noqa: E731
    print(f"  ファイル数        : {s['files']:,}")
    print(f"  フォルダ数        : {s['folders']:,}")
    print(f"  合計サイズ        : {_format_bytes(s['total_bytes'])}")
    print(f"  ディスク使用の目安: {_format_bytes(s['disk_estimate_bytes'])}（4KB単位で切り上げ）")
    print(f"  最長の相対パス    : {s['longest_rel_path']:,} 文字（UTF-16）")
    print(f"  最も深い階層      : {s['max_depth']}")
    print(f"  260文字を超えるパス: {s['long_paths']:,} 件")
    print(f"  NFDを含むパス     : {s['nfd_paths']:,} 件")
    print(f"  更新日時の範囲    : {fmt_date(s['min_mtime'])} 〜 {fmt_date(s['max_mtime'])}（UTC）")


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="架空のファイルツリーを generated/<名前> に作る（V2の測定用）")
    parser.add_argument("--count", type=int, required=True, help="作るファイルの数")
    parser.add_argument("--name", help="出力先 generated/<名前> の名前。省略時は tree-<件数>")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"乱数の種（既定 {DEFAULT_SEED}）")
    parser.add_argument("--dry-run", action="store_true", help="ファイルを作らず、見込みだけを表示する")
    args = parser.parse_args(argv)

    if not 1 <= args.count <= MAX_COUNT:
        print(f"中止: --count は 1〜{MAX_COUNT:,} で指定してください", file=sys.stderr)
        return 2
    name = args.name or f"tree-{args.count}"
    try:
        out = resolve_output_dir(name)
    except OutputError as e:
        print(f"中止: {e}", file=sys.stderr)
        return 2

    entries = generate_entries(args.count, args.seed)
    print(f"出力先: generated/{out.name}（種 {args.seed}）")
    _print_summary(summarize(entries))
    if args.dry_run:
        print("--dry-run のため、ファイルは作っていません。")
        return 0

    started = time.perf_counter()
    try:
        write_tree(entries, out, progress=True)
    except OutputError as e:
        print(f"中止: {e}", file=sys.stderr)
        return 2
    print(f"作成しました（{time.perf_counter() - started:.1f}秒）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
