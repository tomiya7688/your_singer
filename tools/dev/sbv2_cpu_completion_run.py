"""Style-Bert-VITS2のCPU学習を公開データの小規模subsetで完走させ、チェックポイントの推論まで確認する開発用スクリプト。

利用者向けの配布物には含めない。入力・出力は artifacts/ 配下(Git無視)にだけ置く。
学習の工程は既存のワーカー(style_bert_vits2_entry.py)の許可工程をそのまま使い、
公式の学習コードを改変せず、学習量(epochs)だけをこのスクリプトで指定する。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
ENTRY = (
    REPOSITORY
    / "src/process/YourSinger.Process/processing/ml/worker/your_singer_ml/style_bert_vits2_entry.py"
)
SPEAKER = "cv_ja_subset"
_KANA_OR_KANJI_OR_LATIN = re.compile(r"[ぁ-んァ-ヶー一-龠A-Za-z]")


# {
#   責務: [select_indices: 文字数で絞った発話から、シード固定で再現できる部分集合の添字を選ぶ]
#   処理: [1: 文字数が範囲外・文字を含まない発話を除く 2: 残りの添字をシード付き乱数で選び、昇順で返す]
#   引数: [texts: 書き起こし文の一覧, count: 選ぶ件数, seed: 乱数シード]
#   戻り値: [選ばれた添字の昇順リスト(件数不足なら有る分だけ)]
#   補足: [同じ入力・シードなら常に同じ結果になる。学習の再現性のため]
# }
def select_indices(texts: list[str], count: int, seed: int) -> list[int]:
    candidates = [
        index
        for index, text in enumerate(texts)
        if 8 <= len(text) <= 30 and _KANA_OR_KANJI_OR_LATIN.search(text)
    ]
    chosen = random.Random(seed).sample(candidates, min(count, len(candidates)))
    return sorted(chosen)


# {
#   責務: [esd_line: 公式前処理が読むesd.listの1行(音声名|話者|言語|文)を作る]
#   引数: [name: 音声ファイル名, speaker: 話者名, text: 書き起こし文]
#   戻り値: [1行の文字列]
#   エラー: [文に区切り文字や改行が含まれると、行が壊れるため ValueError にする]
# }
def esd_line(name: str, speaker: str, text: str) -> str:
    if "|" in text or "\n" in text or "\r" in text:
        raise ValueError(f"esd.listの区切り文字・改行を含む文は使えません: {name}")
    return f"{name}|{speaker}|JP|{text}"


# {
#   責務: [with_epochs: 公式設定のtrain.epochsだけを指定値へ置き換える]
#   引数: [config: 初期化後のdata/config.jsonの内容, epochs: 学習エポック数]
#   戻り値: [更新後の設定(引数を直接変更する)]
#   補足: [学習の全体ステップ数は (件数 ÷ batch_size) × epochs で決まる。他の設定は触らない]
# }
def with_epochs(config: dict, epochs: int) -> dict:
    if epochs < 1:
        raise ValueError("epochsは1以上を指定してください。")
    config["train"]["epochs"] = epochs
    return config


# {
#   責務: [stage_arguments: ワーカーの許可工程ごとの引数(公式CLIと同じ並び)を作る]
#   引数: [data: 学習データのディレクトリ, assets_parent: model_assetsの親]
#   戻り値: [工程名から引数列への対応]
# }
def stage_arguments(data: Path, assets_parent: Path) -> dict[str, list[str]]:
    return {
        "resample.py": [
            "-i",
            str(data / "raw"),
            "-o",
            str(data / "wavs"),
            "--sr",
            "44100",
            "--num_processes",
            "1",
        ],  # fmt: skip
        "preprocess_text.py": [
            "--config-path",
            str(data / "config.json"),
            "--transcription-path",
            str(data / "esd.list"),
            "--train-path",
            str(data / "train.list"),
            "--val-path",
            str(data / "val.list"),
            "--val-per-lang",
            "0",
            "--yomi_error",
            "raise",
            "--correct_path",
        ],  # fmt: skip
        "bert_gen.py": ["--config", str(data / "config.json")],
        "style_gen.py": ["--config", str(data / "config.json"), "--num_processes", "1"],
        "train_ms.py": [
            "--config",
            str(data / "config.json"),
            "--model",
            str(data),
            "--assets_root",
            str(assets_parent),
        ],  # fmt: skip
    }


# {
#   責務: [prepare_dataset: 公開データの発話を選び、44.1kHz・モノラルのwavとesd.listを作る]
#   処理: [1: parquetから音声と文を読む 2: select_indicesで部分集合を選ぶ 3: ffmpegで各音声を変換する 4: esd.listと対応表を書く]
#   引数: [parquet: 入力parquet, data: 出力先(raw/とesd.listを作る), count: 件数, seed: 乱数シード]
#   戻り値: [発話ごとの記録(元の添字・ファイル名・文・音声のsha256)]
#   エラー: [ffmpegの変換失敗・件数が0の場合に例外にする]
# }
def prepare_dataset(parquet: Path, data: Path, count: int, seed: int) -> list[dict]:
    import pyarrow.parquet as pq

    table = pq.read_table(parquet, columns=["audio", "transcription"]).to_pylist()
    texts = [row["transcription"] for row in table]
    chosen = select_indices(texts, count, seed)
    if not chosen:
        raise ValueError("条件に合う発話がありません。")
    raw = data / "raw"
    raw.mkdir(parents=True)
    records, lines = [], []
    for position, index in enumerate(chosen):
        name = f"utt{position:03d}.wav"
        source = table[index]["audio"]["bytes"]
        converted = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", "44100",
             "-sample_fmt", "s16", "-y", str(raw / name)],
            input=source, check=False, capture_output=True,
        )  # fmt: skip
        if converted.returncode != 0:
            raise RuntimeError(f"ffmpegの変換に失敗しました: index={index}")
        lines.append(esd_line(name, SPEAKER, texts[index]))
        records.append(
            dict(
                index=index,
                file=name,
                text=texts[index],
                source_sha256=hashlib.sha256(source).hexdigest(),
                wav_sha256=hashlib.sha256((raw / name).read_bytes()).hexdigest(),
            )
        )
    (data / "esd.list").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return records


# {
#   責務: [run_stage: ワーカーの許可工程を専用Pythonで1つ起動し、終了コードを確認する]
#   引数: [python: 実行するPython, output: 学習出力先(カレントディレクトリになる), stage: 工程名, arguments: 工程の引数, environment: 環境変数]
#   エラー: [終了コードが0以外なら RuntimeError にする(失敗を黙って続行しない)]
# }
def run_stage(
    python: Path,
    trainer: Path,
    output: Path,
    stage: str,
    arguments: list[str],
    environment: dict[str, str],
) -> float:
    started = time.monotonic()
    command = [str(python), str(ENTRY), str(trainer), str(output), stage, *arguments]
    log = output / "logs" / f"{Path(stage).stem}.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("w", encoding="utf-8") as handle:
        completed = subprocess.run(
            command,
            cwd=output,
            env=environment,
            stdout=handle,
            stderr=subprocess.STDOUT,
            check=False,
        )
    elapsed = time.monotonic() - started
    if completed.returncode != 0:
        raise RuntimeError(
            f"工程 {stage} が失敗しました (終了コード {completed.returncode}): {log}"
        )
    return elapsed


# {
#   責務: [worker_environment: ワーカーと同じく、キャッシュ・一時領域・オフライン指定を出力先に閉じた環境変数を作る]
#   引数: [output: 学習出力先, trainer: 公式ソース(PYTHONPATHに入れる)]
#   戻り値: [環境変数の辞書]
# }
def worker_environment(output: Path, trainer: Path) -> dict[str, str]:
    environment = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "OPEN_JTALK_DICT_DIR"):
        environment.pop(name, None)
    relative = {
        "TEMP": "temp", "TMP": "temp", "HOME": "home", "XDG_CACHE_HOME": "cache",
        "HF_HOME": "cache/huggingface", "TORCH_HOME": "cache/torch",
        "NUMBA_CACHE_DIR": "cache/numba", "MPLCONFIGDIR": "cache/matplotlib",
    }  # fmt: skip
    for name, path in relative.items():
        directory = output / path
        directory.mkdir(parents=True, exist_ok=True)
        environment[name] = str(directory)
    # 日本語辞書ワーカーは別プロセスのため、公式ソースをPYTHONPATHで見つけられるようにする。
    environment.update(
        PYTHONUTF8="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONPATH=str(trainer)
    )
    # 取得済みの事前取得モデルだけを、同梱のmodel-cacheから読む(音声由来の特徴は出力先へ保存する)。
    hub_cache = trainer / "model-cache" / "huggingface" / "hub"
    environment["HF_HUB_CACHE"] = environment["HUGGINGFACE_HUB_CACHE"] = str(hub_cache)
    environment["PYANNOTE_CACHE"] = str(trainer / "model-cache" / "torch" / "pyannote")
    return environment


# {
#   責務: [train: 初期化→前処理→BERT→スタイル→学習の工程を順に実行し、工程ごとの経過秒を返す]
#   処理: [1: request.jsonを作り初期化する 2: 学習エポックを指定値にする 3: 前処理工程を順に起動する 4: 学習工程を起動する]
#   引数: [python: 専用Python, trainer: 公式ソース, job: ワーカーの出力先(data/にwavとesd.listが既にある), mode: fine_tuneかfrom_scratch, model_name: モデル名, epochs: エポック数]
#   戻り値: [工程名から経過秒への対応]
#   エラー: [いずれかの工程が失敗すると RuntimeError にする]
# }
def train(
    python: Path, trainer: Path, job: Path, mode: str, model_name: str, epochs: int
) -> dict[str, float]:
    (job / "request.json").write_text(
        json.dumps(
            dict(
                model_name=model_name,
                source_job={"job_id": "cv-subset"},
                resolved_training_mode=mode,
                weight_manifest=None,
                device="cpu",
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    environment = worker_environment(job, trainer)
    timings = {"initialize": run_stage(python, trainer, job, "initialize", [], environment)}
    data = job / "data"
    config_path = data / "config.json"
    config_path.write_text(
        json.dumps(
            with_epochs(json.loads(config_path.read_text(encoding="utf-8")), epochs),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    arguments = stage_arguments(data, job / "model_assets")
    for stage in ("resample.py", "preprocess_text.py", "bert_gen.py", "style_gen.py"):
        timings[stage] = run_stage(python, trainer, job, stage, arguments[stage], environment)
    import yaml

    # 学習工程は初期化時に作られた設定の分散環境(CPUならCUDA非表示)を使う。
    settings = yaml.safe_load((job / "config.yml").read_text(encoding="utf-8"))
    training_environment = {
        **environment,
        **{k: str(v) for k, v in settings["train_ms"]["env"].items()},
    }
    timings["train_ms.py"] = run_stage(
        python, trainer, job, "train_ms.py", arguments["train_ms.py"], training_environment
    )
    return timings


# {
#   責務: [infer: 学習済みチェックポイントを公式のTTSモデル経路で読み込み、1文を合成してwavへ保存する]
#   引数: [trainer: 公式ソース(辞書・BERTの配置元), assets: model_assets/<モデル名>, text: 合成する文, wav: 出力wav]
#   戻り値: [サンプル数・長さ・RMS・ピーク・NaN有無・音声のsha256の記録]
#   エラー: [チェックポイントが無い・NaNを含む場合は失敗扱いにする]
# }
def infer(trainer: Path, assets: Path, text: str, wav: Path) -> dict:
    import numpy as np
    import soundfile as sf

    sys.path.insert(0, str(trainer))
    from style_bert_vits2.tts_model import TTSModel

    checkpoints = sorted(assets.glob("*.safetensors"))
    if not checkpoints:
        raise FileNotFoundError(f"safetensorsがありません: {assets}")
    model = TTSModel(
        model_path=checkpoints[-1],
        config_path=assets / "config.json",
        style_vec_path=assets / "style_vectors.npy",
        device="cpu",
    )
    model.load()
    sample_rate, audio = model.infer(text)
    audio = np.asarray(audio)
    if not np.isfinite(audio).all():
        raise RuntimeError("推論結果にNaN/infが含まれます。")
    wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(wav, audio, sample_rate)
    return dict(
        checkpoint=checkpoints[-1].name,
        sample_rate=int(sample_rate),
        samples=int(audio.shape[0]),
        seconds=round(audio.shape[0] / sample_rate, 2),
        rms=round(float(np.sqrt(np.mean(np.square(audio.astype(np.float64))))), 5),
        peak=round(float(np.max(np.abs(audio))), 5),
        wav_sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
    )


# {
#   責務: [main: 公開データの準備・CPU学習・推論を1コマンドで行い、結果をJSONで残す]
#   引数: [コマンドライン引数(--trainer, --parquet, --root, --mode, --count, --epochs, --seed, --text)]
#   戻り値: [終了コード(0=完走かつ推論成功)]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--trainer", type=Path, required=True, help="公式ソースの配置先(artifacts配下)"
    )
    parser.add_argument("--python", type=Path, required=True, help="専用Python(sbv2-venv)")
    parser.add_argument("--parquet", type=Path, required=True, help="Common Voice のparquet")
    parser.add_argument("--root", type=Path, required=True, help="出力先(artifacts配下の絶対パス)")
    parser.add_argument("--mode", choices=["fine_tune", "from_scratch"], default="fine_tune")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--seed", type=int, default=109)
    parser.add_argument("--text", default="今日は天気がいいので、公園へ散歩に行きました。")
    args = parser.parse_args(argv)

    run = args.root / args.mode
    model_name = f"cvja_{args.mode}"
    started = time.monotonic()
    if run.exists():
        raise SystemExit(f"既存の出力があるため中止します(上書きしない): {run}")
    job = run / "job"
    job.mkdir(parents=True)
    records = prepare_dataset(args.parquet, job / "data", args.count, args.seed)
    (run / "records.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    timings = train(args.python, args.trainer, job, args.mode, model_name, args.epochs)
    summary = dict(
        mode=args.mode,
        model_name=model_name,
        count=len(records),
        epochs=args.epochs,
        stage_seconds={k: round(v, 1) for k, v in timings.items()},
    )
    summary["inference"] = infer(
        args.trainer, job / "model_assets" / model_name, args.text, run / "inference" / "sample.wav"
    )
    summary["total_seconds"] = round(time.monotonic() - started, 1)
    (run / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
