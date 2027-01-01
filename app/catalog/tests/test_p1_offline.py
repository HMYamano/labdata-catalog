"""P1：外部へ通信しないこと、応答の安全設定（T13の一部）。"""

import logging
import re
import sys
from pathlib import Path

from django.conf import settings

from .base import AppTestCase

APP_DIR = Path(settings.BASE_DIR)


class OfflineTest(AppTestCase):
    def test_T13_pages_and_scripts_have_no_external_reference(self):
        files = [p for d in ("templates", "static") for p in (APP_DIR / "catalog" / d).rglob("*") if p.is_file()]
        self.assertTrue(files)
        for p in files:
            # 画像（SVG）の形式を示す決まり文句は、通信先ではない
            text = p.read_text(encoding="utf-8").replace('xmlns="http://www.w3.org/2000/svg"', "")
            self.assertIsNone(re.search(r"(https?:)?//[\w.-]+\.\w{2,}|sendBeacon|WebSocket|@import", text), p.name)
            self.assertNotIn("innerHTML", text, p.name)

    def test_T13_csp_limits_every_response_to_same_origin(self):
        c = self.client_for(self.alice)
        for url in ("/", "/hdds", "/hdds/new", "/login", "/static/catalog/style.css"):
            csp = c.get(url)["Content-Security-Policy"]
            self.assertIn("default-src 'none'", csp)
            self.assertNotIn("unsafe", csp)
            self.assertNotIn("http", csp)

    def test_T13_confidential_responses_are_not_cached(self):
        c = self.client_for(self.alice)
        self.assertIn("no-store", c.get("/")["Cache-Control"])
        self.assertIn("no-store", self.post(c, "/api/search", {"q": "a"})["Cache-Control"])

    def test_T13_search_words_cannot_be_put_in_url(self):
        self.assertEqual(self.client_for(self.alice).get("/api/search?q=JO15").status_code, 405)

    def test_P1_static_files(self):
        c = self.client_for(self.alice)
        self.assertIn("text/javascript", c.get("/static/catalog/search.js")["Content-Type"])
        with self.assertLogs("django.security", "ERROR"):  # static の外は渡さない
            self.assertEqual(c.get("/static/../config/settings.py").status_code, 400)

    def test_P1_log_does_not_contain_exception_message(self):
        from config.logs import QuietFormatter

        try:
            raise ValueError("極秘/JO15.tif")
        except ValueError:
            record = logging.LogRecord("x", logging.ERROR, "f", 1, "失敗", (), sys.exc_info())
        text = QuietFormatter().format(record)
        self.assertIn("ValueError", text)
        self.assertNotIn("JO15", text)
