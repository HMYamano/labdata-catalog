"""P4：検索用表記への変換（仕様書第3節、決定004）。"""

import unicodedata


def normalize(s: str) -> str:
    """NFKCで全角・半角と濁点の表現をそろえ、英字を小文字にする。

    ギリシャ文字のシグマは語末だけ小文字の形が変わり、検索が漏れるため、1つにそろえる。
    """
    s = unicodedata.normalize("NFKC", s).lower().replace("ς", "σ")
    return unicodedata.normalize("NFKC", s)


def split_terms(query: str) -> list[str]:
    """空白で区切る。Windowsの区切り「\\」は「/」と同じに扱う。"""
    return normalize(query).replace("\\", "/").split()
