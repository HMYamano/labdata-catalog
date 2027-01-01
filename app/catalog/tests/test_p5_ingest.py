"""P5：一覧の分割受信と一括反映（T04）。"""

from datetime import timedelta

from django.utils import timezone

from catalog.models import AuditLog, File, Scan, Scope

from .base import AppTestCase


class IngestTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice)
        self.c = self.client_for(self.alice)
        self.files = {f"JO15/run{i:02d}.tif": i for i in range(30)}

    def begin(self, scope=None, **kw):
        r = self.start(self.c, self.hdd, scope_id=scope and scope.pk, **kw)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["scan"]

    def call(self, scan, action, **body):
        return self.post(self.c, f"/api/scans/{scan}/{action}", body)

    def test_T04_interrupted_update_keeps_previous_list_and_retry_has_no_duplicate(self):
        scope = self.register(self.alice, self.hdd, self.files)
        other = self.register(self.alice, self.hdd, {"別/x.txt": 1}, "別の範囲")
        last = Scope.objects.get(pk=scope.pk).last_success_at

        scan = self.begin(scope)
        self.call(scan, "chunks", index=0, files=[["JO15/new.tif", 9, 0]])  # ここで通信が切れる
        self.assertEqual(self.search(self.bob, "JO15")["count"], 30)
        self.assertEqual(self.search(self.bob, "new.tif")["count"], 0)
        self.assertEqual(Scope.objects.get(pk=scope.pk).last_success_at, last)

        scan = self.begin(scope)
        self.assertEqual(self.send(self.c, scan, {**self.files, "JO15/new.tif": 9}).status_code, 200)
        self.assertEqual(self.search(self.bob, "new.tif")["count"], 0)  # 確定するまでは前の一覧
        self.assertEqual(self.call(scan, "apply").status_code, 200)
        self.assertEqual(self.search(self.bob, "JO15")["count"], 31)
        self.assertEqual(self.search(self.bob, "別/x")["count"], 1)
        self.assertEqual(File.objects.filter(scan=Scope.objects.get(pk=other.pk).current_scan).count(), 1)
        self.assertEqual(File.objects.count(), 32)  # 途中の分と前の一覧は残らない

    def test_T04_same_chunk_can_be_sent_again(self):
        scan = self.begin()
        files = [["a.txt", 1, 0], ["b.txt", 2, 0]]
        for _ in range(2):
            self.assertEqual(self.call(scan, "chunks", index=0, files=files).status_code, 200)
        self.assertEqual(self.call(scan, "chunks", index=0, files=[["a.txt", 5, 0]]).status_code, 409)
        first = self.call(scan, "finish", chunks=1, total=2, unreadable=[])
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), self.call(scan, "finish", chunks=1, total=2, unreadable=[]).json())
        for _ in range(2):
            self.assertEqual(self.call(scan, "apply").status_code, 200)
        self.assertEqual(self.search(self.alice, "txt")["count"], 2)

    def test_T04_missing_chunk_is_not_applied(self):
        scan = self.begin()
        self.call(scan, "chunks", index=0, files=[["a.txt", 1, 0]])
        self.assertEqual(self.call(scan, "finish", chunks=2, total=2, unreadable=[]).status_code, 409)
        self.assertEqual(self.call(scan, "finish", chunks=1, total=2, unreadable=[]).status_code, 409)
        self.assertEqual(self.call(scan, "apply").status_code, 409)
        self.assertEqual(self.search(self.alice, "a.txt")["count"], 0)

    def test_T04_cancelled_and_abandoned_scans_are_removed(self):
        scope = self.register(self.alice, self.hdd, self.files)
        scan = self.begin(scope)
        self.call(scan, "chunks", index=0, files=[["zz.txt", 1, 0]])
        self.assertEqual(self.call(scan, "cancel").status_code, 200)
        self.assertEqual(File.objects.count(), 30)
        self.assertEqual(self.call(scan, "apply").status_code, 409)

        bob = self.client_for(self.bob)
        old = self.start(bob, self.make_hdd(self.bob)).json()["scan"]
        self.post(bob, f"/api/scans/{old}/chunks", {"index": 0, "files": [["zz.txt", 1, 0]]})
        Scan.objects.filter(pk=old).update(started_at=timezone.now() - timedelta(days=2))
        self.begin(scope)
        self.assertEqual(File.objects.filter(scan_id=old).count(), 0)
        self.assertEqual(self.search(self.alice, "JO15")["count"], 30)

    def test_T04_starting_again_replaces_the_unfinished_scan(self):
        scope = self.register(self.alice, self.hdd, self.files)
        first = self.begin(scope)
        self.send(self.c, first, self.files)
        second = self.begin(scope)
        self.send(self.c, second, {**self.files, "new.txt": 1})
        self.assertEqual(self.call(first, "apply").status_code, 409)
        self.assertEqual(self.call(second, "apply").status_code, 200)
        self.assertEqual(self.search(self.alice, "new.txt")["count"], 1)

    def test_P5_bad_paths_and_values_are_rejected(self):
        scan = self.begin()
        bad = ["", "/a", "a//b", "a/", "../a", "a/../b", "./a", "C:/a", "C:\\a", "a\\b", "a\x00b", "\ud800",
               "x" * 40000, 5, None]
        for p in bad:
            self.assertEqual(self.call(scan, "chunks", index=0, files=[[p, 1, 0]]).status_code, 400, repr(p)[:20])
        for row in (["a", -1, 0], ["a", "1", 0], ["a", 1.5, 0], ["a", 1, None], ["a", True, 0], ["a", 2**60, 0],
                    ["a", 1], "abc"):
            self.assertEqual(self.call(scan, "chunks", index=0, files=[row]).status_code, 400, row)
        self.assertEqual(self.call(scan, "chunks", index=0, files=[["a", 1, 0]] * 2).status_code, 400)
        for text in ("{", "[]", '"a"', "[" * 100000):
            r = self.c.post(f"/api/scans/{scan}/chunks", text, content_type="application/json")
            self.assertEqual(r.status_code, 400)

    def test_P5_same_path_in_two_chunks_is_rejected(self):
        scan = self.begin()
        self.call(scan, "chunks", index=0, files=[["a", 1, 0]])
        self.assertEqual(self.call(scan, "chunks", index=1, files=[["a", 1, 0]]).status_code, 409)

    def test_P5_history_has_no_file_names(self):
        self.register(self.alice, self.hdd, self.files)
        self.assertTrue(AuditLog.objects.filter(action="scan.apply").exists())
        self.assertNotIn("JO15", str(list(AuditLog.objects.values())))
