"""P10：共有の設定、証明書の確認、開始と停止（決定014、仕様書第9節）。

共有用のサーバーは別のプロセス（app/share_server.py）で動く。ここは、その設定と、管理用パソコンからの操作を扱う。
設定と証明書は data/share/ に置き、DBには入れない（このパソコンだけのもののため）。
"""

import ipaddress
import json
import os
import re
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.utils.translation import gettext as tr

from filelock import lock, patiently

from . import words

WARN_DAYS = 30
START_SECONDS = 20
# 別のプログラムとして、切り離して起動する指定
APART = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt"
         else {"start_new_session": True})
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


class ShareError(Exception):
    """利用者に見せる理由。"""


@dataclass
class Certificate:
    problem: str = ""
    not_after: datetime | None = None
    expired: bool = False
    trusted: bool = False  # このパソコンが信頼しているか

    @property
    def days(self) -> int | None:
        return (self.not_after - datetime.now(UTC)).days if self.not_after else None


def folder() -> Path:
    return Path(settings.DATA_DIR) / "share"


def load() -> dict:
    try:
        return json.loads((folder() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(name: str, data: bytes) -> None:
    folder().mkdir(parents=True, exist_ok=True)
    path = folder() / name
    partial = path.with_name(name + ".writing")
    partial.write_bytes(data)
    patiently(lambda: os.replace(partial, path))


def parse(host: str, address: str, port, allow: str) -> dict:
    """設定を確かめる。正しくなければ ShareError。"""
    host = host.strip().lower()
    if not _HOST.fullmatch(host):
        raise ShareError(tr("名前は、英数字とハイフンとピリオドで入力してください（例：labdata.example.ac.jp）。"))
    try:
        ip = ipaddress.IPv4Address(address.strip())
    except ValueError:
        raise ShareError(tr("アドレスは、このパソコンのIPv4アドレスを入力してください（例：192.168.1.20）。")) from None
    if ip.is_unspecified or ip.is_multicast:
        raise ShareError(tr("アドレスは、1つに決めてください。0.0.0.0（すべて）は使えません。"))
    if not re.fullmatch(r"\d{1,5}", str(port).strip()) or not 1024 <= int(port) <= 65535:
        raise ShareError(tr("番号（ポート）は、1024から65535までで入力してください。"))
    networks = []
    for part in filter(None, re.split(r"[\s,、]+", allow.strip())):
        try:
            network = ipaddress.IPv4Network(part)
        except ValueError:
            raise ShareError(tr("許可する範囲が正しくありません（例：192.168.1.0/24）。")) from None
        if network.prefixlen < 8:
            raise ShareError(tr("許可する範囲が広すぎます。研究室か学内の範囲だけにしてください。"))
        networks.append(str(network))
    if not networks:
        raise ShareError(tr("許可する範囲を入力してください（例：192.168.1.0/24）。"))
    return {"host": host, "address": str(ip), "port": int(port), "allow": networks}


def save(config: dict) -> None:
    _write("config.json", json.dumps(config, ensure_ascii=False).encode())


# ---------------------------------------------------------------- 証明書


def server_context(path: Path | None = None) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # 鍵に合言葉が付いているとき、文字の画面で入力を待って止まらないようにする
    context.load_cert_chain((path or folder()) / "cert.pem", (path or folder()) / "key.pem", password=lambda: b"")
    return context


def _peer(server: ssl.SSLContext, client: ssl.SSLContext, host: str) -> dict:
    """通信せずに、メモリの中で接続の手続きだけを行い、ブラウザと同じ確認をする。"""
    a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
    sides = [client.wrap_bio(a, b, server_hostname=host), server.wrap_bio(b, a, server_side=True)]
    for _ in range(10):
        for side in sides:
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass
    return sides[0].getpeercert()


def _client() -> ssl.SSLContext:
    return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # 期限と名前を必ず確かめる設定


def certificate(host: str, path: Path | None = None) -> Certificate:
    path = path or folder()
    if not (path / "cert.pem").exists() or not (path / "key.pem").exists():
        return Certificate(tr("証明書と秘密鍵が、まだありません。"))
    try:
        server = server_context(path)
    except (ssl.SSLError, OSError, ValueError):
        return Certificate(tr("証明書と秘密鍵の組が正しくないか、秘密鍵に合言葉が付いています。"
                           "PEM形式（文字のファイル）で、合言葉のないものを選んでください。"))
    client = _client()
    client.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    client.check_hostname = False
    result = Certificate()
    try:
        client.load_verify_locations(cadata=(path / "cert.pem").read_text(encoding="ascii"))
        peer = _peer(server, client, host)
        result.not_after = datetime.fromtimestamp(ssl.cert_time_to_seconds(peer["notAfter"]), UTC)
        client.check_hostname = True
        _peer(server, client, host)
    except ssl.SSLCertVerificationError as error:
        result.problem = {
            9: tr("証明書は、まだ有効期間の前です。パソコンの時計を確かめてください。"),
            10: tr("証明書の期限が切れています。"),
            62: tr("証明書の名前が、共有で使う名前（{host}）と合いません。").format(host=host),
        }.get(error.verify_code, tr("証明書を確かめられませんでした。サーバー用の証明書か確かめてください。"))
        result.expired = error.verify_code == 10
        return result
    except (ssl.SSLError, ValueError, OSError):
        result.problem = tr("証明書を確かめられませんでした。サーバー用の証明書か確かめてください。")
        return result
    system = _client()
    system.load_default_certs()
    try:
        _peer(server, system, host)
        result.trusted = True
    except ssl.SSLError:
        pass
    return result


def save_certificate(host: str, cert: bytes, key: bytes) -> None:
    """別の場所で確かめてから入れ替える。正しくなければ、今のものを残す。"""
    trial = folder() / "trial"
    trial.mkdir(parents=True, exist_ok=True)
    try:
        (trial / "cert.pem").write_bytes(cert)
        (trial / "key.pem").write_bytes(key)
        problem = certificate(host, trial).problem
        if problem:
            raise ShareError(problem)
        _write("key.pem", key)
        _write("cert.pem", cert)
    finally:
        for name in ("cert.pem", "key.pem"):
            (trial / name).unlink(missing_ok=True)
        trial.rmdir()


_cached: tuple = (None, None)


def expiry_days() -> int | None:
    """証明書の残り日数。画面のたびに呼ぶため、ファイルが変わらなければ前の結果を使う。"""
    global _cached
    try:
        stamp = (str(folder()), (folder() / "cert.pem").stat().st_mtime_ns)
    except OSError:
        return None
    key, found = _cached
    if key != stamp:
        found = certificate(load().get("host", "localhost"))
        _cached = (stamp, found)
    return -1 if found.expired else found.days


# ---------------------------------------------------------------- 開始と停止


def problems(config: dict | None = None) -> list:
    """共有を始められない理由。なければ空。"""
    config = load() if config is None else config
    if not config:
        return [tr("名前とアドレスの設定がまだです。")]
    problem = certificate(config["host"]).problem
    return [problem] if problem else []


def _status() -> dict:
    try:
        return json.loads((folder() / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def running() -> dict | None:
    """共有中なら、その情報。プロセスが持つ鍵で確かめるため、異常終了しても「共有中」のまま残らない。"""
    if not (folder() / "running.lock").exists():
        return None
    held = lock(folder() / "running.lock")
    if held:
        held.close()
        return None
    return _status() or {"state": "starting"}


def start() -> dict:
    found = problems()
    if found:
        raise ShareError(" ".join(found))
    now = running()
    if now:
        return now
    for name in ("status.json", "stop"):
        (folder() / name).unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in ("LABDATA_DESKTOP", "LABDATA_WEB_SCAN")}
    env.update(LABDATA_SHARE="1", LABDATA_DATA_DIR=str(settings.DATA_DIR))
    # 窓を閉じても続くように、切り離して動かす
    process = subprocess.Popen(
        [sys.executable, "-B", str(settings.BASE_DIR / "share_server.py")], env=env, close_fds=True, **APART,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + START_SECONDS
    while time.monotonic() < end:
        status = _status()
        if status.get("state") == "failed":
            raise ShareError(words.show(status["error"]))
        if status.get("state") == "running":
            return status
        if process.poll() is not None:
            break
        time.sleep(0.1)
    raise ShareError(tr("共有を始められませんでした。"))


def stop() -> bool:
    if not running():
        return True
    (folder() / "stop").write_bytes(b"")
    end = time.monotonic() + START_SECONDS
    while time.monotonic() < end:
        if not running():
            return True
        time.sleep(0.1)
    return False
