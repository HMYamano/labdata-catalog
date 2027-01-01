"""HDD IDの発行と、入力の読み取り、旧ID（仕様書第11節）。"""

import re
import secrets
import unicodedata

from django.db import IntegrityError, transaction
from django.db.models import Q

from .models import Hdd, HddAlias
from .text import normalize

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # 0、1、I、L、Oを除く31文字
_CODE = re.compile(f"LAB([{ALPHABET}]{{4}})([{ALPHABET}]{{4}})")
_GAPS = re.compile(r"[\s\-‐−ー]")
MAX_ALIASES = 10


def new_code() -> str:
    s = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"LAB-{s[:4]}-{s[4:]}"


def parse_code(text: str) -> str | None:
    """小文字、全角、ハイフンや空白の省略を許す。IDの形でなければ None。"""
    m = _CODE.fullmatch(_GAPS.sub("", unicodedata.normalize("NFKC", text)).upper())
    return f"LAB-{m[1]}-{m[2]}" if m else None


def squeeze(text: str) -> str:
    """旧IDを比べる形。小文字にそろえ、空白とハイフンを除く。"""
    return _GAPS.sub("", normalize(text))


def matches(text: str) -> Q:
    """IDか旧IDが、入力と完全に一致するHDDの条件。"""
    return Q(code=parse_code(text) or "") | Q(pk__in=HddAlias.objects.filter(norm=squeeze(text) or "-").values("hdd"))


def tail_matches(code: str, text) -> bool:
    """決定008：外装のIDの末尾4文字。大文字と小文字は区別しない。"""
    return isinstance(text, str) and unicodedata.normalize("NFKC", text).strip().upper() == code[-4:]


def split_aliases(text: str) -> list[str]:
    """カンマか読点で区切った旧ID。同じものは1つにする。"""
    found = {squeeze(t): t.strip() for t in re.split(r"[,、\n]", text) if squeeze(t)}
    return list(found.values())


def set_aliases(hdd: Hdd, texts: list[str]) -> None:
    hdd.aliases.all().delete()
    HddAlias.objects.bulk_create([HddAlias(hdd=hdd, text=t, norm=squeeze(t)) for t in texts])


def create_hdd(owner, name: str, location: str, kind: str = Hdd.NORMAL) -> Hdd:
    for _ in range(20):
        try:
            with transaction.atomic():
                return Hdd.objects.create(code=new_code(), name=name, name_norm=normalize(name), location=location, owner=owner,
                                          holder=owner, kind=kind)
        except IntegrityError:  # 同じIDが既にある。作り直す
            continue
    raise RuntimeError("HDD IDを発行できませんでした")
