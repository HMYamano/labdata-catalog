"""画面の言語（決定021）。日本語と英語。"""

import re
from datetime import timedelta

from django.test import Client, override_settings
from django.utils import timezone

from catalog import history, words
from catalog.models import AuditLog

from .base import AppTestCase

JAPANESE = re.compile(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uff65]+")
EN = {"HTTP_ACCEPT_LANGUAGE": "en-US,en;q=0.9"}


class LanguageTest(AppTestCase):
    def setUp(self):
        super().setUp()
        for u in (self.alice, self.bob, self.operator):  # 名前は利用者が入れるものなので、英字にして見分ける
            u.display_name = u.username.title()
            u.save()

    def make_data(self):
        a, b = self.make_hdd(self.alice, "Images", "Shelf 2"), self.make_hdd(self.bob, "Results", "Shelf 3")
        c = self.client_for(self.alice)
        self.register(self.alice, a, {"2026/run1.tif": 10}, "Whole drive")
        c.post(f"/hdds/{a.code}/record", {"action": "lend", "due_on": (timezone.localdate() + timedelta(days=3)).isoformat()})
        c.post(f"/hdds/{a.code}/edit", {"name": "Images 2", "location": "Shelf 2", "kind": "normal", "old_ids": ""})
        return a, b

    def test_D021_every_page_is_in_english(self):
        a, b = self.make_data()
        for user, pages in ((self.operator, ["/", "/browse", "/hdds", "/hdds?show=attention", "/users", f"/users/{self.alice.pk}/handover", "/history",
                                             "/backup", "/export", "/password", f"/hdds/{a.code}", "/nothing", "/hdds/new"]),
                            (self.alice, [f"/hdds/{a.code}", f"/hdds/{a.code}/edit", f"/hdds/{a.code}/scan", "/users", "/hdds?show=retired"]),
                            (self.bob, [f"/hdds/{b.code}", f"/hdds/{b.code}/scan", f"/hdds/{a.code}"])):
            for url in pages:
                with self.subTest(url=url, user=user.username):
                    text = self.client_for(user).get(url, **EN).content.decode()
                    self.assertIn('<html lang="en">', text)
                    self.assertEqual(JAPANESE.findall(text.replace(">日本語</button>", "")), [])
        text = Client().get("/login", **EN).content.decode()
        self.assertEqual(JAPANESE.findall(text.replace(">日本語</button>", "")), [])

    def test_D021_pages_of_the_app_are_in_english(self):
        with override_settings(DESKTOP=True, DESKTOP_KEY="key"):
            for url in ("/share", "/backup", "/restore", "/hdds/new"):
                with self.subTest(url=url):
                    r = self.client_for(self.operator).get(url, **EN)
                    self.assertEqual(r.status_code, 200)
                    self.assertEqual(JAPANESE.findall(r.content.decode().replace(">日本語</button>", "")), [])

    def test_D021_messages_from_the_server_follow_the_reader(self):
        a, _ = self.make_data()
        c = self.client_for(self.operator)
        self.assertEqual(c.post("/api/search", "x", content_type="application/json", **EN).json()["error"], "The request format is not valid.")
        self.assertEqual(c.post("/api/search", "x", content_type="application/json").json()["error"], "要求の形式が正しくありません。")
        text = c.post(f"/hdds/{a.code}/record", {"action": "lend", "borrower": self.bob.pk}, **EN).content.decode()
        self.assertIn("A loan cannot be recorded while the status is “On loan”.", text)
        r = c.post("/password", {"old_password": "x", "new_password1": "short", "new_password2": "short"}, **EN).content.decode()
        self.assertIn("This password is too short", r)

    def test_D021_button_switches_and_the_choice_is_kept(self):
        c = self.client_for(self.alice)
        self.assertIn('<html lang="ja">', c.get("/hdds").content.decode())
        r = c.post("/language", {"language": "en", "next": "/hdds?show=mine"})
        self.assertRedirects(r, "/hdds?show=mine")
        cookie = r.cookies["django_language"]
        self.assertTrue(cookie["httponly"] and cookie["samesite"] == "Strict" and int(cookie["max-age"]) > 86400 * 300)
        self.assertIn('<html lang="en">', c.get("/hdds", HTTP_ACCEPT_LANGUAGE="ja").content.decode())
        self.assertIn('lang="ja">日本語</button>', c.get("/").content.decode())  # その言語を読む人に分かる名前で出す
        c.post("/language", {"language": "ja", "next": "/"})
        self.assertIn('lang="en">English</button>', c.get("/").content.decode())
        self.assertIn('<html lang="ja">', c.get("/hdds", **EN).content.decode())
        self.assertEqual(c.post("/language", {"language": "en", "next": "https://example.com/"})["Location"], "/")  # 外へは移らない
        self.assertEqual(Client(enforce_csrf_checks=True).post("/language", {"language": "en"}).status_code, 403)

    def test_D021_records_are_japanese_and_shown_in_the_readers_language(self):
        """英語の画面で行った操作も、記録は日本語。表示は、見る人の言語。"""
        a, _ = self.make_data()
        self.client_for(self.alice).post(f"/hdds/{a.code}/record", {"action": "return"}, **EN)
        row = AuditLog.objects.get(action="hdd.return")
        self.assertEqual((row.before, row.after), ("貸出中", "利用可"))
        from django.utils import translation
        with translation.override("en"):
            shown = {x.action: (x.label, x.before, x.after) for x in history.entries(a.code)}
        self.assertEqual(shown["hdd.return"], ("Returned", "On loan", "Available"))
        self.assertRegex(shown["hdd.lend"][2], r"^On loan: Alice, due \d{4}-\d\d-\d\d$")
        self.assertEqual(shown["hdd.edit"][2], "Images 2 / Shelf 2 / Normal")
        self.assertEqual(shown["scan.apply"][2], "1 files")

    def test_D021_unknown_text_is_shown_as_it_is(self):
        from django.utils import translation
        with translation.override("en"):
            for text in ("", "山田", "50%(x)s", "{0}"):
                self.assertEqual(words.show(text), text)
            self.assertEqual(words.show("3件、一致率40%、理由：その他"), "3 files, 40% match, reason: Other")
