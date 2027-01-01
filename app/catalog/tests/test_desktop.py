"""決定013：HDDの読み取りは、管理用PCのデスクトップアプリの中だけで使える（T03、T05）。"""

import json
import shutil
import socket
import threading
import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from catalog import accounts, local_scan
from catalog.models import User

from .base import PASSWORD, AppTestCase


class WebOnlyTest(AppTestCase):
    """ほかのPCから開くWeb版。"""

    @override_settings(SCAN_ALLOWED=False, DESKTOP=False)
    def test_T05_web_has_no_way_to_register_a_list(self):
        c = self.client_for(self.alice)
        for r in (c.get("/hdds/new"), c.post("/hdds/new", {"name": "x", "location": ""})):
            self.assertContains(r, "管理用のパソコン", status_code=403)
        with override_settings(SCAN_ALLOWED=True):
            hdd = self.make_hdd(self.alice)
        r = self.start(c, hdd)
        self.assertEqual(r.status_code, 403)
        self.assertIn("管理用のパソコン", r.json()["error"])
        page = c.get(f"/hdds/{hdd.code}")
        self.assertNotContains(page, f"/hdds/{hdd.code}/scan")
        self.assertContains(page, "管理用のパソコン")
        self.assertEqual(c.get(f"/hdds/{hdd.code}/scan").status_code, 302)

    @override_settings(DESKTOP=False)
    def test_T05_local_reading_does_not_exist_outside_desktop(self):
        hdd = self.make_hdd(self.alice)
        for path in ("start", "status", "stop", "list"):
            r = self.post(self.client_for(self.alice), f"/api/local/{path}", {"hdd": hdd.code, "id_tail": hdd.code[-4:], "job": 1})
            self.assertEqual(r.status_code, 404, path)


@override_settings(DESKTOP=True, SCAN_ALLOWED=True, DESKTOP_KEY="test-window")
class LocalScanTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice)
        self.c = self.client_for(self.alice)
        self.src = settings.BASE_DIR.parent / "generated" / f"_unittest-{id(self)}-local"
        (self.src / "JO15").mkdir(parents=True)
        (self.src / "JO15" / "run03.tif").write_bytes(b"abc")
        self.addCleanup(shutil.rmtree, self.src)
        self.picked = []
        self.choose(lambda: self.picked.append(1) or str(self.src))

    def choose(self, picker):
        local_scan.picker = picker
        self.addCleanup(setattr, local_scan, "picker", None)

    def begin(self, client=None, tail=None):
        return self.post(client or self.c, "/api/local/start", {"hdd": self.hdd.code, "id_tail": tail or self.hdd.code[-4:]})

    def ended(self, job):
        for _ in range(200):
            s = self.post(self.c, "/api/local/status", {"job": job}).json()
            if s["state"] not in ("picking", "reading"):
                return s
            time.sleep(0.02)
        self.fail("終わらない")

    def test_T03_folder_is_read_on_this_pc_and_returned_as_a_list(self):
        job = self.begin().json()["job"]
        s = self.ended(job)
        self.assertEqual((s["state"], s["files"], s["folders"]), ("done", 1, 1))
        r = self.post(self.c, "/api/local/list", {"job": job})
        rows = [json.loads(x) for x in b"".join(r.streaming_content).decode().splitlines()]
        self.assertEqual((rows[0]["format"], rows[1][:2], rows[-1]["files"]), ("labdata-list", ["JO15/run03.tif", 3], 1))
        # 一覧は、渡したら手元に残さない
        self.assertEqual(self.post(self.c, "/api/local/list", {"job": job}).status_code, 404)

    def test_T05_only_the_owner_can_start_and_see_the_reading(self):
        self.assertEqual(self.begin(self.client_for(self.bob)).status_code, 404)
        self.assertEqual(self.begin(tail="ZZZZ").status_code, 400)
        self.assertEqual(self.picked, [])  # 断ったときは、窓も開かない
        job = self.begin().json()["job"]
        self.ended(job)
        for path in ("status", "stop", "list"):
            self.assertEqual(self.post(self.client_for(self.operator), f"/api/local/{path}", {"job": job}).status_code, 404)

    def test_T03_cancel_and_failure_keep_nothing(self):
        self.choose(lambda: None)
        job = self.begin().json()["job"]
        self.assertEqual(self.ended(job)["state"], "cancelled")
        self.assertEqual(self.post(self.c, "/api/local/list", {"job": job}).status_code, 404)
        self.choose(lambda: str(self.src / "ない"))
        s = self.ended(self.begin().json()["job"])
        self.assertEqual(s["state"], "failed")
        self.assertIn("接続", s["error"])

    def test_T03_second_window_is_not_opened(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.choose(lambda: gate.wait(5) and None)
        job = self.begin().json()["job"]
        self.assertEqual(self.begin().status_code, 409)
        gate.set()
        self.assertEqual(self.ended(job)["state"], "cancelled")

    def test_T03_page_offers_reading_first(self):
        r = self.c.get(f"/hdds/{self.hdd.code}/scan")
        self.assertContains(r, 'id="local"')
        self.assertNotContains(r, "scanner.cmd")


class FirstOperatorTest(TestCase):
    def test_P2_first_operator_is_made_once_with_own_password(self):
        with self.assertRaises(ValidationError):
            accounts.create_first_operator("first", "担当者A", "short")
        self.assertEqual(User.objects.count(), 0)
        user = accounts.create_first_operator("first", "担当者A", PASSWORD)
        self.assertTrue(user.is_operator and user.check_password(PASSWORD) and not user.must_change_password)
        with self.assertRaises(ValidationError):
            accounts.create_first_operator("other", "担当者B", PASSWORD)


class SamePartsTest(SimpleTestCase):
    def test_P6_excluded_names_are_the_same_in_scanner_and_browser(self):
        import re

        core = (Path(settings.BASE_DIR) / "catalog/static/catalog/scan-core.js").read_text(encoding="utf-8")
        names = set(re.findall(r"'([^']+)'", core[core.index("new Set(["):core.index("]);")]))
        self.assertEqual(names, local_scan.scanner().EXCLUDED)


class StartServerTest(SimpleTestCase):
    def test_T13_start_does_not_ask_the_network_for_a_name(self):
        """自分の番号の名前を問い合わせると、Macは周りの機器を探す許可を求め、答えるまでアプリが始まらない。"""
        import desktop

        asked = []
        with mock.patch.object(socket, "getfqdn", lambda *a: asked.append(a) or "x"), \
                mock.patch.object(socket, "gethostbyaddr", lambda *a: asked.append(a) or ("x", [], [])):
            server, url = desktop.start_server()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(asked, [])
        self.assertEqual(url, f"http://127.0.0.1:{server.server_port}")
        self.assertEqual(server.base_environ["SERVER_NAME"], "127.0.0.1")
