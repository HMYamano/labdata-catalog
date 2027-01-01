"""権限の確認。検索、件数、候補、詳細、登録、貸出のすべてが、このファイルを通る。

ほかの場所で Hdd、Scope、Scan を直接問い合わせて、利用者に返さないこと。
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404

from .models import Hdd, Scan, Scope, User


def visible_hdds(user):
    """見てよいHDD。登録準備中のものは、担当者と運用担当者だけに見せる。"""
    if not user.is_authenticated or not user.is_active:
        return Hdd.objects.none()
    if user.is_operator:
        return Hdd.objects.all()
    return Hdd.objects.filter(~Q(status=Hdd.PREPARING) | Q(owner=user))


def visible_scopes(user):
    """検索してよい登録範囲。公開設定が「全員」でないもの（読み取れない値も）は、担当者だけに見せる。"""
    return Scope.objects.filter(Q(visibility=Scope.EVERYONE) | Q(hdd__owner=user if user.is_authenticated else None),
                                hdd__in=visible_hdds(user), current_scan__isnull=False)


def visible_owners(user):
    return User.objects.filter(hdds__in=visible_hdds(user)).distinct().order_by("display_name", "pk")


def active_users():
    """貸す相手や新しい担当者として選べる人。"""
    return User.objects.filter(is_active=True).order_by("display_name", "pk")


def get_hdd(user, code: str) -> Hdd:
    hdd = visible_hdds(user).select_related("owner", "holder").filter(code=code).first()
    if hdd is None:
        raise Http404
    return hdd


def get_own_hdd(user, code: str) -> Hdd:
    """名前や保管場所の変更は担当者だけ。運用担当者も、引き継ぐまではできない（第4節）。"""
    hdd = get_hdd(user, code)
    if hdd.owner_id != user.pk:
        raise PermissionDenied
    return hdd


def can_manage(user, hdd: Hdd) -> bool:
    """貸出、返却、故障、退役などの記録：担当者と運用担当者。"""
    return hdd.owner_id == user.pk or user.is_operator


def can_register(user, hdd: Hdd) -> bool:
    """一覧の登録：担当者。管理用パソコンのアプリでは、運用担当者が代理でもできる（決定015）。"""
    return hdd.owner_id == user.pk or (settings.DESKTOP and user.is_operator)


def get_hdd_to_register(user, code: str) -> Hdd:
    hdd = get_hdd(user, code)
    if not can_register(user, hdd):
        raise PermissionDenied
    return hdd


def get_own_scan(user, pk: int) -> Scan:
    """自分が始めた読み取り。始めたあとに担当が変わったら、続けられない。"""
    scan = (Scan.objects.select_related("scope__hdd")
            .filter(pk=pk, user=user, scope__hdd__in=visible_hdds(user)).first())
    if scan is None or not can_register(user, scan.scope.hdd):
        raise Http404
    return scan


def require_operator(user) -> None:
    if not (user.is_authenticated and user.is_active and user.is_operator):
        raise PermissionDenied
