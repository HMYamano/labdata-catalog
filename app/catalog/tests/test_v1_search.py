"""v1.0：バックアップの区別、旧ID、大量登録、公開設定の準備、前の版からの移行（T08〜T10、T16〜T18）。"""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from catalog.models import AuditLog, Hdd, Scope

from .base import AppTestCase

ROOT = Path(settings.BASE_DIR).parent


class BackupKindTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.normal = self.make_hdd(self.alice, "原本")
        self.copy = self.make_hdd(self.alice, "複製")
        Hdd.objects.filter(pk=self.copy.pk).update(kind=Hdd.BACKUP)
        self.register(self.alice, self.normal, {"JO15/run03.tif": 1})
        self.scope = self.register(self.alice, self.copy, {"JO15/run03.tif": 1, "JO09/run01.tif": 1})

    def numbers(self, q, **extra):
        r = self.search(self.bob, q, **extra)
        return r["count"], r["backup"], [x["hdd"] for x in r["rows"]]

    def test_T08_backup_is_counted_but_hidden_until_asked(self):
        for _ in range(2):  # OFF、ON、もう一度OFF
            self.assertEqual(self.numbers("JO15/run03"), (1, 1, [self.normal.code]))
            self.assertEqual(self.numbers("JO15/run03", backup=True), (2, 1, [self.normal.code, self.copy.code]))
        kinds = [r["kind_label"] for r in self.search(self.bob, "run03", backup=True)["rows"]]
        self.assertEqual(kinds, ["通常", "バックアップ"])

    def test_T09_backup_only_file_and_id_can_be_found(self):
        self.assertEqual(self.numbers("JO09/run01"), (0, 1, []))
        self.assertEqual(self.search(self.bob, self.copy.code)["hdds"][0]["code"], self.copy.code)
        self.assertEqual(self.numbers("run", hdd=self.copy.code), (2, 2, [self.copy.code] * 2))

    def test_T08_filters_are_kept_when_switching(self):
        self.assertEqual(self.numbers("run", owner=self.bob.pk), (0, 0, []))
        self.assertEqual(self.numbers("run03", hdd_name="複製"), (0, 1, []))

    def test_T09_backup_of_a_preparing_hdd_is_not_counted(self):
        Hdd.objects.filter(pk=self.copy.pk).update(status=Hdd.PREPARING)
        self.assertEqual(self.numbers("run03")[:2], (1, 0))

    def test_T10_kind_changes_only_when_the_scan_is_applied(self):
        c = self.client_for(self.alice)
        body = {"hdd": self.copy.code, "id_tail": self.copy.code[-4:], "scope_id": self.scope.pk, "kind": "normal"}
        scan = self.post(c, "/api/scans", body).json()["scan"]
        self.send(c, scan, {"JO15/run03.tif": 1, "JO09/run01.tif": 1})
        self.post(c, f"/api/scans/{scan}/cancel")
        self.assertEqual(Hdd.objects.get(pk=self.copy.pk).kind, Hdd.BACKUP)
        self.assertEqual(self.numbers("run03")[:2], (1, 1))
        scan = self.post(c, "/api/scans", body).json()["scan"]
        self.send(c, scan, {"JO15/run03.tif": 1, "JO09/run01.tif": 1})
        self.post(c, f"/api/scans/{scan}/apply", {"samples_checked": True})
        self.assertEqual(Hdd.objects.get(pk=self.copy.pk).kind, Hdd.NORMAL)
        self.assertEqual(self.numbers("run03")[:2], (2, 0))
        self.assertEqual(AuditLog.objects.get(action="hdd.kind").after, "通常")
        self.assertEqual(self.post(c, "/api/scans", {**body, "kind": "x"}).status_code, 400)

    def test_T10_owner_can_correct_the_kind_in_the_register(self):
        c = self.client_for(self.alice)
        c.post(f"/hdds/{self.copy.code}/edit", {"name": "複製", "location": "", "kind": "normal", "old_ids": ""})
        self.assertEqual(Hdd.objects.get(pk=self.copy.pk).kind, Hdd.NORMAL)
        self.assertIn("バックアップ", AuditLog.objects.get(action="hdd.edit").before)

    def test_T08_unknown_kind_is_in_the_usual_search(self):
        Hdd.objects.filter(pk=self.normal.pk).update(kind=Hdd.UNKNOWN)
        self.assertEqual(self.numbers("run03")[:2], (1, 1))

    def test_T14_unreadable_visibility_is_treated_as_owner_only(self):
        """公開設定はv1.0では「全員」だけ。それ以外の値は、担当者だけに見せる（第4節）。"""
        Scope.objects.filter(pk=self.scope.pk).update(visibility="?")
        for user, expected in ((self.alice, (1, 1)), (self.bob, (1, 0)), (self.operator, (1, 0))):
            r = self.search(user, "run03")
            self.assertEqual((r["count"], r["backup"]), expected)
        self.assertNotContains(self.client_for(self.operator).get(f"/hdds/{self.copy.code}"), "全体")


