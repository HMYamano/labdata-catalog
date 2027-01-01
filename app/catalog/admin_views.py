"""運用担当者の画面：最初の設定、履歴、書き出し、バックアップと復元、共有。"""

import os
from datetime import datetime

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ValidationError
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as tr
from django.utils.translation import gettext_lazy as tr_lazy
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods

from . import access, accounts, backup, export, history, share, words
from .models import Hdd, User

LOCKED_MESSAGE = tr_lazy("失敗が続いたため、15分間止めています。時間をおいて、もう一度試してください。")


def password_error(request) -> str:
    """管理操作の前に、本人のパスワードをもう一度確かめる（第9節）。問題がなければ空。"""
    try:
        user = accounts.check_password(request, request.user.username, request.POST.get("password", ""))
    except accounts.Locked:
        return LOCKED_MESSAGE
    return "" if user == request.user else tr("あなたのパスワードが違います。")


@login_not_required
@require_http_methods(["GET", "POST"])
def setup_page(request):
    """最初の1回だけ：運用担当者（管理する人）を決める。デスクトップアプリの窓だけで開ける。"""
    if not settings.DESKTOP or not accounts.needs_setup():
        raise Http404
    known = User.objects.filter(is_operator=True, is_active=True).order_by("username")
    error = ""
    if request.method == "POST":
        password = request.POST.get("password", "")
        try:
            if password != request.POST.get("again", ""):
                raise ValidationError(tr("2つのパスワードが違います。"))
            if known:  # 復元したカタログ。利用者はいるが、パスワードは保存されていない
                user = accounts.claim_operator(request.POST.get("operator", ""), password)
            else:
                user = accounts.create_first_operator(request.POST.get("username", "").strip(),
                                                      request.POST.get("display_name", "").strip(), password)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("search")
        except ValidationError as e:
            error = " ".join(e.messages)
    return render(request, "catalog/setup.html", {"error": error, "values": request.POST, "known": known})


@require_GET
def history_page(request):
    access.require_operator(request.user)
    text = request.GET.get("from", "0")
    offset = int(text) if text.isascii() and text.isdigit() and len(text) < 10 else 0
    found = history.entries(offset=offset, limit=history.PAGE + 1)
    return render(request, "catalog/history.html", {
        "entries": found[:history.PAGE], "older": offset + history.PAGE if len(found) > history.PAGE else None,
        "newer": max(0, offset - history.PAGE) if offset else None})


# ---------------------------------------------------------------- 書き出しとバックアップ


@require_http_methods(["GET", "POST"])
def export_page(request):
    access.require_operator(request.user)
    error = ""
    if request.method == "POST":
        kind = request.POST.get("kind")
        if kind not in ("csv", "jsonl"):
            error = tr("書き出す形式を選んでください。")
        elif request.POST.get("understood") != "yes":
            error = tr("暗号化されないことを確かめて、印を付けてください。")
        else:
            error = password_error(request)
        if not error:
            hdds, files = export.count(request.user)
            accounts.log(request.user, f"export.{kind}", "カタログ", after=f"HDD {hdds}台、ファイル {files}件")
            response = StreamingHttpResponse(export.stream(request.user, kind), content_type="application/zip")
            name = timezone.localtime().strftime(f"labdata-{kind}-%Y%m%d-%H%M.zip")
            response["Content-Disposition"] = f'attachment; filename="{name}"'
            return response
    return render(request, "catalog/export.html", {"error": error, "count": export.count(request.user)})


def _with_names(kinds: dict | None) -> list:
    """区分ごとの件数を、画面に出す形にする。"""
    return [(label, (kinds or {}).get("hdds", {}).get(k, 0), (kinds or {}).get("files", {}).get(k, 0)) for k, label in Hdd.KINDS]


