"""v1.0：カタログの保存、検証、世代、別のDBへの復元（T07、T11、T12、T15、T29の一部）。暗号化も本物（age形式）を使う。"""

import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.utils import timezone

from catalog import backup, catalogfile, custody, window
from catalog.models import AuditLog, Hdd, User

from .base import PASSWORD, AppTestCase

ROOT = settings.BASE_DIR.parent


class BackupCase(AppTestCase):
    def setUp(self):
        super().setUp()
        self.dir = ROOT / "generated" / f"_unittest-{os.getpid()}-{id(self)}-backup"
        self.media, self.data = self.dir / "media", self.dir / "data"
        self.media.mkdir(parents=True)
        self.data.mkdir()
        self.addCleanup(shutil.rmtree, self.dir)
        o = override_settings(DATA_DIR=self.data)
        o.enable()
        self.addCleanup(o.disable)
        # 復元のときだけ作る2つ目のDBを、Djangoの試験の見張りに許してもらう
        p = mock.patch.object(type(self), "databases", frozenset({"default", "restore"}))
        p.start()
        self.addCleanup(p.stop)
        self.hdd = self.make_hdd(self.alice)
        self.scope = self.register(self.alice, self.hdd, {f"JO15/run{i:02d}.TIF": i for i in range(30)})
        copy = self.make_hdd(self.bob, "控え")
        self.register(self.bob, copy, {"JO15/run03.TIF": 3, "ﾃﾞｰﾀ/結果.csv": 9})
        Hdd.objects.filter(pk=copy.pk).update(kind=Hdd.BACKUP)
        custody.lend(self.alice, self.hdd, self.bob, timezone.localdate())
        User.objects.filter(pk=self.bob.pk).update(is_active=False)

    def prepare(self):
        """保存先と鍵を決める。復旧鍵を返す。"""
        backup.set_destination(str(self.media))
        secret = backup.new_recovery_key()
        backup.confirm_recovery_key(secret)
        return secret

    def saved(self):
        return sorted(p.name for p in self.media.iterdir())

    def restore(self, secret, data=None):
        data = data if data is not None else (self.media / self.saved()[-1]).read_bytes()
        return backup.restore(io.BytesIO(data), len(data), secret)

    def leftovers(self):
        return [p for p in (self.data / "restored").glob("*")] if (self.data / "restored").exists() else []


