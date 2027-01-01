"""画面：ログイン、検索、HDD、利用者。"""

from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.forms import PasswordChangeForm
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as tr
from django.utils.translation import gettext_lazy as tr_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import access, accounts, browse, custody, history, ids, ingest
from .admin_views import LOCKED_MESSAGE, password_error
from .models import Hdd, User
from .text import normalize
from .words import recorded


class PlainForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **{"label_suffix": "", **kwargs})


class HddForm(PlainForm):
    old_ids = forms.CharField(label=tr_lazy("前に使っていたID"), required=False, max_length=300,
                              help_text=tr_lazy("旧IDがあれば入れる。検索に使えます（例：HDD-007）。複数はカンマで区切る。"))

    class Meta:
        model = Hdd
        fields = ["name", "location"]
        help_texts = {
            "name": tr_lazy("見分けやすい名前（例：撮像データ 2026）。ほかのHDDと同じでもかまいません。"),
            "location": tr_lazy("HDDの現物を置く部屋や棚（例：実験室 棚2）。パソコンのフォルダの場所ではありません。空欄でもかまいません。"),
        }

    def clean_old_ids(self):
        found = ids.split_aliases(self.cleaned_data["old_ids"])
        if len(found) > ids.MAX_ALIASES or any(len(t) > 50 for t in found):
            raise forms.ValidationError(tr("旧IDは、50文字までのものを10個までにしてください。"))
        return found


class NewHddForm(HddForm):
    backup = forms.BooleanField(label=tr_lazy("バックアップ用HDD"), required=False,
                                help_text=tr_lazy("ほかのHDDの複製だけが入っている場合に付ける。原本と複製が混ざる場合は付けない。"))


class EditHddForm(HddForm):
    class Meta(HddForm.Meta):
        fields = ["name", "location", "kind"]


class InviteForm(PlainForm):
    class Meta:
        model = User
        fields = ["username", "display_name", "is_operator"]


# ---------------------------------------------------------------- ログイン


@login_not_required
@require_http_methods(["GET", "POST"])
def login_page(request):
    if settings.DESKTOP and accounts.needs_setup():
        return redirect("setup")
    error = ""
    if request.method == "POST":
        try:
            user = accounts.check_password(request, request.POST.get("username", ""), request.POST.get("password", ""))
        except accounts.Locked:
            error = LOCKED_MESSAGE
        else:
            if user is not None:
                login(request, user)
                target = request.GET.get("next", "")
                ok = url_has_allowed_host_and_scheme(target, allowed_hosts=None) and target.startswith("/")
                return redirect(target if ok else "/")
            error = tr("ログイン名かパスワードが違います。")
    return render(request, "catalog/login.html", {"error": error})


@require_POST
def logout_page(request):
    logout(request)
    return redirect("login")


@require_http_methods(["GET", "POST"])
def password_page(request):
    form = PasswordChangeForm(request.user, request.POST or None, label_suffix="")
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["old_password"] == form.cleaned_data["new_password1"]:
            form.add_error("new_password1", tr("今のパスワードと違うものにしてください。"))
        else:
            with transaction.atomic():
                request.user.must_change_password = False
                user = form.save()
                accounts.log(user, "user.password", user.username)
            update_session_auth_hash(request, user)
            return redirect("search")
    return render(request, "catalog/password.html", {"form": form})


# ---------------------------------------------------------------- 検索とHDD


@require_GET
def search_page(request):
    return render(request, "catalog/search.html", {"owners": access.visible_owners(request.user)})


@require_GET
def browse_page(request):
    hdds = sorted(browse.hdds(request.user), key=lambda h: h.status == Hdd.RETIRED)  # 退役は最後に出す
    for h in hdds:
        h.find = normalize(f"{h.name} {h.code} {h.owner.display_name}")
    start = request.GET.get("hdd", "")
    return render(request, "catalog/browse.html", {"hdds": hdds, "start": start if any(h.code == start for h in hdds) else ""})


def _with_loans(hdds) -> list:
    """一覧に出す、貸出と古い登録準備中の情報を付ける。"""
    hdds = list(hdds.select_related("owner", "holder").prefetch_related("loans"))
    limit = timezone.now() - timedelta(days=30)
    for h in hdds:
        h.loan = next((x for x in h.loans.all() if x.returned_at is None), None)
        h.long_preparing = h.status == Hdd.PREPARING and h.created_at < limit
        h.overdue = bool(h.loan and h.loan.due_on and h.loan.due_on < timezone.localdate())
    return hdds