@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def backup_page(request):
    """状態は、共有の画面からも見られる。設定、鍵、実行は、管理用パソコンのアプリだけ。"""
    access.require_operator(request.user)
    error, secret = "", ""
    if request.method == "POST":
        if not settings.DESKTOP:
            raise Http404
        action = request.POST.get("action")
        error = password_error(request)
        if not error:
            try:
                if action == "folder":
                    backup.set_destination(request.POST.get("destination", ""))
                elif action == "key":
                    secret = backup.new_recovery_key()
                elif action == "confirm":
                    backup.confirm_recovery_key(request.POST.get("recovery", ""))
                elif action == "run":
                    backup.run()
                else:
                    raise Http404
                if action != "key":  # 鍵は、控えを確かめたときに記録する
                    accounts.log(request.user, "backup.keys" if action == "confirm" else f"backup.{action}", "バックアップ")
                    return redirect("backup")
            except backup.BackupError as e:
                error = str(e)
    config, status = backup.config(), backup.status()
    return render(request, "catalog/backup.html", {
        "error": error, "last_error": words.show(status.get("error", "")), "secret": secret, "config": config, "status": status, "problems": backup.problems(),
        "last": datetime.fromisoformat(status["last_success"]) if status.get("last_success") else None,
        "tried": datetime.fromisoformat(status["last_try"]) if status.get("last_try") else None,
        "example": r"E:\labdata-backup" if os.name == "nt" else "/Volumes/USB/labdata-backup",
        "same_drive": backup.same_drive(), "kinds": _with_names(status.get("kinds"))})


@sensitive_post_parameters()
@login_not_required
@require_http_methods(["GET", "POST"])
def restore_page(request):
    """保存ファイルからの復元。新しいパソコンでは、利用者がまだいないので、ログインの前に使える。"""
    if not settings.DESKTOP:
        raise Http404
    fresh = not User.objects.exists()
    if not fresh:
        if not request.user.is_authenticated or request.user.must_change_password:
            return redirect("login")
        access.require_operator(request.user)
    error = ""
    if request.method == "POST":
        action = request.POST.get("action")
        error = "" if fresh or action == "discard" else password_error(request)
        if not error:
            try:
                if action == "check":
                    file = request.FILES.get("file")
                    if file is None:
                        raise backup.BackupError(tr("保存ファイルを選んでください。"))
                    backup.restore(file, file.size, request.POST.get("recovery", ""))
                elif action == "discard":
                    backup.discard()
                elif action == "switch":
                    if not share.stop():
                        raise backup.BackupError(tr("共有を止められませんでした。先に、共有を止めてください。"))
                    backup.switch()
                    return render(request, "catalog/restored.html")
                else:
                    raise Http404
                return redirect("restore")
            except backup.BackupError as e:
                error = str(e)
    pending = backup.pending()
    return render(request, "catalog/restore.html", {
        "error": error, "pending": pending, "kinds": _with_names(pending.get("kinds")), "fresh": fresh,
        "created": datetime.fromisoformat(pending["created"]) if pending else None})


# ---------------------------------------------------------------- 共有（管理用パソコンのアプリだけ）


def _share_action(request, config: dict) -> None:
    action = request.POST.get("action")
    if action == "stop":  # 急ぐことがあるため、止めるときはパスワードを求めない
        if not share.stop():
            raise share.ShareError(tr("共有を止められませんでした。もう一度押すか、パソコンを再起動してください。"))
    else:
        error = password_error(request)
        if error:
            raise share.ShareError(error)
        if action == "start":
            share.start()
        elif share.running():
            raise share.ShareError(tr("共有中は変えられません。先に共有を止めてください。"))
        elif action == "config":
            share.save(share.parse(**{k: request.POST.get(k, "") for k in ("host", "address", "port", "allow")}))
        elif action == "certificate":
            files = [request.FILES.get(k) for k in ("cert", "key")]
            if not config:
                raise share.ShareError(tr("先に、名前とアドレスを保存してください。"))
            if not all(files) or any(f.size > 1_000_000 for f in files):
                raise share.ShareError(tr("証明書と秘密鍵のファイルを、両方選んでください。"))
            share.save_certificate(config["host"], *(f.read() for f in files))
        else:
            raise Http404
    accounts.log(request.user, f"share.{action}", "共有")


@require_http_methods(["GET", "POST"])
def share_page(request):
    if not settings.DESKTOP:
        raise Http404
    access.require_operator(request.user)
    saved, error = share.load(), ""
    shown = {**saved, "allow": ", ".join(saved.get("allow", []))}
    if request.method == "POST":
        try:
            _share_action(request, saved)
            return redirect("share")
        except share.ShareError as e:
            error = str(e)
            if request.POST.get("action") == "config":
                shown = request.POST
    return render(request, "catalog/share.html", {
        "config": shown, "error": error, "status": share.running(), "problems": share.problems(saved),
        "certificate": share.certificate(saved["host"]) if saved else None, "warn_days": share.WARN_DAYS})
