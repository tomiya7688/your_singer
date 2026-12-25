from __future__ import annotations

import json
import os
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

from .diffsinger_device import resolve_accelerator, write_device_overlay
from .cpu_threads import apply_cpu_threads, resolve_cpu_threads
from .diffsinger_duration_input import SOURCE_LOCK
from .diffsinger_initialization import (
    collect_checkpoints,
    prepare_initialization,
    verify_dumped_config,
)
from .diffsinger_key_audit import write_key_audit
from .diffsinger_weighted_sampler import read_report
from .process_tree import classify, record_failure, run_reclaiming
from .run_report import build_run_report


# {
#   責務: [_resolve_training_paths: 同梱bundleとジョブ別出力先を検証する]
#   処理: [1: 固定ソースとruntimeの入口を照合する 2: 出力先がbundle外であることを確認する]
#   引数: [payload: trainer、config、job名、出力先を含む要求]
#   戻り値: [paths: trainer入口、config、job名、出力先]
#   エラー: [必須ファイルがない、job名が不正、出力先がbundle内の場合に失敗する]
# }
def _resolve_training_paths(payload: dict) -> tuple[Path, Path, Path, Path, str, Path]:
    trainer_root = Path(str(payload["trainer_root"])).resolve(strict=True)
    trainer_python = trainer_root / "runtime" / "python.exe"
    trainer_entry = trainer_root / "source" / "scripts" / "train.py"
    config_path = Path(str(payload["config_path"])).resolve(strict=True)
    exp_name = str(payload["exp_name"])
    output_dir = Path(str(payload["output_dir"])).resolve()

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", exp_name):
        raise ValueError("DiffSinger job名にパス区切りまたは使用できない文字があります。")
    if trainer_root in output_dir.parents or trainer_root == output_dir:
        raise ValueError("DiffSinger学習出力先は同梱bundleの外に指定してください。")
    if not trainer_entry.is_file():
        raise FileNotFoundError(f"固定DiffSingerの学習入口がありません: {trainer_entry}")
    if not trainer_python.is_file():
        raise FileNotFoundError(f"DiffSinger専用Python runtimeがありません: {trainer_python}")
    if not config_path.is_file():
        raise FileNotFoundError(f"学習configがありません: {config_path}")
    return trainer_root, trainer_python, trainer_entry, config_path, exp_name, output_dir


