"""操作履歴の見せ方。ファイル名と検索語は、もともと記録していない。"""

from .models import AuditLog

LABELS = {
    "user.first": "最初の運用担当者を登録", "user.claim": "復元後にパスワードを決めた", "user.invite": "利用者を招待",
    "user.stop": "利用を停止", "user.resume": "利用を再開", "user.reset": "仮パスワードを発行", "user.password": "パスワードを変更",
    "hdd.create": "HDDを登録", "hdd.edit": "HDDの情報を変更", "hdd.owner": "担当者を変更", "hdd.kind": "区分を変更",
    "hdd.status": "読み取れたため状態を変更", "hdd.lend": "貸出", "hdd.return": "返却", "hdd.missing": "所在不明の報告",
    "hdd.found": "見つかった", "hdd.broken": "故障の記録", "hdd.repaired": "故障を取り消し", "hdd.retire": "退役",
    "hdd.unretire": "退役を取り消し", "scan.apply": "一覧を登録", "scan.restore": "前の一覧に戻した",
    "share.start": "共有を開始", "share.stop": "共有を停止", "share.config": "共有の設定を変更", "share.certificate": "証明書を入れ替え",
    "export.jsonl": "書き出し（JSON Lines）", "export.csv": "書き出し（CSV）", "backup.keys": "復旧鍵を発行",
    "backup.folder": "保存先を変更", "backup.run": "カタログを保存", "backup.restore": "カタログを復元",
}
PAGE = 100


def entries(target: str | None = None, offset: int = 0, limit: int = PAGE) -> list:
    found = AuditLog.objects.select_related("user").order_by("-pk")
    if target is not None:
        found = found.filter(target=target)
    found = list(found[offset:offset + limit])
    for x in found:
        x.label = LABELS.get(x.action, x.action)
        x.who = x.user.display_name if x.user else "（最初の設定など）"
    return found
