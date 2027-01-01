"""保存するデータ（仕様書第3節「データ項目案」）。"""

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext_lazy as tr_lazy


class UserManager(BaseUserManager):
    def create_user(self, username, password, **extra):
        user = self.model(username=self.model.normalize_username(username), **extra)
        user.set_password(password)
        user.save()
        return user


class User(AbstractBaseUser):
    username = models.CharField(tr_lazy("ログイン名"), max_length=50, unique=True)
    display_name = models.CharField(tr_lazy("表示名"), max_length=50)
    is_operator = models.BooleanField(tr_lazy("運用担当者"), default=False)
    is_active = models.BooleanField(tr_lazy("利用中"), default=True)
    must_change_password = models.BooleanField(default=False)
    session_version = models.PositiveIntegerField(default=0)  # 停止のたびに増やし、古いログイン状態を無効にする

    USERNAME_FIELD = "username"
    objects = UserManager()

    def get_session_auth_hash(self):
        return salted_hmac("catalog.session", f"{super().get_session_auth_hash()}:{self.session_version}").hexdigest()


class LoginFailure(models.Model):
    key = models.CharField(max_length=64, unique=True)  # ログイン名と接続元から作った照合値
    count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True)


class Hdd(models.Model):
    PREPARING, AVAILABLE, LOANED, MISSING, BROKEN, RETIRED = "preparing", "available", "loaned", "missing", "broken", "retired"
    STATUSES = [(PREPARING, tr_lazy("登録準備中")), (AVAILABLE, tr_lazy("利用可")), (LOANED, tr_lazy("貸出中")), (MISSING, tr_lazy("所在不明")), (BROKEN, tr_lazy("故障")),
                (RETIRED, tr_lazy("退役"))]
    NORMAL, BACKUP, UNKNOWN = "normal", "backup", "unknown"
    KINDS = [(NORMAL, tr_lazy("通常")), (BACKUP, tr_lazy("バックアップ")), (UNKNOWN, tr_lazy("未確認"))]

    code = models.CharField("HDD ID", max_length=13, unique=True)
    name = models.CharField(tr_lazy("HDD名"), max_length=100)
    name_norm = models.CharField(max_length=400)  # 検索用表記
    location = models.CharField(tr_lazy("保管場所"), max_length=200, blank=True)
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="hdds", verbose_name=tr_lazy("担当者"))
    holder = models.ForeignKey(User, on_delete=models.PROTECT, related_name="held_hdds", verbose_name=tr_lazy("保持者"))
    kind = models.CharField(tr_lazy("区分"), max_length=10, choices=KINDS, default=NORMAL)
    status = models.CharField(max_length=10, choices=STATUSES, default=PREPARING)
    created_at = models.DateTimeField(default=timezone.now)


class HddAlias(models.Model):
    """旧ID（HDD-007 など）。検索用の別名。"""

    hdd = models.ForeignKey(Hdd, on_delete=models.CASCADE, related_name="aliases")
    text = models.CharField(tr_lazy("旧ID"), max_length=50)
    norm = models.CharField(max_length=200, db_index=True)  # 小文字にそろえ、空白とハイフンを除いたもの

    class Meta:
        constraints = [models.UniqueConstraint(fields=["hdd", "norm"], name="alias_per_hdd")]


class Loan(models.Model):
    hdd = models.ForeignKey(Hdd, on_delete=models.PROTECT, related_name="loans")
    borrower = models.ForeignKey(User, on_delete=models.PROTECT, related_name="loans")
    lent_at = models.DateTimeField()
    due_on = models.DateField(null=True)
    returned_at = models.DateTimeField(null=True)

    class Meta:
        # 進行中の貸出は、1台につき1件まで。同時に2人が借りても、DBが2件目を断る
        constraints = [models.UniqueConstraint(fields=["hdd"], condition=models.Q(returned_at=None), name="one_open_loan_per_hdd")]


class Scope(models.Model):
    """登録範囲：HDDの中の、選んだフォルダ1つ。"""

    EVERYONE = "all"  # 公開設定。v1.0は「全員」だけ。ほかの値は「担当者のみ」として扱う（第4節）

    hdd = models.ForeignKey(Hdd, on_delete=models.PROTECT, related_name="scopes")
    name = models.CharField(tr_lazy("範囲名"), max_length=100)
    visibility = models.CharField(tr_lazy("公開設定"), max_length=10, default=EVERYONE)
    current_scan = models.ForeignKey("Scan", null=True, on_delete=models.PROTECT, related_name="+")
    previous_scan = models.ForeignKey("Scan", null=True, on_delete=models.PROTECT, related_name="+")  # 1世代前
    last_success_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["hdd", "name"], name="scope_name_per_hdd")]


class Scan(models.Model):
    """1回の読み取り。受け取った一覧は、確定するまで検索に出ない。"""

    RECEIVING, READY, APPLIED, CANCELLED = "receiving", "ready", "applied", "cancelled"

    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name="scans")
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    state = models.CharField(max_length=10, default=RECEIVING)
    base_scan = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")  # 比較した前回の一覧
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True)
    scanned_at = models.DateTimeField(null=True)  # スキャナーがHDDを読んだ日時（決定012）。ブラウザで読んだときは空
    file_count = models.PositiveIntegerField(default=0)
    unreadable = models.JSONField(default=list)  # 読めなかった場所
    preview = models.JSONField(null=True)  # 前回との差
    reason = models.CharField(max_length=20, blank=True)
    has_files = models.BooleanField(default=False)
    new_kind = models.CharField(max_length=10, blank=True)  # 確定したときに変えるHDDの区分。変えないときは空


class ScanChunk(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE)
    index = models.PositiveIntegerField()
    count = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scan", "index"], name="chunk_index_per_scan")]


class File(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, db_index=False)
    rel_path = models.TextField()
    norm = models.TextField()  # 検索用表記
    size = models.BigIntegerField()
    mtime = models.BigIntegerField()  # 更新日時（ミリ秒）
    carried = models.BooleanField(default=False)  # 今回は読めず、前回の情報を残した項目（決定007）

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scan", "rel_path"], name="path_per_scan")]


class PreviousFile(models.Model):
    """入れ替える前の一覧。検索が遅くならないように、今の一覧とは別の表に置く。"""

    scan = models.ForeignKey(Scan, on_delete=models.CASCADE)
    rel_path = models.TextField()
    norm = models.TextField()
    size = models.BigIntegerField()
    mtime = models.BigIntegerField()
    carried = models.BooleanField(default=False)


class AuditLog(models.Model):
    """操作履歴。ファイル名と検索語は書かない。"""

    at = models.DateTimeField(default=timezone.now)
    user = models.ForeignKey(User, null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=30)
    target = models.CharField(max_length=100)
    before = models.TextField(blank=True)
    after = models.TextField(blank=True)
