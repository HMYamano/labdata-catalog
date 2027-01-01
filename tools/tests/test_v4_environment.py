"""作業V4：uvで作る開発環境の試験。確認を取っていないライブラリが増えたら失敗する。"""

import importlib.metadata
import subprocess
import sys
import tomllib
import unittest

from test_make_fake_tree import REPO_ROOT

# 確認を取った部品（決定003、014、016）。増やす前に、理由とライセンスを示して確認を取る
# jaraco-functools と more-itertools は、cheroot が必要とするもの
APPROVED = {"django", "asgiref", "sqlparse", "tzdata", "pyrage", "cheroot", "jaraco-functools", "more-itertools"}


def read_toml(name: str) -> dict:
    return tomllib.loads((REPO_ROOT / name).read_text(encoding="utf-8"))


class EnvironmentTest(unittest.TestCase):
    def test_V4_locked_packages_are_only_approved_ones(self):
        project = read_toml("pyproject.toml")["project"]["name"]
        names = {p["name"] for p in read_toml("uv.lock")["package"]} - {project}
        self.assertEqual(names, APPROVED)

    def test_V4_every_locked_file_has_a_hash(self):
        for p in read_toml("uv.lock")["package"]:
            for f in [*p.get("wheels", []), *([p["sdist"]] if "sdist" in p else [])]:
                self.assertTrue(f["hash"].startswith("sha256:"), p["name"])

    def test_V4_installed_versions_match_the_lock(self):
        here = APPROVED if sys.platform == "win32" else APPROVED - {"tzdata"}  # Windowsだけに入る
        locked = {p["name"]: p["version"] for p in read_toml("uv.lock")["package"] if p["name"] in here}
        self.assertEqual({n: importlib.metadata.version(n) for n in locked}, locked)

    def test_V4_django_runs_with_the_bundled_sqlite(self):
        code = (
            "import django\n"
            "from django.conf import settings\n"
            "settings.configure(DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})\n"
            "django.setup()\n"
            "from django.db import connection\n"
            "c = connection.cursor()\n"
            "c.execute('SELECT instr(%s, %s)', ['jo15/run03.tif', 'run'])\n"
            "assert c.fetchone()[0] == 6\n"
        )
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
