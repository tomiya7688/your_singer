#!/usr/bin/env python3
# 同じ素材で作った複数checkpointを、固定の評価集合で合成して比較し、比較結果のJSONを残す開発用スクリプト。
# 公開データ（Common Voice 8.0 ja）と、CPUで完走させた checkpoint だけを使う。checkpoint は読み取りのみで書き換えない。
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import random
import re
import subprocess
import sys
from pathlib import Path

# 評価集合の固定値。docs/design/packets/training-a20-a35.md の「#105 固定仕様」と一致させる。
EVAL_SET_ID = "cvja-test-heldout-v1"
TARGET = "sbv2-cvja-cpu-subset"
SELECTION_SEED = 105
EVAL_COUNT = 10
REFERENCE_MIN_SECONDS = 1.0
REFERENCE_MAX_SECONDS = 12.0
TRAIN_TEXT_MIN = 8
TRAIN_TEXT_MAX = 30
MODES = ("fine_tune", "from_scratch")
_KANA_OR_KANJI_OR_LATIN = re.compile(r"[ぁ-んァ-ヶー一-龠A-Za-z]")
# 公式のlog-melとは別に、出力を16kHzへ揃える固定値。
EVAL_RATE = 16000
FULL_SCALE = 32767


# {
#   責務: [sha256_bytes: バイト列のsha256を16進で返す]
#   引数: [data: 対象のバイト列]
#   戻り値: [16進のsha256文字列]
# }
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# {
#   責務: [decode_reference: 参照音声(mp3等)をffmpegで16kHz・モノラルのfloat配列へ復号する]
#   引数: [source: 元の音声のバイト列]
#   戻り値: [16kHz・-1〜1のfloat32配列]
#   エラー: [ffmpegが失敗したら RuntimeError にする]
# }
def decode_reference(source: bytes):
    import numpy as np

    converted = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(EVAL_RATE),
         "-f", "s16le", "pipe:1"],
        input=source, check=False, capture_output=True,
    )  # fmt: skip
    if converted.returncode != 0:
        raise RuntimeError("参照音声のffmpeg復号に失敗しました。")
    return np.frombuffer(converted.stdout, dtype="<i2").astype(np.float32) / FULL_SCALE


# {
#   責務: [select_eval_items: #109の学習データと重ならない固定の評価文を選ぶ]
#   処理: [1: 学習に使った行と同じ文を除外する 2: 条件に合う行をシードの順に並べる 3: 参照音声の長さが範囲内のものを先頭から採る]
#   引数: [table: 行の一覧(audio.bytes・transcriptionを持つ), train_indices: 学習に使った行の番号の集合]
#   戻り値: [評価文の辞書の一覧(index・text・reference_seconds・source_sha256・reference(16kHz配列))]
#   エラー: [件数に足りなければ RuntimeError にする]
# }
def select_eval_items(table: list[dict], train_indices: set[int]) -> list[dict]:
    train_texts = {table[index]["transcription"] for index in train_indices}
    candidates = [
        index
        for index, row in enumerate(table)
        if index not in train_indices
        and TRAIN_TEXT_MIN <= len(row["transcription"]) <= TRAIN_TEXT_MAX
        and _KANA_OR_KANJI_OR_LATIN.search(row["transcription"])
        and row["transcription"] not in train_texts
    ]
    order = random.Random(SELECTION_SEED).sample(candidates, len(candidates))
    items: list[dict] = []
    for index in order:
        if len(items) == EVAL_COUNT:
            break
        source = table[index]["audio"]["bytes"]
        reference = decode_reference(source)
        seconds = len(reference) / EVAL_RATE
        if not (REFERENCE_MIN_SECONDS <= seconds <= REFERENCE_MAX_SECONDS):
            continue
        items.append(
            dict(
                index=index,
                text=table[index]["transcription"],
                reference_seconds=round(seconds, 3),
                source_sha256=sha256_bytes(source),
                reference=reference,
            )
        )
    if len(items) < EVAL_COUNT:
        raise RuntimeError(f"評価文が{EVAL_COUNT}件揃いませんでした: {len(items)}件")
    return items


# {
#   責務: [eval_set_hash: 評価集合の内容(行番号・文・参照音声のsha256)からhashを作る]
#   引数: [items: select_eval_items の結果]
#   戻り値: [16進のsha256文字列]
# }
def eval_set_hash(items: list[dict]) -> str:
    payload = [[item["index"], item["text"], item["source_sha256"]] for item in items]
    return sha256_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


