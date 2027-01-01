"""試験と手作業の確認で使う、架空のデータを入れる。DBは、generated の中だけを受け付ける。

    LABDATA_DATA_DIR=generated/... python -B app/e2e/sample_data.py <全員のパスワード>

使ったIDを、JSONで標準出力に書く。
"""

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))


def register(user, hdd, files: dict, name="全体", scope=None, unreadable=(), **extra):
    from catalog import ingest

    when = 1_790_000_000_000
    scan = ingest.start(user, hdd.code, hdd.code[-4:], scope.pk if scope else None, None if scope else name, **extra)
    ingest.add_chunk(user, scan.pk, 0, [[p, size, when + size * 1000] for p, size in files.items()])
    ingest.finish(user, scan.pk, 1, len(files), list(unreadable))
    return ingest.apply(user, scan.pk, hdd.code[-4:], "cleanup", True).scope


def fill(password: str) -> dict:
    from django.test.utils import override_settings
    from django.utils import timezone

    from catalog import custody, ids
    from catalog.models import Hdd, User

    people = {}
    for name, label, operator in (("ope", "運用 花子", True), ("sato", "佐藤 実験", False), ("old", "卒業 予定", False)):
        user = User.objects.filter(username=name).first() or User(username=name)
        user.display_name, user.is_operator, user.must_change_password = label, operator, False
        user.set_password(password)
        user.save()
        people[name] = user
    ope, sato, old = people.values()

    def make(owner, name, place, files, kind=Hdd.NORMAL, aliases=()):
        hdd = ids.create_hdd(owner, name, place, kind)
        ids.set_aliases(hdd, list(aliases))
        return hdd, register(owner, hdd, files)

    images = {f"2026-11/JO15/run{i:02d}.tif": 4_000_000 + i for i in range(1, 40)}
    with override_settings(SCAN_ALLOWED=True):
        normal, scope = make(ope, "撮像データ 2026", "実験室 棚2", {k: v for k, v in list(images.items())[:30]}, aliases=["HDD-007"])
        register(ope, normal, images, scope=scope, unreadable=[{"path": "2026-11/権限なし", "kind": "folder", "error": "PermissionError"}])
        make(sato, "撮像データの控え", "居室 鍵付き棚", {"2026-11/JO15/run03.tif": 4_000_003}, Hdd.BACKUP)
        loaned, _ = make(sato, "解析結果", "実験室 棚1", {"解析/run03/とても長い名前の集計表_" + "あ" * 60 + ".csv": 120, "解析/まとめ.xlsx": 99})
        missing, _ = make(old, "卒業研究 2025", "居室 机の下", {"卒論/図/run/fig1.svg": 1200})
        broken, _ = make(old, "古い測定機のデータ", "", {"raw/run_0001.dat": 77})
        ids.create_hdd(ope, "これから登録するHDD", "")
        custody.lend(sato, loaned, old, timezone.localdate() + timedelta(days=14))
        custody.report_missing(sato, missing)
        custody.mark(ope, broken, "broken")
    return {"normal": normal.code, "loaned": loaned.code, "missing": missing.code, "leaver": old.pk}


if __name__ == "__main__":
    folder = Path(os.environ.get("LABDATA_DATA_DIR", "")).resolve()
    if not folder.is_relative_to(APP.parent / "generated") or folder == APP.parent / "generated":
        sys.exit("LABDATA_DATA_DIR は、generated の中にしてください。")
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    import django

    django.setup()
    print(json.dumps(fill(sys.argv[1])))
