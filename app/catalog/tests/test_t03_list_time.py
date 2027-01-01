"""決定012：一覧ファイルの登録では、「最終確認」をHDDを読んだ日時にする。"""

from datetime import timedelta

from django.utils import timezone

from catalog.models import Scope

from .base import AppTestCase


class ListTimeTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.c = self.client_for(self.alice)
        self.hdd = self.make_hdd(self.alice)

    def begin(self, when, scope=None):
        body = {"hdd": self.hdd.code, "id_tail": self.hdd.code[-4:], "scanned_at": when}
        body.update({"scope_id": scope.pk} if scope else {"scope_name": "全体"})
        return self.post(self.c, "/api/scans", body)

    def ms(self, **ago):
        return int((timezone.now() - timedelta(**ago)).timestamp() * 1000)

    def register_at(self, when, scope=None):
        r = self.begin(when, scope)
        self.assertEqual(r.status_code, 200, r.content)
        pk = r.json()["scan"]
        self.send(self.c, pk, {f"a{i}.txt": i for i in range(30)})
        self.assertEqual(self.post(self.c, f"/api/scans/{pk}/apply").status_code, 200)
        return Scope.objects.get(hdd=self.hdd)

    def test_T03_last_confirmed_is_the_time_the_drive_was_read(self):
        when = self.ms(days=3)
        scope = self.register_at(when)
        self.assertEqual(int(scope.last_success_at.timestamp() * 1000), when)
        self.assertEqual(self.search(self.alice, "a1.txt")["rows"][0]["checked_at"], when)

    def test_T04_older_list_cannot_replace_a_newer_one(self):
        scope = self.register_at(self.ms(days=3))
        r = self.begin(self.ms(days=4), scope)
        self.assertEqual(r.status_code, 409)
        self.assertIn("前回の登録より古い", r.json()["error"])
        self.register_at(self.ms(days=1), scope)

    def test_T03_bad_times_are_refused(self):
        for when in ("x", -1, True, 1.5, self.ms(days=-1)):
            self.assertEqual(self.begin(when).status_code, 400, when)
