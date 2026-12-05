"""現行 worker の自己相関 F0 を評価データへ実行し、予測の JSON を作る(numpy が必要)。"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "src/process/YourSinger.Process/processing/ml/worker"
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(WORKER))

from evaluate import PREDICTION_SCHEMA_VERSION  # noqa: E402
from gold_audio import sha256_of  # noqa: E402
from your_singer_ml import audio_features, pitch_period  # noqa: E402

# 現行の特徴は窓の開始時刻を time_sec に保存する。評価では解析した窓の中央と対応させる設定も選べる。
WINDOW_SECONDS = 0.040
TIME_REFERENCES = {"window_start": 0.0, "window_center": WINDOW_SECONDS / 2}
# この Baseline で実行していない構成要素。実行できるまで revision を推測で埋めない。
NOT_RUN_STAGES = ("separation", "transcription", "speaker", "classifier")


# {
#   "責務": "run_baseline: 全 item に現行の F0 抽出を実行し、予測と実行設定を作る",
#   "処理": ["現行の読込と抽出の関数をそのまま呼ぶ", "worker の有声判定を使う", "失敗は例外の型だけを残す"],
#   "引数": ["manifest_path: gold の manifest.json", "time_reference: 予測の時刻の基準"],
#   "戻り値": ["predictions: 予測の辞書"]
# }
def run_baseline(manifest_path: Path, time_reference: str = "window_start") -> dict:
    import numpy

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    offset = TIME_REFERENCES[time_reference]
    items = {}
    for item in manifest["items"]:
        try:
            rate, samples = audio_features._load_pcm16_mono(
                manifest_path.parent / item["audio"]["path"]
            )
            f0, _, voicing = audio_features._extract_frame_features(samples, rate)
        except (OSError, ValueError, EOFError, wave.Error) as error:
            items[item["item_id"]] = {"f0": {"status": "failed", "error": type(error).__name__}}
            continue
        frames = [
            {
                "time": pitch["time_sec"] + offset,
                "voiced": voiced["value"] == 1.0,
                "hz": pitch["value"] if voiced["value"] == 1.0 else None,
            }
            for pitch, voiced in zip(f0, voicing)
        ]
        items[item["item_id"]] = {"f0": {"status": "ok", "frames": frames}}
    run = {
        "pipeline": "baseline-v1-autocorrelation-f0",
        "revisions": {
            "audio_features_sha256": sha256_of(Path(audio_features.__file__)),
            "pitch_period_sha256": sha256_of(Path(pitch_period.__file__)),
            "numpy": numpy.__version__,
            "python": platform.python_version(),
        },
        "settings": {"time_reference": time_reference},
        "stages_not_run": list(NOT_RUN_STAGES),
    }
    return {"schema_version": PREDICTION_SCHEMA_VERSION, "run": run, "items": items}


# {
#   "責務": "main: 現行 F0 の予測を作って保存する",
#   "処理": ["引数を読む", "予測を保存する"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は保存完了"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--time-reference", choices=sorted(TIME_REFERENCES), default="window_start")
    arguments = parser.parse_args(argv)
    predictions = run_baseline(arguments.manifest, arguments.time_reference)
    arguments.output.write_text(json.dumps(predictions), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
