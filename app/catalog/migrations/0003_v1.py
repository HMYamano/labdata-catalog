"""v1.0：所在、貸出、区分、旧ID、公開設定、1世代前の一覧。今のデータは消さず、項目を足すだけ。"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
from django.db.models import F


def fill(apps, schema_editor):
    """前の版のHDDは、担当者が持っているとし、区分は「未確認」とする（仕様書第7節）。

    using を必ず付ける。復元では別の新しいDBを作るため、付けないと、今使っているDBを書き換えてしまう。
    """
    apps.get_model("catalog", "Hdd").objects.using(schema_editor.connection.alias).update(holder=F("owner"), kind="unknown")


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_scan_scanned_at")]

    operations = [
        migrations.AddField("hdd", "kind", models.CharField(
            choices=[("normal", "通常"), ("backup", "バックアップ"), ("unknown", "未確認")], default="normal", max_length=10,
            verbose_name="区分")),
        migrations.AddField("hdd", "holder", models.ForeignKey(
            null=True, on_delete=django.db.models.deletion.PROTECT, related_name="held_hdds", to=settings.AUTH_USER_MODEL,
            verbose_name="保持者")),
        migrations.RunPython(fill, migrations.RunPython.noop),
        migrations.AlterField("hdd", "holder", models.ForeignKey(
            on_delete=django.db.models.deletion.PROTECT, related_name="held_hdds", to=settings.AUTH_USER_MODEL,
            verbose_name="保持者")),
        migrations.AlterField("hdd", "status", models.CharField(
            choices=[("preparing", "登録準備中"), ("available", "利用可"), ("loaned", "貸出中"), ("missing", "所在不明"),
                     ("broken", "故障"), ("retired", "退役")], default="preparing", max_length=10)),
        migrations.AddField("scope", "visibility", models.CharField(default="all", max_length=10, verbose_name="公開設定")),
        migrations.AddField("scope", "previous_scan", models.ForeignKey(
            null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="catalog.scan")),
        migrations.AddField("scan", "new_kind", models.CharField(blank=True, default="", max_length=10), preserve_default=False),
        migrations.CreateModel("HddAlias", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("text", models.CharField(max_length=50, verbose_name="旧ID")),
            ("norm", models.CharField(db_index=True, max_length=200)),
            ("hdd", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="aliases", to="catalog.hdd")),
        ], options={"constraints": [models.UniqueConstraint(fields=("hdd", "norm"), name="alias_per_hdd")]}),
        migrations.CreateModel("Loan", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("lent_at", models.DateTimeField()),
            ("due_on", models.DateField(null=True)),
            ("returned_at", models.DateTimeField(null=True)),
            ("borrower", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="loans",
                                           to=settings.AUTH_USER_MODEL)),
            ("hdd", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="loans", to="catalog.hdd")),
        ], options={"constraints": [models.UniqueConstraint(
            condition=models.Q(("returned_at", None)), fields=("hdd",), name="one_open_loan_per_hdd")]}),
        migrations.CreateModel("PreviousFile", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("rel_path", models.TextField()),
            ("norm", models.TextField()),
            ("size", models.BigIntegerField()),
            ("mtime", models.BigIntegerField()),
            ("carried", models.BooleanField(default=False)),
            ("scan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="catalog.scan")),
        ]),
        # 復元のときに、元の日時をそのまま入れられるようにする。表の形は変わらないので、DBには触らない
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AlterField("hdd", "created_at", models.DateTimeField(default=django.utils.timezone.now)),
            migrations.AlterField("auditlog", "at", models.DateTimeField(default=django.utils.timezone.now)),
        ]),
    ]
