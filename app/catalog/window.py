"""デスクトップアプリの窓の見分け（決定014）。

起動のたびに作る鍵で窓を開き、その窓にだけ目印（Cookie）を渡す。デスクトップアプリのサーバーは、
目印のない要求をすべて断る。普段のブラウザやほかのプログラムからは、読み取りも検索もできない。
"""

import secrets

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as tr

from . import backup

COOKIE = "labdata_window"
_tickets: set = set()


def ticket_url(url: str) -> str:
    """窓を開くための、1回だけ使える場所。"""
    ticket = secrets.token_urlsafe(32)
    _tickets.add(ticket)
    return f"{url}/open?key={ticket}"


class DesktopWindow:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.DESKTOP:
            return self.get_response(request)
        request.get_host()  # 127.0.0.1 以外の名前で来た要求を断る
        if request.path == "/open" and request.method == "GET":
            ticket = request.GET.get("key", "")
            if ticket in _tickets:
                _tickets.discard(ticket)
                response = HttpResponseRedirect("/")
                response.set_cookie(COOKIE, settings.DESKTOP_KEY, httponly=True, samesite="Strict")
                return response
        elif settings.DESKTOP_KEY and constant_time_compare(request.COOKIES.get(COOKIE, ""), settings.DESKTOP_KEY):
            if backup.switched() and not request.path.startswith("/static/"):  # 前のDBに、もう書かせない
                return HttpResponse(tr("復元したカタログに切り替えました。この窓を閉じて、アプリを開き直してください。"), status=409,
                                    content_type="text/plain; charset=utf-8")
            return self.get_response(request)
        return HttpResponse(tr("デスクトップアプリの窓から使ってください。"), status=403, content_type="text/plain; charset=utf-8")
