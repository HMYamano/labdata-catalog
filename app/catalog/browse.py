"""「フォルダで見る」（決定020）：検索せずに、HDDの中のフォルダを1段ずつ見る。

一覧にはファイルだけがあるので、フォルダはファイルの場所から作る。空のフォルダは出ない。
「範囲の番号と場所」の索引をたどり、そのフォルダの下だけを読む。
"""

from django.db import connection
from django.http import Http404

from . import access
from .search import snapshot

PAGE_SIZE = 200
MAX_OFFSET = 10_000_000


def hdds(user):
    """中を見られるHDD。一覧を登録していないものは出さない。"""
    return (access.visible_hdds(user).filter(scopes__in=access.visible_scopes(user)).distinct()
            .select_related("owner", "holder").order_by("name", "code"))


def browse(user, code: str, scope_id: int | None = None, path: str = "", offset: int = 0) -> dict:
    """path の直下のフォルダとファイル。範囲が2つ以上あり、まだ選んでいなければ、範囲の一覧だけを返す。"""
    with snapshot():
        hdd = access.get_hdd(user, code)
        scopes = list(access.visible_scopes(user).filter(hdd=hdd).select_related("current_scan").order_by("name", "pk"))
        if scope_id is not None:
            scope = next((s for s in scopes if s.pk == scope_id), None)
        else:
            scope = scopes[0] if len(scopes) == 1 else None
        if not scopes or (scope is None and (scope_id is not None or path)):
            raise Http404
        answer = {
            "hdd": hdd.code, "hdd_name": hdd.name, "path": path, "scope": None,
            "scopes": [{"id": s.pk, "name": s.name, "files": s.current_scan.file_count} for s in scopes],
            "folders": [], "files": [], "folder_count": 0, "file_count": 0, "unreadable": [], "next": None,
        }
        if scope is None:
            return answer
        scan = scope.current_scan
        folders, file_count = _folders(scan.pk, path)
        unreadable = _unreadable(scan.unreadable, path)
        if path and not folders and not file_count:
            raise Http404
        shown = folders[offset:offset + PAGE_SIZE]
        files = _files(scan.pk, path, max(0, offset - len(folders)), PAGE_SIZE - len(shown))
        end = offset + len(shown) + len(files)
        return {**answer, "scope": {"id": scope.pk, "name": scope.name}, "scan": scan.pk,
                "checked_at": int(scope.last_success_at.timestamp() * 1000),
                "folders": [{"name": n, "files": c} for n, c in shown], "files": files,
                "folder_count": len(folders), "file_count": file_count, "unreadable": unreadable if offset == 0 else [],
                "next": end if end < len(folders) + file_count else None}


def _below(scan_id: int, path: str) -> tuple:
    """path の下にある行の条件と、場所のうち path より後ろを取り出す式。"""
    if not path:
        return "scan_id = %s", [scan_id], "rel_path"
    # 「2026/」で始まるものは、「2026/」から「20260」の手前まで（「/」の次の文字が「0」）
    return "scan_id = %s AND rel_path >= %s AND rel_path < %s", [scan_id, path + "/", path + "0"], f"substr(rel_path, {len(path) + 2})"


def _folders(scan_id: int, path: str) -> tuple:
    """直下のフォルダの（名前、下にあるファイル数）と、直下のファイル数。"""
    where, params, rest = _below(scan_id, path)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT CASE WHEN instr({rest}, '/') > 0 THEN substr({rest}, 1, instr({rest}, '/') - 1) END AS folder, count(*)"
                       f" FROM catalog_file WHERE {where} GROUP BY folder ORDER BY folder", params)
        rows = cursor.fetchall()
    return [(n, c) for n, c in rows if n is not None], sum(c for n, c in rows if n is None)


def _files(scan_id: int, path: str, offset: int, limit: int) -> list:
    if limit <= 0:
        return []
    where, params, rest = _below(scan_id, path)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT rel_path, size, mtime, carried FROM catalog_file WHERE {where} AND instr({rest}, '/') = 0"
                       " ORDER BY rel_path LIMIT %s OFFSET %s", [*params, limit, offset])
        return [{"path": p, "name": p.rsplit("/", 1)[-1], "size": size, "mtime": mtime, "carried": bool(carried)}
                for p, size, mtime, carried in cursor.fetchall()]


def _unreadable(places: list, path: str) -> list:
    """読めなかった場所のうち、path の直下にあるものの名前。"""
    parts = [p["path"].rpartition("/") for p in places if p["path"]]
    return sorted({name for parent, _, name in parts if parent == path})
