"""暗号化カタログ（.labcat）の保存、検証、世代、別のDBへの復元（仕様書第8節、T07、T11、T12、T15）。

- 暗号化は自作せず、age形式の部品 pyrage に任せる（決定016）。平文で代わりに保存することはしない。
- 設定、鍵、結果の記録は data/backup/ に置く。復旧鍵は、どこにも保存しない。
- 復元は、いつも新しいDBファイルに行い、今のDBには触らない。切り替えは、どのDBを使うかの指し先を変えるだけ。
"""

import errno
import io
import json
import os
import queue
import re
import shutil
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pyrage
from django.conf import settings
from django.core.management import call_command
from django.db import connection, connections
from django.utils import timezone
from django.utils.translation import gettext as tr

from filelock import lock

from . import catalogfile, words
from .catalogfile import BadCatalog
from .search import snapshot


WARN = timedelta(days=3)
RETRY = timedelta(hours=1)
DAYS, MONTHS = 7, 12  # 残す世代：直近7日分と、月ごとの12世代
NAME = re.compile(r"labdata-(\d{8}-\d{6})-v1\.labcat")


class BackupError(Exception):
    """利用者に見せる理由。"""


# ---------------------------------------------------------------- 暗号化（age形式、X25519の鍵）


def _identity(secret: str):
    """紙の控えを写したときの、空白や大文字小文字の違いは許す。鍵の形が正しくなければ ValueError。"""
    try:
        return pyrage.x25519.Identity.from_str("".join(secret.split()).upper())
    except pyrage.IdentityError:
        raise ValueError("鍵の形が正しくない") from None


def new_key() -> tuple:
    """(秘密の鍵, 公開の宛先)。どちらも文字。"""
    key = pyrage.x25519.Identity.generate()
    return str(key), str(key.to_public())


def recipient(secret: str) -> str:
    return str(_identity(secret).to_public())


class _Output(io.RawIOBase):
    """書き込みの失敗の理由（空き容量など）を覚えておく。部品を通すと、番号が消えて文字だけになるため。"""

    def __init__(self, writer):
        self.writer, self.error = writer, None

    def writable(self):
        return True

    def write(self, b):
        try:
            return self.writer.write(b)
        except OSError as e:
            self.error = e
            raise


def encrypt(reader, writer, recipients: list) -> None:
    """どの宛先の鍵でも開けるように暗号化する。大きくても、少しずつ処理する。"""
    out = _Output(writer)
    try:
        pyrage.encrypt_io(reader, out, [pyrage.x25519.Recipient.from_str(r) for r in recipients])
    except pyrage.EncryptError:
        raise out.error or BackupError(tr("暗号化の途中で失敗しました。")) from None


def decrypt(reader, writer, secret: str) -> None:
    """鍵違い、改ざん、末尾の欠落は、必ず例外になる。"""
    pyrage.decrypt_io(reader, writer, [_identity(secret)])


# ---------------------------------------------------------------- 設定と記録


def folder() -> Path:
    return Path(settings.DATA_DIR) / "backup"


