"""現行 worker の歌声分離(Demucs)を評価データへ実行し、分離の Baseline manifest を作る。"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import platform
import random
import sys
import wave
from collections.abc import Callable
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "src/process/YourSinger.Process/processing/ml/worker"
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(WORKER))

import gold_set  # noqa: E402
from evaluate import config_hash  # noqa: E402
from gold_audio import sha256_of  # noqa: E402
from your_singer_ml import preprocessing, vocal_separation  # noqa: E402

BASELINE_SCHEMA_VERSION = "1"
# この Baseline で実行していない構成要素。実行できるまで revision を推測で埋めない。
NOT_RUN_STAGES = ("f0", "transcription", "speaker", "classifier")
# Demucs は既定で Python の乱数により入力をずらすため、種を固定しないと出力が毎回変わる。
SHIFT_SEED = 0
Separator = Callable[[Path, Path], None]


# {
#   "責務": "run_baseline: 全 item に現行の歌声分離を実行し、状態・出力の観測値・失敗率をまとめる",
#   "処理": ["gold の形式と hash を検証する", "出力先が評価音声と重ならないことを確認する", "モデルが無ければ実行せず not_run にする", "item ごとに分離して観測する", "派生と同一音声を除いて失敗率を数える"],
#   "引数": ["manifest_path: gold の manifest.json", "output_dir: 分離音声の保存先", "separator: 分離の関数。省略時は現行 worker の Demucs"],
#   "戻り値": ["baseline: run・config_hash・items・summary を持つ辞書。正解が無い指標は持たない"],
#   "エラー": ["gold の検証に失敗した場合と、出力先が評価音声と同じパスになる場合 ValueError"]
# }
def run_baseline(manifest_path: Path, output_dir: Path, separator: Separator | None = None) -> dict:
    if gold_set.validate(manifest_path)["status"] == "fail":
        raise ValueError("評価データの検証に失敗しました。gold_set.py で確認してください。")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run = _describe_run()
    available = separator is not None or run["revisions"]["demucs"] is not None
    separator = separator or vocal_separation.DemucsVocalSeparator.separate_vocals
    targets = _targets(manifest_path, manifest, output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    items, seen = [], set()
    for index, item in enumerate(manifest["items"]):
        audio = item["audio"]
        pooled = audio["derived_from"] is None and audio["sha256"] not in seen
        if audio["derived_from"] is None:
            seen.add(audio["sha256"])
        result = {"status": "not_run", "reason": "model_missing"}
        if available:
            source = manifest_path.parent / audio["path"]
            result = _separate(source, targets[index], separator)
        items.append(
            {
                "item_id": item["item_id"],
                "split": item["split"],
                "pooled": pooled,
                "input_sha256": audio["sha256"],
                "separation": result,
            }
        )
    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "set_id": manifest["set_id"],
        "set_version": manifest["set_version"],
        "manifest_sha256": sha256_of(manifest_path),
        "run": run,
        "config_hash": config_hash(run),
        "items": items,
        "summary": _summarize(items),
    }


# {
#   "責務": "_targets: item ごとの分離音声の保存先を決め、評価音声を上書きしないことを確認する",
#   "処理": ["item_id を保存名に使わず順番で一意にする", "評価音声と同じパスがあれば何も書く前に拒否する"],
#   "引数": ["manifest_path: gold の manifest.json", "manifest: 読み込んだ manifest", "output_dir: 分離音声の保存先"],
#   "戻り値": ["targets: item の順の保存先"],
#   "エラー": ["保存先が評価音声と重なる場合 ValueError"]
# }
def _targets(manifest_path: Path, manifest: dict, output_dir: Path) -> list[Path]:
    items = manifest["items"]
    sources = [manifest_path.parent / x["audio"]["path"] for x in items]
    targets = [output_dir / f"item{index:04d}.wav" for index in range(len(items))]
    if {x.resolve() for x in sources} & {x.resolve() for x in targets}:
        raise ValueError("分離音声の保存先が評価音声と重なります。別のフォルダにしてください。")
    return targets


# {
#   "責務": "_describe_run: 分離の構成・版・設定を記録する",
#   "処理": ["worker が報告するモデル版を使う", "入っていないパッケージの版は null にする"],
#   "引数": [],
#   "戻り値": ["run: 実行設定"]
# }
def _describe_run() -> dict:
    torch_version = _version("torch")
    return {
        "pipeline": "baseline-v1-demucs-separation",
        "revisions": {
            "model": vocal_separation.DemucsVocalSeparator.model_info(),
            "demucs": _version("demucs"),
            "torch": torch_version,
            "vocal_separation_sha256": sha256_of(Path(vocal_separation.__file__)),
            "python": platform.python_version(),
        },
        "settings": {
            "two_stems": "vocals",
            "device": _device(torch_version),
            "shift_seed": SHIFT_SEED,
        },
        "stages_not_run": list(NOT_RUN_STAGES),
    }


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


# {
#   "責務": "_device: Demucs が既定で使う装置を返す",
#   "処理": ["torch が無ければ不明にする", "CUDA が使えれば cuda、無ければ cpu"],
#   "引数": ["torch_version: 導入済みの版。無ければ null"],
#   "戻り値": ["device: 装置名。不明なら null"]
# }
def _device(torch_version: str | None) -> str | None:
    if torch_version is None:
        return None
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


# {
#   "責務": "_separate: 1件を分離して出力の観測値を返す",
#   "処理": ["前回の出力を消す", "item の順番に依らないよう毎回乱数の種を固定する", "Demucs が入力パスを表示するので標準出力と標準エラーを捨てて分離する", "出力の形式・hash・長さの差・完全な無音かを記録する", "失敗は例外の型だけを残す"],
#   "引数": ["source: 入力 WAV", "output: 保存先", "separator: 分離の関数"],
#   "戻り値": ["result: status が ok か failed の辞書"],
#   "副作用": ["Python の乱数の状態を固定値にする"]
# }
def _separate(source: Path, output: Path, separator: Separator) -> dict:
    try:
        output.unlink(missing_ok=True)
        random.seed(SHIFT_SEED)
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            separator(source, output)
        rate, channels, frames = _shape(output)
        input_rate, _, input_frames = _shape(source)
        return {
            "status": "ok",
            "output_sha256": sha256_of(output),
            "sample_rate": rate,
            "channels": channels,
            "frames": frames,
            "duration_difference_seconds": frames / rate - input_frames / input_rate,
            "digital_silence": preprocessing._is_digital_silence(output),
        }
    # Demucs は失敗を SystemExit で返すことがある。例外の本文はパスを含み得るため残さない。
    except (Exception, SystemExit) as error:
        return {"status": "failed", "error": type(error).__name__}


def _shape(path: Path) -> tuple[int, int, int]:
    with wave.open(str(path), "rb") as audio:
        return audio.getframerate(), audio.getnchannels(), audio.getnframes()


# {
#   "責務": "_summarize: 集計対象の状態を数えて失敗率を求める",
#   "処理": ["派生と同一音声を除く", "not_run は失敗率の分母に入れない"],
#   "引数": ["items: item ごとの結果"],
#   "戻り値": ["summary: ok・failed・not_run・digital_silence の件数と failure_rate"]
# }
def _summarize(items: list[dict]) -> dict:
    results = [x["separation"] for x in items if x["pooled"]]
    counts = {
        status: sum(x["status"] == status for x in results)
        for status in ("ok", "failed", "not_run")
    }
    attempted = counts["ok"] + counts["failed"]
    return {
        **counts,
        "digital_silence": sum(x.get("digital_silence") is True for x in results),
        "failure_rate": counts["failed"] / attempted if attempted else None,
    }


# {
#   "責務": "main: 分離の Baseline manifest を作って保存する",
#   "処理": ["引数を読む", "実行して保存する", "失敗は例外の本文がパスを含み得るので型だけを表示する"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は保存完了、2 は入力の不正"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path, help="Baseline manifest の保存先")
    parser.add_argument("audio_dir", type=Path, help="分離音声の保存先")
    arguments = parser.parse_args(argv)
    try:
        baseline = run_baseline(arguments.manifest, arguments.audio_dir)
    except (OSError, ValueError) as error:
        name = type(error).__name__
        print(f"分離の Baseline を作れませんでした({name})。", file=sys.stderr)
        return 2
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(baseline, ensure_ascii=False, indent=2)
    arguments.output.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
