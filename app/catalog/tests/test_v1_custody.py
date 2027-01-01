"""v1.0：所在、貸出、担当者の変更、前の一覧に戻す、代理登録（T05、T06、T26、T27）。"""

import shutil
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.utils import timezone

from catalog import custody, local_scan
from catalog.models import AuditLog, File, Hdd, Loan, PreviousFile, Scan, Scope, User

from .base import PASSWORD, AppTestCase

DESKTOP = {"DESKTOP": True, "SCAN_ALLOWED": True, "DESKTOP_KEY": "test-window"}


class CustodyCase(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hdd = self.make_hdd(self.alice)
        self.scope = self.register(self.alice, self.hdd, {"JO15/run03.tif": 1})

    def act(self, user, action, hdd=None, **body):
        return self.client_for(user).post(f"/hdds/{(hdd or self.hdd).code}/record", {"action": action, **body})

    def row(self, user=None):
        return self.search(user or self.bob, "run03", hdd=self.hdd.code)["rows"][0]

    def status(self):
        return Hdd.objects.get(pk=self.hdd.pk).status


class LoanTest(CustodyCase):
    def test_T27_loan_and_return_are_shown_in_search_at_once(self):
        due = (timezone.localdate() + timedelta(days=7)).isoformat()
        self.assertEqual(self.row()["holder"], "担当者alice")
        self.assertEqual(self.act(self.bob, "lend", due_on=due).status_code, 302)  # 自分が借りる
        r = self.row()
        self.assertEqual((r["status"], r["holder"], r["due"]), ("loaned", "担当者bob", due))
        self.assertContains(self.client_for(self.alice).get(f"/hdds/{self.hdd.code}"), "担当者bob")
        self.assertEqual(self.act(self.bob, "return").status_code, 302)
        r = self.row()
        self.assertEqual((r["status"], r["holder"], r["due"]), ("available", "担当者alice", None))
        self.assertEqual(list(AuditLog.objects.filter(target=self.hdd.code, action__in=("hdd.lend", "hdd.return"))
                              .order_by("pk").values_list("action", flat=True)), ["hdd.lend", "hdd.return"])

    def test_T27_second_loan_is_refused(self):
        self.act(self.alice, "lend", borrower=self.bob.pk)
        self.assertContains(self.act(self.operator, "lend", borrower=self.operator.pk), "貸出中", status_code=409)
        self.assertEqual(Loan.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():  # 画面を通らなくても、DBが断る
            Loan.objects.create(hdd=self.hdd, borrower=self.alice, lent_at=timezone.now())

    def test_T27_members_can_record_only_their_own_loans(self):
        carol = User.objects.create_user("carol", PASSWORD, display_name="担当者C")
        self.assertEqual(self.act(self.bob, "lend", borrower=carol.pk).status_code, 403)
        self.act(self.alice, "lend", borrower=self.bob.pk)
        self.assertEqual(self.act(carol, "return").status_code, 403)
        self.assertEqual(self.status(), Hdd.LOANED)
        self.assertEqual(self.act(self.operator, "return").status_code, 302)

    def test_T27_anyone_can_report_missing_and_owner_can_settle_it(self):
        self.assertEqual(self.act(self.bob, "missing").status_code, 302)
        self.assertEqual(self.row()["status"], "missing")
        self.assertEqual(self.act(self.bob, "found").status_code, 403)
        self.assertContains(self.act(self.bob, "lend"), "所在不明", status_code=409)
        self.assertEqual(self.act(self.alice, "found").status_code, 302)
        self.assertEqual(self.status(), Hdd.AVAILABLE)
        # 貸出中に見失い、見つかったら貸出中に戻る。見失ったまま返却されたら、利用可になる
        self.act(self.bob, "lend")
        self.act(self.alice, "missing")
        self.act(self.alice, "found")
        self.assertEqual(self.status(), Hdd.LOANED)
        self.act(self.alice, "missing")
        self.act(self.bob, "return")
        self.assertEqual(self.status(), Hdd.AVAILABLE)

    def test_T27_broken_and_retired(self):
        self.assertEqual(self.act(self.bob, "broken").status_code, 403)
        self.act(self.alice, "broken")
        self.assertEqual(self.row()["status"], "broken")  # 故障しても、検索には出る
        self.act(self.alice, "repaired")
        self.act(self.bob, "lend")
        self.assertEqual(self.act(self.alice, "retire").status_code, 409)  # 貸したまま退役にはできない
        self.act(self.bob, "return")
        self.assertEqual(self.act(self.operator, "retire").status_code, 302)
        found = self.search(self.bob, "run03")
        self.assertEqual((found["count"], found["hdds"]), (0, []))  # 通常の検索から外れる
        self.assertEqual(self.search(self.bob, "撮像")["hdds"], [])
        self.assertEqual(self.search(self.bob, self.hdd.code)["hdds"][0]["status"], "retired")  # IDなら出る
        self.assertEqual(self.start(self.client_for(self.alice), self.hdd, "別").status_code, 409)
        self.act(self.alice, "unretire")
        self.assertEqual(self.search(self.bob, "run03")["count"], 1)

    def test_T27_bad_input_is_refused(self):
        for body in ({"due_on": "2000-01-01"}, {"due_on": "あした"}, {"borrower": "999999"}, {"borrower": "x"}):
            self.assertIn(self.act(self.alice, "lend", **{"borrower": self.bob.pk, **body}).status_code, (400, 409), body)
        self.assertEqual(self.act(self.alice, "なにか").status_code, 404)
        self.assertEqual(Loan.objects.count(), 0)

    def test_T05_preparing_hdd_is_hidden_from_members_in_every_operation(self):
        other = self.make_hdd(self.alice, "準備中")
        for action in ("lend", "missing", "return", "retire"):
            self.assertEqual(self.act(self.bob, action, other).status_code, 404)

    def test_T05_stopped_and_anonymous_users_cannot_record(self):
        User.objects.filter(pk=self.bob.pk).update(is_active=False)
        self.assertTrue(self.act(self.bob, "missing")["Location"].startswith("/login"))
        self.assertTrue(Client().post(f"/hdds/{self.hdd.code}/record", {"action": "missing"})["Location"].startswith("/login"))
        self.assertEqual(self.status(), Hdd.AVAILABLE)

    def test_T27_works_in_the_web_version(self):
        with override_settings(SCAN_ALLOWED=False):
            self.assertEqual(self.act(self.bob, "lend").status_code, 302)
            self.assertEqual(self.act(self.bob, "return").status_code, 302)
            self.assertEqual(self.act(self.bob, "missing").status_code, 302)


class OwnerTest(CustodyCase):
    def handover(self, client, **body):
        return client.post(f"/users/{self.alice.pk}/handover",
                           {"password": PASSWORD, "owner": self.bob.pk, "hdd": [self.hdd.code], **body})

    def test_T06_new_owner_can_update_with_the_same_id_and_old_session_is_dead(self):
        old = self.client_for(self.alice)
        scan = self.start(old, self.hdd, scope_id=self.scope.pk).json()["scan"]
        ope = self.client_for(self.operator)
        self.assertEqual(self.handover(ope).status_code, 302)
        after = Hdd.objects.get(pk=self.hdd.pk)
        self.assertEqual((after.code, after.owner, after.holder), (self.hdd.code, self.bob, self.bob))
        # 前の担当者が始めていた読み取りは、続けられない
        self.assertEqual(self.post(old, f"/api/scans/{scan}/chunks", {"index": 0, "files": [["a", 1, 1]]}).status_code, 404)
        self.assertEqual(self.start(old, self.hdd, scope_id=self.scope.pk).status_code, 403)
        ope.post(f"/users/{self.alice.pk}/stop", {"password": PASSWORD})
        self.assertEqual(self.post(old, "/api/search", {"q": "run"}).status_code, 401)
        bob = self.client_for(self.bob)
        scan = self.start(bob, self.hdd, scope_id=self.scope.pk).json()["scan"]
        self.send(bob, scan, {"JO15/run03.tif": 1, "new.txt": 2})
        self.assertEqual(self.post(bob, f"/api/scans/{scan}/apply", {"samples_checked": True}).status_code, 200)
        self.assertEqual(self.row(self.operator)["owner"], "担当者bob")
        change = AuditLog.objects.get(action="hdd.owner")
        self.assertEqual((change.target, change.before, change.after), (self.hdd.code, "担当者alice", "担当者bob"))

    def test_T14_members_cannot_change_the_owner(self):
        for user in (self.alice, self.bob):
            self.assertEqual(self.handover(self.client_for(user)).status_code, 403)
        ope = self.client_for(self.operator)
        self.assertContains(self.handover(ope, password="x"), "パスワードが違います")
        User.objects.filter(pk=self.bob.pk).update(is_active=False)
        self.assertEqual(self.handover(ope).status_code, 200)  # 停止した人には渡せない
        self.assertEqual(Hdd.objects.get(pk=self.hdd.pk).owner, self.alice)

    def test_T06_handover_page_lists_owned_and_held_hdds(self):
        other = self.make_hdd(self.bob, "借りているもの")
        self.register(self.bob, other, {"x.txt": 1})
        custody.lend(self.alice, other, self.alice, None)
        page = self.client_for(self.operator).get(f"/users/{self.alice.pk}/handover")
        for text in (self.hdd.code, other.code, "実験室 棚2"):
            self.assertContains(page, text)
        # 貸出中のHDDの担当を変えても、持っている人は変わらない
        custody.change_owner(self.operator, [other], self.operator)
        self.assertEqual(Hdd.objects.get(pk=other.pk).holder, self.alice)


class RestoreListTest(CustodyCase):
    def setUp(self):
        super().setUp()
        self.old = {f"旧/{i:02d}.txt": i for i in range(30)}
        self.scope = self.register(self.alice, self.hdd, self.old, "戻す範囲")
        self.c = self.client_for(self.alice)

    def update(self, files):
        scan = self.start(self.c, self.hdd, scope_id=self.scope.pk).json()["scan"]
        self.send(self.c, scan, files)
        r = self.post(self.c, f"/api/scans/{scan}/apply", {"id_tail": self.hdd.code[-4:], "reason": "cleanup", "samples_checked": True})
        self.assertEqual(r.status_code, 200, r.content)

    def restore(self, client=None):
        return (client or self.c).post(f"/hdds/{self.hdd.code}/restore", {"scope": self.scope.pk})

    def rows(self):
        return sorted((r["path"], r["size"], r["mtime"]) for r in self.search(self.bob, "/", hdd=self.hdd.code)["rows"]
                      if r["scope"] == "戻す範囲")

    def test_T26_previous_list_comes_back_and_history_is_kept(self):
        before = self.rows()
        self.update({"新/a.txt": 1, "新/b.txt": 2})
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(PreviousFile.objects.count(), 30)
        self.assertEqual(self.restore().status_code, 302)
        self.assertEqual(self.rows(), before)
        self.assertEqual(Scope.objects.get(pk=self.scope.pk).current_scan.file_count, 30)
        log = AuditLog.objects.get(action="scan.restore")
        self.assertEqual((log.target, log.before, log.after), (self.hdd.code, "2件", "30件"))
        self.assertEqual(File.objects.count(), 31)  # 使わない一覧が、検索の表に残らない
        # もう一度押すと、戻す前に返る
        self.restore()
        self.assertEqual(len(self.rows()), 2)

    def test_T26_only_one_generation_is_kept(self):
        self.update({"二/a.txt": 1})
        self.update({"三/a.txt": 1})
        self.assertEqual(list(PreviousFile.objects.values_list("rel_path", flat=True)), ["二/a.txt"])

    def test_T26_others_cannot_restore_and_first_list_has_no_previous(self):
        self.assertEqual(self.restore().status_code, 409)
        self.update({"新/a.txt": 1})
        for user in (self.bob, self.operator):
            self.assertEqual(self.restore(self.client_for(user)).status_code, 403)
        self.assertEqual(len(self.rows()), 1)

    def test_T26_broken_copy_is_not_used(self):
        self.update({"新/a.txt": 1})
        PreviousFile.objects.first().delete()
        self.assertEqual(self.restore().status_code, 409)
        self.assertEqual([r[0] for r in self.rows()], ["新/a.txt"])
        self.assertEqual(PreviousFile.objects.count(), 29)

    def test_T26_update_started_before_the_restore_cannot_be_applied(self):
        self.update({"新/a.txt": 1})
        scan = self.start(self.c, self.hdd, scope_id=self.scope.pk).json()["scan"]
        self.send(self.c, scan, {"新/c.txt": 1})
        self.restore()
        self.assertEqual(Scan.objects.get(pk=scan).state, Scan.CANCELLED)


@override_settings(**DESKTOP)
class ProxyTest(AppTestCase):
    """決定015：管理用パソコンで、運用担当者がほかの人のHDDを登録する。"""

    def test_T05_operator_registers_an_hdd_for_its_owner_in_the_app(self):
        c = self.client_for(self.operator)
        self.assertEqual(c.post("/hdds/new", {"name": "代理", "location": "", "owner": self.alice.pk}).status_code, 302)
        hdd = Hdd.objects.get()
        self.assertEqual((hdd.owner, hdd.holder), (self.alice, self.alice))
        self.register(self.operator, hdd, {"a.txt": 1})
        self.assertEqual(Scan.objects.get().user, self.operator)
        logs = {x.action: x.user for x in AuditLog.objects.filter(target=hdd.code)}
        self.assertEqual((logs["hdd.create"], logs["scan.apply"]), (self.operator, self.operator))
        # 名前や保管場所の変更は、代理ではできない
        self.assertEqual(c.post(f"/hdds/{hdd.code}/edit", {"name": "x", "location": ""}).status_code, 403)

    def test_T05_members_cannot_choose_another_owner(self):
        self.client_for(self.bob).post("/hdds/new", {"name": "自分", "location": "", "owner": self.alice.pk})
        self.assertEqual(Hdd.objects.get().owner, self.bob)

    def test_T05_proxy_is_not_available_outside_the_app(self):
        hdd = self.make_hdd(self.alice)
        with override_settings(DESKTOP=False):
            self.assertEqual(self.start(self.client_for(self.operator), hdd).status_code, 403)

    def test_T05_proxy_can_use_the_folder_window(self):
        src = settings.BASE_DIR.parent / "generated" / f"_unittest-{id(self)}-proxy"
        src.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, src)
        local_scan.picker = lambda: str(src)
        self.addCleanup(setattr, local_scan, "picker", None)
        hdd = self.make_hdd(self.alice)
        r = self.post(self.client_for(self.operator), "/api/local/start", {"hdd": hdd.code, "id_tail": hdd.code[-4:]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.post(self.client_for(self.bob), "/api/local/start", {"hdd": hdd.code}).status_code, 404)
