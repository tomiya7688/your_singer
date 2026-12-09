from __future__ import annotations

import json
import subprocess
from pathlib import Path

# 学習デバイスの選択。GPUがあればGPUを使い、無ければCPUで動かす。
ACCELERATOR_GPU = "gpu"
ACCELERATOR_CPU = "cpu"
ACCELERATOR_AUTO = "auto"
PROBE_TIMEOUT_SECONDS = 60


# {
#   責務: [resolve_accelerator: 要求された学習デバイス(auto・gpu・cpu)を、実際に使う gpu か cpu に決める]
#   処理: [1: 要求が cpu ならそのまま cpu 2: auto・gpu は trainer の Python で CUDA の有無を確かめる 3: gpu を要求したのに無ければ失敗させる]
#   引数: [requested: 要求された値, trainer_python: 公式 trainer と同じ環境の Python, environment: 子プロセスの環境変数]
#   戻り値: [gpu または cpu]
#   エラー: [gpu を要求したのに CUDA が使えない時は RuntimeError。auto の確認に失敗した時は cpu として扱う]
#   補足: [auto の確認は torch を読み込むため、公式 trainer と同じ Python で行う]
# }
def resolve_accelerator(requested: str, trainer_python: Path, environment: dict[str, str]) -> str:
    value = (requested or ACCELERATOR_AUTO).strip().lower()
    if value not in (ACCELERATOR_AUTO, ACCELERATOR_GPU, ACCELERATOR_CPU):
        raise ValueError(f"未対応の学習デバイスです: {requested}")
    if value == ACCELERATOR_CPU:
        return ACCELERATOR_CPU
    available = _cuda_available(trainer_python, environment)
    if value == ACCELERATOR_GPU and not available:
        raise RuntimeError("GPUが指定されましたが、CUDAを使える環境がありません。")
    return ACCELERATOR_GPU if available else ACCELERATOR_CPU


# {
#   責務: [_cuda_available: trainer の Python で torch.cuda が使えるかを確かめる]
#   処理: [1: 短い子プロセスで torch.cuda.is_available() を呼ぶ 2: 結果が True の時だけ True]
#   引数: [trainer_python: 公式 trainer の Python, environment: 子プロセスの環境変数]
#   戻り値: [CUDA が使えれば True]
#   エラー: [torch の読込失敗・時間切れは False として扱う(CPU で続ける)]
# }
def _cuda_available(trainer_python: Path, environment: dict[str, str]) -> bool:
    try:
        completed = subprocess.run(
            [
                str(trainer_python),
                "-c",
                "import torch,sys;sys.stdout.write('1' if torch.cuda.is_available() else '0')",
            ],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
            env=environment,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and completed.stdout.strip() == "1"


# {
#   責務: [write_device_overlay: 選んだデバイスの pl_trainer 設定を、元の学習設定へ重ねる overlay を作る]
#   処理: [1: cpu は 32-bit・accelerator cpu、gpu は 16-mixed・accelerator gpu を設定する 2: 元の config を base_config として参照する overlay をJSONで書く]
#   引数: [config_path: 元の学習設定, accelerator: gpu または cpu, output_dir: 書き出し先]
#   戻り値: [作成した overlay のパス]
#   エラー: [未対応の accelerator は ValueError]
#   補足: [base_config は絶対パスで参照し、作業ディレクトリに依存しない]
# }
def write_device_overlay(config_path: Path, accelerator: str, output_dir: Path) -> Path:
    if accelerator == ACCELERATOR_GPU:
        trainer = {
            "pl_trainer_accelerator": "gpu",
            "pl_trainer_devices": "auto",
            "pl_trainer_precision": "16-mixed",
        }
    elif accelerator == ACCELERATOR_CPU:
        trainer = {
            "pl_trainer_accelerator": "cpu",
            "pl_trainer_devices": 1,
            "pl_trainer_precision": "32-true",
        }
    else:
        raise ValueError(f"未対応の学習デバイスです: {accelerator}")
    overlay = output_dir / f"device-{accelerator}.yaml"
    # JSONはYAMLの部分集合なので、公式の読込(YAML)でそのまま読める。PyYAMLへの依存を増やさない。
    overlay.write_text(
        json.dumps(
            {"base_config": [str(config_path.resolve())], **trainer}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )
    return overlay
