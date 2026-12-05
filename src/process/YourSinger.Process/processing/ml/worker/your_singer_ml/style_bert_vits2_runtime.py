from __future__ import annotations

import os
from pathlib import Path


# {
#   責務: [isolated_environment: 専用Pythonを起動する環境変数を、作業先に閉じて作る]
#   処理: [1: 親環境のPython指定を外す 2: 一時・キャッシュ・ホームを作業先へ向ける 3: 追加取得を禁止する 4: 同梱モデルの参照先を固定する]
#   引数: [output: ジョブ専用の作業先, trainer: 同梱公式ソース, python: 専用Python]
#   戻り値: [environment: 子プロセスへ渡す環境変数]
#   副作用: [作業先にキャッシュ用のディレクトリを作る]
# }
def isolated_environment(output: Path, trainer: Path, python: Path) -> dict[str, str]:
    environment = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "OPEN_JTALK_DICT_DIR"):
        environment.pop(name, None)
    directories = {
        "TEMP": "temp",
        "TMP": "temp",
        "HOME": "home",
        "USERPROFILE": "home",
        "APPDATA": "app-data",
        "LOCALAPPDATA": "local-app-data",
        "HF_HOME": "cache/huggingface",
        "TORCH_HOME": "cache/torch",
        "XDG_CACHE_HOME": "cache",
        "NUMBA_CACHE_DIR": "cache/numba",
        "MPLCONFIGDIR": "cache/matplotlib",
        "PYTHONPYCACHEPREFIX": "cache/bytecode",
    }
    for name, relative in directories.items():
        directory = output / relative
        directory.mkdir(parents=True, exist_ok=True)
        environment[name] = str(directory)
    # 実行中に不足資源をダウンロードせず、配布資源の欠落として失敗させる。
    environment.update(
        PYTHONUTF8="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    environment["PYTHONPATH"] = str(trainer)
    # 取得済みモデルだけを共有し、音声由来の特徴と一時ファイルは作業先へ保存する。
    environment["HF_HUB_CACHE"] = str(trainer / "model-cache" / "huggingface" / "hub")
    environment["HUGGINGFACE_HUB_CACHE"] = environment["HF_HUB_CACHE"]
    environment["PYANNOTE_CACHE"] = str(trainer / "model-cache" / "torch" / "pyannote")
    for name in ("MASTER_ADDR", "MASTER_PORT", "WORLD_SIZE", "LOCAL_RANK", "RANK"):
        environment.pop(name, None)
    environment["PATH"] = os.pathsep.join(
        (str(python.parent), str(python.parent / "Scripts"), environment.get("PATH", ""))
    )
    return environment
