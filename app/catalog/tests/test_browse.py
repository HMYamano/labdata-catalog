"""決定020「フォルダで見る」：検索せずに、HDDの中のフォルダをたどる（T05、T09、T13、T14と同じ決まりを守る）。"""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from catalog import browse
from catalog.models import File, Hdd, Scope

from .base import AppTestCase

FILES = {"メモ.txt": 5, "2026/JO15/run01.tif": 10, "2026/JO15/run02.tif": 20, "2026/JO15/図/a.png": 1, "2026/一覧.csv": 3,
         "2026-予備/run.tif": 7, "2026_x/run.tif": 8, "%/_.txt": 9, "a'b/c.txt": 1}


class BrowseTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice, "撮像データ")
        self.scope = self.register(self.alice, self.hdd, FILES)

    def look(self, user=None, expect=200, **body):
        r = self.post(self.client_for(user or self.bob), "/api/browse", {"hdd": self.hdd.code, **body})
        self.assertEqual(r.status_code, expect, r.content)
        return r.json()

    def names(self, **body):
        r = self.look(**body)
        return [(f["name"], f["files"]) for f in r["folders"]], [f["name"] for f in r["files"]]

    def test_D020_each_folder_shows_only_what_is_directly_inside(self):
        self.assertEqual(self.names(), ([("%", 1), ("2026", 4), ("2026-予備", 1), ("2026_x", 1), ("a'b", 1)], ["メモ.txt"]))
        self.assertEqual(self.names(path="2026"), ([("JO15", 3)], ["一覧.csv"]))  # 名前が似た「2026-予備」を混ぜない
        self.assertEqual(self.names(path="2026/JO15"), ([("図", 1)], ["run01.tif", "run02.tif"]))
        self.assertEqual(self.names(path="%"), ([], ["_.txt"]))
        self.assertEqual(self.names(path="a'b"), ([], ["c.txt"]))
        f = self.look(path="2026/JO15")["files"][1]
        self.assertEqual((f["size"], f["path"], f["carried"]), (20, "2026/JO15/run02.tif", False))

    def test_D020_missing_folder_is_404_and_bad_requests_are_400(self):
        for path in ("ない", "2026/JO", "メモ.txt", "2026/", "/2026"):
            self.look(path=path, expect=404)
        for body in ({"path": 1}, {"path": "a\x00"}, {"offset": -1}, {"offset": True}, {"scope": "x"}, {"hdd": 5}):
            self.look(expect=400, **body)
        self.assertEqual(self.client_for(self.bob).get("/api/browse?path=2026").status_code, 405)  # 名前をURLに残さない

    def test_D020_long_folder_is_sent_in_parts_without_gaps(self):
        files = {f"多い/{i:04d}.txt": i for i in range(browse.PAGE_SIZE + 7)} | {f"多い/中{i}/x": 1 for i in range(5)}
        self.hdd = self.make_hdd(self.alice, "多いHDD")
        self.register(self.alice, self.hdd, files)
        got, offset = [], 0
        while offset is not None:
            r = self.look(path="多い", offset=offset)
            got += [x["name"] for x in r["folders"] + r["files"]]
            self.assertEqual((r["folder_count"], r["file_count"]), (5, browse.PAGE_SIZE + 7))
            offset = r["next"]
        self.assertEqual(got, [f"中{i}" for i in range(5)] + [f"{i:04d}.txt" for i in range(browse.PAGE_SIZE + 7)])

    def test_D020_scopes_are_chosen_first_when_there_are_two(self):
        self.assertEqual(self.look()["scope"]["name"], "全体")
        second = self.register(self.alice, self.hdd, {"追加/b.txt": 1}, scope_name="追加分")
        r = self.look()
        self.assertEqual(([s["name"] for s in r["scopes"]], r["scope"]), (["全体", "追加分"], None))
        self.assertEqual(self.names(scope=second.pk), ([("追加", 1)], []))

    def test_D020_unreadable_places_are_shown_in_their_folder(self):
        scan = self.scope.current_scan
        scan.unreadable = [{"path": "2026/権限なし", "kind": "folder", "error": "x"}, {"path": "", "kind": "folder", "error": "x"}]
        scan.save()
        self.assertEqual(self.look()["unreadable"], [])
        self.assertEqual(self.look(path="2026")["unreadable"], ["権限なし"])

    def test_T05_T14_hidden_hdd_and_scope_cannot_be_browsed(self):
        other = self.make_hdd(self.alice, "別のHDD")
        elsewhere = self.register(self.alice, other, {"別/x": 1})
        self.look(scope=elsewhere.pk, expect=404)  # ほかのHDDの範囲を、このHDDとして開けない
        Scope.objects.filter(pk=self.scope.pk).update(visibility="?")
        self.look(expect=404)
        self.look(scope=self.scope.pk, expect=404)
        self.assertNotIn(self.hdd.code, self.client_for(self.bob).get("/browse").content.decode())
        self.assertEqual(self.names(user=self.alice)[1], ["メモ.txt"])
        Scope.objects.update(visibility=Scope.EVERYONE)
        Hdd.objects.filter(pk=self.hdd.pk).update(status=Hdd.PREPARING)
        self.look(expect=404)
        self.assertEqual(self.client.post("/api/browse", "{}", content_type="application/json").status_code, 401)
        self.assertEqual(self.client.get("/browse").status_code, 302)

    def test_D020_old_and_unfinished_lists_are_not_shown(self):
        c = self.client_for(self.alice)
        scan = self.start(c, self.hdd, scope_id=self.scope.pk).json()["scan"]
        self.send(c, scan, {"途中/x.txt": 1})
        self.assertNotIn("途中", [n for n, _ in self.names()[0]])

    def test_T09_backup_and_retired_hdds_can_be_chosen(self):
        Hdd.objects.filter(pk=self.hdd.pk).update(kind=Hdd.BACKUP, status=Hdd.RETIRED)
        empty = self.make_hdd(self.alice, "まだ空のHDD")
        page = self.client_for(self.alice).get(f"/browse?hdd={self.hdd.code}").content.decode()
        for word in (self.hdd.code, "バックアップ", "退役"):
            self.assertIn(word, page)
        self.assertNotIn(empty.code, page)
        self.assertIn("メモ.txt", self.names()[1])
        self.assertIn(f"/browse?hdd={self.hdd.code}", self.client_for(self.bob).get(f"/hdds/{self.hdd.code}").content.decode())

    def test_D020_listing_uses_the_index_of_the_hdd(self):
        """ほかのHDDの行を読まない。件数が増えても遅くならないように。"""
        with CaptureQueriesContext(connection) as q:
            self.look(path="2026")
        for sql in [x["sql"] for x in q if "catalog_file" in x["sql"]]:
            with connection.cursor() as cursor:
                cursor.execute("EXPLAIN QUERY PLAN " + sql)
                plan = " ".join(r[3] for r in cursor.fetchall())
            self.assertIn("SEARCH", plan)
            self.assertNotIn("SCAN catalog_file", plan)
        self.assertTrue(File.objects.exists())
