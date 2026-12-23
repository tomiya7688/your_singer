from __future__ import annotations

import csv
import math
import re
from pathlib import Path

from .diffsinger_initialization import _yaml_text
from .diffsinger_weighted_sampler import read_item_names
from .process_tree import classify, record_failure, run_reclaiming

ENTRY_NAME = "diffsinger_binarize_entry.py"
CONFIG_NAME = "acoustic-training.yaml"
# 検証用に取り分ける割合と上限。少数素材でも学習用を1件以上残す。
VALID_FRACTION = 0.1
MAX_VALID = 5


VOCODER_RELATIVE = Path("models") / "vocoder" / "nsf_hifigan" / "model.ckpt"
VOCODER_CONFIG_RELATIVE = Path("models") / "vocoder" / "nsf_hifigan" / "config.json"


# {
#   責務: [vocoder_lines: bundle の models/vocoder/nsf_hifigan に model.ckpt と config.json の両方があれば、ckpt の絶対パスを vocoder_ckpt として指定する設定行を返す]
#   引数: [trainer_root: 固定版trainerの配置先]
#   戻り値: [両方あれば vocoder_ckpt 行1つの一覧、どちらも無ければ空の一覧]
#   エラー: [片方だけ有るとき FileNotFoundError(欠けたファイル名を含める)]
#   補足: [
#     公式の vocoder(load_model)は model.ckpt の隣の config.json を必ず読むため、両方を配置の定義とする。
#     どちらも無い時は従来どおり空を返し学習の前提確認で理由付きに停止する。片方だけは半端な配置で、
#     そのまま進むと公式側で別の場所のFileNotFoundErrorになるため、ここで欠けた名前を示して例外にする。
#   ]
# }
def vocoder_lines(trainer_root: Path) -> list[str]:
    checkpoint = trainer_root / VOCODER_RELATIVE
    config = trainer_root / VOCODER_CONFIG_RELATIVE
    has_checkpoint, has_config = checkpoint.is_file(), config.is_file()
    if has_checkpoint and has_config:
        return [f"vocoder_ckpt: {_yaml_text(str(checkpoint))}"]
    if has_checkpoint or has_config:
        missing = config if has_checkpoint else checkpoint
        raise FileNotFoundError(
            f"vocoder の配置が不完全です。{missing.name} がありません: {missing}"
        )
    return []


# {
#   責務: [read_clip_names: transcriptions.csv をCSVとして読み、クリップ名の一覧を返す]
#   エラー: [name列が無い、名前が空、または重複しているとき ValueError(検証分割と件数照合を狂わせない)]
# }
def read_clip_names(csv_path: Path) -> list[str]:
    with csv_path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or "name" not in reader.fieldnames:
            raise ValueError("transcriptions.csv に name 列がありません。")
        names = [row["name"] for row in reader]
    if not names or any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError("transcriptions.csv のクリップ名が空または重複しています。")
    return names


# {
#   責務: [choose_test_prefixes: 検証用に取り分ける区間名を、名前の順で決定的に選ぶ]
#   引数: [names: 音響学習入力のクリップ名]
#   戻り値: [prefixes: 検証用の名前。1件以下の入力では空(学習用を残す)]
#   補足: [公式の test_prefixes と同じく名前で指定する。学習用が必ず1件以上残る]
# }
def choose_test_prefixes(names: list[str]) -> list[str]:
    ordered = sorted(names)
    if len(ordered) < 2:
        return []
    count = min(MAX_VALID, max(1, math.floor(len(ordered) * VALID_FRACTION)), len(ordered) - 1)
    step = len(ordered) / count
    return [ordered[int(index * step)] for index in range(count)]


# {
#   責務: [verify_binarized_names: 公式binarizationが取り込んだ学習itemの名前が、入力のクリップ名から検証用を除いた集合と一致することを確認する]
#   引数: [
#     names: 記録された学習itemの名前(item番号順),
#     clip_names: 音響学習入力のクリップ名,
#     prefixes: 検証用に取り分けた名前
#   ]
#   処理: [1: 記録に重複が無いことを確認する 2: 期待集合(clip_names - prefixes)と記録の集合が一致することを確認する]
#   エラー: [件数だけ一致して名前が違う・重複・欠落・余分があれば RuntimeError(公式が黙って落としたitemへの重みを無視しない)]
#   補足: [件数の照合だけでは、落ちたitemと余分なitemが相殺されるため、名前で照合する]
# }
def verify_binarized_names(names: list[str], clip_names: list[str], prefixes: list[str]) -> None:
    recorded = set(names)
    expected = set(clip_names) - set(prefixes)
    if len(recorded) != len(names) or recorded != expected:
        missing = len(expected - recorded)
        extra = len(recorded - expected)
        raise RuntimeError(
            "記録された学習itemの名前が、入力から検証用を除いた区間と一致しません"
            f"(欠落{missing}件・余分{extra}件・重複{len(names) - len(recorded)}件)。"
        )


