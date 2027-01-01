"""P8：再スキャン、差分、一致率による停止（T25、決定007、008）。"""

from .base import AppTestCase


class RescanTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice)
        self.c = self.client_for(self.alice)
        self.files = {f"d{i % 4}/f{i:02d}.txt": i for i in range(40)}
        self.scope = self.register(self.alice, self.hdd, self.files)

    def rescan(self, files, scope=None, unreadable=()):
        scan = self.start(self.c, self.hdd, scope_id=(scope or self.scope).pk).json()["scan"]
        return scan, self.send(self.c, scan, files, unreadable=unreadable)

    def apply(self, scan, **body):
        return self.post(self.c, f"/api/scans/{scan}/apply", body)

    def test_P8_wrong_id_tail_does_not_start(self):
        wrong = "2222" if self.hdd.code[-4:] != "2222" else "3333"
        for tail in (wrong, "", None):
            r = self.post(self.c, "/api/scans", {"hdd": self.hdd.code, "scope_id": self.scope.pk, "id_tail": tail})
            self.assertEqual(r.status_code, 400)
        r = self.start(self.c, self.hdd, scope_id=self.scope.pk, tail=self.hdd.code[-4:].lower())
        self.assertEqual(r.status_code, 200)

    def test_P8_difference_counts(self):
        new = dict(self.files)
        del new["d0/f00.txt"]
        new["d1/f01.txt"] = 999
        new["new.txt"] = 1
        scan, r = self.rescan(new)
        got = r.json()
        self.assertEqual((got["verdict"], got["added"], got["changed"], got["missing"], got["previous"]),
                         ("ok", 1, 1, 1, 40))
        self.assertAlmostEqual(got["rate"], 38 / 40)
        self.assertEqual(self.apply(scan).status_code, 200)
        self.assertEqual(self.search(self.bob, "f00.txt")["count"], 0)

    def test_T25_other_folder_is_stopped_and_list_is_unchanged(self):
        scan, r = self.rescan({f"other/{i}.dat": 1 for i in range(40)})
        self.assertEqual((r.json()["verdict"], r.json()["rate"]), ("low", 0))
        tail = self.hdd.code[-4:]
        for body in ({}, {"id_tail": tail}, {"reason": "moved"}, {"id_tail": "0000", "reason": "moved"},
                     {"id_tail": tail, "reason": "自由な文"}):
            self.assertEqual(self.apply(scan, **body).status_code, 409, body)
        self.assertEqual(self.search(self.bob, "txt")["count"], 40)
        self.assertEqual(self.apply(scan, id_tail=tail, reason="moved").status_code, 200)
        self.assertEqual(self.search(self.bob, "dat")["count"], 40)

    def test_P8_threshold_is_exactly_half(self):
        half = dict(list(self.files.items())[:20])
        self.assertEqual(self.rescan(half)[1].json()["verdict"], "ok")
        half.popitem()
        self.assertEqual(self.rescan(half)[1].json()["verdict"], "low")

    def test_P8_small_previous_list_needs_visual_check(self):
        scope = self.register(self.alice, self.hdd, {f"s{i}.txt": 1 for i in range(19)}, "小さい範囲")
        scan, r = self.rescan({"zzz.txt": 1}, scope)
        got = r.json()
        self.assertEqual(got["verdict"], "small")
        self.assertEqual(got["samples_new"], ["zzz.txt"])
        self.assertIn("s0.txt", got["samples_old"])
        self.assertEqual(self.apply(scan).status_code, 409)
        self.assertEqual(self.apply(scan, samples_checked=True).status_code, 200)

    def test_P8_unreadable_folder_keeps_previous_items(self):
        new = {p: s for p, s in self.files.items() if not p.startswith("d1/")}
        scan, r = self.rescan(new, unreadable=["d1"])
        got = r.json()
        self.assertEqual((got["verdict"], got["rate"], got["missing"], got["carried"]), ("ok", 1, 0, 10))
        self.apply(scan)
        rows = {x["path"]: x["carried"] for x in self.search(self.bob, "txt")["rows"]}
        self.assertEqual(len(rows), 40)
        self.assertTrue(rows["d1/f01.txt"])
        self.assertFalse(rows["d0/f00.txt"])

    def test_P8_unreadable_name_is_not_a_prefix_match(self):
        new = {p: s for p, s in self.files.items() if not p.startswith("d1/")}
        r = self.rescan(new, unreadable=["d"])[1]
        self.assertEqual((r.json()["carried"], r.json()["missing"]), (0, 10))

    def test_P8_unreadable_root_is_a_failure(self):
        scan, r = self.rescan({}, unreadable=[""])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.apply(scan).status_code, 409)
        self.assertEqual(self.search(self.bob, "txt")["count"], 40)

    def test_P8_everything_unreadable_is_stopped(self):
        r = self.rescan({}, unreadable=["d0", "d1", "d2", "d3"])[1]
        self.assertEqual(r.json()["verdict"], "low")

    def test_P8_scope_of_another_hdd_is_refused(self):
        self.assertEqual(self.start(self.c, self.make_hdd(self.alice), scope_id=self.scope.pk).status_code, 404)

    def test_P8_existing_scope_name_must_use_rescan(self):
        self.assertEqual(self.start(self.c, self.hdd, scope_name="全体").status_code, 409)
