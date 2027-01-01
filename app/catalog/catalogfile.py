"""カタログの中身（仕様書第8節、docs/labcat.md）。DBの内容を、JSON Linesの部分ファイルの並びにし、検証しながら別のDBに戻す。

ここでは暗号化しない。暗号化して保存するのは backup.py、平文で書き出すのは export.py。
入れないもの：パスワード、ログイン状態、ログインの失敗回数、検索用の表記（戻すときに作り直す）、終わっていない読み取り。
"""

import hashlib
import json
import tarfile
from collections import Counter
from datetime import UTC, date, datetime

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.db import Error, connections, models, transaction
from django.utils import timezone
from django.utils.translation import gettext as tr

from .models import AuditLog, File, Hdd, HddAlias, Loan, PreviousFile, Scan, Scope, User
from .text import normalize

FORMAT, VERSION = "labdata-catalog", 1
PART_ROWS = 20_000
MAX_PART = 512 * 1024 * 1024
# (名前, モデル, 入れない列)。戻す順番でもある
SMALL = [
    ("users", User, {"password", "last_login"}),
    ("hdds", Hdd, {"name_norm"}),
    ("aliases", HddAlias, {"norm"}),
    ("loans", Loan, set()),
    ("scopes", Scope, set()),
    ("scans", Scan, set()),
    ("audit", AuditLog, set()),
]
FILES = {"files": File, "previous": PreviousFile}
FILE_COLUMNS = ["scan", "path", "size", "mtime", "carried"]
NAMES = [name for name, _, _ in SMALL] + list(FILES)


class BadCatalog(Exception):
    """読み込めない理由。利用者に見せるため、ファイル名などの中身は入れない。"""


# ---------------------------------------------------------------- 書く