# {
#   責務: [write_training_config: 音響学習入力から、公式のbinarizationと学習が読む設定(overlay)を作る]
#   処理: [固定ソースの configs/acoustic.yaml を base_config に取り、辞書・データセット・検証分割・binary_data_dirだけを指定する]
#   戻り値: [config_path, binary_dir, test_prefixes]
#   エラー: [設定が既にある(上書きしない)、入力のCSV/辞書が無いときに失敗する]
# }
def write_training_config(
    job_dir: Path, source: Path, speaker_id: str
) -> tuple[Path, Path, list[str]]:
    acoustic = job_dir / "acoustic-input"
    csv_path, dictionary = acoustic / "transcriptions.csv", acoustic / "dictionary-ja.txt"
    if not csv_path.is_file() or not dictionary.is_file():
        raise FileNotFoundError("音響学習入力(transcriptions.csv・dictionary-ja.txt)がありません。")
    names = read_clip_names(csv_path)
    prefixes = choose_test_prefixes(names)
    binary_dir = job_dir / "binary"
    config = job_dir / CONFIG_NAME
    if config.exists():
        raise FileExistsError(f"学習設定が既にあります(上書きしません): {config}")
    lines = [
        "base_config:",
        f"  - {_yaml_text(str(source / 'configs' / 'acoustic.yaml'))}",
        "dictionaries:",
        f"  ja: {_yaml_text(str(dictionary))}",
        "datasets:",
        f"  - raw_data_dir: {_yaml_text(str(acoustic))}",
        f"    speaker: {_yaml_text(speaker_id)}",
        "    spk_id: 0",
        "    language: ja",
        "    test_prefixes:" if prefixes else "    test_prefixes: []",
        *[f"      - {_yaml_text(name)}" for name in prefixes],
        f"binary_data_dir: {_yaml_text(str(binary_dir))}",
        # 呼吸・声質・テンション埋め込みは使わない設定のため、外部のVocal Removerモデル(vr)を要求しない方式にする。
        "hnsep: world",
        *vocoder_lines(source.parent),
        # 重みmanifestは元のクリップ1件ごとに持つため、増幅した別名のitemを作らない。
        "augmentation_args:",
        "  random_pitch_shifting:",
        "    enabled: false",
        "  fixed_pitch_shifting:",
        "    enabled: false",
        "  random_time_stretching:",
        "    enabled: false",
        "",
    ]
    config.write_text("\n".join(lines), encoding="utf-8")
    return config, binary_dir, prefixes


# {
#   責務: [binarize_diffsinger: 学習設定を作り、公式binarizationを子孫ごと回収できる形で実行して、item名の記録を確認する]
#   引数: [payload: trainer_root, project_root, job_id, speaker_id, stage_timeout_seconds(省略可)]
#   戻り値: [summary: config_path, binary_data_dir, test_prefixes, item_count]
#   エラー: [bundle欠落、非0終了、タイムアウト、item名の記録欠落/名前の不一致で失敗し、run_failure.jsonに種別を残す]
#   補足: [実GPU/実モデルでの公式binarization実行は未検証。vocoderなどの外部モデルの取得は含まない]
# }
def binarize_diffsinger(payload: dict) -> dict:
    job_id = str(payload["job_id"])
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
    config, binary_dir, prefixes = write_training_config(
        job_dir, source, str(payload["speaker_id"])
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
            raise RuntimeError(
                f"DiffSingerのbinarizationが終了コード{completed.returncode}で失敗しました。"
            )
        names = read_item_names(binary_dir)
        verify_binarized_names(
            names,
            read_clip_names(job_dir / "acoustic-input" / "transcriptions.csv"),
            prefixes,
        )
    except BaseException as error:
        record_failure(job_dir, classify(error), str(error))
        raise
    return dict(
        config_path=str(config),
        binary_data_dir=str(binary_dir),
        test_prefixes=prefixes,
        item_count=len(names),
    )
