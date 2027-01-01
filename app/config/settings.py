"""設定。試作版は、1台のPCの中（localhost）だけで使う（決定009）。"""

import mimetypes
import os
import re
import secrets
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# DBと秘密鍵の置き場所。gitの管理外
DATA_DIR = Path(os.environ.get("LABDATA_DATA_DIR") or BASE_DIR.parent / "data")
TESTING = "test" in sys.argv
# 決定013：一覧の登録は、管理用PCのデスクトップアプリ（app/desktop.py）でだけ受け付ける。
# Web版の登録の画面は、将来のために残してあり、LABDATA_WEB_SCAN=1 で使える（試験と、手作業の確認でも使う）
# 決定014：共有用のサーバー（app/share_server.py）では、ほかの環境変数で何を指定されても、読み取りと登録を許さない
SHARE = os.environ.get("LABDATA_SHARE") == "1"
DESKTOP = not SHARE and os.environ.get("LABDATA_DESKTOP") == "1"
SCAN_ALLOWED = not SHARE and (DESKTOP or TESTING or os.environ.get("LABDATA_WEB_SCAN") == "1")
DESKTOP_KEY = secrets.token_urlsafe(32) if DESKTOP else ""  # アプリの窓の目印。起動のたびに変わる


def _secret_key() -> str:
    """ログイン状態の署名に使う鍵。初回に作って保存する。"""
    if TESTING:
        return "test-only"
    path = DATA_DIR / "secret_key"
    if not path.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(64), encoding="ascii")
    return path.read_text(encoding="ascii")


SECRET_KEY = _secret_key()
DEBUG = False
ALLOWED_HOSTS = [os.environ["LABDATA_SHARE_HOST"]] if SHARE else ["127.0.0.1", "localhost"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "catalog",
]
MIDDLEWARE = [
    "config.middleware.SecurityHeaders",
    "django.middleware.locale.LocaleMiddleware",  # 選んだ言語（Cookie）、なければブラウザの言語
    "catalog.window.DesktopWindow",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "config.middleware.IdleTimeout",
    "config.middleware.LoginRequired",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
APPEND_SLASH = False
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "catalog.notices.notices",
    ]},
}]


def active_database(folder: Path = DATA_DIR) -> Path:
    """今使うDB。復元したDBに切り替えたときは、data/active-db に書いてある（catalog/backup.py）。"""
    try:
        name = (folder / "active-db").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return folder / "labdata.sqlite3"
    path = folder / name
    if not re.fullmatch(r"restored/labdata-\d{8}-\d{6}\.sqlite3", name) or not path.exists():
        # 空のDBを黙って作らないように、ここで止める
        raise RuntimeError("data/active-db が指すDBがありません。")
    return path


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": active_database(),
        "OPTIONS": {
            # 書き込みは始めに順番待ちをする。途中で「使用中」のエラーになるのを防ぐ
            "transaction_mode": "IMMEDIATE",
            "timeout": 30,
            # WAL：登録中も、検索は前の一覧を読める書き込み方式
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "catalog.User"
LOGIN_URL = "/login"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
if TESTING:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # 試験を速くするため

IDLE_SECONDS = 60 * 60  # 決定010：60分操作がなければ失効
SESSION_COOKIE_AGE = IDLE_SECONDS
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SHARE  # 共有では、HTTPSのときだけ送る
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024 * 1024  # 一覧の1回分の上限

LANGUAGE_CODE = "ja"  # もとの文の言語（決定021）
LANGUAGES = [("ja", "日本語"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60
LANGUAGE_COOKIE_HTTPONLY = True
LANGUAGE_COOKIE_SAMESITE = "Strict"
LANGUAGE_COOKIE_SECURE = SHARE
TIME_ZONE = "Asia/Tokyo"
USE_TZ = True
STATIC_URL = "/static/"
# Windowsの設定によって、JavaScriptの種類が誤って判定されるのを防ぐ
mimetypes.add_type("text/javascript", ".js")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"quiet": {"()": "config.logs.QuietFormatter", "format": "%(asctime)s %(levelname)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "quiet"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "ERROR" if TESTING else "WARNING", "propagate": False},
        "django.server": {"handlers": [], "level": "CRITICAL", "propagate": False},  # アクセスの記録は残さない
    },
}