def _load(name: str) -> dict:
    try:
        return json.loads((folder() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(name: str, value: dict) -> None:
    folder().mkdir(parents=True, exist_ok=True)
    partial = folder() / (name + ".writing")
    partial.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, folder() / name)


def config() -> dict:
    """destination（保存先）、recovery（復旧鍵の宛先）、server（サーバー用の鍵の宛先）、confirmed（復旧鍵の控えを確かめた日時）。"""
    return _load("config.json")


def status() -> dict:
    """last_success、last_try、error。"""
    return _load("status.json")


def _now() -> str:
    return timezone.now().isoformat(timespec="seconds")


def _age(text) -> timedelta | None:
    return timezone.now() - datetime.fromisoformat(text) if text else None


def set_destination(text: str) -> None:
    path = Path(text.strip().strip('"'))
    if not path.is_absolute() or not path.is_dir():
        raise BackupError(tr("保存先のフォルダが見つかりません。つないだ媒体の中に作ったフォルダを、C:\\…やE:\\…の形で入力してください。") if os.name == "nt"
                          else tr("保存先のフォルダが見つかりません。つないだ媒体の中に作ったフォルダを、/Volumes/…の形で入力してください。"))
    if path.resolve().is_relative_to(Path(settings.DATA_DIR).resolve()) or path.parent == path or os.path.ismount(path):
        raise BackupError(tr("アプリのデータの中や、ドライブの一番上は選べません。別の媒体に、保存用のフォルダを作ってください。"))
    _save("config.json", {**config(), "destination": str(path)})


def _device(path: str):
    """その場所がある媒体の番号。外してあるときは None。"""
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def same_drive() -> bool:
    where = config().get("destination")
    return bool(where) and _device(where) == _device(str(settings.DATA_DIR))


def new_recovery_key() -> str:
    """復旧鍵を作り、1回だけ返す。控えを確かめるまでは、次の保存に使わない。"""
    secret, public = new_key()
    _save("config.json", {**config(), "pending": public})
    return secret


def confirm_recovery_key(secret: str) -> None:
    """控えを入力してもらい、作った鍵と同じか確かめてから、使い始める。"""
    now = config()
    try:
        public = recipient(secret)
    except ValueError:
        public = None
    if not now.get("pending") or public != now["pending"]:
        raise BackupError(tr("入力した復旧鍵が、作ったものと違います。控えを見直してください。"))
    del now["pending"]
    _save("config.json", {**now, "recovery": public, "confirmed": _now()})
    if not (folder() / "server.key").exists():
        new_server_key()


def new_server_key() -> None:
    secret, public = new_key()
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / "server.key").write_text(secret, encoding="ascii")
    _save("config.json", {**config(), "server": public})


def problems() -> list:
    """保存を始められない理由。なければ空。"""
    c = config()
    found = []
    if not c.get("destination"):
        found.append(tr("保存先がまだ決まっていません。"))
    if not c.get("recovery"):
        found.append(tr("復旧鍵がまだありません。"))
    return found


def warning() -> str:
    """管理画面に出す知らせ。なければ空。"""
    if problems():
        return ""  # まだ始めていない。画面には、始め方を出す
    s = status()
    age = _age(s.get("last_success"))
    if age is None:
        return tr("カタログのバックアップが、まだ一度も成功していません。")
    return tr("カタログのバックアップが、{days}日間成功していません。").format(days=age.days) if age >= WARN else ""


# ---------------------------------------------------------------- 保存


class _Reader(io.RawIOBase):
    """断片の並びを、ファイルのように読ませる。"""

    def __init__(self, chunks):
        self.chunks, self.left = iter(chunks), b""

    def readable(self):
        return True

    def readinto(self, into):
        while not self.left:
            try:
                self.left = self.chunks.__next__()
            except StopIteration:
                return 0
        n = min(len(into), len(self.left))
        into[:n], self.left = self.left[:n], self.left[n:]
        return n


class _Decrypted:
    """復号しながら読む。復号は別のスレッドで行い、結果はメモリの中だけで受け渡す。"""

    def __init__(self, source, secret: str):
        self.queue, self.stopped, self.error, self.ended = queue.Queue(maxsize=16), threading.Event(), None, False
        self.thread = threading.Thread(target=self._work, args=(source, secret), daemon=True)
        self.thread.start()

    def _put(self, item) -> None:
        while not self.stopped.is_set():
            try:
                return self.queue.put(item, timeout=0.2)
            except queue.Full:
                continue
        raise OSError("止めた")

    def _work(self, source, secret):
        outer = self

        class Writer(io.RawIOBase):
            def writable(self):
                return True

            def write(self, b):
                if len(b):
                    outer._put(bytes(b))
                return len(b)

        try:
            decrypt(source, Writer(), secret)
        except BaseException as e:  # 部品の中の異常は Exception でないことがある。見逃すと、読む側が待ち続ける
            self.error = e
        try:
            self._put(None)
        except OSError:
            pass

    def chunks(self):
        while not self.ended:
            item = self.queue.get()
            if item is None:
                self.ended = True  # 終わりの印は1回しか来ない。2回待つと止まってしまう
            else:
                yield item

    def finish(self) -> None:
        """tarの終わりのあとまで読み切り、復号が最後まで成功したことを確かめる。"""
        for _ in self.chunks():
            pass
        self.thread.join()
        if self.error:
            raise BadCatalog(tr("復旧鍵が違うか、保存ファイルが壊れています。"))

    def close(self) -> None:
        self.stopped.set()
        self.thread.join()