# {
#   責務: [attach_nonfinite_counter: 公式の変換(peak正規化・int16化)へ渡る前の float 出力のNaN/inf数を数える]
#   処理: [1: 公式の convert_to_16_bit_wav を包む 2: 渡された配列の非有限値数を記録する 3: 元の変換を呼んで結果を返す]
#   引数: [model: 読み込み済みの TTSModel]
#   戻り値: [非有限値数を入れる辞書(nonfinite・次の文の前にNoneへ戻す)]
#   副作用: [model の変換メソッドをインスタンスごとに置き換える(checkpoint 本体は変えない)]
# }
def attach_nonfinite_counter(model) -> dict:
    import numpy as np

    counter: dict = {"nonfinite": None}
    original = model.convert_to_16_bit_wav

    def counting(data):
        values = np.asarray(data)
        counter["nonfinite"] = int(values.size - np.count_nonzero(np.isfinite(values)))
        return original(data)

    model.convert_to_16_bit_wav = counting
    return counter


# {
#   責務: [measure_output: 出力WAVと参照音声から、固定の測定値(decodable・nonfinite・長さ・RMS・音割れ率・距離)を作る]
#   引数: [wav: 出力WAVのパス, sample_rate: 出力のサンプリング周波数, output_16k: 16kHzへ揃えた出力, reference: 参照音声(16kHz), nonfinite: 非有限値数, reference_seconds: 参照の長さ]
#   戻り値: [測定値の辞書。距離が計算できない場合は mel_dtw_distance を None にする]
#   補足: [無音はRMSを -200 dBFS とし、欠損(None)とは区別して不合格にする]
# }
def measure_output(wav: Path, nonfinite, output_16k, reference, reference_seconds: float) -> dict:
    import numpy as np
    import soundfile as sf

    from your_singer_ml import checkpoint_comparison as cc
    from your_singer_ml.style_bert_vits2_inference import inspect_wav

    inspection = inspect_wav(wav)
    decodable = bool(inspection["checks"]["decodable"])
    if not decodable:
        return dict(
            decodable=False,
            nonfinite_samples=nonfinite,
            duration_s=None,
            rms_dbfs=None,
            clip_rate=None,
            mel_dtw_distance=None,
            duration_ratio=None,
        )
    samples = sf.read(str(wav), dtype="int16")[0].astype(np.float64)
    seconds = len(samples) / float(sf.info(str(wav)).samplerate)
    rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
    rms_dbfs = 20.0 * np.log10(max(rms, 1e-10) / 32768.0)
    clip_rate = float(np.mean(np.abs(samples) >= FULL_SCALE)) if samples.size else 1.0
    distance = None
    if nonfinite == 0 and output_16k.size and reference.size:
        try:
            distance = float(cc.log_mel_distance(reference, output_16k))
        except ValueError:
            distance = None
    return dict(
        decodable=True,
        nonfinite_samples=nonfinite,
        duration_s=round(seconds, 4),
        rms_dbfs=round(float(rms_dbfs), 4),
        clip_rate=round(clip_rate, 8),
        mel_dtw_distance=None if distance is None else round(distance, 8),
        duration_ratio=round(seconds / reference_seconds, 4),
    )


