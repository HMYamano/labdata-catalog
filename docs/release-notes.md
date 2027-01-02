ベータ版です。Mac用の試作版を加えました。日本語の画面で、言語のボタンが「英語(米国)」と出ていたのを「English」に直しました。使い方は [公開ページ](https://hmyamano.github.io/labdata-catalog/) を見てください。

- `labdata-setup-….exe` が、Windows 11（64ビット）用のインストーラーです。前の版から上書きで更新でき、データは残ります。
- `labdata-…-arm64.dmg` が、Mac（Appleシリコン）用の**試作版**です。本物のMacと外付けHDDでは、まだ確かめていません。照合用の値は `SHA256SUMS-mac.txt` です。Mac用のファイルは、Windows用より10分ほど遅れて並びます。
- 署名をまだ付けていないため、Windowsの警告が出ます。`SHA256SUMS.txt` の値と照らし合わせて、正しいファイルか確かめられます。

まだ確かめていないこと：外付けHDDでの大量の読み取り、実際の研究室のネットワークでの共有、開発者以外の人による導入と復元。大切な記録は、別の方法でも残してください。

## English

Beta version. This release adds a trial version for Mac and corrects the label of the language button. See the [website](https://hmyamano.github.io/labdata-catalog/en/) for how to use it.

- `labdata-setup-….exe` is the installer for Windows 11 (64-bit). You can install it over an earlier version; your data is kept.
- `labdata-…-arm64.dmg` is a **trial version** for Macs with Apple silicon. It has not been tested on a real person's Mac or with external HDDs. Its checksum is in `SHA256SUMS-mac.txt`. The Mac file appears about 10 minutes after the Windows one.
- The installer is not signed yet, so Windows shows a warning. Compare the file with `SHA256SUMS.txt` to check it.

Not tested yet: reading large numbers of files from external HDDs, sharing on a real lab network, and installation or restore by someone other than the developer. Keep important records in another form too.
