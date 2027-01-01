"""画面の言語（決定021）。もとの文は日本語で、ほかの言語は app/locale と static/catalog/lang-*.js に置く。

操作の履歴や、裏で動く処理の結果は、誰が見ても分かるように日本語で記録し、見る人の言語に直して出す。
"""

import re

from django.utils.translation import get_language, override
from django.utils.translation import gettext as tr
from django.utils.translation import gettext_noop as mark

# 記録に残る文の形。具体的なものを先に置く
PATTERNS = [
    mark("貸出中：{0}、返却予定 {1}"), mark("貸出中：{0}"), mark("HDD {0}台、ファイル {1}件"),
    mark("{0}件、一致率{1}、理由：{2}"), mark("{0}件、一致率{1}"), mark("{0}件、理由：{1}"), mark("{0}件"), mark("{0}／担当 {1}"),
    mark("途中で失敗しました（{0}）。"), mark("共有を始められませんでした（{0}）。"),
    mark("思わぬエラーで止まりました（{0}）。一覧は送っていません。"), mark("証明書の名前が、共有で使う名前（{0}）と合いません。"),
]
# 形の決まった文のうち、ほかの所で翻訳の印を付けられないもの
FIXED = [
    mark("メンバー"), mark("カタログ"), mark("共有"),
    mark("そのアドレスと番号では始められません。アドレスがこのパソコンのものか、番号がほかで使われていないか確かめてください。"),
    mark("選んだフォルダを読めません。HDDの接続を確かめて、もう一度読み取ってください。一覧は保存していません。"),
]
_SHAPES = [(p, re.compile("(.+)".join(re.escape(x) for x in re.split(r"\{\d\}", p)), re.S)) for p in PATTERNS]
_REASONS = re.compile("大幅に整理した|フォルダを移動した|中身を入れ替えた|その他")


def recorded(make) -> str:
    """記録に残す文を、日本語で作る。"""
    with override("ja"):
        return str(make())


def show(text: str) -> str:
    """日本語で記録した文を、見る人の言語に直す。分からない文は、そのまま返す。"""
    if not text or get_language() == "ja":
        return text
    if tr(text) != text:
        return tr(text)
    for pattern, shape in _SHAPES:
        found = shape.fullmatch(text)
        if found:
            return tr(pattern).format(*(tr(v) if _REASONS.fullmatch(v) else v for v in found.groups()))
    return text
