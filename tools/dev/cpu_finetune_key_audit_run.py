"""本番経路の fine_tune をCPUで数ステップ実行し、key_audit.json の出力を確かめる開発用スクリプト。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/process/YourSinger.Process/processing/ml/worker"))

from your_singer_ml import diffsinger_training  # noqa: E402

DEFAULT_CONFIG = Path("/home/user/openvpi/diffsinger/checkpoints/cpu-smoke/config.yaml")
DEFAULT_TRAINER = Path("/home/user/openvpi/diffsinger")
DEFAULT_VOCODER = (
    DEFAULT_TRAINER / "checkpoints/pc_nsf_hifigan_44.1k_hop512_128bin_2025.02/model.ckpt"
)
DEFAULT_PYTHON = ROOT / "artifacts/diffsinger-venv/bin/python"


# {
#   責務: [main: ワーカーの _run_training を fine_tune で呼び、key_audit.json と終了コードを表示する]
#   処理: [1: 初期重みのsha256を計算する 2: cpu-smokeのconfigを base にした短いconfigを書く 3: 学習を実行する 4: key_audit.json を読んで表示する]
#   引数: [なし(コマンドライン: --checkpoint, --output-dir, --config, --steps, --trainer-root, --python)]
#   戻り値: [exit_code: 学習が成功し key_audit.json が出れば0、それ以外は1]
#   副作用: [出力フォルダへconfig・checkpoint・ログ・key_audit.jsonを書く]
# }
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True, help="初期重み(.ckpt)")
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="出力フォルダ(artifacts以下)"
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--steps", type=int, default=2, help="学習ステップ数")
    parser.add_argument("--trainer-root", type=Path, default=DEFAULT_TRAINER)
    parser.add_argument("--vocoder", type=Path, default=DEFAULT_VOCODER)
    parser.add_argument("--python", type=Path, default=DEFAULT_PYTHON)
    args = parser.parse_args()

    checkpoint = args.checkpoint.resolve(strict=True)
    job_dir = args.output_dir.resolve()
    output_dir = job_dir / "trainer"
    job_dir.mkdir(parents=True, exist_ok=True)
    config_path = job_dir / "config.yaml"
    config_path.write_text(
        f"base_config:\n  - {args.config.resolve(strict=True)}\n"
        f"vocoder_ckpt: {args.vocoder}\n"
        f"max_updates: {args.steps}\nval_check_interval: {args.steps}\n",
        encoding="utf-8",
    )
    # ワーカーは <trainer_root>/source から configs と dictionaries を複製するため、公式ソースを source として見せる。
    shim_root = job_dir / "trainer-root"
    shim_root.mkdir(exist_ok=True)
    shim_source = shim_root / "source"
    if not shim_source.exists():
        shim_source.symlink_to(args.trainer_root.resolve(strict=True))
    payload = dict(
        seed=0,
        accelerator="cpu",
        resolved_training_mode="fine_tune",
        initialization=dict(
            type="pretrained_checkpoint",
            components=[
                dict(
                    name="acoustic",
                    path=str(checkpoint),
                    sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
                )
            ],
        ),
    )
    exit_code = 1
    try:
        result = diffsinger_training._run_training(
            payload,
            shim_root,
            args.python,
            shim_source / "scripts/train.py",
            config_path,
            "cpu-finetune",
            output_dir,
        )
        exit_code = int(result["exit_code"])
    except Exception as error:  # noqa: BLE001 - 失敗内容を表示して非0で返す
        print("training failed:", error)
    print("training exit code:", exit_code)
    audit_path = output_dir / "key_audit.json"
    if not audit_path.is_file():
        print("key_audit.json: missing")
        return 1
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    print(
        "key_audit.json status:", audit.get("status"), "missing_count:", audit.get("missing_count")
    )
    return 0 if exit_code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
