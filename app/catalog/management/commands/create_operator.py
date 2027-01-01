"""最初の運用担当者を作る。仮パスワードを1回だけ画面に出す。"""

from django.core.management.base import BaseCommand, CommandError

from catalog import accounts
from catalog.models import User


class Command(BaseCommand):
    help = "運用担当者を作り、仮パスワードを表示する"

    def add_arguments(self, parser):
        parser.add_argument("username", help="ログイン名")
        parser.add_argument("--display-name", help="表示名（省略時はログイン名）")

    def handle(self, username, display_name=None, **_options):
        if User.objects.filter(username=username).exists():
            raise CommandError("同じログイン名の利用者がいます")
        _, password = accounts.invite(None, username, display_name or username, True)
        self.stdout.write(f"仮パスワード: {password}\n最初のログインで、新しいパスワードに変更します。")
