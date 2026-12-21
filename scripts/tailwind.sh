#!/bin/sh
# Rebuild static/css/app.css after changing templates. Add --watch while developing.
set -e
cd "$(dirname "$0")/.."
BIN=.bin/tailwindcss
if [ ! -x "$BIN" ]; then
  mkdir -p .bin
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) ASSET=tailwindcss-macos-arm64 ;;
    Darwin-x86_64) ASSET=tailwindcss-macos-x64 ;;
    Linux-aarch64) ASSET=tailwindcss-linux-arm64 ;;
    *) ASSET=tailwindcss-linux-x64 ;;
  esac
  curl -sSL -o "$BIN" "https://github.com/tailwindlabs/tailwindcss/releases/download/v4.3.5/$ASSET"
  chmod +x "$BIN"
fi
"$BIN" -i assets/input.css -o static/css/app.css --minify "$@"
