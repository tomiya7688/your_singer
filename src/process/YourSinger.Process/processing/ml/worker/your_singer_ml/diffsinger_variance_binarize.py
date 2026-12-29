from __future__ import annotations

import json
import re
from pathlib import Path

from .diffsinger_binarize import ENTRY_NAME, choose_test_prefixes, read_clip_names
from .diffsinger_initialization import _yaml_text
from .diffsinger_variance_input import VALID_STAGES
from .diffsinger_weighted_sampler import read_item_names
from .process_tree import classify, record_failure, run_reclaiming


# {
#   責務: [write_variance_config: PitchまたはVariance学習用のbinarization設定を作成する]
#   引数: [job_dir: ジョブ領域, source: 公式ソース, speaker_id: 話者ID, stage: pitch|variance, options: 予測フラグ]
#   戻り値: [(config_path, binary_dir, prefixes)]
#   エラー: [Energy+Breathiness+Voicingの無条件同時ONや設定既存・入力欠損は例外にする]
# }
def write_variance_config(
    job_dir: Path,
    source: Path,
    speaker_id: str,
    stage: str,
    options: dict | None = None,
) -> tuple[Path, Path, list[str]]:
    if stage not in VALID_STAGES:
        raise ValueError(f"未対応の学習stageです: {stage}")
    opts = options or {}
    predict_energy = bool(opts.get("predict_energy", False))
    predict_breathiness = bool(opts.get("predict_breathiness", stage == "variance"))
    predict_voicing = bool(opts.get("predict_voicing", False))
    predict_tension = bool(opts.get("predict_tension", False))
    if predict_energy and predict_breathiness and predict_voicing:
        raise ValueError("Energy・Breathiness・Voicingの同時有効化は禁止されています。")

    input_dir = job_dir / f"{stage}-input"
    csv_path, dictionary = input_dir / "transcriptions.csv", input_dir / "dictionary-ja.txt"
    if not csv_path.is_file() or not dictionary.is_file():
        raise FileNotFoundError(f"{stage}入力(transcriptions.csv・dictionary-ja.txt)がありません。")
    prefixes = choose_test_prefixes(read_clip_names(csv_path))
    binary_dir = job_dir / f"binary-{stage}"
    config = job_dir / f"{stage}-training.yaml"
    if config.exists():
        raise FileExistsError(f"{stage}学習設定が既にあります(上書きしません): {config}")

    predict_pitch = stage == "pitch"
    lines = [
        "base_config:",
        f"  - {_yaml_text(str(source / 'configs' / 'variance.yaml'))}",
        "dictionaries:",
        f"  ja: {_yaml_text(str(dictionary))}",
        "datasets:",
        f"  - raw_data_dir: {_yaml_text(str(input_dir))}",
        f"    speaker: {_yaml_text(speaker_id)}",
        "    spk_id: 0",
        "    language: ja",
        "    test_prefixes:" if prefixes else "    test_prefixes: []",
        *[f"      - {_yaml_text(name)}" for name in prefixes],
        f"binary_data_dir: {_yaml_text(str(binary_dir))}",
        # Durationとは分離して学習する。
        "predict_dur: false",
        f"predict_pitch: {'true' if predict_pitch else 'false'}",
        f"predict_energy: {'true' if predict_energy else 'false'}",
        f"predict_breathiness: {'true' if predict_breathiness else 'false'}",
        f"predict_voicing: {'true' if predict_voicing else 'false'}",
        f"predict_tension: {'true' if predict_tension else 'false'}",
        "hnsep: world",
        "",
    ]
    config.write_text("\n".join(lines), encoding="utf-8")
    return config, binary_dir, prefixes


# {
#   責務: [binarize_diffsinger_variance: Pitch/Variance入力の設定を作り公式binarizationを実行する]
#   引数: [payload: trainer_root, project_root, job_id, speaker_id, stage, options(省略可)]
#   戻り値: [summary: config_path, binary_data_dir, test_prefixes, item_count]
# }
def binarize_diffsinger_variance(payload: dict) -> dict:
    job_id = str(payload["job_id"])
    stage = str(payload.get("stage") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job_id):
        raise ValueError("歌唱jobの識別子が不正です。")
    trainer_root = Path(str(payload["trainer_root"])).resolve(strict=True)
    python = trainer_root / "runtime" / "python.exe"
    source = trainer_root / "source"
    if not python.is_file() or not (source / "scripts" / "binarize.py").is_file():
        raise FileNotFoundError("DiffSingerのbundle(runtime・binarize入口)がありません。")
    job_dir = (
        Path(str(payload["project_root"])).resolve(strict=True) / "training/diffsinger" / job_id
    ).resolve(strict=True)
    config, binary_dir, prefixes = write_variance_config(
        job_dir, source, str(payload["speaker_id"]), stage, payload.get("options")
    )
    try:
        completed = run_reclaiming(
            [
                str(python),
                str(Path(__file__).with_name(ENTRY_NAME)),
                str(trainer_root),
                "--config",
                str(config),
            ],
            timeout=payload.get("stage_timeout_seconds"),
            cwd=str(source),
        )
        if completed.returncode != 0:
            kind = classify(completed.returncode, completed.stdout or "")
            record_failure(
                job_dir,
                f"{stage}-binarize",
                kind,
                completed.stdout or "",
                exit_code=completed.returncode,
            )
            raise RuntimeError(f"DiffSinger {stage} binarization失敗(code={completed.returncode})")
    except TimeoutError:
        record_failure(job_dir, f"{stage}-binarize", "timeout", "")
        raise
    items_path = binary_dir / "train_items.json"
    if not items_path.is_file():
        raise FileNotFoundError(f"{stage} train_items.jsonがありません: {items_path}")
    names = read_item_names(json.loads(items_path.read_text(encoding="utf-8")))
    return dict(
        config_path=str(config),
        binary_data_dir=str(binary_dir),
        test_prefixes=prefixes,
        item_count=len(names),
    )
