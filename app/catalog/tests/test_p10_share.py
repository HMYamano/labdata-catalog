"""P10：共有の条件、アプリの窓の見分け、最初の設定（T05、T13、決定014）。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.test import Client, SimpleTestCase, TestCase, override_settings

from catalog import share, window
from catalog.models import User
from e2e import testcert

from .base import PASSWORD, AppTestCase

DESKTOP = {"DESKTOP": True, "SCAN_ALLOWED": True, "DESKTOP_KEY": "test-window"}
GOOD = {"host": "localhost", "address": "127.0.0.1", "port": "8443", "allow": "127.0.0.0/8"}


class TempData:
    """data/ の代わりに、generated/ の中の空のフォルダを使う。"""

    def use_temp_data(self):
        self.dir = Path(settings.BASE_DIR).parent / "generated" / f"_unittest-{os.getpid()}-{id(self)}-data"
        self.dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.dir)
        change = override_settings(DATA_DIR=self.dir)
        change.enable()
        self.addCleanup(change.disable)


class SettingsTest(SimpleTestCase):
    def test_T05_share_process_never_allows_reading_or_registration(self):
        code = ("from django.conf import settings as s; import json;"
                "print(json.dumps([s.DESKTOP, s.SCAN_ALLOWED, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.ALLOWED_HOSTS]))")
        env = {**os.environ, "LABDATA_SHARE": "1", "LABDATA_DESKTOP": "1", "LABDATA_WEB_SCAN": "1", "LABDATA_SHARE_HOST": "lab.test",
               "LABDATA_DATA_DIR": str(Path(settings.BASE_DIR).parent / "generated" / "settings-check"),
               "DJANGO_SETTINGS_MODULE": "config.settings"}
        r = subprocess.run([sys.executable, "-B", "-c", code], cwd=settings.BASE_DIR, env=env, capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout), [False, False, True, True, ["lab.test"]], r.stderr[-500:])


@override_settings(**DESKTOP)
class WindowKeyTest(AppTestCase):
    def test_T05_only_the_app_window_can_use_the_desktop_server(self):
        outside = Client()
        outside.force_login(self.operator)  # 正しいログイン状態でも、窓の目印がなければ断る
        for url in ("/", "/login", "/hdds", "/share", "/static/catalog/style.css"):
            self.assertEqual(outside.get(url).status_code, 403, url)
        for url in ("/api/search", "/api/local/start", "/api/scans"):
            self.assertEqual(self.post(outside, url).status_code, 403, url)
        self.assertEqual(self.client_for(self.operator).get("/").status_code, 200)

    def test_T05_opening_key_works_only_once(self):
        path = window.ticket_url("http://127.0.0.1:1").removeprefix("http://127.0.0.1:1")
        c = Client()
        self.assertEqual(c.get(path).status_code, 302)
        self.assertTrue(c.cookies[window.COOKIE]["httponly"])
        self.assertEqual(c.get("/login").status_code, 200)
        self.assertEqual(Client().get(path).status_code, 403)
        self.assertEqual(Client().get("/open?key=").status_code, 403)

    @override_settings(DESKTOP_KEY="")
    def test_T05_missing_key_setting_refuses_everyone(self):
        self.assertEqual(self.client_for(self.operator).get("/").status_code, 403)


@override_settings(**DESKTOP)
class SetupTest(TestCase):
    def client_in_window(self):
        c = Client()
        c.cookies[window.COOKIE] = settings.DESKTOP_KEY
        return c

    def test_P2_first_setup_is_a_page_in_the_same_window(self):
        c = self.client_in_window()
        self.assertEqual(c.get("/", follow=True).redirect_chain[-1][0], "/setup")
        body = {"username": "first", "display_name": "担当者A", "password": PASSWORD, "again": "x"}
        self.assertContains(c.post("/setup", body), "2つのパスワードが違います")
        self.assertRedirects(c.post("/setup", {**body, "again": PASSWORD}), "/")
        self.assertEqual(c.get("/setup").status_code, 404)  # 2回目は開けない
        self.assertEqual(c.post("/setup", {**body, "username": "z", "again": PASSWORD}).status_code, 404)

    def test_T05_setup_does_not_exist_outside_the_app(self):
        with override_settings(DESKTOP=False):
            self.assertEqual(Client().get("/setup").status_code, 404)

    def test_T07_restored_operator_sets_a_new_password(self):
        User.objects.create(username="ope", display_name="担当者A", is_operator=True, password=make_password(None))
        User.objects.create(username="mem", display_name="担当者B", password=make_password(None))
        c = self.client_in_window()
        self.assertNotContains(c.get("/setup"), "mem")
        body = {"password": PASSWORD, "again": PASSWORD}
        self.assertEqual(c.post("/setup", {**body, "operator": "mem"}).status_code, 200)
        self.assertRedirects(c.post("/setup", {**body, "operator": "ope"}), "/")


@override_settings(**DESKTOP)
@skipUnless(testcert.OPENSSL, "openssl がないため飛ばす")
class ShareTest(TempData, AppTestCase):
    def setUp(self):
        super().setUp()
        self.use_temp_data()
        self.c = self.client_for(self.operator)

    def act(self, action, **body):
        return self.c.post("/share", {"action": action, "password": PASSWORD, **body})

    def give(self, cert, key):
        with open(cert, "rb") as a, open(key, "rb") as b:
            return self.act("certificate", cert=a, key=b)

    def test_T05_share_page_is_only_for_operators_in_the_app(self):
        self.assertEqual(self.client_for(self.alice).get("/share").status_code, 403)
        with override_settings(DESKTOP=False):
            self.assertEqual(self.c.get("/share").status_code, 404)
            self.assertEqual(self.act("start").status_code, 404)

    def test_T13_sharing_is_off_and_cannot_start_until_everything_is_ready(self):
        self.assertContains(self.c.get("/share"), "共有していません")
        with mock.patch("subprocess.Popen") as popen:
            self.assertContains(self.act("start"), "設定がまだです")
            self.assertEqual(self.act("config", **GOOD).status_code, 302)
            self.assertContains(self.act("start"), "証明書と秘密鍵が、まだありません")
            popen.assert_not_called()

    def test_T13_password_is_needed_except_for_stopping(self):
        self.assertContains(self.act("config", **GOOD | {"password": "x"}), "パスワードが違います")
        self.assertEqual(share.load(), {})
        self.assertEqual(self.act("stop", password="").status_code, 302)

    def test_T13_lan_address_also_needs_a_certificate(self):
        self.assertEqual(self.act("config", **GOOD | {"address": "192.168.1.20", "allow": "192.168.1.0/24"}).status_code, 302)
        self.assertEqual(share.problems(), ["証明書と秘密鍵が、まだありません。"])

    def test_T13_bad_settings_are_refused(self):
        for bad in ({"address": "0.0.0.0"}, {"address": "::"}, {"host": "a b"}, {"host": ""}, {"port": "80"}, {"port": "x"},
                    {"allow": ""}, {"allow": "0.0.0.0/0"}, {"allow": "なに"}):
            self.assertEqual(self.act("config", **GOOD | bad).status_code, 200, bad)
        self.assertEqual(share.load(), {})

    def test_T13_certificate_is_checked_before_it_is_used(self):
        self.act("config", **GOOD)
        good = testcert.make(self.dir / "good", "localhost")
        other = testcert.make(self.dir / "other", "other.test")
        expired = testcert.make(self.dir / "expired", "localhost", begin="20200101000000Z", end="20210101000000Z")
        for pair, message in ((other, "名前が"), (expired, "期限が切れています"), ((good[0], other[1]), "組が正しくない"),
                              ((good[1], good[1]), "組が正しくない")):
            self.assertContains(self.give(*pair), message)
            self.assertFalse((self.dir / "share" / "cert.pem").exists())
        self.assertEqual(self.give(*good).status_code, 302)
        self.assertEqual(share.problems(), [])
        self.assertFalse((self.dir / "share" / "trial").exists())
        self.assertContains(self.c.get("/share"), "まだ信頼されていない証明書")
        self.assertContains(self.give(*other), "名前が")  # 正しくないものでは、今の証明書を替えない
        self.assertEqual(share.problems(), [])

    def test_T13_operator_is_warned_30_days_before_expiry(self):
        from datetime import UTC, datetime, timedelta

        self.act("config", **GOOD)
        end = (datetime.now(UTC) + timedelta(days=20, hours=1)).strftime("%Y%m%d%H%M%SZ")
        self.give(*testcert.make(self.dir / "soon", "localhost", end=end))
        self.assertContains(self.c.get("/"), "あと20日")
        self.assertNotContains(self.client_for(self.alice).get("/"), "あと20日")
