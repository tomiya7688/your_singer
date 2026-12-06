#!/usr/bin/env bash
# クラウド(Linux)セッション用の開発依存を導入する。冪等。失敗しても終了コード0で続行する。
# 導入対象: npm依存(prettier)、ruff、.NET 10 SDK(aptの dotnet-sdk-10.0)、dotnet restore。
set -u
cd "$(dirname "$0")/../.." || exit 0
[ "$(uname -s)" = "Linux" ] || exit 0

log() { echo "[setup_cloud] $*" >&2; }

if [ ! -d node_modules/prettier ] && command -v npm >/dev/null 2>&1; then
  npm ci --no-audit --no-fund >&2 || log "npm ci に失敗しました"
fi

if ! python3 -m ruff --version >/dev/null 2>&1; then
  python3 -m pip install -q -r tools/dev/requirements-format.txt >&2 || log "ruff の導入に失敗しました"
fi

if ! command -v dotnet >/dev/null 2>&1 && [ "$(id -u)" = "0" ]; then
  # 公式配布ホストは遮断されるため、Ubuntu の apt パッケージを使う。
  { apt-get update -qq && apt-get install -y -qq dotnet-sdk-10.0; } >&2 || log "dotnet-sdk-10.0 の導入に失敗しました"
fi

if command -v dotnet >/dev/null 2>&1; then
  dotnet restore tests/YourSinger.Process.Tests >&2 || log "dotnet restore に失敗しました"
fi
log "完了"
exit 0
