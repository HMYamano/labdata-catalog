"""HDDの所在：貸出、返却、所在不明、故障、退役、担当者の変更（仕様書第3、4節、T06、T27）。"""

from datetime import date

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as tr

from . import access
from .accounts import log
from .ingest import Refused
from .models import Hdd, Loan, Scan, User
from .words import recorded

# 操作: (元の状態, 新しい状態。None は貸出などから決める, 履歴での名前)
MARKS = {
    "found": ((Hdd.MISSING,), None),
    "broken": ((Hdd.AVAILABLE, Hdd.LOANED, Hdd.MISSING), Hdd.BROKEN),
    "repaired": ((Hdd.BROKEN,), None),
    "retire": ((Hdd.PREPARING, Hdd.AVAILABLE, Hdd.MISSING, Hdd.BROKEN), Hdd.RETIRED),
    "unretire": ((Hdd.RETIRED,), None),
}


def open_loan(hdd: Hdd) -> Loan | None:
    return hdd.loans.select_related("borrower").filter(returned_at=None).first()


def usual_status(hdd: Hdd) -> str:
    """問題がないときの状態。"""
    if hdd.loans.filter(returned_at=None).exists():
        return Hdd.LOANED
    return Hdd.AVAILABLE if hdd.scopes.filter(current_scan__isnull=False).exists() else Hdd.PREPARING


def _fresh(user, hdd: Hdd) -> Hdd:
    """ほかの人の変更を見落とさないよう、トランザクションの中で読み直す。"""
    return access.get_hdd(user, hdd.code)


def _set(user, hdd: Hdd, action: str, status: str, after: str = "") -> None:
    before = recorded(hdd.get_status_display)
    hdd.status = status
    hdd.save(update_fields=["status", "holder"])
    log(user, action, hdd.code, before=before, after=after or recorded(hdd.get_status_display))


def lend(user, hdd: Hdd, borrower: User, due_on: date | None) -> Loan:
    """貸す、または借りる。担当分のHDDか、自分が借りるときだけ（運用担当者は、すべて）。"""
    try:
        with transaction.atomic():
            hdd = _fresh(user, hdd)
            if not (access.can_manage(user, hdd) or borrower.pk == user.pk):
                raise PermissionDenied
            if hdd.status != Hdd.AVAILABLE:
                raise Refused(tr("今の状態が「{status}」のため、貸出を記録できません。").format(status=hdd.get_status_display()))
            if not borrower.is_active:
                raise Refused(tr("利用を停止した人には貸せません。"))
            if due_on and due_on < timezone.localdate():
                raise Refused(tr("返却予定日は、今日か、それより後にしてください。"))
            loan = Loan.objects.create(hdd=hdd, borrower=borrower, lent_at=timezone.now(), due_on=due_on)
            hdd.holder = borrower
            _set(user, hdd, "hdd.lend", Hdd.LOANED,
                 f"貸出中：{borrower.display_name}" + (f"、返却予定 {due_on.isoformat()}" if due_on else ""))
    except IntegrityError:
        raise Refused(tr("ほかの人への貸出が、先に記録されました。")) from None
    return loan


def give_back(user, hdd: Hdd) -> None:
    with transaction.atomic():
        hdd = _fresh(user, hdd)
        loan = open_loan(hdd)
        if loan is None:
            raise Refused(tr("貸出中ではありません。"))
        if not (access.can_manage(user, hdd) or loan.borrower_id == user.pk):
            raise PermissionDenied
        loan.returned_at = timezone.now()
        loan.save(update_fields=["returned_at"])
        hdd.holder = hdd.owner
        _set(user, hdd, "hdd.return", hdd.status if hdd.status in (Hdd.BROKEN, Hdd.RETIRED) else usual_status(hdd))


def report_missing(user, hdd: Hdd) -> None:
    """所在不明の報告は、メンバーの誰でもできる。"""
    with transaction.atomic():
        hdd = _fresh(user, hdd)
        if hdd.status not in (Hdd.AVAILABLE, Hdd.LOANED):
            raise Refused(tr("今の状態が「{status}」のため、報告できません。").format(status=hdd.get_status_display()))
        _set(user, hdd, "hdd.missing", Hdd.MISSING)


def mark(user, hdd: Hdd, action: str) -> None:
    allowed, status = MARKS[action]
    with transaction.atomic():
        hdd = _fresh(user, hdd)
        if not access.can_manage(user, hdd):
            raise PermissionDenied
        if hdd.status not in allowed:
            raise Refused(tr("今の状態が「{status}」のため、この操作はできません。").format(status=hdd.get_status_display()))
        if status == Hdd.RETIRED and open_loan(hdd):
            raise Refused(tr("先に、返却を記録してください。"))
        _set(user, hdd, f"hdd.{action}", status or usual_status(hdd))


def change_owner(by, hdds: list, owner: User) -> None:
    """担当者を変える。IDと履歴は変わらない。手元にある（貸出中でない）ものは、保持者も新しい担当者にする。"""
    access.require_operator(by)
    if not owner.is_active:
        raise Refused(tr("利用を停止した人は、担当者にできません。"))
    with transaction.atomic():
        for hdd in hdds:
            hdd = Hdd.objects.select_related("owner").get(pk=hdd.pk)
            if hdd.owner_id == owner.pk:
                continue
            before = hdd.owner.display_name
            hdd.owner = owner
            if not open_loan(hdd):
                hdd.holder = owner
            hdd.save(update_fields=["owner", "holder"])
            # 前の担当者が始めた読み取りは、続けさせない
            Scan.objects.filter(scope__hdd=hdd, state__in=(Scan.RECEIVING, Scan.READY)).update(state=Scan.CANCELLED)
            log(by, "hdd.owner", hdd.code, before=before, after=owner.display_name)
