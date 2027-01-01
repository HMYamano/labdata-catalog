"""すべての画面に渡す値と、運用担当者の画面の上に出す知らせ。"""

from django.conf import settings
from django.utils.translation import gettext as tr

from . import backup, share


def notices(request) -> dict:
    found = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_operator and not user.must_change_password:
        days = share.expiry_days()
        if days is not None and days < 0:
            found.append(tr("共有の証明書の期限が切れています。新しい証明書に入れ替えてください。"))
        elif days is not None and days <= share.WARN_DAYS:
            found.append(tr("共有の証明書の期限まで、あと{days}日です。新しい証明書を用意してください。").format(days=days))
        if backup.warning():
            found.append(backup.warning())
    return {"notices": found, "desktop": settings.DESKTOP, "scan_allowed": settings.SCAN_ALLOWED}