@require_GET
def hdd_list(request):
    hdds = access.visible_hdds(request.user)
    show = request.GET.get("show", "")
    filters = {"": ~Q(status=Hdd.RETIRED), "mine": Q(owner=request.user) | Q(holder=request.user),
               "attention": Q(status__in=(Hdd.MISSING, Hdd.BROKEN, Hdd.LOANED, Hdd.PREPARING)), "retired": Q(status=Hdd.RETIRED)}
    if show not in filters:
        show = ""
    return render(request, "catalog/hdds.html", {
        "hdds": _with_loans(hdds.filter(filters[show]).order_by("name", "code")), "show": show,
        "tabs": [("", tr("すべて")), ("mine", tr("自分の担当・手元")), ("attention", tr("確認が必要・貸出中")), ("retired", tr("退役"))]})


@require_http_methods(["GET", "POST"])
def hdd_new(request):
    if not settings.SCAN_ALLOWED:  # 決定014：登録は、管理用パソコンだけで行う
        return render(request, "403.html", {"reason": tr("HDDの登録は、管理用のパソコンのアプリで行います。")}, status=403)
    form = NewHddForm(request.POST or None)
    proxy = settings.DESKTOP and request.user.is_operator  # 決定015：運用担当者は、ほかの人のHDDも登録できる
    owner = request.user
    if proxy and request.POST.get("owner"):
        owner = access.active_users().filter(pk=_number(request.POST["owner"])).first()
    if request.method == "POST" and form.is_valid() and owner:
        data = form.cleaned_data
        with transaction.atomic():
            hdd = ids.create_hdd(owner, data["name"], data["location"], Hdd.BACKUP if data["backup"] else Hdd.NORMAL)
            ids.set_aliases(hdd, data["old_ids"])
            accounts.log(request.user, "hdd.create", hdd.code, after=f"{hdd.name}／担当 {owner.display_name}")
        return redirect("hdd", code=hdd.code)
    return render(request, "catalog/hdd_form.html", {
        "form": form, "title": tr("HDDを登録"), "owners": access.active_users() if proxy else None, "owner": owner or request.user})


def _detail(request, hdd, error="", status=200):
    user = request.user
    loan = custody.open_loan(hdd)
    manage = access.can_manage(user, hdd)
    scopes = list(access.visible_scopes(user).filter(hdd=hdd).select_related("current_scan", "previous_scan").order_by("name"))
    return render(request, "catalog/hdd.html", {
        "hdd": hdd, "scopes": scopes, "loan": loan, "error": error, "manage": manage, "mine": hdd.owner_id == user.pk,
        "overdue": bool(loan and loan.due_on and loan.due_on < timezone.localdate()),
        "aliases": hdd.aliases.order_by("pk"), "can_register": access.can_register(user, hdd),
        "can_scan": settings.SCAN_ALLOWED and access.can_register(user, hdd) and hdd.status != Hdd.RETIRED,
        "can_return": loan and (manage or loan.borrower_id == user.pk), "today": timezone.localdate().isoformat(),
        "borrowers": access.active_users() if manage else None,
        "log": history.entries(hdd.code, limit=30) if manage else None}, status=status)


@require_GET
def hdd_detail(request, code):
    return _detail(request, access.get_hdd(request.user, code))


@require_http_methods(["GET", "POST"])
def hdd_edit(request, code):
    hdd = access.get_own_hdd(request.user, code)

    def summary(h):
        return "／".join([h.name, h.location, recorded(h.get_kind_display), *h.aliases.order_by("pk").values_list("text", flat=True)])

    before = summary(hdd)
    form = EditHddForm(request.POST or None, instance=hdd,
                       initial={"old_ids": ", ".join(hdd.aliases.order_by("pk").values_list("text", flat=True))})
    kind = hdd.kind
    form.fields["kind"].required = False
    form.fields["kind"].choices = [c for c in Hdd.KINDS if c[0] != Hdd.UNKNOWN or kind == Hdd.UNKNOWN]  # 前の版から引き継いだものだけ
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            hdd = form.save(commit=False)
            hdd.kind = form.cleaned_data["kind"] or kind
            hdd.name_norm = normalize(hdd.name)
            hdd.save(update_fields=["name", "name_norm", "location", "kind"])
            ids.set_aliases(hdd, form.cleaned_data["old_ids"])
            accounts.log(request.user, "hdd.edit", hdd.code, before=before, after=summary(hdd))
        return redirect("hdd", code=hdd.code)
    return render(request, "catalog/hdd_form.html", {"form": form, "title": tr("HDDの情報を変更"), "hdd": hdd})


def _number(text) -> int:
    return int(text) if isinstance(text, str) and text.isascii() and text.isdigit() and len(text) < 19 else 0


