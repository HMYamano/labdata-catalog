"""ログの書式。ファイル名、パス、検索語を残さない。"""

import logging
import traceback


class QuietFormatter(logging.Formatter):
    """例外は、種類と、プログラムのどこで起きたかだけを書く。

    例外の文にはファイル名や検索語が入ることがあるため、書かない。
    """

    def formatException(self, ei) -> str:
        frames = traceback.extract_tb(ei[2])
        return "\n".join([f"{ei[0].__name__}（内容は記録しない）"] + [f"  {f.name} ({f.lineno})" for f in frames[-8:]])

    def formatStack(self, stack_info) -> str:
        return ""