def _plain(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def _rows(using: str, scopes: list | None):
    """(表の名前, 1行分の辞書) を順に返す。scopes を渡すと、その登録範囲の一覧だけにする。"""
    shown = Scope.objects.using(using).all() if scopes is None else Scope.objects.using(using).filter(pk__in=scopes)
    current = list(shown.exclude(current_scan=None).values_list("current_scan", flat=True))
    previous = list(shown.exclude(previous_scan=None).values_list("previous_scan", flat=True))
    for name, model, hidden in SMALL:
        fields = [f.attname for f in model._meta.concrete_fields if f.attname not in hidden]
        found = model.objects.using(using).order_by("pk")
        if model is Scope:
            found = shown.order_by("pk")
        elif model is Scan:
            found = found.filter(state=Scan.APPLIED, scope__in=shown)
        for values in found.values_list(*fields).iterator(2000):
            yield name, dict(zip(fields, map(_plain, values), strict=True))
    for name, model in FILES.items():
        for scan in current if name == "files" else previous:
            with connections[using].cursor() as cursor:
                cursor.execute(f"SELECT rel_path, size, mtime, carried FROM {model._meta.db_table} WHERE scan_id = %s"
                               " ORDER BY id", [scan])
                while rows := cursor.fetchmany(5000):
                    for path, size, mtime, carried in rows:
                        yield name, dict(zip(FILE_COLUMNS, (scan, path, size, mtime, bool(carried)), strict=True))


def kinds(using: str) -> dict:
    """区分ごとのHDDとファイルの数。復元の前に、画面で見比べるためのもの。"""
    hdds = Counter(Hdd.objects.using(using).values_list("kind", flat=True))
    files = Counter()
    for kind, n in Scope.objects.using(using).exclude(current_scan=None).values_list("hdd__kind", "current_scan__file_count"):
        files[kind] += n
    return {"hdds": dict(sorted(hdds.items())), "files": dict(sorted(files.items()))}


def parts(using: str = "default", scopes: list | None = None, settings: dict | None = None):
    """(ファイル名, 中身) を順に返す。最初に版、最後に目録。呼ぶ側で、同じ時点のDBを読めるようにしておく。"""
    from . import VERSION as APP_VERSION

    created = timezone.now().astimezone(UTC).isoformat(timespec="seconds")
    yield "format.json", _json({"format": FORMAT, "version": VERSION, "app": APP_VERSION, "created": created})
    listed, counts = [], dict.fromkeys(NAMES, 0)
    now, lines, number = None, [], 0

    def part():
        data = "".join(lines).encode()
        name = f"{now}/{number:04d}.jsonl"
        listed.append({"name": name, "rows": len(lines), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        return name, data

    for name, row in _rows(using, scopes):
        if name != now or len(lines) >= PART_ROWS:
            if lines:
                yield part()
            number = number + 1 if name == now else 1
            now, lines = name, []
        counts[name] += 1
        lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    if lines:
        yield part()
    yield "manifest.json", _json({"format": FORMAT, "version": VERSION, "created": created, "counts": counts,
                                  "kinds": kinds(using) if scopes is None else None, "settings": settings or {}, "files": listed})


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=1).encode()


def tar(items):
    """部分ファイルを1つのtarにする。全体を貯めずに、少しずつ返す。"""
    for name, data in items:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        yield info.tobuf(tarfile.PAX_FORMAT)
        yield data
        yield bytes(-len(data) % 512)
    yield bytes(1024)


# ---------------------------------------------------------------- 読む


def _members(reader):
    """tarの中の (名前, 中身)。ディスクには広げない。"""
    try:
        with tarfile.open(fileobj=reader, mode="r|") as t:
            for info in t:
                if not info.isreg() or info.size > MAX_PART:
                    raise BadCatalog(tr("保存ファイルの中に、想定しないものがあります。"))
                yield info.name, t.extractfile(info).read()
    except (tarfile.TarError, EOFError, UnicodeError):
        raise BadCatalog(tr("保存ファイルが壊れているか、途中で切れています。")) from None


def _load(data: bytes) -> dict:
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict):
        raise BadCatalog(tr("保存ファイルの形式が正しくありません。"))
    return value


def read(reader, take=None) -> dict:
    """中身を最後まで確かめ、目録を返す。take(表の名前, 行の一覧) を渡すと、確かめた部分から順に渡す。

    目録は最後にあるため、take が受け取ったものは、この関数が無事に終わるまで使ってはいけない。
    """
    members = _members(reader)
    name, data = next(members, ("", b""))
    head = _load(data) if name == "format.json" else {}
    if head.get("format") != FORMAT:
        raise BadCatalog(tr("このアプリの保存ファイルではありません。"))
    if head.get("version") != VERSION:
        raise BadCatalog(tr("この版のアプリでは読めない保存ファイルです。新しい版のアプリを使ってください。"))
    seen, counts, manifest = [], dict.fromkeys(NAMES, 0), None
    for name, data in members:
        if manifest is not None:
            raise BadCatalog(tr("保存ファイルの目録のあとに、余分なものがあります。"))
        if name == "manifest.json":
            manifest = _load(data)
            continue
        table = name.split("/")[0]
        if table not in counts:
            raise BadCatalog(tr("保存ファイルの中に、想定しないものがあります。"))
        rows = [_load(line) for line in data.splitlines()]
        counts[table] += len(rows)
        seen.append({"name": name, "rows": len(rows), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        if take:
            take(table, rows)
    if manifest is None:
        raise BadCatalog(tr("保存ファイルが途中で切れています。"))
    if manifest.get("files") != seen or manifest.get("counts") != counts or manifest.get("created") != head.get("created"):
        raise BadCatalog(tr("保存ファイルの中身が、目録と合いません。"))
    return manifest


class _Into:
    """確かめた行を、作ったばかりの空のDBに入れる。"""

    def __init__(self, using: str):
        self.using = using
        self.small = {name: (model, hidden) for name, model, hidden in SMALL}

    def __call__(self, table: str, rows: list) -> None:
        if table in FILES:
            values = []
            for r in rows:
                if list(r) != FILE_COLUMNS or not isinstance(r["path"], str):
                    raise BadCatalog(tr("保存ファイルの項目が、この版と合いません。"))
                values.append((r["scan"], r["path"], normalize(r["path"]), r["size"], r["mtime"], r["carried"]))
            with connections[self.using].cursor() as cursor:
                cursor.executemany(f"INSERT INTO {FILES[table]._meta.db_table} (scan_id, rel_path, norm, size, mtime, carried)"
                                   " VALUES (%s, %s, %s, %s, %s, %s)", values)
            return
        model, hidden = self.small[table]
        fields = {f.attname: f for f in model._meta.concrete_fields if f.attname not in hidden}
        objects = []
        for r in rows:
            if r.keys() != fields.keys():
                raise BadCatalog(tr("保存ファイルの項目が、この版と合いません。"))
            objects.append(model(**{k: self._value(fields[k], v) for k, v in r.items()}, **self._made(model, r)))
        model.objects.using(self.using).bulk_create(objects, batch_size=500)

    @staticmethod
    def _value(field, v):
        if isinstance(field, models.JSONField) or isinstance(field, models.ForeignKey):
            return v
        return field.to_python(v)

    @staticmethod
    def _made(model, r) -> dict:
        """保存しなかった列を作る。"""
        from .ids import squeeze

        if model is User:
            return {"password": make_password(None)}  # どのパスワードでも入れない。復元したあとに決め直す
        if model is Hdd:
            return {"name_norm": normalize(r["name"])}
        return {"norm": squeeze(r["text"])} if model is HddAlias else {}


def restore_into(using: str, reader) -> dict:
    """空のDB（using）に戻す。1つでもおかしければ BadCatalog。呼ぶ側は、そのDBを捨てること。"""
    try:
        with transaction.atomic(using=using):
            manifest = read(reader, _Into(using))
            with connections[using].cursor() as cursor:
                if cursor.execute("PRAGMA foreign_key_check").fetchone():
                    raise BadCatalog(tr("保存ファイルの中で、IDのつながりが壊れています。"))
            counted = dict(Counter(File.objects.using(using).values_list("scan", flat=True)))
            for pk, n in Scan.objects.using(using).filter(pk__in=Scope.objects.using(using).exclude(current_scan=None)
                                                          .values("current_scan")).values_list("pk", "file_count"):
                if counted.pop(pk, 0) != n:
                    raise BadCatalog(tr("保存ファイルの中で、ファイルの件数が合いません。"))
            if counted or manifest.get("kinds") != kinds(using):
                raise BadCatalog(tr("保存ファイルの中で、件数が合いません。"))
    except (Error, ValidationError, TypeError, ValueError, OverflowError):
        raise BadCatalog(tr("保存ファイルの中身に、正しくない値があります。")) from None
    return manifest