# {
#   責務: [run_candidate: 1つのcheckpointを公式TTSで評価文すべてに合成し、文ごとの測定値を集める]
#   処理: [1: 資源と版を確認して読み込む(失敗は load_error) 2: 文ごとに合成しWAVを書く 3: 測定値を作る]
#   引数: [mode: 方式名, runtime: 公式ソースの展開先, checkpoint_root: 学習出力の親, output_dir: WAVの出力先, items: 評価文]
#   戻り値: [候補の辞書(name・key・load_error・utterances・checkpoint情報)]
#   エラー: [例外は投げず、読み込み失敗は load_error、文の失敗は error に残す]
#   副作用: [output_dirにWAVを書く。checkpoint と設定は読むだけ]
# }
def run_candidate(
    mode: str, runtime: Path, checkpoint_root: Path, output_dir: Path, items: list[dict]
) -> dict:
    import numpy as np
    from scipy.signal import resample_poly

    from your_singer_ml.style_bert_vits2_inference import check_runtime, sha256_file

    model_dir = checkpoint_root / mode / "job" / "model_assets"
    model_name = f"cvja_{mode}"
    candidate: dict = dict(
        name=mode,
        mode=mode,
        key=dict(eval_set_id=EVAL_SET_ID, metric_set_version=_metric_version(), target=TARGET),
        load_error=None,
        utterances=[],
        checkpoint=None,
    )
    safetensors = sorted((model_dir / model_name).glob("*.safetensors"))
    if len(safetensors) != 1:
        candidate["load_error"] = f"checkpointが1個ではありません: {len(safetensors)}個"
        return candidate
    try:
        paths = check_runtime(runtime, model_dir, model_name, safetensors[0].name)
    except (FileNotFoundError, RuntimeError) as error:
        candidate["load_error"] = str(error)
        return candidate
    checkpoint = Path(paths["model"])
    candidate["checkpoint"] = dict(
        file=checkpoint.name,
        path=str(checkpoint),
        sha256_before=sha256_file(checkpoint),
        config_sha256=sha256_file(Path(paths["config"])),
    )
    sys.path.insert(0, str(runtime))
    try:
        from style_bert_vits2.constants import Languages
        from style_bert_vits2.tts_model import TTSModel

        model = TTSModel(
            model_path=checkpoint,
            config_path=Path(paths["config"]),
            style_vec_path=Path(paths["style_vectors"]),
            device="cpu",
        )
        model.load()
    except Exception as error:  # 読み込みの失敗は候補の状態として残す
        candidate["load_error"] = f"{type(error).__name__}: {error}"
        return candidate
    counter = attach_nonfinite_counter(model)
    output_dir.mkdir(parents=True, exist_ok=True)
    for position, item in enumerate(items):
        wav = output_dir / f"utt{position:02d}.wav"
        entry: dict = dict(
            index=item["index"], text=item["text"], file=str(wav), error=None, measures=None
        )
        counter["nonfinite"] = None
        try:
            rate, audio = model.infer(item["text"], language=Languages.JP)
            if counter["nonfinite"] is None:
                raise RuntimeError("変換が呼ばれず、NaN/infを確認できませんでした。")
            output = np.asarray(audio, dtype="<i2")
            wav_sha = _write_pcm16(wav, output, int(rate))
            resampled = resample_poly(output.astype(np.float64) / FULL_SCALE, EVAL_RATE, int(rate))
            entry["measures"] = measure_output(
                wav,
                counter["nonfinite"],
                resampled.astype(np.float32),
                item["reference"],
                item["reference_seconds"],
            )
            entry["sha256"] = wav_sha
        except Exception as error:  # 文の失敗は理由を残し、次の文へ進む
            entry["error"] = f"{type(error).__name__}: {error}"
        candidate["utterances"].append(entry)
    candidate["checkpoint"]["sha256_after"] = sha256_file(checkpoint)
    candidate["checkpoint"]["unchanged"] = (
        candidate["checkpoint"]["sha256_before"] == candidate["checkpoint"]["sha256_after"]
    )
    return candidate


# {
#   責務: [_write_pcm16: 16bitモノラルのWAVを書き、そのsha256を返す]
#   引数: [path: 出力先, samples: int16配列, rate: サンプリング周波数]
#   戻り値: [WAVのsha256]
# }
def _write_pcm16(path: Path, samples, rate: int) -> str:
    import soundfile as sf

    sf.write(str(path), samples, rate, subtype="PCM_16")
    return sha256_bytes(path.read_bytes())


# {
#   責務: [_metric_version: 固定の指標版を比較モジュールから読む]
#   戻り値: [指標版の文字列]
# }
def _metric_version() -> str:
    from your_singer_ml import checkpoint_comparison as cc

    return cc.METRIC_SET_VERSION