# { 責務: [_file_sha256: ファイル全体のSHA-256(16進小文字)を返す] }
def _file_sha256(path) -> str:
    with open(str(path), "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


# {
#   責務: [verify_config_sha256: 実configファイルのSHA-256を、計画が固定したhashと照合する]
#   引数: [config_path: 学習config, expected: 計画のSHA-256(16進)。None/空なら照合しない]
#   戻り値: [actual: 実ファイルのSHA-256(16進小文字)]
#   エラー: [ValueError: 不一致(改ざん・差し替え)]
# }
def verify_config_sha256(config_path: Path, expected) -> str:
    actual = _file_sha256(config_path)
    if expected and str(expected).lower() != actual:
        raise ValueError(f"学習configのSHA-256が計画と一致しません: 計画={expected} 実={actual}")
    return actual


# 固定DiffSingerのAcoustic設定のうち、Recipeのoverlayが設定してよい表現埋め込みキー(公式acoustic.yamlに存在するもの)。
RECIPE_OVERLAY_KEYS = (
    "use_breathiness_embed",
    "use_energy_embed",
    "use_tension_embed",
    "use_voicing_embed",
)
_OVERLAY_LINE = re.compile(r"(use_[a-z]+_embed): (true|false)")


# {
#   責務: [write_recipe_overlay: 質感Recipeの設定overlayを検証し、実configを base_config に持つoverlayとして書き出す]
#   処理: [1: overlay全体のSHA-256を計画と照合する 2: 1行ずつ公式の表現埋め込みキーと真偽値だけを許す 3: base_config へ重ねたYAMLを出力先へ書く]
#   引数: [base_config: 実configのパス, overlay_yaml: Recipeが作った「キー: 真偽値」の行, expected_sha256: 計画のSHA-256(16進), output_dir: ジョブ専用の出力先]
#   戻り値: [(path, sha256): 書き出したoverlayのパスと、その内容のSHA-256(16進小文字)]
#   エラー: [ValueError: hash不一致・未指定、未知キー、重複、書式不正、教師の特徴列が無いため true を指定した場合、空の場合]
#   補足: [表現教師の特徴列はbinarizeがまだ作らないため、true は受け付けない(空値を0にして水増ししない)]
# }
def write_recipe_overlay(base_config: Path, overlay_yaml: str, expected_sha256, output_dir: Path):
    actual = hashlib.sha256(overlay_yaml.encode("utf-8")).hexdigest()
    if not expected_sha256 or str(expected_sha256).lower() != actual:
        raise ValueError(
            f"設定overlayのSHA-256が計画と一致しません: 計画={expected_sha256} 実={actual}"
        )
    seen: set[str] = set()
    for line in overlay_yaml.splitlines():
        match = _OVERLAY_LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"設定overlayの行が不正です: {line!r}")
        key, value = match.groups()
        if key not in RECIPE_OVERLAY_KEYS:
            raise ValueError(f"未知の設定キーです: {key}")
        if key in seen:
            raise ValueError(f"設定キーが重複しています: {key}")
        if value == "true":
            raise ValueError(
                f"{key}=true には実測の教師の特徴列が必要ですが、学習入力にはまだありません。"
            )
        seen.add(key)
    if not seen:
        raise ValueError("設定overlayが空です。")
    path = output_dir / "recipe-overlay.yaml"
    if path.exists():
        raise FileExistsError(f"設定overlayが既にあります(上書きしません): {path}")
    path.write_text(
        "\n".join(
            [
                "base_config:",
                f"  - {json.dumps(str(base_config.resolve()))}",
                *overlay_yaml.splitlines(),
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path, actual


# { 責務: [_has_weight_manifest: 学習入力が区間Weight manifestを持つか(重み付き学習が必要か)を返す] }
def _has_weight_manifest(job_dir: Path) -> bool:
    dataset = job_dir / "dataset.json"
    if not dataset.is_file():
        return False
    try:
        return (
            json.loads(dataset.read_text(encoding="utf-8-sig")).get("weight_manifest_file")
            is not None
        )
    except (OSError, ValueError):
        return False


# {
#   責務: [_build_training_environment: Pythonと音声処理の一時領域をジョブ内へ固定する]
#   処理: [1: ジョブ別runtime-stateを作る 2: 各ライブラリのcache環境変数を返す]
#   引数: [output_dir: ジョブ専用のtrainer出力先]
#   戻り値: [environment: subprocessへ渡す環境変数]
# }
def _build_training_environment(output_dir: Path) -> dict[str, str]:
    runtime_state = output_dir / "runtime-state"
    environment = os.environ.copy()
    state_directories = {
        "TEMP": runtime_state / "temp",
        "TMP": runtime_state / "temp",
        "HOME": runtime_state / "home",
        "USERPROFILE": runtime_state / "home",
        "APPDATA": runtime_state / "app-data",
        "LOCALAPPDATA": runtime_state / "local-app-data",
        "MPLCONFIGDIR": runtime_state / "matplotlib",
        "NUMBA_CACHE_DIR": runtime_state / "numba",
        "TORCH_HOME": runtime_state / "torch",
        "PYTHONPYCACHEPREFIX": runtime_state / "bytecode",
    }
    # 各キャッシュを配布bundleから分離し、書込権限のあるジョブ領域に置く。
    for variable, directory in state_directories.items():
        directory.mkdir(parents=True, exist_ok=True)
        environment[variable] = str(directory)
    environment["WANDB_MODE"] = "disabled"
    return environment


# {
#   責務: [train_diffsinger: 固定DiffSinger acoustic Trainerを専用runtimeで実行する]
#   処理: [1: bundleと出力先を検証する 2: 公式Trainerを実行しログを追記する]
#   引数: [payload: trainer、runtime、config、job名、出力先を含む要求]
#   戻り値: [result: 終了コード、ログ、実行設定]
#   エラー: [bundleが不正、Trainer起動失敗、または非0終了時に失敗する]
# }
def train_diffsinger(payload: dict) -> dict:
    trainer_root, trainer_python, trainer_entry, config_path, exp_name, output_dir = (
        _resolve_training_paths(payload)
    )
    payload = dict(
        payload,
        _config_sha256=verify_config_sha256(config_path, payload.get("expected_config_sha256")),
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    overlay_sha256 = None
    # Recipeの設定overlayがあれば、実configを base_config に持つ overlay を作り、それを学習の入口にする。
    if payload.get("config_overlay_yaml") is not None:
        config_path, overlay_sha256 = write_recipe_overlay(
            config_path,
            str(payload["config_overlay_yaml"]),
            payload.get("expected_config_overlay_sha256"),
            output_dir,
        )
    try:
        result = _run_training(
            payload, trainer_root, trainer_python, trainer_entry, config_path, exp_name, output_dir
        )
    except BaseException as error:
        # 取消・タイムアウト・異常終了を区別して診断用に残す。成功として公開しない。
        record_failure(output_dir, classify(error), str(error))
        raise
    # 使った設定overlayのSHA-256を結果に残す(overlayが無ければ null)。C#側で計画と照合する。
    result["config_overlay_sha256"] = overlay_sha256
    return result


# { 責務: [_run_training: 検証済みのパスで学習を実行し、成果物と実行記録を返す(失敗は呼び出し側が記録する)] }
def _run_training(
    payload, trainer_root, trainer_python, trainer_entry, config_path, exp_name, output_dir
) -> dict:
    # 学習モード(fine_tune / from_scratch)が指定されたときは、初期化方式を固定するoverlayのconfigで起動する。
    plan = prepare_initialization(payload, config_path, output_dir, exp_name)
    environment = _build_training_environment(output_dir)
    # 利用者指定のCPUコア数を解決し、子プロセスのスレッド数へ反映する(未指定は全コア)。
    environment = apply_cpu_threads(environment, resolve_cpu_threads(payload.get("cpu_threads")))
    # 公式の設定は base_config を作業ディレクトリ基準の相対パス(configs/base.yaml)で辿る。作業ディレクトリは
    # 出力先(同梱bundleを汚さないため)なので、固定ソースの configs をそこへ複製して辿れるようにする。
    configs = trainer_root / "source" / "configs"
    if configs.is_dir():
        shutil.copytree(configs, output_dir / "configs", dirs_exist_ok=True)
    # 公式の音素辞書も作業ディレクトリ基準(dictionaries/)で探すため、同じ要領で複製する。
    dictionaries = trainer_root / "source" / "dictionaries"
    if dictionaries.is_dir():
        shutil.copytree(dictionaries, output_dir / "dictionaries", dirs_exist_ok=True)
    # 重み付きサンプラーの使用記録は出力先へ書く(音響とDurationの学習で出力先が異なるため、入口へ明示する)。
    environment["YOURSINGER_WEIGHT_REPORT"] = str(output_dir / "weight_sampling.json")
    # GPUがあればGPU、無ければCPUで学習する。要求(payloadのaccelerator)が無ければ auto。
    # 精度とデバイスは選んだ方に合わせて overlay で固定する(公式の既定の16-mixedはCPUで使えないため)。
    accelerator = resolve_accelerator(
        str(payload.get("accelerator") or "auto"), trainer_python, environment
    )
    device_overlay = write_device_overlay(
        plan.overlay_path if plan else config_path, accelerator, output_dir
    )
    train_arguments = [
        "--config",
        str(device_overlay),
        "--exp_name",
        exp_name,
        "--reset",
    ]
    # 重みmanifestを持つ学習入力(job直下のdataset.json)では、重み付きサンプラーへ差し替える入口で起動する。
    job_dir = output_dir.parent
    weighted = _has_weight_manifest(job_dir)
    if weighted:
        command = [
            str(trainer_python),
            str(Path(__file__).with_name("diffsinger_train_entry.py")),
            str(trainer_root),
            str(job_dir),
            str(int(payload.get("seed") or 0)),
            "--",
            *train_arguments,
        ]
    else:
        command = [str(trainer_python), str(trainer_entry), *train_arguments]

    log_path = output_dir / "trainer.log"
    # 同じjobを再実行しても以前のログを上書きしない。
    with log_path.open("a", encoding="utf-8") as log_file:
        completed = run_reclaiming(
            command,
            timeout=payload.get("stage_timeout_seconds"),
            cwd=output_dir,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=environment,
        )

    if completed.returncode != 0:
        raise RuntimeError(
            f"DiffSinger trainerが終了コード{completed.returncode}で失敗しました。 log={log_path}"
        )

    result = {
        "exit_code": completed.returncode,
        "accelerator": accelerator,
        "log_path": str(log_path),
        "trainer_root": str(trainer_root),
        "config_path": str(config_path),
        "config_sha256": payload.get("_config_sha256"),
        "exp_name": exp_name,
    }
    # 重み付きサンプラーが学習中に実際に使われたことを要求する(使われなければ失敗)。
    weight_sampling = read_report(output_dir / "weight_sampling.json") if weighted else None
    if weight_sampling is not None:
        result["weight_sampling"] = weight_sampling
    if plan is not None:
        # Trainerが実際に使った設定と、出力されたcheckpointを計画と照合して記録する。
        observed_mode = verify_dumped_config(plan, output_dir, exp_name)
        checkpoints = collect_checkpoints(output_dir, exp_name)
        if plan.mode == "fine_tune" and plan.checkpoint_path is not None and checkpoints:
            # 欠けた鍵は無言で既定値のまま残るため、記録と警告だけ行う(学習は止めない)。
            audit = write_key_audit(
                trainer_python, plan.checkpoint_path, checkpoints[-1], output_dir, environment
            )
            result["key_audit"] = audit["status"]
            if audit["missing_count"]:
                result["warnings"] = [
                    f"fine_tune の初期重みに欠けた鍵が{audit['missing_count']}件あります(key_audit.json)"
                ]
        result["run_report"] = build_run_report(
            str(payload.get("job_id", exp_name)),
            plan.mode,
            payload.get("seed"),
            completed.returncode,
            output_dir,
            [("checkpoint", path) for path in checkpoints],
            plan.staged,
            "staged_before_launch",
            weight_sampling,
            observed_mode=observed_mode,
            # 資源revisionとして、使った固定ソースのlockのsha256を残す(D-34)。
            resource_lock=SOURCE_LOCK,
        )
    return result