class OldIdTest(AppTestCase):
    def test_T18_old_and_new_ids_find_the_same_hdd(self):
        c = self.client_for(self.alice)
        c.post("/hdds/new", {"name": "撮像", "location": "", "old_ids": "HDD-007、 旧 12"})
        hdd = Hdd.objects.get()
        self.register(self.alice, hdd, {"a.txt": 1})
        for q in ("HDD-007", "hdd007", "ＨＤＤ 007", "旧12", hdd.code, hdd.code.lower().replace("-", ""), hdd.code.replace("-", " ")):
            self.assertEqual([h["code"] for h in self.search(self.bob, q)["hdds"]], [hdd.code], q)
            self.assertEqual(self.search(self.bob, "a.txt", hdd=q)["count"], 1, q)
        self.assertEqual(self.search(self.bob, "a.txt", hdd="HDD-008")["count"], 0)
        self.assertEqual(self.search(self.bob, "HDD-00")["hdds"], [])  # 途中までの一致では出さない
        self.assertContains(self.client_for(self.bob).get(f"/hdds/{hdd.code}"), "HDD-007")

    def test_T17_same_names_and_renaming_keep_id_and_history(self):
        a, b = self.make_hdd(self.alice), self.make_hdd(self.bob)
        self.client_for(self.alice).post(f"/hdds/{a.code}/edit", {"name": "改名", "location": "", "kind": "normal", "old_ids": ""})
        self.assertEqual(Hdd.objects.get(pk=a.pk).code, a.code)
        self.assertEqual(Hdd.objects.get(pk=b.pk).name, "撮像データ")
        self.assertEqual(AuditLog.objects.filter(target=a.code).count(), 2)