class RoundTripTest(BackupCase):
    def test_T07_T11_restored_catalog_is_the_same_on_another_pc(self):
        secret = self.prepare()
        backup.run()
        expected = json.loads(json.dumps(self.search(self.operator, "run03", backup=True)))
        # 別のPCの代わりに、別のデータの置き場所へ復元する。渡すのは、保存ファイルと復旧鍵だけ
        other = self.dir / "other"
        other.mkdir()
        with override_settings(DATA_DIR=other):
            found = self.restore(secret)
            self.assertEqual(found["kinds"], {"hdds": {"backup": 1, "normal": 1}, "files": {"backup": 2, "normal": 30}})
            self.assertFalse((other / "active-db").exists())  # 確かめるだけでは、切り替わらない
            backup.switch()
        out = self.run_code(other, f"""
import json
from django.contrib.sessions.models import Session
from catalog import accounts, catalogfile
from catalog.models import *
from catalog.search import search
print(json.dumps(search(User.objects.get(username="ope"), "run03", backup=True)))
print(Session.objects.count(), accounts.needs_setup(), [u.has_usable_password() for u in User.objects.all()])
print([(u.username, u.is_operator, u.is_active) for u in User.objects.order_by("pk")])
rows = [[t, r] for t, r in catalogfile._rows("default", None)]
print(json.dumps(rows))
""").splitlines()
        self.assertEqual(json.loads(out[0]), expected)
        self.assertEqual(out[1], "0 True [False, False, False]")
        self.assertEqual(out[2], "[('alice', False, True), ('bob', False, False), ('ope', True, True)]")
        self.assertEqual(json.loads(out[3]), json.loads(json.dumps([[t, r] for t, r in catalogfile._rows("default", None)])))

    def run_code(self, data, code):
        env = {**os.environ, "LABDATA_DATA_DIR": str(data), "PYTHONUTF8": "1", "DJANGO_SETTINGS_MODULE": "config.settings"}
        r = subprocess.run([sys.executable, "-B", "-c", "import django; django.setup()\n" + code], cwd=settings.BASE_DIR, env=env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return r.stdout.strip()

    def test_T07_secrets_are_not_in_the_catalog(self):
        whole = b"".join(catalogfile.tar(catalogfile.parts()))
        for user in User.objects.all():
            self.assertNotIn(user.password.encode(), whole)
        for s in Session.objects.all():
            self.assertNotIn(s.session_key.encode(), whole)
        with tarfile.open(fileobj=io.BytesIO(whole)) as t:  # 一般的なtarとして読める
            names = t.getnames()
        self.assertEqual((names[0], names[-1]), ("format.json", "manifest.json"))

    def test_T12_wrong_key_damage_truncation_and_unknown_version_are_refused(self):
        secret = self.prepare()
        backup.run()
        good = (self.media / self.saved()[0]).read_bytes()
        middle = len(good) // 2
        plain = b"".join(catalogfile.tar(catalogfile.parts()))
        future = plain.replace(b'"version": 1', b'"version": 2')
        changed = plain.replace(b"run03", b"run99", 1)
        short = plain[:len(plain) // 2]

        def pack(data):
            out = io.BytesIO()
            backup.encrypt(io.BytesIO(data), out, [backup.recipient(secret)])
            return out.getvalue()

        long = pack(plain + bytes(300_000))  # 中身を読み終えたあとの、別の区切りだけが壊れている
        cases = {
            "中身のあとの破損": (secret, long[:-1] + bytes([long[-1] ^ 1]), "壊れています"),
            "鍵違い": (backup.new_key()[0], good, "復旧鍵が違う"),
            "鍵の形が違う": ("x", good, "復旧鍵が違う"),
            "破損": (secret, good[:middle] + bytes([good[middle] ^ 1]) + good[middle + 1:], "壊れています"),
            "末尾欠落": (secret, good[:-40], "壊れています"),
            "最後の区切りだけ欠落": (secret, good[:-44], "壊れています"),
            "空": (secret, b"", "壊れています"),
            "未対応の版": (secret, pack(future), "この版のアプリでは読めない"),
            "目録と違う": (secret, pack(changed), "目録と合いません"),
            "中身が途中で切れている": (secret, pack(short), "切れています"),
            "別の形式": (secret, pack(b"hello" * 500), "壊れているか"),
        }
        before = list(Hdd.objects.values_list())
        for name, (key, data, message) in cases.items():
            with self.subTest(name), self.assertRaises(backup.BackupError) as e:
                self.restore(key, data)
            self.assertIn(message, str(e.exception), name)
            self.assertEqual(self.leftovers(), [], name)  # 平文の作業ファイルを残さない
            self.assertEqual(backup.pending(), {}, name)
        self.assertEqual(list(Hdd.objects.values_list()), before)
        for p in self.data.rglob("*"):  # 鍵は、どのファイルにも残らない
            if p.is_file():
                self.assertNotIn(secret.encode(), p.read_bytes(), p.name)

    def test_T12_broken_references_and_counts_are_refused(self):
        secret = self.prepare()
        real = catalogfile._rows

        def damage(table, change):
            def rows(using, scopes):
                for name, row in real(using, scopes):
                    yield name, ({**row, **change} if name == table else row)
            return rows

        for table, change in (("hdds", {"owner_id": 999}), ("files", {"scan": 999}), ("scans", {"file_count": 7}),
                              ("users", {"is_active": "たぶん"}), ("loans", {"extra": 1})):
            with mock.patch.object(catalogfile, "_rows", damage(table, change)):
                data = io.BytesIO()
                backup.encrypt(io.BytesIO(b"".join(catalogfile.tar(catalogfile.parts()))), data, [backup.recipient(secret)])
            with self.subTest(table), self.assertRaises(backup.BackupError):
                self.restore(secret, data.getvalue())
            self.assertEqual(self.leftovers(), [])


class FailureTest(BackupCase):
    def failed(self, text):
        with self.assertRaises(backup.BackupError) as e:
            backup.run()
        self.assertIn(text, str(e.exception))
        page = self.client_for(self.operator).get("/backup")
        self.assertContains(page, text)
        self.assertContains(page, "失敗")
        return page

    def test_T15_full_or_missing_media_is_shown_as_failure_and_old_copy_remains(self):
        secret = self.prepare()
        backup.run()
        first, success = self.saved(), backup.status()["last_success"]
        real = os.fsync

        def full(fd):
            raise OSError(errno.ENOSPC, "x")

        with mock.patch.object(backup.os, "fsync", full):
            self.failed("空き容量が足りません")
        self.assertEqual(self.saved(), first)  # 途中のファイルも残らない
        self.assertIs(os.fsync, real)
        self.media.rename(self.dir / "pulled")
        self.failed("媒体がつながっているか")
        (self.dir / "pulled").rename(self.media)
        self.assertEqual(backup.status()["last_success"], success)
        self.assertEqual(self.restore(secret)["counts"]["files"], 32)

    def test_T15_copy_that_cannot_be_read_back_is_not_accepted(self):
        self.prepare()
        with mock.patch.object(backup, "encrypt", lambda r, w, k: w.write(b"{}\n")):
            self.failed("壊れています")
        self.assertEqual(self.saved(), [])

    def test_T15_file_held_for_a_moment_by_another_program_is_not_a_failure(self):
        """書いた直後のファイルを、ウイルス対策などが一瞬つかむことがある。"""
        self.prepare()
        real, calls = os.rename, []

        def held(*args):
            calls.append(args)
            if len(calls) < 3:
                raise PermissionError(13, "x")
            return real(*args)

        with mock.patch.object(backup.os, "rename", held):
            backup.run()
        self.assertEqual(len(self.saved()), 1)
        self.assertTrue(self.saved()[0].endswith("-v1.labcat"))

    def test_T15_warning_after_three_days(self):
        self.prepare()
        self.assertIn("一度も成功していません", backup.warning())
        backup.run()
        self.assertEqual(backup.warning(), "")
        later = timezone.now() + timedelta(days=3, minutes=1)
        with mock.patch.object(backup.timezone, "now", return_value=later):
            self.assertIn("3日間成功していません", backup.warning())
            self.assertTrue(backup.due())
        self.assertFalse(backup.due())
        self.assertNotContains(self.client_for(self.alice).get("/"), "バックアップが")

    def test_T15_generations_are_seven_days_and_twelve_months(self):
        days = [timezone.now() - timedelta(days=n) for n in range(500)]
        names = [d.strftime(f"labdata-%Y%m%d-{h}-v1.labcat") for d in days for h in ("010000", "230000")]
        keep = backup.to_keep(names)
        self.assertTrue(all("-230000-" in n for n in keep))
        self.assertEqual(len({n[8:16] for n in keep} & {d.strftime("%Y%m%d") for d in days[:7]}), 7)
        self.assertEqual(len({n[8:14] for n in keep}), 12)

    def test_T15_only_our_own_files_are_cleaned_up(self):
        self.prepare()
        for name in ("大事なメモ.txt", "labdata-20200101-000000-v1.labcat", "labdata-20200101-010000-v1.labcat",
                     "labdata-20200103-000000-v1.labcat.partial", "labdata-20200104-memo.labcat"):
            (self.media / name).write_bytes(b"x")
        backup.run()
        left = self.saved()
        self.assertIn("大事なメモ.txt", left)
        self.assertIn("labdata-20200104-memo.labcat", left)
        self.assertNotIn("labdata-20200101-000000-v1.labcat", left)  # 同じ日の、早いほう
        self.assertIn("labdata-20200101-010000-v1.labcat", left)
        self.assertNotIn("labdata-20200103-000000-v1.labcat.partial", left)


class AgeTest(BackupCase):
    def test_T12_saved_file_is_age_and_shows_nothing(self):
        self.prepare()
        backup.run()
        data = (self.media / self.saved()[0]).read_bytes()
        self.assertTrue(data.startswith(b"age-encryption.org/v1\n-> X25519 "))
        for word in (b"run03", b"alice", b"format.json", self.hdd.code.encode()):
            self.assertNotIn(word, data)

    def test_T12_both_keys_open_it_and_the_written_key_may_have_spaces(self):
        secret = self.prepare()
        backup.run()
        server = (self.data / "backup" / "server.key").read_text()
        spaced = " ".join(secret[i:i + 6] for i in range(0, len(secret), 6)).lower()  # 紙の控えの写し方の揺れ
        for key in (server, spaced):
            with (self.media / self.saved()[0]).open("rb") as f:
                out = io.BytesIO()
                backup.decrypt(f, out, key)
            self.assertIn(b"format.json", out.getvalue()[:200])

    def test_T15_reason_of_a_full_disk_survives_the_encryption(self):
        class Full(io.RawIOBase):
            def writable(self):
                return True

            def write(self, b):
                raise OSError(errno.ENOSPC, "x")

        with self.assertRaises(OSError) as e:
            backup.encrypt(io.BytesIO(b"x" * 300_000), Full(), [backup.new_key()[1]])
        self.assertEqual(e.exception.errno, errno.ENOSPC)

    def test_T29_catalog_opens_without_this_app(self):
        """アプリのコードもDjangoも読み込まず、age形式の部品、tar、JSONだけで開く。ageのコマンドでの確認は、人が行う。"""
        secret = self.prepare()
        backup.run()
        code = """
import io, json, sys, tarfile
import pyrage
out = io.BytesIO()
with open(sys.argv[1], "rb") as f:
    pyrage.decrypt_io(f, out, [pyrage.x25519.Identity.from_str(sys.stdin.read())])
out.seek(0)
rows = {}
with tarfile.open(fileobj=out) as t:
    for m in t:
        if m.name.endswith(".jsonl"):
            rows.setdefault(m.name.split("/")[0], []).extend(json.loads(x) for x in t.extractfile(m).read().splitlines())
    counts = json.loads(t.extractfile("manifest.json").read())["counts"]
assert "django" not in sys.modules
print(json.dumps([{k: len(v) for k, v in rows.items()}, counts, [r["path"] for r in rows["files"]]]))
"""
        r = subprocess.run([sys.executable, "-B", "-I", "-c", code, str(self.media / self.saved()[0])], input=secret, cwd=self.dir,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        found, counts, paths = json.loads(r.stdout)
        self.assertEqual(found, {k: v for k, v in counts.items() if v})
        self.assertEqual((found["hdds"], found["files"]), (2, 32))
        self.assertIn("ﾃﾞｰﾀ/結果.csv", paths)


@override_settings(DESKTOP=True, SCAN_ALLOWED=True, DESKTOP_KEY="test-window")
class ScreenTest(BackupCase):
    def act(self, action, **body):
        return self.client_for(self.operator).post("/backup", {"action": action, "password": PASSWORD, **body})

    def test_T07_key_is_shown_once_and_must_be_confirmed(self):
        self.assertEqual(self.act("folder", destination=str(self.media)).status_code, 302)
        secret = self.act("key").context["secret"]
        self.assertContains(self.act("run"), "復旧鍵がまだありません")
        self.assertContains(self.act("confirm", recovery=backup.new_key()[0]), "作ったものと違います")
        self.assertEqual(self.act("confirm", recovery=f" {secret} ").status_code, 302)
        self.assertNotContains(self.client_for(self.operator).get("/backup"), secret)
        self.assertEqual(self.act("run").status_code, 302)
        self.assertEqual(len(self.saved()), 1)
        self.assertFalse(AuditLog.objects.filter(after__contains=secret).exists())

    def test_T07_bad_destinations_are_refused(self):
        for bad in ("", "media", str(self.media / "ない"), str(self.data), Path(self.data).anchor):
            with self.assertRaises(backup.BackupError):
                backup.set_destination(bad)

    def test_T07_top_of_a_mounted_media_is_refused(self):
        """Macでは、つないだ媒体の一番上が /Volumes/名前 になり、フォルダと区別が付かない。"""
        with mock.patch.object(backup.os.path, "ismount", lambda p: Path(p) == self.media), self.assertRaises(backup.BackupError):
            backup.set_destination(str(self.media))

    def test_T07_settings_are_saved_even_if_the_file_is_busy_for_a_moment(self):
        """Windowsでは、ウイルス対策などが開いている一瞬、ファイルを入れ替えられない。"""
        real, left = os.replace, [1, 1]

        def busy(a, b):
            if left:
                left.pop()
                raise PermissionError(13, "x")
            real(a, b)

        with mock.patch("os.replace", busy):
            backup.set_destination(str(self.media))
        self.assertEqual(backup.config()["destination"], str(self.media))
        with mock.patch("filelock.TRIES", 2), mock.patch("os.replace", side_effect=PermissionError(13, "x")), \
                self.assertRaises(PermissionError):  # ずっと使われていれば、失敗として伝える
            backup.set_destination(str(self.media))

    def test_T07_same_media_is_told_from_the_device(self):
        backup.set_destination(str(self.media))
        self.assertTrue(backup.same_drive())
        with mock.patch.object(backup, "_device", lambda p: str(p)):
            self.assertFalse(backup.same_drive())

    def test_T14_restore_and_settings_are_only_in_the_app_and_for_the_operator(self):
        for member in (self.alice,):
            c = self.client_for(member)
            for path in ("/restore", "/backup"):
                self.assertEqual(c.get(path).status_code, 403)
                self.assertEqual(c.post(path, {"action": "switch", "password": PASSWORD}).status_code, 403)
        anonymous = Client()
        anonymous.cookies[window.COOKIE] = settings.DESKTOP_KEY
        self.assertRedirects(anonymous.get("/restore"), "/login", fetch_redirect_response=False)
        with override_settings(DESKTOP=False):
            c = self.client_for(self.operator)
            self.assertEqual(c.get("/restore").status_code, 404)
            self.assertEqual(c.post("/restore", {"action": "switch", "password": PASSWORD}).status_code, 404)
            self.assertEqual(c.get("/backup").status_code, 200)
            self.assertEqual(c.post("/backup", {"action": "run", "password": PASSWORD}).status_code, 404)

    def test_T07_restore_on_the_page_keeps_the_current_database(self):
        secret = self.prepare()
        backup.run()
        file = SimpleUploadedFile("a.labcat", (self.media / self.saved()[0]).read_bytes())
        c = self.client_for(self.operator)
        r = c.post("/restore", {"action": "check", "password": PASSWORD, "recovery": backup.new_key()[0], "file": file})
        self.assertContains(r, "復旧鍵が違う")
        file.seek(0)
        self.assertEqual(c.post("/restore", {"action": "check", "password": PASSWORD, "recovery": secret, "file": file}).status_code, 302)
        self.assertContains(c.get("/restore"), "30件")
        self.assertContains(c.post("/restore", {"action": "switch", "password": "x"}), "パスワードが違います")
        self.assertFalse((self.data / "active-db").exists())
        self.assertContains(c.post("/restore", {"action": "switch", "password": PASSWORD}), "開き直して")
        self.assertRegex((self.data / "active-db").read_text(), r"^restored/labdata-\d{8}-\d{6}\.sqlite3$")
        self.assertEqual(Hdd.objects.count(), 2)

    def test_T07_cancelled_restore_leaves_nothing(self):
        secret = self.prepare()
        backup.run()
        self.restore(secret)
        self.assertEqual(len(self.leftovers()), 1)
        self.client_for(self.operator).post("/restore", {"action": "discard"})
        self.assertEqual(self.leftovers(), [])