def _check(source, secret: str, take) -> dict:
    """保存ファイル（開いたもの）を復号し、take(読み口) で最後まで確かめる。"""
    with closing(_Decrypted(source, secret)) as plain:
        try:
            result = take(io.BufferedReader(_Reader(plain.chunks())))
        except BadCatalog:
            plain.thread.join(1)  # 復号の失敗で途切れたのなら、そちらの理由を伝える
            if plain.error is None:
                raise
            raise BadCatalog(tr("復旧鍵が違うか、保存ファイルが壊れています。")) from None
        plain.finish()
        return result


def _reason(error: Exception) -> str:
    """画面と記録に残す理由。場所やファイル名は入れない。"""
    if isinstance(error, (BackupError, BadCatalog)):
        return str(error)
    if isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112)):
        return tr("保存先の空き容量が足りません。")
    if isinstance(error, OSError):
        return tr("保存先に書き込めませんでした。媒体がつながっているか確かめてください。")
    return tr("途中で失敗しました（{kind}）。").format(kind=type(error).__name__)


def run() -> dict:
    """今の台帳を保存する。検証できたときだけ世代に加える。失敗したら理由を記録し、BackupError を出す。"""
    found = problems()
    if found:
        raise BackupError(" ".join(found))
    held = lock(folder() / "running.lock")
    if held is None:
        raise BackupError(tr("いま、別の保存が動いています。"))
    try:
        try:
            manifest, name = _write()
        except Exception as e:
            _save("status.json", {**status(), "last_try": _now(), "error": words.recorded(lambda: _reason(e))})
            raise BackupError(_reason(e)) from None
        now = _now()
        done = {"last_success": now, "last_try": now, "error": "", "file": name, "kinds": manifest["kinds"],
                "created": manifest["created"]}
        _save("status.json", done)
        _prune(Path(config()["destination"]))
        return done
    finally:
        held.close()


def _patiently(action) -> None:
    """書いた直後のファイルは、ウイルス対策などが一瞬つかむことがある。少し待って、やり直す。"""
    for _ in range(20):
        try:
            return action()
        except PermissionError:
            time.sleep(0.1)
    action()


def _write() -> tuple:
    c = config()
    where = Path(c["destination"])
    if not where.is_dir():
        raise BackupError(tr("保存先が見つかりません。媒体がつながっているか確かめてください。"))
    name = timezone.localtime().strftime("labdata-%Y%m%d-%H%M%S-v1.labcat")
    partial = where / (name + ".partial")
    try:
        with snapshot(), open(partial, "xb") as f:
            content = catalogfile.tar(catalogfile.parts(settings={"recovery": c["recovery"]}))
            encrypt(io.BufferedReader(_Reader(content)), f, [c["server"], c["recovery"]])
            f.flush()
            os.fsync(f.fileno())
        with open(partial, "rb") as f:  # 書いたものを読み直し、サーバー用の鍵で最後まで確かめる
            manifest = _check(f, (folder() / "server.key").read_text(encoding="ascii"), catalogfile.read)
        if (where / name).exists():
            raise BackupError(tr("同じ名前の保存ファイルがあります。"))
        _patiently(lambda: os.rename(partial, where / name))
    finally:
        try:
            _patiently(lambda: partial.unlink(missing_ok=True))
        except OSError:
            pass  # 媒体が外れた。次に成功したときに片付ける
    return manifest, name


def generations(where: Path) -> list:
    """このアプリが作った保存ファイル。新しい順。"""
    try:
        return sorted((p for p in where.iterdir() if NAME.fullmatch(p.name)), key=lambda p: p.name, reverse=True)
    except OSError:
        return []


def to_keep(names: list) -> set:
    """残す世代：新しい日から7日分と、新しい月から12か月分の、それぞれ最後の1つ。"""
    days, months = {}, {}
    for name in sorted(names, reverse=True):
        stamp = NAME.fullmatch(name)[1]
        days.setdefault(stamp[:8], name)
        months.setdefault(stamp[:6], name)
    return {days[d] for d in sorted(days, reverse=True)[:DAYS]} | {months[m] for m in sorted(months, reverse=True)[:MONTHS]}


