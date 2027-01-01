"""すべての応答と要求に共通の処理。"""

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.translation import gettext as tr

CSP = "; ".join([
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self'", "connect-src 'self'",
    "form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'",
])
TOUCH_SECONDS = 60  # 最後の操作の時刻を、これより細かくは書き込まない（検索のたびにDBへ書かないため）


def now():
    return timezone.now()


class SecurityHeaders:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["Content-Security-Policy"] = CSP
        response["Cache-Control"] = "no-store"
        return response


class IdleTimeout:
    """決定010：60分間操作がなければ、ログイン状態を失効させる。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            t = now().timestamp()
            last = request.session.get("last_seen")
            if last is not None and t - last > settings.IDLE_SECONDS:
                logout(request)
            elif last is None or t - last >= TOUCH_SECONDS:
                request.session["last_seen"] = t
        return self.get_response(request)


class LoginRequired(LoginRequiredMiddleware):
    """公開と明示した画面以外は、ログインを必須にする。停止した利用者は未ログインと同じ扱いになる。"""

    def process_view(self, request, view_func, view_args, view_kwargs):
        denied = super().process_view(request, view_func, view_args, view_kwargs)
        if denied is not None or not getattr(view_func, "login_required", True):
            return denied
        if request.user.must_change_password and request.resolver_match.url_name not in ("password", "logout"):
            if request.path.startswith("/api/"):
                return JsonResponse({"error": tr("先に、仮パスワードを変更してください。")}, status=403)
            return redirect("password")
        return None

    def handle_no_permission(self, request, view_func):
        if request.path.startswith("/api/"):
            return JsonResponse({"error": tr("ログインが必要です。")}, status=401)
        return super().handle_no_permission(request, view_func)
