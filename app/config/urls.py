"""URLの一覧。ログインなしで開けるのは login、language、static と、利用者がまだいないときの setup、restore だけ。"""

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.urls import path
from django.views.i18n import set_language
from django.views.static import serve

from catalog import admin_views, api, local_scan, views

urlpatterns = [
    # setup、share、restore は、管理用パソコンのデスクトップアプリだけで開ける
    path("setup", admin_views.setup_page, name="setup"),
    path("share", admin_views.share_page, name="share"),
    path("restore", admin_views.restore_page, name="restore"),
    path("backup", admin_views.backup_page, name="backup"),
    path("export", admin_views.export_page, name="export"),
    path("language", login_not_required(set_language), name="language"),
    path("login", views.login_page, name="login"),
    path("logout", views.logout_page, name="logout"),
    path("password", views.password_page, name="password"),
    path("", views.search_page, name="search"),
    path("browse", views.browse_page, name="browse"),
    path("hdds", views.hdd_list, name="hdds"),
    path("hdds/new", views.hdd_new, name="hdd_new"),
    path("hdds/<str:code>", views.hdd_detail, name="hdd"),
    path("hdds/<str:code>/edit", views.hdd_edit, name="hdd_edit"),
    path("hdds/<str:code>/scan", views.scan_page, name="scan"),
    path("hdds/<str:code>/record", views.hdd_record, name="hdd_record"),
    path("hdds/<str:code>/restore", views.hdd_restore, name="hdd_restore"),
    path("history", admin_views.history_page, name="history"),
    path("users", views.users_page, name="users"),
    path("users/<int:pk>/handover", views.handover_page, name="handover"),
    path("users/<int:pk>/<str:action>", views.user_action, name="user_action"),
    path("api/search", api.search, name="api_search"),
    path("api/browse", api.browse, name="api_browse"),
    path("api/scans", api.scan_start, name="api_scan_start"),
    path("api/scans/<int:pk>/chunks", api.scan_chunk, name="api_scan_chunk"),
    path("api/scans/<int:pk>/finish", api.scan_finish, name="api_scan_finish"),
    path("api/scans/<int:pk>/apply", api.scan_apply, name="api_scan_apply"),
    path("api/scans/<int:pk>/cancel", api.scan_cancel, name="api_scan_cancel"),
    # デスクトップアプリの中だけで使える。Web版では「見つからない」になる
    path("api/local/start", local_scan.start, name="api_local_start"),
    path("api/local/status", local_scan.status, name="api_local_status"),
    path("api/local/stop", local_scan.stop, name="api_local_stop"),
    path("api/local/list", local_scan.take_list, name="api_local_list"),
    # 画面の部品（スクリプトと書式）。中身に秘密はない
    path("static/<path:path>", login_not_required(serve),
         {"document_root": settings.BASE_DIR / "catalog" / "static"}, name="static"),
]
