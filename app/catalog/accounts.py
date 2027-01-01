"""ログインの試行制限と、利用者の管理（決定010）。"""

import secrets
from datetime import timedelta

from django.contrib.auth import authenticate
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as tr

from .models import AuditLog, LoginFailure, User

MAX_FAILURES = 5
LOCK = timedelta(minutes=15)
_TEMP_CHARS = "23456789abcdefghjkmnpqrstuvwxyz"


def now():
    return timezone.now()


class Locked(Exception):
    """失敗が続いたため、止めている。"""


def check_password(request, username: str, password: str):
    """正しければ利用者を返す。違えば None、止めている間は Locked。

    失敗は、ログイン名と接続元の組ごとに、連続した回数を数える。
    ログイン名だけで数えると、他人がわざと失敗して、その人を止められるため。
    """
    source = f"{User.normalize_username(username).lower()}\n{request.META.get('REMOTE_ADDR', '')}"
    key = salted_hmac("catalog.login", source).hexdigest()
    failure = LoginFailure.objects.filter(key=key).first()
    if failure and failure.locked_until and failure.locked_until > now():
        raise Locked
    user = authenticate(request, username=username, password=password)
    if user is not None:
        if failure:
            failure.delete()
        return user
    with transaction.atomic():
        failure, _ = LoginFailure.objects.get_or_create(key=key)
        failure.count += 1
        failure.locked_until = None
        if failure.count >= MAX_FAILURES:
            failure.count, failure.locked_until = 0, now() + LOCK
        failure.save()
    return None


def temporary_password() -> str:
    s = "".join(secrets.choice(_TEMP_CHARS) for _ in range(16))
    return "-".join(s[i:i + 4] for i in range(0, 16, 4))


def log(user, action: str, target: str, before: str = "", after: str = "") -> None:
    AuditLog.objects.create(user=user, action=action, target=target, before=before, after=after)


def invite(by, username: str, display_name: str, is_operator: bool) -> tuple[User, str]:
    password = temporary_password()
    with transaction.atomic():
        user = User.objects.create_user(username, password, display_name=display_name, is_operator=is_operator,
                                        must_change_password=True)
        log(by, "user.invite", user.username, after="運用担当者" if is_operator else "メンバー")
    return user, password


def create_first_operator(username: str, display_name: str, password: str) -> User:
    """デスクトップアプリの最初の設定。利用者がまだ1人もいないときだけ、本人が決めたパスワードで作る。"""
    user = User(username=User.normalize_username(username), display_name=display_name, is_operator=True)
    with transaction.atomic():
        if User.objects.exists():
            raise ValidationError(tr("利用者がもう登録されています。"))
        user.full_clean(exclude=["password"])
        validate_password(password, user)
        user.set_password(password)
        user.save()
        log(None, "user.first", user.username)
    return user


def needs_setup() -> bool:
    """パスワードで入れる運用担当者が、まだ1人もいない。"""
    ready = User.objects.filter(is_operator=True, is_active=True).exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX)
    return not ready.exists()


def claim_operator(username: str, password: str) -> User:
    """復元した直後：台帳にいる運用担当者が、このパソコンでパスワードを決め直す。"""
    with transaction.atomic():
        user = User.objects.filter(username=username, is_operator=True, is_active=True).first()
        if user is None or not needs_setup():
            raise ValidationError(tr("運用担当者を選んでください。"))
        validate_password(password, user)
        user.set_password(password)
        user.must_change_password = False
        user.session_version += 1
        user.save()
        log(None, "user.claim", user.username)
    return user


def stop(by, pk: int) -> bool:
    """利用を止める。最後の運用担当者は止められない。"""
    with transaction.atomic():
        user = User.objects.get(pk=pk)
        others = User.objects.filter(is_operator=True, is_active=True).exclude(pk=pk)
        if user.is_operator and not others.exists():
            return False
        user.is_active = False
        user.session_version += 1
        user.save()
        log(by, "user.stop", user.username)
    return True


def resume(by, pk: int) -> None:
    with transaction.atomic():
        user = User.objects.get(pk=pk)
        user.is_active = True
        user.save()
        log(by, "user.resume", user.username)


def reset_password(by, pk: int) -> str:
    password = temporary_password()
    with transaction.atomic():
        user = User.objects.get(pk=pk)
        user.set_password(password)
        user.must_change_password = True
        user.save()
        log(by, "user.reset", user.username)
    return password