def _prune(where: Path) -> None:
    """このアプリが作った古い世代と、途中で終わった保存の残りだけを片付ける。"""
    found = generations(where)
    keep = to_keep([p.name for p in found])
    old = [p for p in found if p.name not in keep]
    try:
        for p in old + [p for p in where.glob("labdata-*-v1.labcat.partial") if NAME.fullmatch(p.name[:-8])]:
            p.unlink(missing_ok=True)
    except OSError:
        pass  # 次の保存のときに、もう一度行う


def due() -> bool:
    """今日の分がまだか。失敗したあとは、1時間おいてやり直す。"""
    if problems():
        return False
    s = status()
    last, tried = s.get("last_success"), _age(s.get("last_try"))
    if last and timezone.localtime(datetime.fromisoformat(last)).date() == timezone.localdate():
        return False
    return tried is None or tried >= RETRY


def watch(seconds: float = 600) -> None:
    """毎日の保存。デスクトップアプリと共有用のサーバーの、どちらかが動いていれば行う。"""

    def work():
        while True:
            try:
                if due():
                    run()
            except BackupError:
                pass  # 理由は status に残っている
            finally:
                connection.close()
            time.sleep(seconds)

    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- 復元


def _place() -> Path:
    return Path(settings.DATA_DIR) / "restored"


def _remove(path: Path) -> None:
    for end in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{end}").unlink(missing_ok=True)


def pending() -> dict:
    """確かめ終わり、切り替えを待っている復元。"""
    p = _load("restore.json")
    return p if p and (_place() / p["name"]).exists() else {}


def discard() -> None:
    p = pending()
    if p:
        _remove(_place() / p["name"])
    (folder() / "restore.json").unlink(missing_ok=True)


def restore(source, size: int, secret: str) -> dict:
    """保存ファイル（開いたもの）を、新しいDBファイルに戻して確かめる。まだ切り替えない。"""
    held = lock(folder() / "restoring.lock")
    if held is None:
        raise BackupError(tr("いま、別の復元が動いています。"))
    with held:
        return _restore(source, size, secret)


def _restore(source, size: int, secret: str) -> dict:
    discard()
    _place().mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(_place()).free < size * 5:
        raise BackupError(tr("このパソコンの空き容量が足りません。"))
    target = _place() / timezone.localtime().strftime("labdata-%Y%m%d-%H%M%S.sqlite3")
    if target.exists():
        raise BackupError(tr("少し待って、もう一度試してください。"))
    alias = "restore"
    connections.databases[alias] = {**connections.databases["default"], "NAME": target}
    try:
        call_command("migrate", database=alias, verbosity=0)
        manifest = _check(source, secret, lambda reader: catalogfile.restore_into(alias, reader))
        with connections[alias].cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=DELETE")  # 1つのファイルにまとめる
    except (Exception, KeyboardInterrupt) as e:
        connections[alias].close()
        _remove(target)
        raise BackupError(_reason(e) if not isinstance(e, OSError) else tr("このパソコンに、復元用のファイルを書けませんでした。")) from None
    finally:
        connections[alias].close()
        del connections[alias]
        del connections.databases[alias]
    found = {"name": target.name, "created": manifest["created"], "kinds": manifest["kinds"], "counts": manifest["counts"],
             "recovery": manifest["settings"].get("recovery")}
    _save("restore.json", found)
    return found


def switch() -> None:
    """次の起動から、復元したDBを使う。今までのDBは、そのまま残る。"""
    p = pending()
    if not p:
        raise BackupError(tr("切り替えられる復元がありません。"))
    c = config()
    if p.get("recovery"):
        c = {**c, "recovery": p["recovery"]}
    _save("config.json", c)
    new_server_key()
    _save("status.json", {})
    partial = Path(settings.DATA_DIR) / "active-db.writing"
    partial.write_text(f"restored/{p['name']}", encoding="ascii")
    os.replace(partial, Path(settings.DATA_DIR) / "active-db")
    (folder() / "restore.json").unlink(missing_ok=True)


def switched() -> bool:
    """このプロセスが開いているDBが、もう使うべきDBではない。"""
    from config.settings import active_database

    return not settings.TESTING and active_database(Path(settings.DATA_DIR)) != Path(settings.DATABASES["default"]["NAME"])
