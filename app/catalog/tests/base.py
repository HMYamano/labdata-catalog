"""試験の共通部品。名前はすべて架空。"""

import faulthandler
import json
import os

from django.conf import settings
from django.test import Client, TestCase

from catalog import window
from catalog.models import Hdd, Scan, User

PASSWORD = "tanuki-no-kasa-88"
if os.environ.get("LABDATA_TEST_LIMIT"):  # tools/test_all.py から動かしたとき：止まったら、その場所を出して終わる
    faulthandler.dump_traceback_later(int(os.environ["LABDATA_TEST_LIMIT"]), exit=True)


def make_user(username, **extra):
    extra.setdefault("display_name", f"担当者{username}")
    return User.objects.create_user(username=username, password=PASSWORD, **extra)


class AppTestCase(TestCase):
    def setUp(self):
        self.alice = make_user("alice")
        self.bob = make_user("bob")
        self.operator = make_user("ope", is_operator=True)

    def client_for(self, user):
        c = Client()
        c.cookies[window.COOKIE] = settings.DESKTOP_KEY  # アプリの窓の目印。デスクトップ以外では空
        c.force_login(user)
        return c

    def post(self, client, url, data=None):
        return client.post(url, json.dumps(data or {}), content_type="application/json")

    def make_hdd(self, user, name="撮像データ", location="実験室 棚2"):
        before = list(Hdd.objects.values_list("code", flat=True))
        r = self.client_for(user).post("/hdds/new", {"name": name, "location": location})
        self.assertEqual(r.status_code, 302)
        return Hdd.objects.exclude(code__in=before).get()

    def start(self, client, hdd, scope_name="全体", scope_id=None, tail=None):
        body = {"hdd": hdd.code, "id_tail": tail or hdd.code[-4:]}
        body.update({"scope_id": scope_id} if scope_id else {"scope_name": scope_name})
        return self.post(client, "/api/scans", body)

    def send(self, client, scan_id, files, chunk=20, unreadable=()):
        """files は {相対パス: サイズ} か [(パス, サイズ, 更新日時)]。分割して送り、finish の応答を返す。"""
        if isinstance(files, dict):
            files = [(p, s, 1_700_000_000_000) for p, s in files.items()]
        parts = [files[i:i + chunk] for i in range(0, len(files), chunk)]
        for i, part in enumerate(parts):
            r = self.post(client, f"/api/scans/{scan_id}/chunks", {"index": i, "files": part})
            self.assertEqual(r.status_code, 200, r.content)
        return self.post(client, f"/api/scans/{scan_id}/finish", {
            "chunks": len(parts), "total": len(files),
            "unreadable": [{"path": p, "kind": "folder", "error": "NotFoundError"} for p in unreadable]})

    def register(self, user, hdd, files, scope_name="全体"):
        """初回登録を最後まで行う。"""
        c = self.client_for(user)
        r = self.start(c, hdd, scope_name)
        self.assertEqual(r.status_code, 200, r.content)
        scan_id = r.json()["scan"]
        r = self.send(c, scan_id, files)
        self.assertEqual(r.status_code, 200, r.content)
        r = self.post(c, f"/api/scans/{scan_id}/apply")
        self.assertEqual(r.status_code, 200, r.content)
        return Scan.objects.get(pk=scan_id).scope

    def search(self, user, q, **extra):
        r = self.post(self.client_for(user), "/api/search", {"q": q, **extra})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def paths(self, user, q, **extra):
        return [row["path"] for row in self.search(user, q, **extra)["rows"]]
