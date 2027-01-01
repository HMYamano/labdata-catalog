"""P5、P8：一覧の分割受信、前回との比較、一括反映（T04、T25、決定007、008）。

受け取った一覧は、新しい読み取り（Scan）として別に貯める。全件そろって利用者が確定したときに、
登録範囲の「今の一覧」の指し先を一度に切り替える。途中で止まっても、前の一覧はそのまま残る。
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.translation import gettext as tr
from django.utils.translation import gettext_lazy as tr_lazy

from . import access, ids
from .accounts import log
from .models import File, Hdd, Scan, ScanChunk, Scope
from .text import normalize
from .words import recorded

MAX_CHUNK_FILES = 5000
MAX_PATH = 32767  # Windowsで扱えるパスの上限
MAX_UNREADABLE = 10_000
MAX_INT = 2**53
SMALL = 20  # 前回がこの件数未満なら、率で判断しない（仮の値、第2節）
SAMPLES = 10
ABANDONED = timedelta(hours=24)
CLOCK_GAP = timedelta(minutes=10)  # 登録する人のPCとサーバーの、時計のずれの許容
DELETE_BATCH = 20_000
REASONS = {"cleanup": tr_lazy("大幅に整理した"), "moved": tr_lazy("フォルダを移動した"), "replaced": tr_lazy("中身を入れ替えた"), "other": tr_lazy("その他")}
_BAD_PATH = re.compile(r"[\x00-\x1f\\]|(^|/)\.{0,2}(/|$)|^[A-Za-z]:")


class Refused(Exception):
    """要求を受け付けない理由。文は利用者に見せるため、ファイル名を入れない。"""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _bad(message: str) -> Refused:
    return Refused(message, 400)


def _is_int(v, low: int = 0) -> bool:
    return type(v) is int and low <= v < MAX_INT


def _good_path(p) -> bool:
    if not isinstance(p, str) or not p or len(p) > MAX_PATH or _BAD_PATH.search(p):
        return False
    try:
        p.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# ---------------------------------------------------------------- 開始と受信


def _scanned_at(ms):
    """一覧ファイルの、HDDを読んだ日時（決定012）。"""
    if ms is None:
        return None
    now = timezone.now()
    try:
        when = datetime.fromtimestamp(ms / 1000, UTC) if _is_int(ms) else None
    except (OverflowError, OSError, ValueError):
        when = None
    if when is None or when > now + CLOCK_GAP:
        raise _bad(tr("HDDを読んだ日時が正しくありません。パソコンの時計を確かめて、もう一度読み取ってください。"))
    return min(when, now)


def check_hdd(user, code, id_tail) -> Hdd:
    """一覧を登録してよい場所、人、HDDかを確かめる。"""
    if not settings.SCAN_ALLOWED:
        raise Refused(tr("HDDの読み取りと登録は、管理用のパソコンのアプリで行います。"), 403)
    hdd = access.get_hdd_to_register(user, code if isinstance(code, str) else "")
    if hdd.status == Hdd.RETIRED:
        raise Refused(tr("退役したHDDです。登録するには、先に「退役を取り消す」を行ってください。"))
    if not ids.tail_matches(hdd.code, id_tail):
        raise _bad(tr("外装のIDの末尾4文字が、選んだHDDのIDと合いません。HDDを取り違えていないか確かめてください。"))
    return hdd


def start(user, code, id_tail, scope_id=None, scope_name=None, scanned_at=None, kind=None) -> Scan:
    hdd = check_hdd(user, code, id_tail)
    if kind not in (None, Hdd.NORMAL, Hdd.BACKUP):
        raise _bad(tr("区分が正しくありません。"))
    scanned_at = _scanned_at(scanned_at)
    with transaction.atomic():
        if scope_id is not None:
            scope = Scope.objects.filter(pk=scope_id, hdd=hdd).first() if _is_int(scope_id) else None
            if scope is None:
                raise Refused(tr("登録範囲が見つかりません。"), 404)
        else:
            name = scope_name.strip() if isinstance(scope_name, str) else ""
            if not 1 <= len(name) <= 100:
                raise _bad(tr("範囲名を100文字までで入力してください。"))
            scope, _ = Scope.objects.get_or_create(hdd=hdd, name=name)
            if scope.current_scan_id:
                raise Refused(tr("同じ名前の登録範囲があります。更新する場合は、その範囲を選んでください。"))
        if scanned_at and scope.last_success_at and scanned_at < scope.last_success_at:
            raise Refused(tr("この一覧は、前回の登録より古いものです。HDDをもう一度読み取ってください。"))
        # 同じ範囲の、終わっていない読み取りは取り消す（やり直しで重複させない）
        scope.scans.filter(state__in=(Scan.RECEIVING, Scan.READY)).update(state=Scan.CANCELLED)
        scan = Scan.objects.create(scope=scope, user=user, base_scan_id=scope.current_scan_id, started_at=timezone.now(),
                                   scanned_at=scanned_at, new_kind=kind or "")
    purge()
    return scan


def add_chunk(user, pk: int, index, files) -> int:
    access.get_own_scan(user, pk)  # 形式より先に、権限を確かめる
    if not _is_int(index) or not isinstance(files, list) or not 1 <= len(files) <= MAX_CHUNK_FILES:
        raise _bad(tr("一覧の形式が正しくありません。"))
    rows = []
    for f in files:
        if not (isinstance(f, list) and len(f) == 3 and _good_path(f[0]) and _is_int(f[1]) and _is_int(f[2], -MAX_INT)):
            raise _bad(tr("一覧に、受け付けられない項目があります。"))
        rows.append((pk, f[0], normalize(f[0]), f[1], f[2], False))
    if len({r[1] for r in rows}) != len(rows):
        raise _bad(tr("一覧に、同じ場所が重複しています。"))
    digest = hashlib.sha256(json.dumps(files).encode()).hexdigest()
    with transaction.atomic():
        scan = access.get_own_scan(user, pk)
        if scan.state != Scan.RECEIVING:
            raise Refused(tr("この読み取りは、一覧を受け付ける状態ではありません。もう一度読み取ってください。"))
        same = ScanChunk.objects.filter(scan=scan, index=index).first()
        if same:  # 応答が届かず、同じ分がもう一度送られた
            if same.digest != digest:
                raise Refused(tr("送り直された一覧の内容が、前と違います。もう一度読み取ってください。"))
            return same.count
        ScanChunk.objects.create(scan=scan, index=index, count=len(rows), digest=digest)
        if not scan.has_files:
            Scan.objects.filter(pk=pk).update(has_files=True)
        try:
            _insert(rows)
        except IntegrityError:
            raise Refused(tr("一覧に、同じ場所が重複しています。もう一度読み取ってください。")) from None
    return len(rows)


def _insert(rows) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO catalog_file (scan_id, rel_path, norm, size, mtime, carried) VALUES (%s, %s, %s, %s, %s, %s)", rows)


# ---------------------------------------------------------------- 全件の確認と比較


def _check_unreadable(items) -> list:
    if not isinstance(items, list) or len(items) > MAX_UNREADABLE:
        raise _bad(tr("読めなかった場所が多すぎるか、形式が正しくありません。"))
    result = []
    for u in items:
        if not isinstance(u, dict) or u.get("kind") not in ("folder", "file"):
            raise _bad(tr("読めなかった場所の形式が正しくありません。"))
        if u.get("path") == "":
            raise _bad(tr("選んだフォルダ自体を読めませんでした。前回の一覧はそのまま残っています。"))
        error = u.get("error")
        if not _good_path(u.get("path")) or not isinstance(error, str) or not re.fullmatch(r"[A-Za-z]{1,50}", error):
            raise _bad(tr("読めなかった場所の形式が正しくありません。"))
        result.append({"path": u["path"], "kind": u["kind"], "error": error})
    return result


def _under(path: str, places: set) -> bool:
    """path が、読めなかった場所そのものか、その中にあるか。"""
    if path in places:
        return True
    i = path.rfind("/")
    while i > 0:
        if path[:i] in places:
            return True
        i = path.rfind("/", 0, i)
    return False


def finish(user, pk: int, chunks, total, unreadable) -> dict:
    """全件の受領を確かめ、前回の一覧と比べる。まだ検索には反映しない。"""
    access.get_own_scan(user, pk)
    if not _is_int(chunks) or not _is_int(total):
        raise _bad(tr("件数の形式が正しくありません。"))
    unreadable = _check_unreadable(unreadable)
    with transaction.atomic():
        scan = access.get_own_scan(user, pk)
        if scan.state == Scan.READY:
            return scan.preview
        if scan.state != Scan.RECEIVING:
            raise Refused(tr("この読み取りは終わっています。もう一度読み取ってください。"))
        got = list(ScanChunk.objects.filter(scan=scan).order_by("index").values_list("index", "count"))
        if [i for i, _ in got] != list(range(chunks)) or sum(c for _, c in got) != total:
            raise Refused(tr("一覧の一部が届いていません。もう一度送ってください。"))
        carried = _carry_over(scan, unreadable)
        scan.preview = _compare(scan, total, carried)
        scan.unreadable = unreadable
        scan.file_count = total + carried
        scan.has_files = scan.has_files or carried > 0
        scan.state = Scan.READY
        scan.save()
    return scan.preview


def _carry_over(scan: Scan, unreadable: list) -> int:
    """決定007：読めなかった場所にある前回の項目を、前回の情報として残す。"""
    if scan.base_scan_id is None or not unreadable:
        return 0
    places = {u["path"] for u in unreadable}
    sent = File.objects.filter(scan=scan)
    keep = [r for r in File.objects.filter(scan=scan.base_scan_id).values_list("rel_path", "norm", "size", "mtime").iterator()
            if _under(r[0], places)]
    present = set()
    for i in range(0, len(keep), 5000):
        present.update(sent.filter(rel_path__in=[r[0] for r in keep[i:i + 5000]]).values_list("rel_path", flat=True))
    rows = [(scan.pk, *r, True) for r in keep if r[0] not in present]
    _insert(rows)
    return len(rows)


def _compare(scan: Scan, total: int, carried: int) -> dict:
    base = scan.base_scan
    result = {"total": total, "carried": carried, "previous": 0, "added": total, "changed": 0, "missing": 0,
              "rate": None, "verdict": "first", "samples_old": [], "samples_new": []}
    if base is None:
        return result
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*), coalesce(sum(n.size = o.size), 0), coalesce(sum(n.size <> o.size OR n.mtime <> o.mtime), 0)"
            " FROM catalog_file o JOIN catalog_file n ON n.scan_id = %s AND n.rel_path = o.rel_path AND NOT n.carried"
            " WHERE o.scan_id = %s", [scan.pk, base.pk])
        found, same_size, changed = cursor.fetchone()
    # 読めなかった場所の項目は、あるともないとも言えないため、率の計算から除く
    known = base.file_count - carried
    rate = same_size / known if known else 0
    verdict = "small" if base.file_count < SMALL else ("ok" if known and same_size * 2 >= known else "low")

    def samples(scan_id):
        return list(File.objects.filter(scan=scan_id).order_by("rel_path").values_list("rel_path", flat=True)[:SAMPLES])

    result.update(previous=base.file_count, added=total - found, changed=changed, missing=known - found, rate=rate,
                  verdict=verdict, samples_old=samples(base.pk), samples_new=samples(scan.pk))
    return result


# ---------------------------------------------------------------- 確定と取り消し


def apply(user, pk: int, id_tail=None, reason=None, samples_checked=None) -> Scan:
    with transaction.atomic():
        scan = access.get_own_scan(user, pk)
        scope, hdd = scan.scope, scan.scope.hdd
        if scan.state == Scan.APPLIED and scope.current_scan_id == scan.pk:
            return scan  # 応答が届かず、もう一度送られた
        if scan.state != Scan.READY or scope.current_scan_id != scan.base_scan_id:
            raise Refused(tr("この読み取りは確定できません。もう一度読み取ってください。"))
        verdict = scan.preview["verdict"]
        if verdict == "low" and not (ids.tail_matches(hdd.code, id_tail) and reason in REASONS):
            raise Refused(tr("別のHDDまたは別のフォルダの可能性があります。続けるには、IDの再入力と理由の選択が必要です。"))
        if verdict == "small" and samples_checked is not True:
            raise Refused(tr("前回と今回の一覧の例を見比べて、確認してください。"))
        scan.state = Scan.APPLIED
        scan.finished_at = timezone.now()
        scan.reason = reason if verdict == "low" else ""
        scan.save()
        _keep_previous(scope, scan.base_scan_id)
        scope.current_scan = scan
        scope.last_success_at = scan.scanned_at or scan.finished_at
        scope.save()
        before = recorded(hdd.get_status_display)
        if hdd.status != Hdd.LOANED:  # 読み取れたので、所在不明と故障は解ける
            hdd.status = Hdd.LOANED if hdd.loans.filter(returned_at=None).exists() else Hdd.AVAILABLE
            if before != recorded(hdd.get_status_display):
                log(user, "hdd.status", hdd.code, before=before, after=recorded(hdd.get_status_display))
        if scan.new_kind and scan.new_kind != hdd.kind:  # 区分は、一覧と同時に変える（T10）
            before = recorded(hdd.get_kind_display)
            hdd.kind = scan.new_kind
            log(user, "hdd.kind", hdd.code, before=before, after=recorded(hdd.get_kind_display))
        hdd.save(update_fields=["status", "kind"])
        rate = scan.preview["rate"]
        log(user, "scan.apply", hdd.code, before=f"{scan.preview['previous']}件",
            after=f"{scan.file_count}件" + ("" if rate is None else f"、一致率{rate:.0%}")
            + (f"、理由：{recorded(lambda: REASONS[reason])}" if scan.reason else ""))
    purge()
    return scan


_COLUMNS = "scan_id, rel_path, norm, size, mtime, carried"


def _keep_previous(scope: Scope, scan_id) -> None:
    """scan_id の一覧を「1世代前」として別の表に写す。それより前のものは消す。"""
    with connection.cursor() as cursor:
        if scope.previous_scan_id:
            cursor.execute("DELETE FROM catalog_previousfile WHERE scan_id = %s", [scope.previous_scan_id])
        if scan_id:
            cursor.execute(f"INSERT INTO catalog_previousfile ({_COLUMNS}) SELECT {_COLUMNS} FROM catalog_file"
                           " WHERE scan_id = %s", [scan_id])
    scope.previous_scan_id = scan_id


def restore_previous(user, code: str, scope_id: int) -> Scope:
    """更新を取りやめ、1世代前の一覧に戻す（T26）。今の一覧が、新しい「1世代前」になる。"""
    hdd = access.get_hdd_to_register(user, code)
    with transaction.atomic():
        scope = access.visible_scopes(user).select_related("previous_scan", "current_scan").filter(hdd=hdd, pk=scope_id).first()
        if scope is None:
            raise Refused(tr("登録範囲が見つかりません。"), 404)
        target, current = scope.previous_scan, scope.current_scan
        if target is None:
            raise Refused(tr("戻せる一覧がありません。"))
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM catalog_file WHERE scan_id = %s", [target.pk])  # 消し残りがあれば、先に消す
            cursor.execute(f"INSERT INTO catalog_file ({_COLUMNS}) SELECT {_COLUMNS} FROM catalog_previousfile"
                           " WHERE scan_id = %s", [target.pk])
            if cursor.rowcount != target.file_count:
                raise Refused(tr("前の一覧の件数が合わないため、戻していません。今の一覧はそのままです。"))
        _keep_previous(scope, current.pk)
        scope.scans.filter(state__in=(Scan.RECEIVING, Scan.READY)).update(state=Scan.CANCELLED)
        target.has_files = True
        target.save(update_fields=["has_files"])
        scope.current_scan = target
        scope.last_success_at = target.scanned_at or target.finished_at
        scope.save()
        log(user, "scan.restore", hdd.code, before=f"{current.file_count}件", after=f"{target.file_count}件")
    purge()
    return scope


def cancel(user, pk: int) -> None:
    with transaction.atomic():
        scan = access.get_own_scan(user, pk)
        if scan.state in (Scan.RECEIVING, Scan.READY):
            scan.state = Scan.CANCELLED
            scan.finished_at = timezone.now()
            scan.save()
    purge()


def purge() -> None:
    """使わなくなった一覧（取り消し、入れ替え前、24時間以上の放置）を、少しずつ消す。"""
    old = timezone.now() - ABANDONED
    Scan.objects.filter(state__in=(Scan.RECEIVING, Scan.READY), started_at__lt=old).update(state=Scan.CANCELLED)
    current = Scope.objects.filter(current_scan__isnull=False).values("current_scan")
    stale = Scan.objects.filter(has_files=True, state__in=(Scan.CANCELLED, Scan.APPLIED)).exclude(pk__in=current)
    for pk in list(stale.values_list("pk", flat=True)):
        while True:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM catalog_file WHERE id IN (SELECT id FROM catalog_file WHERE scan_id = %s LIMIT %s)",
                               [pk, DELETE_BATCH])
                if cursor.rowcount < DELETE_BATCH:
                    break
        Scan.objects.filter(pk=pk).update(has_files=False)
