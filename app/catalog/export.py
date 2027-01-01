"""一般形式での書き出し（仕様書第8節、T30）。暗号化しない。運用担当者だけが、警告と再認証のあとに使える。

サーバーのディスクには、途中の平文を残さない。作りながら、そのままブラウザへ送る。
"""

import csv
import io
import zipfile

from django.utils import timezone
from django.utils.translation import gettext as tr
from django.utils.translation import gettext_lazy as tr_lazy

from . import access
from .catalogfile import parts
from .models import Hdd
from .search import snapshot

# 表計算ソフトが数式と解釈し得る先頭の文字。「'」も含めることで、付けた「'」を必ず元に戻せる
FORMULA = ("=", "+", "-", "@", "＝", "＋", "－", "＠", "\t", "\r", "\n", "'")
HDD_HEAD = ["HDD ID", tr_lazy("HDD名"), tr_lazy("前のID"), tr_lazy("区分"), tr_lazy("状態"), tr_lazy("担当者"), tr_lazy("保持者"), tr_lazy("保管場所"), tr_lazy("返却予定日"), tr_lazy("登録範囲"), tr_lazy("ファイル数"), tr_lazy("最終確認")]
FILE_HEAD = ["HDD ID", tr_lazy("HDD名"), tr_lazy("区分"), tr_lazy("担当者"), tr_lazy("登録範囲"), tr_lazy("相対パス"), tr_lazy("サイズ（バイト）"), tr_lazy("更新日時"), tr_lazy("前回の情報")]
CHUNK = 256 * 1024


def safe(value):
    """数式に見える値の先頭に「'」を付け、文字として扱わせる。先頭の「'」を1つ取れば、元の値に戻る。"""
    return "'" + value if isinstance(value, str) and value.startswith(FORMULA) else value


class _Pipe(io.RawIOBase):
    """書かれたものを、送るまで貯めるだけの入れ物。"""

    def __init__(self):
        self.data = bytearray()

    def writable(self):
        return True

    def write(self, b):
        self.data += b
        return len(b)

    def take(self) -> bytes:
        out = bytes(self.data)
        self.data.clear()
        return out


def _zip(entries):
    """(ファイル名, 中身の断片の並び) からzipを作り、少しずつ返す。"""
    pipe = _Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for name, chunks in entries:
            info = zipfile.ZipInfo(name, timezone.localtime().timetuple()[:6])
            info.compress_type, info.compress_level = zipfile.ZIP_DEFLATED, 1
            with z.open(info, "w", force_zip64=True) as f:
                for c in chunks:
                    f.write(c)
                    if len(pipe.data) >= CHUNK:
                        yield pipe.take()
    yield pipe.take()


def _lines(head, rows):
    """CSVの断片。先頭の目印（BOM）で、Excelが日本語を正しく開ける。"""
    text = io.StringIO()
    writer = csv.writer(text)
    text.write("\ufeff")
    writer.writerow(head)
    for row in rows:
        writer.writerow([safe(v) for v in row])
        if text.tell() >= CHUNK:
            yield text.getvalue().encode()
            text.seek(0)
            text.truncate()
    yield text.getvalue().encode()


def _when(ms: int) -> str:
    from datetime import UTC, datetime, timedelta

    return timezone.localtime(datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)).strftime("%Y-%m-%d %H:%M:%S")


def _hdd_rows(user, scopes):
    by_hdd = {}
    for s in scopes:
        by_hdd.setdefault(s.hdd_id, []).append(s)
    for h in (access.visible_hdds(user).select_related("owner", "holder").prefetch_related("aliases", "loans").order_by("name", "code")):
        due = next((x.due_on for x in h.loans.all() if x.returned_at is None), None)
        base = [h.code, h.name, "、".join(a.text for a in h.aliases.all()), h.get_kind_display(), h.get_status_display(),
                h.owner.display_name, h.holder.display_name, h.location, due.isoformat() if due else ""]
        for s in by_hdd.get(h.pk) or [None]:
            yield base + ([s.name, s.current_scan.file_count, timezone.localtime(s.last_success_at).strftime("%Y-%m-%d %H:%M")]
                          if s else ["", 0, ""])


def _file_rows(scopes):
    from django.db import connection

    labels = dict(Hdd.KINDS)
    for s in scopes:
        base = [s.hdd.code, s.hdd.name, labels.get(s.hdd.kind, s.hdd.kind), s.hdd.owner.display_name, s.name]
        with connection.cursor() as cursor:
            cursor.execute("SELECT rel_path, size, mtime, carried FROM catalog_file WHERE scan_id = %s ORDER BY id", [s.current_scan_id])
            while rows := cursor.fetchmany(5000):
                for path, size, mtime, carried in rows:
                    yield [*base, path, size, _when(mtime), tr("はい") if carried else ""]


def _scopes(user) -> list:
    return list(access.visible_scopes(user).select_related("hdd__owner", "current_scan").order_by("hdd__name", "hdd__code", "name"))


def count(user) -> tuple:
    scopes = _scopes(user)
    return access.visible_hdds(user).count(), sum(s.current_scan.file_count for s in scopes)


def stream(user, kind: str):
    """zipの断片を順に返す。最後まで、同じ時点のDBを読む。"""
    with snapshot():
        scopes = _scopes(user)
        if kind == "csv":
            entries = [("hdds.csv", _lines(HDD_HEAD, _hdd_rows(user, scopes))), ("files.csv", _lines(FILE_HEAD, _file_rows(scopes)))]
        else:
            entries = ((name, [data]) for name, data in parts(scopes=[s.pk for s in scopes]))
        yield from _zip(entries)
