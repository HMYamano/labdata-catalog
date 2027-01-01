"""v1.0：一般形式での書き出し（T30）と、管理操作の制限（T14）。"""

import csv
import io
import json
import zipfile

from catalog import custody, export
from catalog.models import AuditLog, Hdd, Scope, User

from .base import PASSWORD, AppTestCase

NAMES = {"=1+1.txt": 1, "+SUM(A1).csv": 2, "-2.txt": 3, "@cmd.txt": 4, "'quoted.txt": 5, "＝全角.txt": 6,
         "データ/カンマ,と\"引用符\".txt": 7, "普通/run03.TIF": 8}


class ExportTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice, "=HYPERLINK(1)", "棚\n2")
        self.scope = self.register(self.alice, self.hdd, NAMES)
        custody.lend(self.alice, self.hdd, self.bob, None)

    def ask(self, user, kind="csv", **body):
        return self.client_for(user).post("/export", {"kind": kind, "understood": "yes", "password": PASSWORD, **body})

    def files(self, kind):
        r = self.ask(self.operator, kind)
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        z = zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content)))
        self.assertIsNone(z.testzip())
        return {n: z.read(n) for n in z.namelist()}

    def test_T30_csv_keeps_every_name_and_never_makes_a_formula(self):
        files = self.files("csv")
        rows = list(csv.DictReader(io.StringIO(files["files.csv"].decode("utf-8-sig"), newline="")))
        self.assertEqual(len(rows), len(NAMES))
        for r in rows:
            for v in r.values():
                self.assertNotIn(v[:1], tuple("=+-@＝＋－＠\t\r"))
        plain = {r["相対パス"].removeprefix("'"): int(r["サイズ（バイト）"]) for r in rows}
        self.assertEqual(plain, NAMES)
        hdd, = csv.DictReader(io.StringIO(files["hdds.csv"].decode("utf-8-sig"), newline=""))
        self.assertEqual((hdd["HDD名"], hdd["保管場所"], hdd["状態"], hdd["保持者"], hdd["ファイル数"]),
                         ("'=HYPERLINK(1)", self.hdd.location, "貸出中", "担当者bob", str(len(NAMES))))

    def test_T30_json_lines_has_everything_in_the_original_form(self):
        files = self.files("jsonl")
        rows = [json.loads(x) for x in files["files/0001.jsonl"].splitlines()]
        self.assertEqual({r["path"]: r["size"] for r in rows}, NAMES)
        manifest = json.loads(files["manifest.json"])
        self.assertEqual((manifest["counts"]["files"], manifest["counts"]["hdds"], manifest["counts"]["users"]), (len(NAMES), 1, 3))
        everything = b"".join(files.values()).decode()
        for user in User.objects.all():
            self.assertNotIn(user.password, everything)
        self.assertNotIn("password", files["users/0001.jsonl"].decode().replace("must_change_password", ""))

    def test_T30_history_is_kept(self):
        b"".join(self.ask(self.operator, "csv").streaming_content)
        log = AuditLog.objects.get(action="export.csv")
        self.assertEqual((log.user, log.after), (self.operator, f"HDD 1台、ファイル {len(NAMES)}件"))

    def test_T30_warning_and_password_are_required(self):
        self.assertContains(self.client_for(self.operator).get("/export"), "暗号化されません")
        self.assertContains(self.ask(self.operator, understood=""), "印を付けて")
        self.assertContains(self.ask(self.operator, password="x"), "パスワードが違います")
        self.assertContains(self.ask(self.operator, kind="exe"), "形式を選んで")
        self.assertFalse(AuditLog.objects.filter(action__startswith="export").exists())

    def test_T30_scopes_that_are_not_public_do_not_appear(self):
        Scope.objects.filter(pk=self.scope.pk).update(visibility="private")
        self.assertEqual(export.count(self.operator), (1, 0))
        self.assertNotIn(b"run03", b"".join(self.files("jsonl").values()))
        self.assertNotIn(b"run03", b"".join(self.files("csv").values()))

    def test_T14_members_and_stopped_users_cannot_use_management(self):
        stopped = self.client_for(self.operator)
        User.objects.filter(pk=self.operator.pk).update(is_active=False, session_version=1)
        pages = ("/export", "/backup", "/history", "/users", f"/users/{self.bob.pk}/handover", f"/users/{self.bob.pk}/stop",
                 f"/users/{self.bob.pk}/reset")
        for path in pages:
            for member in (self.alice, self.bob):
                c = self.client_for(member)
                body = {"kind": "csv", "understood": "yes", "password": PASSWORD, "action": "run", "hdd": self.hdd.code, "owner": self.bob.pk}
                self.assertIn(c.get(path).status_code, (403, 405), path)
                self.assertEqual(c.post(path, body).status_code, 405 if path == "/history" else 403, path)
            for r in (stopped.get(path), stopped.post(path, {"password": PASSWORD})):
                self.assertEqual(r.status_code, 302, path)
                self.assertTrue(r["Location"].startswith("/login"))
        self.assertEqual(Hdd.objects.get(pk=self.hdd.pk).owner, self.alice)
        self.assertTrue(User.objects.get(pk=self.bob.pk).is_active)
