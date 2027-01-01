"""導入一式を作る道具の試験。Python本体の代わりに、小さな作り物のフォルダを使う。"""

import json
import os
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import make_kit  # noqa: E402


@unittest.skipUnless(os.name == "nt", "Windows用の一式")
class MakeKitTest(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "generated" / f"_unittest-{os.getpid()}-kit"
        python = self.dir / "python"
        for name in ("python.exe", "pythonw.exe", "LICENSE.txt", "Lib/os.py", "Lib/site-packages/勝手に入れた部品.py", "Lib/test/x.py"):
            (python / name).parent.mkdir(parents=True, exist_ok=True)
            (python / name).write_text("x", encoding="utf-8")
        self.addCleanup(shutil.rmtree, self.dir)
        self.python, self.site = python, ROOT / ".venv" / "Lib" / "site-packages"

    def test_C3_kit_has_only_what_is_needed(self):
        kit = make_kit.make(self.python, self.site, self.dir / "out")
        for name in ("app/desktop.py", "app/share_server.py", "app/catalog/static/catalog/style.css", "scanner/labdata_scan.py",
                     "python/python.exe", "python/Lib/site-packages/django/__init__.py", "docs/manual.md", "licenses/一覧.md",
                     "ラボのデータ管理.cmd", "LICENSE", "NOTICE"):
            self.assertTrue((kit / name).is_file(), name)
        names = [p.relative_to(kit).as_posix() for p in kit.rglob("*")]
        for part in ("app/e2e", "app/catalog/tests","__pycache__", "secret_key", ".sqlite3", "勝手に入れた部品", "Lib/test"):
            self.assertEqual([n for n in names if part in n and not n.startswith("python/Lib/site-packages/django")], [], part)
        installed = {p.name.split("-")[0] for p in (kit / "python/Lib/site-packages").glob("*.dist-info")}
        self.assertEqual(installed, {"django", "asgiref", "sqlparse", "tzdata", "pyrage", "cheroot", "jaraco_functools", "more_itertools"})
        licenses = (kit / "licenses" / "一覧.md").read_text(encoding="utf-8")
        for name, version in make_kit.packages():
            self.assertIn(f"| {name} | {version} |", licenses)
            self.assertTrue(any((kit / "licenses" / f"{name}-{version}").rglob("LICENSE*")), name)
        # データの置き場所は、アプリとは別
        start = (kit / "ラボのデータ管理.cmd").read_bytes().decode("cp932")
        self.assertIn("%LOCALAPPDATA%\\labdata", start)
        made = json.loads((kit / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(len(made["files"]), sum(p.is_file() for p in kit.rglob("*")) - 1)
        with self.assertRaises(SystemExit):  # 前に作ったものを上書きしない
            make_kit.make(self.python, self.site, self.dir / "out")


if __name__ == "__main__":
    unittest.main()