# {
#   責務: [main: 評価集合を作り、各checkpointを合成して固定の規則で比較し、比較結果のJSONを新規に保存する]
#   引数: [コマンドライン引数(--runtime, --parquet, --checkpoint-root, --run-dir)]
#   戻り値: [終了コード(0=比較まで完了、1=失敗)]
#   エラー: [既存の比較結果がある場合は上書きせず失敗にする]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runtime", required=True, type=Path, help="公式Style-Bert-VITS2ソースの展開先"
    )
    parser.add_argument(
        "--parquet", required=True, type=Path, help="Common Voice 8.0 ja の test parquet"
    )
    parser.add_argument("--checkpoint-root", required=True, type=Path, help="#109のCPU学習出力の親")
    parser.add_argument(
        "--run-dir", required=True, type=Path, help="比較結果を置く新規ディレクトリ(既存なら失敗)"
    )
    args = parser.parse_args(argv)

    import pyarrow.parquet as pq

    from your_singer_ml import checkpoint_comparison as cc

    run_dir = args.run_dir.resolve()
    if (run_dir / "comparison.json").exists():
        print(f"既存の比較結果があるため中止します: {run_dir}", file=sys.stderr)
        return 1
    records = {
        mode: json.loads((args.checkpoint_root / mode / "records.json").read_text(encoding="utf-8"))
        for mode in MODES
    }
    train_sets = {mode: {row["index"] for row in rows} for mode, rows in records.items()}
    if len(set(map(frozenset, train_sets.values()))) != 1:
        print(
            "方式ごとの学習データが一致しないため、評価集合を1つに決められません。", file=sys.stderr
        )
        return 1
    table = pq.read_table(args.parquet, columns=["audio", "transcription"]).to_pylist()
    items = select_eval_items(table, next(iter(train_sets.values())))
    run_dir.mkdir(parents=True, exist_ok=True)
    eval_hash = eval_set_hash(items)

    candidates = [
        run_candidate(
            mode, args.runtime.resolve(), args.checkpoint_root.resolve(), run_dir / mode, items
        )
        for mode in MODES
    ]
    expected_key = dict(
        eval_set_id=EVAL_SET_ID, metric_set_version=cc.METRIC_SET_VERSION, target=TARGET
    )
    ranking = cc.rank_candidates(candidates, expected_key)
    record = dict(
        record_version=cc.RECORD_VERSION,
        kind="checkpoint_comparison",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        eval_set=dict(
            eval_set_id=EVAL_SET_ID,
            eval_set_hash=eval_hash,
            source="Common Voice 8.0 ja test（公開データ）",
            excluded="#109 の学習に使った行と、その書き起こし",
            selection=dict(
                seed=SELECTION_SEED,
                count=EVAL_COUNT,
                reference_seconds=[REFERENCE_MIN_SECONDS, REFERENCE_MAX_SECONDS],
                text_chars=[TRAIN_TEXT_MIN, TRAIN_TEXT_MAX],
            ),
            items=[{k: v for k, v in item.items() if k != "reference"} for item in items],
        ),
        rule=dict(
            metric_set_version=cc.METRIC_SET_VERSION,
            rule_version=cc.RULE_VERSION,
            tie_tolerance=cc.TIE_TOLERANCE,
            gates=dict(
                decodable=True,
                nonfinite_samples=0,
                duration_s=[cc.MIN_DURATION_SECONDS, cc.MAX_DURATION_SECONDS],
                rms_dbfs=[cc.MIN_RMS_DBFS, cc.MAX_RMS_DBFS],
                clip_rate_max=cc.MAX_CLIP_RATE,
            ),
            reference_rms_dbfs=cc.REFERENCE_RMS_DBFS,
            mel=dict(
                sample_rate=cc.MEL_SAMPLE_RATE,
                n_fft=cc.N_FFT,
                win=cc.WIN_LENGTH,
                hop=cc.HOP_LENGTH,
                n_mels=cc.N_MELS,
                fmax=cc.MEL_FMAX,
            ),
        ),
        expected_key=expected_key,
        runtime=dict(
            source_revision="d8148f3090ee5038ca7b4e4b327116c64467f952", device="cpu", language="JP"
        ),
        inputs=candidates,
        result=ranking,
        not_measured=[
            "自然さ",
            "話者類似度",
            "発音の正しさ（ASR照合なし）",
            "音高（F0）の正確さ",
            "目標質感（classic・natural等）との一致",
            "聴感",
            "モデル内部の音割れ（公式の正規化後のみ）",
            "別話者・別素材への汎化",
            "GPU学習",
        ],
    )
    cc.write_record(run_dir / "comparison.json", record)
    print(
        json.dumps(
            dict(
                selected=ranking["selected"],
                decision=ranking["decision"],
                ranking=ranking["ranking"],
                rejected=ranking["rejected"],
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    worker = (
        Path(__file__).resolve().parents[2] / "src/process/YourSinger.Process/processing/ml/worker"
    )
    sys.path.insert(0, str(worker))
    raise SystemExit(main())