@require_POST
def hdd_record(request, code):
    """貸出、返却、所在不明などの記録。HDDを読まないので、Web版からもできる。"""
    hdd, user, action = access.get_hdd(request.user, code), request.user, request.POST.get("action")
    try:
        if action == "lend":
            borrower, due = user, None
            if request.POST.get("borrower"):
                borrower = access.active_users().filter(pk=_number(request.POST["borrower"])).first()
            if request.POST.get("due_on"):
                try:
                    due = parse_date(request.POST["due_on"])
                except ValueError:
                    due = None
                if due is None:
                    raise ingest.Refused(tr("返却予定日が正しくありません。"), 400)
            if borrower is None:
                raise ingest.Refused(tr("借りる人を選んでください。"), 400)
            custody.lend(user, hdd, borrower, due)
        elif action == "return":
            custody.give_back(user, hdd)
        elif action == "missing":
            custody.report_missing(user, hdd)
        elif action in custody.MARKS:
            custody.mark(user, hdd, action)
        else:
            raise Http404
    except ingest.Refused as e:
        return _detail(request, access.get_hdd(user, code), str(e), e.status)
    return redirect("hdd", code=hdd.code)


@require_POST
def hdd_restore(request, code):
    hdd = access.get_hdd_to_register(request.user, code)
    try:
        ingest.restore_previous(request.user, code, _number(request.POST.get("scope")))
    except ingest.Refused as e:
        return _detail(request, hdd, str(e), e.status)
    return redirect("hdd", code=hdd.code)


@require_GET
def scan_page(request, code):
    hdd = access.get_hdd_to_register(request.user, code)
    if not settings.SCAN_ALLOWED or hdd.status == Hdd.RETIRED:
        return redirect("hdd", code=hdd.code)
    scopes = access.visible_scopes(request.user).filter(hdd=hdd).order_by("name")
    return render(request, "catalog/scan.html", {
        "hdd": hdd, "scopes": scopes, "selected": request.GET.get("scope", ""), "reasons": ingest.REASONS.items(),
        "proxy": hdd.owner_id != request.user.pk})


# ---------------------------------------------------------------- 利用者の管理（運用担当者だけ）


def _users(request, form=None, **extra):
    users = User.objects.annotate(owned=Count("hdds", filter=~Q(hdds__status=Hdd.RETIRED), distinct=True),
                                  held=Count("held_hdds", filter=~Q(held_hdds__status=Hdd.RETIRED), distinct=True))
    return render(request, "catalog/users.html", {
        "form": form or InviteForm(), "users": users.order_by("-is_active", "username"), **extra})


@require_http_methods(["GET", "POST"])
def users_page(request):
    access.require_operator(request.user)
    if request.method == "GET":
        return _users(request)
    form = InviteForm(request.POST)
    if not form.is_valid():
        return _users(request, form)
    error = password_error(request)
    if error:
        return _users(request, form, error=error)
    data = form.cleaned_data
    user, password = accounts.invite(request.user, data["username"], data["display_name"], data["is_operator"])
    return _users(request, temporary_password=password, target=user)


@require_POST
def user_action(request, pk, action):
    access.require_operator(request.user)
    target = User.objects.filter(pk=pk).first()
    if target is None or action not in ("stop", "resume", "reset"):
        raise Http404
    error = password_error(request)
    if error:
        return _users(request, error=error)
    if action == "stop":
        if not accounts.stop(request.user, pk):
            return _users(request, error=tr("最後の運用担当者は停止できません。先に、別の運用担当者を招待してください。"))
    elif action == "resume":
        accounts.resume(request.user, pk)
    else:
        return _users(request, temporary_password=accounts.reset_password(request.user, pk), target=target)
    return redirect("users")


@require_http_methods(["GET", "POST"])
def handover_page(request, pk):
    """卒業や異動のとき：その人が担当か保持しているHDDを確かめ、担当者を変える（第4節、T06）。"""
    access.require_operator(request.user)
    person = User.objects.filter(pk=pk).first()
    if person is None:
        raise Http404
    hdds = access.visible_hdds(request.user).filter(Q(owner=person) | Q(holder=person)).exclude(status=Hdd.RETIRED)
    error = ""
    if request.method == "POST":
        chosen = list(hdds.filter(owner=person, code__in=request.POST.getlist("hdd")))
        owner = access.active_users().exclude(pk=person.pk).filter(pk=_number(request.POST.get("owner"))).first()
        error = password_error(request)
        if not error and not chosen:
            error = tr("担当者を変えるHDDを選んでください。")
        if not error and owner is None:
            error = tr("新しい担当者を選んでください。")
        if not error:
            custody.change_owner(request.user, chosen, owner)
            return redirect("handover", pk=pk)
    return render(request, "catalog/handover.html", {
        "person": person, "hdds": _with_loans(hdds.order_by("name", "code")), "error": error,
        "owners": access.active_users().exclude(pk=person.pk)})
