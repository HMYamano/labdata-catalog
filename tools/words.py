"""画面の訳（決定021）。プログラムから文を集め、訳の漏れを見つけ、Djangoが読む形（.mo）を作る。

    uv run --locked python -B tools/words.py

- もとの文は日本語。訳は app/locale/en/LC_MESSAGES/django.po と app/catalog/static/catalog/lang-en.js に書く。
- 言語を足すとき：同じ形のファイルを作り、settings.py の LANGUAGES と words.js に足す。
"""

import ast
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
PO = APP / "locale" / "en" / "LC_MESSAGES" / "django.po"
SCRIPTS = APP / "catalog" / "static" / "catalog"
JAPANESE = re.compile(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uff65]")
TEXT = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)')"""


def server_words() -> set:
    """ひな形とPythonにある、翻訳の印が付いた文。"""
    found = set()
    for p in (APP / "catalog" / "templates").rglob("*.html"):
        text = p.read_text(encoding="utf-8")
        for pattern in (r"\{% translate " + TEXT, r"_\(" + TEXT + r"\)"):
            found |= {a or b for a, b in re.findall(pattern, text)}
        for body in re.findall(r"\{% blocktranslate.*?%\}(.*?)\{% endblocktranslate %\}", text, re.S):
            found.add(re.sub(r"\{\{ (\w+) \}\}", r"%(\1)s", body.replace("%", "%%")))
    for p in [*(APP / "catalog").glob("*.py"), *(APP / "config").glob("*.py")]:
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("tr", "tr_lazy", "mark") and node.args
                    and isinstance(node.args[0], ast.Constant)):
                found.add(node.args[0].value)
    return found


def script_words() -> set:
    """画面用プログラムの文。t( ) の中と、そこへ渡す文を選ぶ所の、どちらも拾えるよう、日本語の文字列をすべて集める。"""
    found = set()
    for p in SCRIPTS.glob("*.js"):
        if not p.name.startswith("lang-"):
            code = re.sub(r"/\*.*?\*/|//[^'\n]*$", "", p.read_text(encoding="utf-8"), flags=re.S | re.M)
            found |= {x for x in re.findall(r"'((?:[^'\\\n]|\\.)*)'", code) if JAPANESE.search(x)}
    return found - {"全体"}  # 範囲名と比べるだけの文字


def read_po(path: Path = PO) -> dict:
    """1行ずつの msgid と msgstr だけを使う。"""
    rows = re.findall(r'^msgid (".*")\nmsgstr (".*")$', path.read_text(encoding="utf-8"), re.M)
    return {json.loads(a): json.loads(b) for a, b in rows}


def read_script(path: Path = SCRIPTS / "lang-en.js") -> dict:
    text = path.read_text(encoding="utf-8")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def compiled(words: dict) -> bytes:
    """.po の内容を、gettextの .mo の形にする。"""
    items = sorted((k.encode(), v.encode()) for k, v in words.items())
    start = 28 + 16 * len(items)
    keys, values, body = [], [], b""
    for group, table in ((0, keys), (1, values)):
        for item in items:
            table += [len(item[group]), start + len(body)]
            body += item[group] + b"\0"
    return struct.pack("<7I", 0x950412DE, 0, len(items), 28, 28 + 8 * len(items), 0, 0) + struct.pack(f"<{4 * len(items)}I", *keys, *values) + body


def problems(source: set, words: dict) -> list:
    """訳の漏れ、使っていない訳、訳に残った日本語、差し込む場所の違い。"""
    found = [f"訳がない: {w}" for w in sorted(source - words.keys())]
    found += [f"使っていない: {w}" for w in sorted(words.keys() - source - {""})]
    for k, v in words.items():
        if k and (not v or JAPANESE.search(v)):
            found.append(f"訳が正しくない: {k}")
        if k and sorted(re.findall(r"%\(\w+\)s|\{\w+\}", k)) != sorted(re.findall(r"%\(\w+\)s|\{\w+\}", v)):
            found.append(f"差し込む場所が違う: {k}")
    return found


def main() -> int:
    words = read_po()
    PO.with_suffix(".mo").write_bytes(compiled(words))
    found = problems(server_words(), words) + problems(script_words(), read_script())
    print("\n".join(found) or f"訳はそろっています（{len(words) - 1}件と{len(read_script())}件）。")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
