"""操作履歴の見せ方。ファイル名と検索語は、もともと記録していない。"""

from django.utils.translation import gettext as tr
from django.utils.translation import gettext_lazy as tr_lazy

from . import words
from .models import AuditLog, Hdd

LABELS = {
    "user.first": tr_lazy("最初の運用担当者を登録"), "user.claim": tr_lazy("復元後にパスワードを決めた"), "user.invite": tr_lazy("利用者を招待"),
    "user.stop": tr_lazy("利用を停止"), "user.resume": tr_lazy("利用を再開"), "user.reset": tr_lazy("仮パスワードを発行"), "user.password": tr_lazy("パスワードを変更"),
    "hdd.create": tr_lazy("HDDを登録"), "hdd.edit": tr_lazy("HDDの情報を変更"), "hdd.owner": tr_lazy("担当者を変更"), "hdd.kind": tr_lazy("区分を変更"),
    "hdd.status": tr_lazy("読み取れたため状態を変更"), "hdd.lend": tr_lazy("貸出"), "hdd.return": tr_lazy("返却"), "hdd.missing": tr_lazy("所在不明の報告"),
    "hdd.found": tr_lazy("見つかった"), "hdd.broken": tr_lazy("故障の記録"), "hdd.repaired": tr_lazy("故障を取り消し"), "hdd.retire": tr_lazy("退役"),
    "hdd.unretire": tr_lazy("退役を取り消し"), "scan.apply": tr_lazy("一覧を登録"), "scan.restore": tr_lazy("前の一覧に戻した"),
    "share.start": tr_lazy("共有を開始"), "share.stop": tr_lazy("共有を停止"), "share.config": tr_lazy("共有の設定を変更"), "share.certificate": tr_lazy("証明書を入れ替え"),
    "export.jsonl": tr_lazy("書き出し（JSON Lines）"), "export.csv": tr_lazy("書き出し（CSV）"), "backup.keys": tr_lazy("復旧鍵を発行"),
    "backup.folder": tr_lazy("保存先を変更"), "backup.run": tr_lazy("カタログを保存"), "backup.restore": tr_lazy("カタログを復元"),
}
KINDS = {words.recorded(lambda label=label: label): label for _, label in Hdd.KINDS}  # 記録の日本語: 見る人の言語
PAGE = 100


def entries(target: str | None = None, offset: int = 0, limit: int = PAGE) -> list:
    found = AuditLog.objects.select_related("user").order_by("-pk")
    if target is not None:
        found = found.filter(target=target)
    found = list(found[offset:offset + limit])
    for x in found:
        x.label = LABELS.get(x.action, x.action)
        x.who = x.user.display_name if x.user else tr("（最初の設定など）")
        if x.action == "hdd.edit":  # 名前、場所、区分、旧IDを「／」でつないだもの。区分だけを直す
            x.before, x.after = (tr("／").join(str(KINDS.get(v, v)) for v in t.split("／")) for t in (x.before, x.after))
        else:
            x.before, x.after = words.show(x.before), words.show(x.after)
        if x.action.startswith(("share.", "export.", "backup.")):
            x.target = words.show(x.target)
    return found
