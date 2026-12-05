#!/usr/bin/env bash
# 開発・検証用に、Style-Bert-VITS2の学習用Python環境と事前学習モデルを artifacts/ に用意する。冪等。
# 利用者向けの配布物には含めない。PyTorchは PyPI の固定版を使い、CPUでも動作する。
set -eu
cd "$(dirname "$0")/../.."

PYTHON_BIN="${SBV2_PYTHON:-/usr/bin/python3.12}"
VENV=artifacts/sbv2-venv
LOCK=tools/style-bert-vits2-training-requirements.lock.txt

if [ ! -x "$VENV/bin/python" ]; then
  uv venv -q -p "$PYTHON_BIN" "$VENV" >&2
fi
if ! "$VENV/bin/python" -c "import torch, pyopenjtalk, transformers" >/dev/null 2>&1; then
  # ロックの +cu121 は専用インデックスが必要なため外し、同じ版をPyPIから取得する。
  mkdir -p artifacts/sbv2-venv-work
  sed -e 's/+cu121//' "$LOCK" > artifacts/sbv2-venv-work/requirements.txt
  uv pip install -q -p "$VENV/bin/python" -r artifacts/sbv2-venv-work/requirements.txt >&2
fi

python3 tools/dev/fetch_sbv2_pretrained.py >&2
echo "[setup_trainer_runtimes] 完了: $VENV" >&2
