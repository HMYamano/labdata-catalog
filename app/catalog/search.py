"""P7：検索（決定002、004、005）と、区分別の件数（仕様書第7節）。

検索用表記の列を全件走査する。件数が増えて遅くなったら、このファイルだけを2文字索引に替える。
"""

from contextlib import contextmanager

from django.db import connection

from . import access, ids
from .models import Hdd, Loan
from .text import split_terms

PAGE_SIZE = 50
COUNT_LIMIT = 1000
MAX_OFFSET = 10_000
MAX_HDDS = 20


@contextmanager
def snapshot():
    """中の問い合わせを、すべて同じ時点の一覧に対して行う。書き込みの順番待ちはしない。"""
    if connection.in_atomic_block:
        yield
        return
    connection.ensure_connection()
    with connection.cursor() as cursor:
        cursor.execute("BEGIN DEFERRED")
        try:
            yield
        finally:
            cursor.execute("COMMIT")


def search(user, query: str, hdd: str = "", hdd_name: str = "", owner: int | None = None, offset: int = 0,
           backup: bool = False) -> dict:
    """backup が False なら、バックアップ用HDDの中身は出さず、件数だけを返す。"""
    terms = split_terms(query)
    if not terms:
        return {"count": 0, "over": False, "backup": 0, "backup_over": False, "rows": [], "hdds": []}
    with snapshot():
        scopes = access.visible_scopes(user)
        narrowed = False
        if hdd:  # IDを指定したときは、区分にも退役にも関係なく探す
            scopes, narrowed = scopes.filter(hdd__in=Hdd.objects.filter(ids.matches(hdd))), True
            backup = True
        else:
            scopes = scopes.exclude(hdd__status=Hdd.RETIRED)
        for t in split_terms(hdd_name):
            scopes, narrowed = scopes.filter(hdd__name_norm__contains=t), True
        if owner is not None:
            scopes, narrowed = scopes.filter(hdd__owner=owner), True
        by_scan = {s.current_scan_id: s for s in scopes.select_related("hdd__owner", "hdd__holder")}
        backups = [k for k, s in by_scan.items() if s.hdd.kind == Hdd.BACKUP]
        shown = list(by_scan) if backup else [k for k in by_scan if k not in set(backups)]
        in_backup = _count(backups, terms, True)
        count = _count(shown, terms, narrowed)
        rows = _rows(shown, terms, narrowed, offset) if count > min(offset, COUNT_LIMIT) else []
        loans = _loans([by_scan[r[0]].hdd_id for r in rows])
        return {
            "count": min(count, COUNT_LIMIT), "over": count > COUNT_LIMIT,
            "backup": min(in_backup, COUNT_LIMIT), "backup_over": in_backup > COUNT_LIMIT,
            "rows": [_row(by_scan[scan_id], loans, *rest) for scan_id, *rest in rows],
            "hdds": _hdds(user, query, terms) if offset == 0 else [],
        }


def _where(scan_ids: list, terms: list, narrowed: bool) -> tuple:
    # 全体を調べるときは、索引をたどらずに表を順に読むほうが速い（先頭の + は索引を使わせない印）
    column = "f.scan_id" if narrowed else "+f.scan_id"
    return (f"{column} IN ({', '.join(['%s'] * len(scan_ids))})" + " AND instr(f.norm, %s) > 0" * len(terms),
            [*scan_ids, *terms])


def _count(scan_ids: list, terms: list, narrowed: bool) -> int:
    if not scan_ids:
        return 0
    where, params = _where(scan_ids, terms, narrowed)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM (SELECT 1 FROM catalog_file f WHERE {where} LIMIT {COUNT_LIMIT + 1})", params)
        return cursor.fetchone()[0]


def _rows(scan_ids: list, terms: list, narrowed: bool, offset: int) -> list:
    where, params = _where(scan_ids, terms, narrowed)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT f.scan_id, f.rel_path, f.size, f.mtime, f.carried FROM catalog_file f"
            " CROSS JOIN catalog_scope s ON s.current_scan_id = f.scan_id CROSS JOIN catalog_hdd h ON h.id = s.hdd_id"
            f" WHERE {where} ORDER BY h.name, f.rel_path, h.code, s.name LIMIT %s OFFSET %s",
            [*params, PAGE_SIZE, offset])
        return cursor.fetchall()


def _loans(hdd_ids: list) -> dict:
    """貸出中のHDDの、返却予定日。"""
    return dict(Loan.objects.filter(hdd__in=set(hdd_ids), returned_at=None).values_list("hdd_id", "due_on"))


def _place(hdd: Hdd, loans: dict) -> dict:
    """「誰の、どのHDDで、今どこにあるか」。"""
    due = loans.get(hdd.pk)
    return {"owner": hdd.owner.display_name, "location": hdd.location, "kind": hdd.kind, "kind_label": hdd.get_kind_display(),
            "status": hdd.status, "status_label": hdd.get_status_display(), "holder": hdd.holder.display_name,
            "due": due.isoformat() if due else None}


def _row(scope, loans, rel_path, size, mtime, carried) -> dict:
    hdd = scope.hdd
    return {
        "path": rel_path, "size": size, "mtime": mtime, "carried": bool(carried), "hdd": hdd.code, "hdd_name": hdd.name,
        "scope": scope.name, "checked_at": int(scope.last_success_at.timestamp() * 1000), **_place(hdd, loans),
    }


def _hdds(user, query: str, terms: list) -> list:
    """ID、旧ID、名前のどれかが一致するHDD。"""
    hdds = access.visible_hdds(user)
    found = hdds.filter(ids.matches(query))
    if not found.exists():
        found = hdds.exclude(status=Hdd.RETIRED)
        for t in terms:
            found = found.filter(name_norm__contains=t)
    found = list(found.select_related("owner", "holder").order_by("name", "code")[:MAX_HDDS])
    loans = _loans([h.pk for h in found])
    return [{"code": h.code, "name": h.name, **_place(h, loans)} for h in found]
