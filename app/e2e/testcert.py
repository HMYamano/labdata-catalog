"""試験用の証明書を generated/ の中に作る。Gitに付いてくる openssl を使う。本番には使わない。"""

import base64
import hashlib
import os
import shutil
import socket
import ssl
import subprocess
from pathlib import Path

HOST = "share.test"  # 架空の名前（.test は、試験のために予約されている）
GENERATED = Path(__file__).resolve().parents[2] / "generated"
BREW = Path("/opt/homebrew/opt/openssl@3/bin/openssl")  # Macに付いてくるopensslは、期限の日付を指定できない
OPENSSL = str(BREW) if BREW.exists() else shutil.which("openssl") or next(
    (str(p) for v in ("ProgramFiles", "LOCALAPPDATA") for p in [
        Path(os.environ.get(v, "C:/none")) / "Git/mingw64/bin/openssl.exe",
        Path(os.environ.get(v, "C:/none")) / "Programs/Git/mingw64/bin/openssl.exe"] if p.exists()), None)


def make(folder: Path, host: str = HOST, begin: str = "20260101000000Z", end: str = "20991231000000Z") -> tuple:
    """自分で署名した証明書と秘密鍵。返すのは2つの場所。"""
    folder = folder.resolve()
    if not folder.is_relative_to(GENERATED):
        raise ValueError("試験用の証明書は、generated の中にだけ作る")
    folder.mkdir(parents=True, exist_ok=True)
    cert, key = folder / f"{host}-cert.pem", folder / f"{host}-key.pem"
    subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
                    "-subj", "/CN=labdata test only", "-addext", f"subjectAltName=DNS:{host}",
                    "-not_before", begin, "-not_after", end], check=True, capture_output=True,
                   env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    return cert, key


def get(port: int, cert: Path, host: str = HOST, path: str = "/login", timeout: float = 5) -> bytes:
    """このPCの中の共有に、証明書と名前を確かめてつなぐ。Windowsの名前解決を待たない。返すのは応答のすべて。"""
    context = ssl.create_default_context(cafile=str(cert))
    with socket.create_connection(("127.0.0.1", port), timeout=min(timeout, 1)) as raw:
        raw.settimeout(timeout)
        with context.wrap_socket(raw, server_hostname=host) as s:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
            with s.makefile("rb") as f:
                return f.read()


def fingerprint(cert: Path) -> str:
    """Edgeに、この1枚だけを信頼させるための照合値（公開鍵のSHA-256）。Windowsの設定は変えない。"""
    public = subprocess.run([OPENSSL, "x509", "-in", str(cert), "-pubkey", "-noout"], check=True, capture_output=True).stdout
    der = subprocess.run([OPENSSL, "pkey", "-pubin", "-outform", "DER"], input=public, check=True, capture_output=True).stdout
    return base64.b64encode(hashlib.sha256(der).digest()).decode()
