"""P4、P7：検索用表記と検索（T01、T02、決定004、005）。"""

import unicodedata

from catalog.text import normalize

from .base import AppTestCase

NFD = unicodedata.normalize("NFD", "ガラス基板/ばね.txt")
PATHS = ["JO15/run03.TIF", "ＪＯ１５/ＲＵＮ０４.tif", "ﾃﾞｰﾀ/ﾌﾟﾛｯﾄ1.png", NFD, "図 1/結果　２.png", "a%b_c.txt",
         "x'y\"z.txt", "𠮷/😀.png", "ΑΣ.txt", "あ"]
QUERIES = ["j", "J", "Ｊ", "１", "%", "_", "'", '"', "😀", "Σ", "ς", "あ", "/", "\\", " ", "",
           "JO", "ｊｏ", "デー", "ﾃﾞｰ", "ばね", unicodedata.normalize("NFD", "ばね"), "ガラ", "2.",
           "JO15/run03", "jo15\\RUN04", "図 1", "図　結果", "プロット", "a%b", "run png", "run tif", "ない語"]


class SearchTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice)
        self.register(self.alice, self.hdd, {p: i for i, p in enumerate(PATHS)})

    def test_T02_notations_are_unified(self):
        for a, b in (("ＪＯ１５", "jo15"), ("ﾃﾞｰﾀ", "データ"), (NFD, "ガラス基板/ばね.txt"), ("Ａ　Ｂ", "a b")):
            self.assertEqual(normalize(a), b)

    def test_T02_no_missing_hits_and_original_path_is_returned(self):
        for q in QUERIES:
            terms = normalize(q).replace("\\", "/").split()
            want = sorted(p for p in PATHS if terms and all(t in normalize(p) for t in terms))
            with self.subTest(q=q):
                self.assertEqual(self.paths(self.bob, q), want)
        self.assertIn(NFD, self.paths(self.bob, "ガラス"))
        self.assertEqual(len(self.paths(self.bob, "jo15")), 2)

    def test_T01_same_file_on_same_named_hdds_can_be_told_apart(self):
        other = self.make_hdd(self.bob)
        self.register(self.bob, other, {"JO15/run03.TIF": 7})
        rows = self.search(self.operator, "run03")["rows"]
        self.assertEqual({(r["hdd"], r["owner"]) for r in rows},
                         {(self.hdd.code, "担当者alice"), (other.code, "担当者bob")})
        rows = self.search(self.operator, "run03", hdd=other.code.lower())["rows"]
        self.assertEqual([r["hdd"] for r in rows], [other.code])
        for key in ("path", "hdd_name", "location", "size", "mtime", "checked_at", "scope", "carried"):
            self.assertIn(key, rows[0])

    def test_P7_filters_by_hdd_name_and_owner(self):
        other = self.make_hdd(self.bob, name="解析用　ＢＯＸ")
        self.register(self.bob, other, {"JO15/run03.TIF": 7})
        self.assertEqual(self.search(self.alice, "run03", hdd_name="box")["count"], 1)
        self.assertEqual(self.search(self.alice, "run03", owner=self.alice.pk)["rows"][0]["hdd"], self.hdd.code)
        self.assertEqual(self.search(self.alice, "run03", hdd_name="ない")["count"], 0)

    def test_P7_hdd_id_or_name_finds_the_medium(self):
        for q in (self.hdd.code.replace("-", "").lower(), "撮像"):
            self.assertEqual([h["code"] for h in self.search(self.bob, q)["hdds"]], [self.hdd.code])

    def test_P7_order_paging_and_count_limit(self):
        hdd = self.make_hdd(self.alice, name="A 先頭")
        self.register(self.alice, hdd, {f"many/f{i:04d}.dat": 1 for i in range(1001)})
        r = self.search(self.bob, "many")
        self.assertEqual((r["count"], r["over"], len(r["rows"])), (1000, True, 50))
        self.assertEqual(r["rows"][0]["path"], "many/f0000.dat")
        self.assertEqual(self.paths(self.bob, "many", offset=50)[0], "many/f0050.dat")
        r = self.search(self.bob, "f099")
        self.assertEqual((r["count"], r["over"]), (10, False))
        self.assertEqual(self.search(self.bob, "0")["rows"][0]["hdd_name"], "A 先頭")

    def test_P7_bad_requests(self):
        c = self.client_for(self.bob)
        for body in ({"q": 5}, {"q": "a", "offset": -1}, {"q": "a", "offset": "x"}, {"q": "a", "owner": "x"},
                     {"q": "a" * 2000}, {"q": "\ud800"}):
            self.assertEqual(self.post(c, "/api/search", body).status_code, 400)
