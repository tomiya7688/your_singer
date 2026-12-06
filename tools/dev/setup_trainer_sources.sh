#!/usr/bin/env bash
# 開発・検証用に、固定版の公式学習ソース(DiffSinger・Style-Bert-VITS2)を artifacts/ へ配置して検証する。冪等。
# 利用者向けの配布物には含めない。ソースはcommitで固定し、DiffSingerはファイル単位のsha256も確認する。
set -eu
cd "$(dirname "$0")/../.."

DIFFSINGER_COMMIT=323a5693245b827caba0ab1a7371fe5ca885b061
SBV2_COMMIT=d8148f3090ee5038ca7b4e4b327116c64467f952
ROOT=artifacts

# DiffSinger: 既存スクリプトが固定commitの取得とファイル単位の検証を行う。
DIFFSINGER_DIR="$ROOT/diffsinger-source/DiffSinger-$DIFFSINGER_COMMIT"
if [ -d "$DIFFSINGER_DIR" ]; then
  python3 tools/prepare_diffsinger_source.py --git --verify-only --output "$DIFFSINGER_DIR" >&2
else
  python3 tools/prepare_diffsinger_source.py --git --output "$DIFFSINGER_DIR" >&2
fi

# Style-Bert-VITS2: 固定commitを取得し、HEADがcommitと一致することを確認する(commitのSHAが内容を固定する)。
SBV2_DIR="$ROOT/style-bert-vits2-source/$SBV2_COMMIT"
if [ ! -d "$SBV2_DIR" ]; then
  mkdir -p "$SBV2_DIR.partial"
  git -C "$SBV2_DIR.partial" init -q
  git -C "$SBV2_DIR.partial" fetch -q --depth 1 https://github.com/litagin02/Style-Bert-VITS2.git "$SBV2_COMMIT"
  git -C "$SBV2_DIR.partial" checkout -q FETCH_HEAD
  mv "$SBV2_DIR.partial" "$SBV2_DIR"
fi
test "$(git -C "$SBV2_DIR" rev-parse HEAD)" = "$SBV2_COMMIT"
# CPU学習のパッチを固定版へ当てる。既に当たっていれば何もしない(冪等)。
if git -C "$SBV2_DIR" apply --reverse --check tools/patches/style-bert-vits2-cpu.patch >/dev/null 2>&1; then
  echo "[setup_trainer_sources] CPUパッチは適用済み" >&2
else
  git -C "$SBV2_DIR" apply --check tools/patches/style-bert-vits2-cpu.patch
  git -C "$SBV2_DIR" apply tools/patches/style-bert-vits2-cpu.patch
fi
echo "[setup_trainer_sources] 完了: DiffSinger $DIFFSINGER_COMMIT / Style-Bert-VITS2 $SBV2_COMMIT" >&2
