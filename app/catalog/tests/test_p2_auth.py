"""P2：ログイン、利用者の停止、権限の確認（T05前半、決定010）。"""

import re
from datetime import timedelta
from unittest import mock

from django.test import Client
from django.urls import get_resolver
from django.utils import timezone

from catalog.models import AuditLog, User

from .base import PASSWORD, AppTestCase

APIS = ["/api/search", "/api/scans"] + [f"/api/scans/1/{x}" for x in ("chunks", "finish", "apply", "cancel")]


class LoginTest(AppTestCase):
    def login(self, username="alice", password=PASSWORD, ip="127.0.0.1"):
        client = Client()
        return client, client.post("/login", {"username": username, "password": password}, REMOTE_ADDR=ip)

    def test_T05_anonymous_and_stopped_users_get_no_data(self):
        self.register(self.alice, self.make_hdd(self.alice), {"JO15/run03.tif": 1})
        stopped = self.client_for(self.bob)
        User.objects.filter(pk=self.bob.pk).update(is_active=False)
        for c in (Client(), stopped):
            for url in APIS:
                r = self.post(c, url, {"q": "JO15"})
                self.assertEqual(r.status_code, 401, url)
                self.assertEqual(set(r.json()), {"error"})
                self.assertNotIn("JO15", r.content.decode())
            for url in ("/", "/hdds", "/hdds/new", "/users"):
                r = c.get(url)
                self.assertEqual(r.status_code, 302)
                self.assertTrue(r["Location"].startswith("/login"))

    def test_T05_only_known_urls_are_public(self):
        public = {p.name for p in get_resolver().url_patterns if not getattr(p.callback, "login_required", True)}
        # setup と restore は、利用者がまだいないときだけ開ける（test_p10_share.py、test_v1_backup.py）
        self.assertEqual(public, {"login", "language", "static", "setup", "restore"})

    def test_T05_stopped_user_cannot_login(self):
        User.objects.filter(pk=self.bob.pk).update(is_active=False)
        c, r = self.login("bob")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.post(c, "/api/search", {"q": "a"}).status_code, 401)

    def test_P2_five_failures_lock_for_15_minutes(self):
        t = [timezone.now()]
        with mock.patch("catalog.accounts.now", side_effect=lambda: t[0]):
            for _ in range(5):
                self.login(password="まちがい")
            c, r = self.login()
            self.assertNotIn("_auth_user_id", c.session)
            self.assertContains(r, "15分")
            self.assertEqual(self.login("bob")[1].status_code, 302)  # 別の人には影響しない
            self.assertEqual(self.login(ip="127.0.0.2")[1].status_code, 302)  # 別の接続元の本人は入れる
            t[0] += timedelta(minutes=15, seconds=1)
            self.assertEqual(self.login()[1].status_code, 302)

    def test_P2_success_resets_failure_count(self):
        for _ in range(2):
            for _ in range(4):
                self.login(password="x")
            self.assertEqual(self.login()[1].status_code, 302)

    def test_P2_message_does_not_tell_whether_user_exists(self):
        def message(r):
            return re.search(r'<p class="error".*?</p>', r.content.decode(), re.S).group()

        self.assertEqual(message(self.login(password="x")[1]), message(self.login("inai", "x")[1]))

    def test_P2_session_expires_after_60_idle_minutes(self):
        c, _ = self.login()
        t = [timezone.now()]
        with mock.patch("config.middleware.now", side_effect=lambda: t[0]):
            c.get("/")
            for _ in range(3):  # 操作していれば続く
                t[0] += timedelta(minutes=50)
                self.assertEqual(c.get("/").status_code, 200)
            t[0] += timedelta(minutes=61)
            self.assertEqual(c.get("/").status_code, 302)

    def test_P2_login_does_not_redirect_outside(self):
        r = Client().post("/login?next=//example.invalid/", {"username": "alice", "password": PASSWORD})
        self.assertEqual(r["Location"], "/")


class UserAdminTest(AppTestCase):
    def invite(self, **over):
        body = {"username": "carol", "display_name": "担当者C", "password": PASSWORD, **over}
        return self.client_for(self.operator).post("/users", body)

    def test_P2_members_cannot_manage_users(self):
        c = self.client_for(self.alice)
        self.assertEqual(c.get("/users").status_code, 403)
        for url in ("/users", f"/users/{self.bob.pk}/stop", f"/users/{self.bob.pk}/reset"):
            r = c.post(url, {"username": "z", "display_name": "z", "password": PASSWORD})
            self.assertEqual(r.status_code, 403)
        self.assertTrue(User.objects.get(pk=self.bob.pk).is_active)

    def test_P2_invited_user_must_change_temporary_password(self):
        temp = self.invite().context["temporary_password"]
        self.assertGreaterEqual(len(temp), 12)
        c = Client()
        c.post("/login", {"username": "carol", "password": temp})
        self.assertRedirects(c.get("/"), "/password")
        self.assertEqual(self.post(c, "/api/search", {"q": "a"}).status_code, 403)
        r = c.post("/password", {"old_password": temp, "new_password1": temp, "new_password2": temp})
        self.assertEqual(r.status_code, 200)  # 仮パスワードのままにはできない
        c.post("/password", {"old_password": temp, "new_password1": PASSWORD, "new_password2": PASSWORD})
        self.assertEqual(c.get("/").status_code, 200)
        self.assertNotIn(temp, str(list(AuditLog.objects.values())))

    def test_P2_admin_actions_need_password_again(self):
        self.assertEqual(self.invite(password="x").status_code, 200)
        self.assertFalse(User.objects.filter(username="carol").exists())

    def test_P2_stop_resume_reset_and_last_operator(self):
        c, bob = self.client_for(self.operator), self.client_for(self.bob)
        c.post(f"/users/{self.bob.pk}/stop", {"password": PASSWORD})
        self.assertEqual(self.post(bob, "/api/search", {"q": "a"}).status_code, 401)
        c.post(f"/users/{self.bob.pk}/resume", {"password": PASSWORD})
        self.assertEqual(bob.get("/").status_code, 302)  # 停止前のログイン状態は復活しない
        bob = self.client_for(User.objects.get(pk=self.bob.pk))
        self.assertEqual(bob.get("/").status_code, 200)
        c.post(f"/users/{self.bob.pk}/reset", {"password": PASSWORD})
        self.assertEqual(self.post(bob, "/api/search", {"q": "a"}).status_code, 401)
        c.post(f"/users/{self.operator.pk}/stop", {"password": PASSWORD})
        self.assertTrue(User.objects.get(pk=self.operator.pk).is_active)
