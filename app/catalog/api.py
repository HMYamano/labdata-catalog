"""画面のスクリプトが呼ぶAPI。要求の中身はすべて本文（JSON）で受け取り、URLに検索語を残さない。"""

import json
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.utils.translation import gettext as tr
from django.views.decorators.http import require_POST

from . import browse as browse_module
from . import ingest
from . import search as search_module

MAX_QUERY = 1000


def json_api(view):
    @require_POST
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            body = json.loads(request.body)
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            return JsonResponse({"error": tr("要求の形式が正しくありません。")}, status=400)
        try:
            return JsonResponse(view(request, body, *args, **kwargs))
        except ingest.Refused as e:
            return JsonResponse({"error": str(e)}, status=e.status)
        except PermissionDenied:
            return JsonResponse({"error": tr("このHDDを変更する権限がありません。")}, status=403)
        except Http404:
            return JsonResponse({"error": tr("見つかりません。")}, status=404)

    return wrapper


def _good_text(t, limit=MAX_QUERY) -> bool:
    if not isinstance(t, str) or len(t) > limit or "\x00" in t:
        return False
    return not any("\ud800" <= c <= "\udfff" for c in t)  # 対になっていないサロゲート（壊れた文字）


@json_api
def search(request, body):
    texts = [body.get(k, "") for k in ("q", "hdd", "hdd_name")]
    owner, offset, backup = body.get("owner"), body.get("offset", 0), body.get("backup", False)
    ok = (all(map(_good_text, texts)) and type(backup) is bool
          and (owner is None or type(owner) is int)
          and type(offset) is int and 0 <= offset <= search_module.MAX_OFFSET)
    if not ok:
        raise ingest.Refused(tr("検索の条件が正しくありません。"), 400)
    q, hdd, hdd_name = texts
    return search_module.search(request.user, q, hdd=hdd, hdd_name=hdd_name, owner=owner, offset=offset, backup=backup)


@json_api
def browse(request, body):
    """フォルダの名前は、検索語と同じく本文で受け取る。"""
    hdd, scope, path, offset = body.get("hdd"), body.get("scope"), body.get("path", ""), body.get("offset", 0)
    ok = (_good_text(hdd) and _good_text(path, ingest.MAX_PATH) and (scope is None or type(scope) is int)
          and type(offset) is int and 0 <= offset <= browse_module.MAX_OFFSET)
    if not ok:
        raise ingest.Refused(tr("フォルダの指定が正しくありません。"), 400)
    return browse_module.browse(request.user, hdd, scope, path, offset)


@json_api
def scan_start(request, body):
    scan = ingest.start(request.user, body.get("hdd"), body.get("id_tail"), body.get("scope_id"), body.get("scope_name"),
                        body.get("scanned_at"), body.get("kind"))
    return {"scan": scan.pk}


@json_api
def scan_chunk(request, body, pk):
    return {"received": ingest.add_chunk(request.user, pk, body.get("index"), body.get("files"))}


@json_api
def scan_finish(request, body, pk):
    return ingest.finish(request.user, pk, body.get("chunks"), body.get("total"), body.get("unreadable"))


@json_api
def scan_apply(request, body, pk):
    scan = ingest.apply(request.user, pk, body.get("id_tail"), body.get("reason"), body.get("samples_checked"))
    return {"count": scan.file_count, "applied_at": int(scan.finished_at.timestamp() * 1000)}


@json_api
def scan_cancel(request, body, pk):
    ingest.cancel(request.user, pk)
    return {"cancelled": True}
