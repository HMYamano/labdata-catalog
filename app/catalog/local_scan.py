"""決定013：デスクトップアプリの中での、HDDの読み取り。サーバーと同じPCのフォルダを、スキャナーで読む。

デスクトップアプリ（app/desktop.py）のときだけ使える。Web版では、どのURLも「見つからない」になる。
読んだ一覧はメモリにだけ置き、画面に1回渡したら捨てる。登録は、利用者が画面で確かめたあとに行う。
"""

import itertools
import sys
import threading

from django.conf import settings
from django.http import Http404, StreamingHttpResponse
from django.utils.translation import gettext as tr
from django.views.decorators.http import require_POST

from . import ingest, words
from .api import json_api

picker = None  # フォルダを選ぶ窓を開き、場所（取り消しなら None）を返す関数。デスクトップアプリが入れる
_lock = threading.Lock()
_numbers = itertools.count(1)
_job = None  # 読み取りは、同時に1つだけ


def scanner():
    """スキャナー本体。Web版では読み込まない。"""
    path = str(settings.BASE_DIR.parent / "scanner")
    if path not in sys.path:
        sys.path.append(path)
    import labdata_scan

    return labdata_scan


class Job:
    def __init__(self, user_id: int):
        self.number, self.user_id = next(_numbers), user_id
        self.state = "picking"  # picking、reading のあと、done、cancelled、stopped、failed
        self.stop = threading.Event()
        self.files = self.folders = self.unreadable = 0
        self.error = self.name = ""
        self.result = None

    def progress(self, r) -> None:
        self.files, self.folders, self.unreadable = len(r.files), r.folders, len(r.unreadable)

    def run(self) -> None:
        ls = scanner()
        try:
            folder = picker()
            if not folder:
                self.state = "cancelled"
                return
            self.name = ls.Path(folder).name
            self.state = "reading"
            result = ls.scan(folder, self.progress, self.stop.is_set)
            self.progress(result)
            self.result = result
            self.state = "done"
        except ls.Stopped:
            self.state = "stopped"
        except ls.ScanError as e:
            self.error, self.state = str(e), "failed"
        except Exception as e:  # 画面を「読み取り中」のまま止めない
            self.error, self.state = f"思わぬエラーで止まりました（{type(e).__name__}）。一覧は送っていません。", "failed"


def _desktop_only() -> None:
    if not settings.DESKTOP or picker is None:
        raise Http404


def _find(user, number) -> Job:
    _desktop_only()
    job = _job
    if job is None or job.number != number or job.user_id != user.pk:
        raise Http404
    return job


@json_api
def start(request, body):
    global _job
    _desktop_only()
    ingest.check_hdd(request.user, body.get("hdd"), body.get("id_tail"))  # 窓を開く前に、権限とIDを確かめる
    with _lock:
        if _job and _job.state == "picking":
            raise ingest.Refused(tr("フォルダを選ぶ窓が、もう開いています。ほかの窓の後ろに隠れていないか確かめてください。"))
        if _job and _job.state == "reading":
            if _job.user_id != request.user.pk:
                raise ingest.Refused(tr("ほかの人の読み取りが動いています。終わるまで待ってください。"))
            _job.stop.set()  # 画面を開き直した場合。前の読み取りは捨てる
        job = _job = Job(request.user.pk)
    threading.Thread(target=job.run, daemon=True).start()
    return {"job": job.number}


@json_api
def status(request, body):
    job = _find(request.user, body.get("job"))
    return {"state": job.state, "files": job.files, "folders": job.folders, "unreadable": job.unreadable, "error": words.show(job.error)}


@json_api
def stop(request, body):
    _find(request.user, body.get("job")).stop.set()
    return {"stopping": True}


@json_api
def _take(request, body):
    """一覧があれば取り出して request に付ける。なければ「見つからない」。"""
    job = _find(request.user, body.get("job"))
    with _lock:
        result, job.result = job.result, None
    if result is None:
        raise Http404
    request.local_list = scanner().lines(result, job.name)
    return {}


@require_POST
def take_list(request):
    response = _take(request)
    if response.status_code != 200:
        return response
    return StreamingHttpResponse(request.local_list, content_type="application/x-ndjson; charset=utf-8")