class SeparateDatabaseTest(SimpleTestCase):
    """本物と同じファイルのDBを、generated/ に作って確かめる。"""

    def setUp(self):
        self.dir = ROOT / "generated" / f"_unittest-{os.getpid()}-{id(self)}-db"
        self.dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.dir)
        self.env = {**os.environ, "LABDATA_DATA_DIR": str(self.dir), "PYTHONUTF8": "1", "DJANGO_SETTINGS_MODULE": "config.settings"}

    def run_code(self, code):
        r = subprocess.run([sys.executable, "-B", "-c", "import django; django.setup()\n" + code], cwd=settings.BASE_DIR, env=self.env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return r.stdout.strip()

    def test_T16_a_thousand_parallel_registrations_are_all_unique(self):
        out = self.run_code("""
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
import random
from django.core.management import call_command
from django.db import connection
from catalog import ids
from catalog.models import Hdd, User
call_command("migrate", verbosity=0)
user = User.objects.create_user("a", "x", display_name="A")
pool = [ids.new_code() for _ in range(1000)]
real = ids.new_code
def risky():
    return random.choice(pool) if random.random() < 0.5 else real()  # 半分は、重なりやすい候補を返す
def work(n):
    try:
        return [ids.create_hdd(user, "同じ名前", "").code for _ in range(n)]
    finally:
        connection.close()
with mock.patch("catalog.ids.new_code", side_effect=risky) as calls:
    with ThreadPoolExecutor(10) as threads:
        made = [c for part in threads.map(work, [100] * 10) for c in part]
    print(len(made), len(set(made)), Hdd.objects.count(), calls.call_count > 1000)
""")
        self.assertEqual(out, "1000 1000 1000 True")

    def test_T18_database_of_the_previous_version_is_migrated_without_loss(self):
        """試作版の形のDB（架空のデータ）を作り、起動と同じ手順で移す。"""
        self.run_code("""
from django.core.management import call_command
call_command("migrate", "catalog", "0002", verbosity=0)
for app in ("auth", "contenttypes", "sessions"):
    call_command("migrate", app, verbosity=0)
""")
        path = self.dir / "labdata.sqlite3"
        db = sqlite3.connect(path)
        now = "2026-12-30 01:02:03"
        db.executescript(f"""
INSERT INTO catalog_user (id, password, username, display_name, is_operator, is_active, must_change_password, session_version)
  VALUES (1, 'x', 'a', '担当者A', 1, 1, 0, 0), (2, 'x', 'b', '担当者B', 0, 1, 0, 0);
INSERT INTO catalog_hdd (id, code, name, name_norm, location, status, created_at, owner_id)
  VALUES (1, 'LAB-7K3M-9Q2D', '撮像', '撮像', '棚2', 'available', '{now}', 1),
         (2, 'LAB-3P6T-5N8C', '準備', '準備', '', 'preparing', '{now}', 2);
INSERT INTO catalog_scope (id, name, hdd_id, last_success_at) VALUES (1, '全体', 1, '{now}');
INSERT INTO catalog_scan (id, state, started_at, finished_at, file_count, unreadable, reason, has_files, scope_id, user_id)
  VALUES (1, 'applied', '{now}', '{now}', 2, '[]', '', 1, 1, 1);
UPDATE catalog_scope SET current_scan_id = 1;
INSERT INTO catalog_file (scan_id, rel_path, norm, size, mtime, carried)
  VALUES (1, 'JO15/run03.TIF', 'jo15/run03.tif', 3, 1, 0), (1, 'ﾃﾞｰﾀ.csv', 'データ.csv', 4, 2, 0);
INSERT INTO catalog_auditlog (at, action, target, before, after, user_id) VALUES ('{now}', 'hdd.create', 'LAB-7K3M-9Q2D', '', '撮像', 1);
""")
        db.commit()
        tables = ("catalog_user", "catalog_file", "catalog_auditlog")
        kept = {t: db.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in tables}
        db.close()
        out = self.run_code("""
import desktop
copied = desktop.update_database()
from catalog.models import Hdd, User
from catalog.search import search
print(copied.name.startswith("labdata-"), desktop.update_database())
print([(h.code, h.owner_id, h.holder_id, h.kind, h.status) for h in Hdd.objects.order_by("id")])
r = search(User.objects.get(pk=2), "デー")
print(r["count"], r["rows"][0]["path"], r["rows"][0]["kind_label"])
""")
        self.assertEqual(out.splitlines(), [
            "True None",
            "[('LAB-7K3M-9Q2D', 1, 1, 'unknown', 'available'), ('LAB-3P6T-5N8C', 2, 2, 'unknown', 'preparing')]",
            "1 ﾃﾞｰﾀ.csv 未確認"])
        db = sqlite3.connect(path)
        self.assertEqual({t: db.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in tables}, kept)
        db.close()
        # 変える前のDBが、前の形のまま残っている
        copy = sqlite3.connect(next((self.dir / "before-update").iterdir()))
        self.assertEqual(copy.execute("SELECT count(*) FROM catalog_file").fetchone(), (2,))
        self.assertNotIn("holder_id", [c[1] for c in copy.execute("PRAGMA table_info(catalog_hdd)")])
        copy.close()
