"""作業V2の準備：架空ツリーの生成スクリプト（tools/make_fake_tree.py）の試験。

実行（リポジトリの最上位で）:
    python3.12 -B -m unittest discover -s tools/tests -v

試験で作るファイルは generated/_unittest-* に置き、試験の終わりに消す。
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import unicodedata
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = TOOLS_DIR.parent
GENERATED = REPO_ROOT / "generated"
sys.path.insert(0, str(TOOLS_DIR))

import make_fake_tree as mft  # noqa: E402

WINDOWS_FORBIDDEN = set('<>:"/\\|?*')
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def has_japanese(s: str) -> bool:
    return any("\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" for c in s)


def has_fullwidth_alnum(s: str) -> bool:
    return any("\uff10" <= c <= "\uff19" or "\uff21" <= c <= "\uff3a" or "\uff41" <= c <= "\uff5a" for c in s)


def has_halfwidth_kana(s: str) -> bool:
    return any("\uff66" <= c <= "\uff9f" for c in s)


def is_nfd_only(s: str) -> bool:
    return s != unicodedata.normalize("NFC", s)


def long_path(p: Path) -> str:
    """Windowsで260文字を超えるパスを扱うため、\\\\?\\ を付ける。"""
    s = str(p)
    if os.name == "nt" and not s.startswith("\\\\?\\"):
        s = "\\\\?\\" + s
    return s


def read_tree(root: Path) -> dict:
    """書き込まれたツリーを読み、{相対パス: (サイズ, 更新日時)} を返す。"""
    base = long_path(root)
    found = {}
    for dirpath, _dirnames, filenames in os.walk(base):
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = full[len(base) + 1 :].replace("\\", "/")
            st = os.stat(full)
            found[rel] = (st.st_size, int(st.st_mtime))
    return found


def remove_test_output(path: Path) -> None:
    """試験が作った generated/_unittest-* だけを消す。"""
    path = Path(path).resolve()
    gen = GENERATED.resolve()
    if not (path.parent == gen and path.name.startswith("_unittest-")):
        raise AssertionError("試験の出力先ではないため消さない")
    if path.exists():
        shutil.rmtree(long_path(path))


def unittest_output_name(label: str) -> str:
    return f"_unittest-{os.getpid()}-{label}"


class GenerateEntriesTest(unittest.TestCase):
    def test_V2_exact_count(self):
        for n in (1, 7, 100, 1234):
            with self.subTest(count=n):
                self.assertEqual(len(mft.generate_entries(n)), n)

    def test_V2_same_seed_gives_same_entries(self):
        a = mft.generate_entries(500)
        b = mft.generate_entries(500)
        self.assertEqual(a, b)
        self.assertNotEqual(a, mft.generate_entries(500, seed=mft.DEFAULT_SEED + 1))

    def test_V2_100_entries_cover_required_kinds(self):
        entries = mft.generate_entries(100)
        names = [part for e in entries for part in e.parts]
        paths = [e.rel_path for e in entries]
        checks = {
            "日本語": any(has_japanese(n) for n in names),
            "全角英数字": any(has_fullwidth_alnum(n) for n in names),
            "半角カナ": any(has_halfwidth_kana(n) for n in names),
            "NFD": any(is_nfd_only(n) for n in names),
            "半角の空白": any(" " in n for n in names),
            "全角の空白": any("\u3000" in n for n in names),
            "英大文字": any(c.isascii() and c.isupper() for n in names for c in n),
            "英小文字": any(c.isascii() and c.islower() for n in names for c in n),
            "260文字を超える相対パス": any(utf16_len(p) > 260 for p in paths),
        }
        missing = [kind for kind, ok in checks.items() if not ok]
        self.assertEqual(missing, [])

    def test_V2_names_are_valid_and_unique_on_windows(self):
        entries = mft.generate_entries(20000)
        problems = []
        siblings = {}  # 親フォルダ -> {大文字小文字を無視した名前: (名前, フォルダか)}
        for e in entries:
            for i, name in enumerate(e.parts):
                is_dir = i < len(e.parts) - 1
                if not name:
                    problems.append(("空の名前", e.parts))
                if any(c in WINDOWS_FORBIDDEN or ord(c) < 32 for c in name):
                    problems.append(("使えない文字", e.parts))
                if name.endswith((" ", ".")):
                    problems.append(("末尾が空白か点", e.parts))
                if name.split(".")[0].strip().upper() in WINDOWS_RESERVED:
                    problems.append(("予約された名前", e.parts))
                if utf16_len(name) > 255:
                    problems.append(("255文字を超える名前", e.parts))
                seen = siblings.setdefault(e.parts[:i], {})
                if seen.setdefault(name.casefold(), (name, is_dir)) != (name, is_dir):
                    problems.append(("大文字小文字だけ違う同名", e.parts))
            if not 0 <= e.size <= 16384:
                problems.append(("サイズが範囲外", e.parts))
            if not mft.MTIME_MIN <= e.mtime <= mft.MTIME_MAX:
                problems.append(("更新日時が範囲外", e.parts))
        self.assertEqual(problems[:5], [])
        self.assertEqual(len({e.rel_path for e in entries}), len(entries), "同じ相対パスが重複している")

    def test_V2_summary_counts(self):
        entries = [
            mft.Entry(("a", "b.txt"), 10, 1000),
            mft.Entry(("a", "c", "d.txt"), 5, 2000),
            mft.Entry(("e.txt",), 0, 1500),
        ]
        s = mft.summarize(entries)
        self.assertEqual(s["files"], 3)
        self.assertEqual(s["folders"], 2)
        self.assertEqual(s["total_bytes"], 15)
        self.assertEqual(s["longest_rel_path"], len("a/c/d.txt"))
        self.assertEqual(s["max_depth"], 3)
        self.assertEqual(s["min_mtime"], 1000)
        self.assertEqual(s["max_mtime"], 2000)


class OutputDirTest(unittest.TestCase):
    def test_V2_rejects_names_that_escape_generated(self):
        bad_names = ["", ".", "..", "../x", "..\\x", "a/b", "a\\b", "C:x", "C:\\x", "/x", "x ", "x.", "CON", "a*b"]
        for bad in bad_names:
            with self.subTest(name=bad):
                with self.assertRaises(mft.OutputError):
                    mft.resolve_output_dir(bad)

    def test_V2_rejects_generated_root_outside_repo(self):
        outside = REPO_ROOT.parent / "labdata-outside-check"
        with self.assertRaises(mft.OutputError):
            mft.resolve_output_dir("tree", generated_root=outside)
        self.assertFalse(outside.exists())

    def test_V2_rejects_nonempty_folder(self):
        out = GENERATED / unittest_output_name("nonempty")
        out.mkdir(parents=True)
        try:
            (out / "keep.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(mft.OutputError):
                mft.resolve_output_dir(out.name)
            with self.assertRaises(mft.OutputError):
                mft.write_tree(mft.generate_entries(3), out)
            self.assertEqual(sorted(os.listdir(out)), ["keep.txt"])
            self.assertEqual((out / "keep.txt").read_text(encoding="utf-8"), "x")
        finally:
            remove_test_output(out)

    def test_V2_generated_folder_is_ignored_by_git(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git がないため飛ばす")
        r = subprocess.run([git, "check-ignore", "-q", "generated/tree-100/x.txt"], cwd=REPO_ROOT)
        self.assertEqual(r.returncode, 0, "generated/ がgitの管理外になっていない")


class WriteTreeTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "見本の長い場所は、Windowsでだけ作れる")
    def test_V2_written_tree_matches_entries(self):
        entries = mft.generate_entries(100)
        out = mft.resolve_output_dir(unittest_output_name("write"))
        try:
            mft.write_tree(entries, out)
            expected = {e.rel_path: (e.size, e.mtime) for e in entries}
            self.assertEqual(read_tree(out), expected)
        finally:
            remove_test_output(out)

    def test_V2_dry_run_writes_nothing(self):
        name = unittest_output_name("dry")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mft.main(["--count", "50", "--name", name, "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse((GENERATED / name).exists())
        self.assertIn("50", out.getvalue())

    def test_V2_cli_refuses_bad_name(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = mft.main(["--count", "5", "--name", "..\\escape"])
        self.assertNotEqual(code, 0)
        self.assertFalse((REPO_ROOT / "escape").exists())


if __name__ == "__main__":
    unittest.main()
