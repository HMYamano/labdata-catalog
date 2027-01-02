#!/bin/bash
# GitHubのMacで使う：配る形から入れて、開き、動いているかを確かめて、終わらせる
set -e
hdiutil attach generated/mac/labdata-*.dmg -nobrowse -mountpoint "$RUNNER_TEMP/image"
ditto "$RUNNER_TEMP/image/Lab Data Catalog.app" "/Applications/Lab Data Catalog.app"
hdiutil detach "$RUNNER_TEMP/image"
open "/Applications/Lab Data Catalog.app"
sleep 25
mkdir -p generated/mac-look
screencapture -x generated/mac-look/opened.png || true
pid=$(pgrep -f "Lab Data Catalog.app/Contents/MacOS/labdata")
lsof -nP -a -p "$pid" -iTCP -sTCP:LISTEN | tee generated/mac-look/listening.txt
grep -q "127.0.0.1" generated/mac-look/listening.txt
test -f "$HOME/Library/Application Support/labdata/labdata.sqlite3"
test "$(stat -f %Lp "$HOME/Library/Application Support/labdata/secret_key")" = 600
pgrep -f "Application Support/labdata/edge" > /dev/null
kill "$pid"
codesign --verify --deep --strict "/Applications/Lab Data Catalog.app"
(cd generated/mac && shasum -a 256 labdata-*.dmg | tee SHA256SUMS-mac.txt)
