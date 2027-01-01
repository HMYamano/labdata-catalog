# ラボのデータ管理（labdata-catalog）

取り外したHDDに入っているファイルの一覧を登録し、「誰の、どのHDDにあるか」を探すWindows用のアプリです。

**[使い方とダウンロード](https://hmyamano.github.io/labdata-catalog/)** ｜ [手順書](docs/manual.md) ｜ [Releases](https://github.com/HMYamano/labdata-catalog/releases)

**English**: An offline Windows app for research labs. Register file listings of unplugged hard drives, then search who has which drive. The app is available in English and Japanese. See the [website and download](https://hmyamano.github.io/labdata-catalog/en/) and the [manual](docs/manual.en.md).

![検索の画面](site/search.png)

## できること

- HDDをつないで、ファイルの名前、大きさ、更新日時の一覧を登録する。**ファイルの中身は読まず、HDDには何も書き込みません。**
- HDDを棚に戻したあとも、ファイル名の一部から、HDDのID、担当者、置き場所を探す。
- 画面を日本語と英語で切り替える。
- HDDを選び、検索せずにフォルダをたどって、ファイルの名前を見る。
- 貸出、返却、所在不明、担当者の引き継ぎを記録する。
- 研究室の中で、ほかのパソコンのブラウザから検索する（証明書が必要）。
- 記録を暗号化して保存し、別のパソコンで復元する（[age](https://age-encryption.org)形式）。

アプリは外部へ通信しません。利用状況の収集もありません。

## 今の状態

ベータ版です。外付けHDDでの大量の読み取り、実際の研究室のネットワークでの共有、開発者以外の人による導入と復元は、まだ確かめていません。

## 開発

Windows 11、[uv](https://docs.astral.sh/uv/)、Microsoft Edgeを使います。

```powershell
uv sync --locked
uv run --locked python -B tools/test_all.py
.\labdata.cmd
```

- 設計の要点：[docs/design.md](docs/design.md)
- 保存ファイルの形式：[docs/labcat.md](docs/labcat.md)
- 参加の手順：[CONTRIBUTING.md](CONTRIBUTING.md)
- 弱点（脆弱性）の報告：[SECURITY.md](SECURITY.md)

開発には、AI（Claude Code）を使っています。

## 支援

役に立ったら、[GitHub Sponsors](https://github.com/sponsors/HMYamano) から開発を支援できます。支援の有無で、使える機能は変わりません。

## ライセンス

[Apache License 2.0](LICENSE)。インストーラーに含まれるPythonなどのライセンスは、アプリの `licenses` フォルダにあります。
