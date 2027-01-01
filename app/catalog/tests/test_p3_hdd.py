"""P3：HDDの登録、IDの発行、登録範囲（T01の一部、T05後半）。"""

from unittest import mock

from catalog import ids
from catalog.models import AuditLog, Hdd

from .base import AppTestCase


class HddTest(AppTestCase):
    def test_P3_id_format_uses_only_31_characters(self):
        self.assertEqual(len(set(ids.ALPHABET)), 31)
        for _ in range(200):
            self.assertRegex(ids.new_code(), r"^LAB-[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$")

    def test_P3_duplicate_id_is_generated_again(self):
        a = self.make_hdd(self.alice)
        with mock.patch("catalog.ids.new_code", side_effect=[a.code, a.code, "LAB-ZZZZ-2222"]):
            self.assertEqual(self.make_hdd(self.bob).code, "LAB-ZZZZ-2222")

    def test_T01_same_name_gets_different_ids(self):
        a, b = self.make_hdd(self.alice), self.make_hdd(self.bob)
        self.assertEqual(a.name, b.name)
        self.assertNotEqual(a.code, b.code)
        self.assertEqual((a.owner, b.owner), (self.alice, self.bob))

    def test_P3_preparing_hdd_is_shown_only_to_registrar_and_operator(self):
        hdd = self.make_hdd(self.alice)
        for user, code in ((self.alice, 200), (self.operator, 200), (self.bob, 404)):
            c = self.client_for(user)
            self.assertEqual(c.get(f"/hdds/{hdd.code}").status_code, code)
            self.assertEqual(hdd.code in c.get("/hdds").content.decode(), code == 200)
            self.assertEqual(len(self.search(user, hdd.code)["hdds"]), 1 if code == 200 else 0)
        self.register(self.alice, hdd, {"a.txt": 1})
        self.assertEqual(self.client_for(self.bob).get(f"/hdds/{hdd.code}").status_code, 200)

    def test_T05_others_cannot_change_or_scan(self):
        hdd = self.make_hdd(self.alice)
        scope = self.register(self.alice, hdd, {"a.txt": 1})
        for user in (self.bob, self.operator):  # 運用担当者も、引き継ぐまでは変更できない
            c = self.client_for(user)
            self.assertEqual(c.post(f"/hdds/{hdd.code}/edit", {"name": "x", "location": "y"}).status_code, 403)
            self.assertEqual(c.get(f"/hdds/{hdd.code}/scan").status_code, 403)
            self.assertEqual(self.start(c, hdd, scope_id=scope.pk).status_code, 403)
        self.assertEqual(Hdd.objects.get(pk=hdd.pk).name, "撮像データ")

    def test_T05_others_cannot_touch_a_scan_in_progress(self):
        hdd = self.make_hdd(self.alice)
        scan = self.start(self.client_for(self.alice), hdd).json()["scan"]
        for user in (self.bob, self.operator):
            for action in ("chunks", "finish", "apply", "cancel"):
                r = self.post(self.client_for(user), f"/api/scans/{scan}/{action}", {"index": 0, "files": []})
                self.assertEqual(r.status_code, 404)

    def test_P3_owner_can_rename_and_history_is_kept(self):
        hdd = self.make_hdd(self.alice)
        r = self.client_for(self.alice).post(f"/hdds/{hdd.code}/edit", {"name": "新しい名前", "location": "居室 机"})
        self.assertEqual(r.status_code, 302)
        after = Hdd.objects.get(pk=hdd.pk)
        self.assertEqual((after.name, after.location, after.code), ("新しい名前", "居室 机", hdd.code))
        self.assertIn("撮像データ", AuditLog.objects.get(target=hdd.code, action="hdd.edit").before)

    def test_P3_code_input_is_forgiving(self):
        for s in ("lab-7k3m-9q2d", "LAB7K3M9Q2D", " lab 7k3m 9q2d ", "ＬＡＢ－７Ｋ３Ｍ－９Ｑ２Ｄ"):
            self.assertEqual(ids.parse_code(s), "LAB-7K3M-9Q2D")
        for s in ("", "撮像", "LAB-7K3M", "LAB-0000-1111"):
            self.assertIsNone(ids.parse_code(s))

    def test_P3_names_are_escaped(self):
        hdd = self.make_hdd(self.alice, name="<script>x</script>")
        for url in ("/hdds", f"/hdds/{hdd.code}", f"/hdds/{hdd.code}/scan"):
            self.assertNotIn("<script>x", self.client_for(self.alice).get(url).content.decode())


class LocationHelpTest(AppTestCase):
    def test_T01_form_explains_that_location_is_a_physical_place(self):
        r = self.client_for(self.alice).get("/hdds/new")
        self.assertContains(r, "HDDの現物を置く部屋や棚")
        self.assertContains(r, "パソコンのフォルダの場所ではありません")
