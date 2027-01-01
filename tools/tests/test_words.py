"""画面の訳（決定021）：漏れがないこと、.mo が .po と同じ内容であること。"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import words  # noqa: E402


class WordsTest(unittest.TestCase):
    def test_D021_every_word_has_a_translation(self):
        self.assertGreater(len(words.server_words()), 400)
        self.assertEqual(words.problems(words.server_words(), words.read_po()), [])
        self.assertEqual(words.problems(words.script_words(), words.read_script()), [])

    def test_D021_compiled_file_is_up_to_date(self):
        self.assertEqual(words.PO.with_suffix(".mo").read_bytes(), words.compiled(words.read_po()), "tools/words.py を動かしてください")

    def test_D021_no_text_without_a_mark(self):
        """ひな形と画面用プログラムに、翻訳の印のない日本語がない。"""
        for p in (words.APP / "catalog" / "templates").rglob("*.html"):
            text = re.sub(r"\{% blocktranslate.*?endblocktranslate %\}|\{% translate .*?%\}|_\(\"[^\"]*\"\)", "", p.read_text(encoding="utf-8"), flags=re.S)
            self.assertEqual(words.JAPANESE.findall(text), [], p.name)
        for p in words.SCRIPTS.glob("*.js"):
            if p.name.startswith("lang-"):
                continue
            code = re.sub(r"/\*.*?\*/|//[^'\n]*$", "", p.read_text(encoding="utf-8"), flags=re.S | re.M)
            for m in re.finditer(r"'(?:[^'\\\n]|\\.)*'", code):
                if words.JAPANESE.search(m[0]) and "全体" != m[0][1:-1]:
                    self.assertRegex(code[max(0, m.start() - 190):m.start()], r"(?<![\w.])t\((?:[^()]|\([^()]*\))*$", f"{p.name}: {m[0]}")

    def test_D021_a_missing_word_is_found(self):
        self.assertEqual(words.problems({"あ", "い{0}"}, {"い{0}": "b", "う": "c"}), ["訳がない: あ", "使っていない: う", "差し込む場所が違う: い{0}"])


if __name__ == "__main__":
    unittest.main()
