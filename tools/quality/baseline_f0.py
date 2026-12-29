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
from your_singer_ml import audio_features, f0_octave, pitch_period  # noqa: E402

# 現行の特徴は窓の開始時刻を time_sec に保存する。評価では解析した窓の中央と対応させる設定も選べる。
WINDOW_SECONDS = 0.040
TIME_REFERENCES = {"window_start": 0.0, "window_center": WINDOW_SECONDS / 2}
ESTIMATOR_MODES = ("autocorrelation", "yin", "multi_agree")
# この Baseline で実行していない構成要素。実行できるまで revision を推測で埋めない。
NOT_RUN_STAGES = ("separation", "transcription", "speaker", "classifier")


# {
#   "責務": "run_baseline: 全 item に F0 抽出を実行し、予測と実行設定を作る",
#   "処理": ["既定は現行の自己相関 F0 をそのまま呼ぶ", "候補モードでは YIN または自己相関×YIN 一致判定を使う", "失敗は例外の型だけを残す"],
#   "引数": ["manifest_path: gold の manifest.json", "time_reference: 予測の時刻の基準", "estimator: 推定モード", "tolerance_cents: 複数推定器の一致許容差(セント)"],
#   "戻り値": ["predictions: 予測の辞書"]
# }
def run_baseline(
    manifest_path: Path,
    time_reference: str = "window_start",
    estimator: str = "autocorrelation",
    tolerance_cents: float = f0_octave.DEFAULT_TOLERANCE_CENTS,
) -> dict:
    import numpy

    if estimator not in ESTIMATOR_MODES:
        raise ValueError(f"未対応の estimator です: {estimator}")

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

        if estimator == "autocorrelation":
            frames = [
                {
                    "time": pitch["time_sec"] + offset,
                    "voiced": voiced["value"] == 1.0,
                    "hz": pitch["value"] if voiced["value"] == 1.0 else None,
                }
                for pitch, voiced in zip(f0, voicing)
            ]
            items[item["item_id"]] = {"f0": {"status": "ok", "frames": frames}}
        elif estimator == "yin":
            series = f0_octave.estimate_frame_series(
                samples, rate, {"yin": f0_octave.estimate_yin_pitch}
            )["yin"]
            frames = [
                {
                    "time": record["time_sec"] + offset,
                    "voiced": record["hz"] is not None,
                    "hz": record["hz"],
                }
                for record in series["frames"]
            ]
            items[item["item_id"]] = {"f0": {"status": "ok", "frames": frames}}
        else:
            provenance = f0_octave.annotate_f0_records(
                f0, samples, rate, estimators=f0_octave.default_estimators()
            )
            if abs(tolerance_cents - f0_octave.DEFAULT_TOLERANCE_CENTS) > 1e-9:
                # カスタム許容差時は判定のみ再計算し、同じ格子で採用可否を揃える。
                series = f0_octave.estimate_frame_series(
                    samples, rate, f0_octave.default_estimators()
                )
                judged = f0_octave.judge_frames(
                    series["autocorrelation"], series["yin"], tolerance_cents=tolerance_cents
                )
                for record, j in zip(f0, judged):
                    record["octave_relation"] = j["relation"]
                    record["adopted_hz"] = j["adopted_hz"]
                provenance["relations"] = f0_octave.summarize_relations(judged)["counts"]
            total_frames = len(f0)
            adopted_count = sum(1 for record in f0 if record["adopted_hz"] is not None)
            primary_voiced = sum(1 for v in voicing if v["value"] == 1.0)
            frames = [
                {
                    "time": record["time_sec"] + offset,
                    "voiced": record["adopted_hz"] is not None,
                    "hz": record["adopted_hz"],
                }
                for record in f0
            ]
            provenance["adoption_rate"] = adopted_count / total_frames if total_frames else 0.0
            provenance["voiced_adoption_rate"] = (
                adopted_count / primary_voiced if primary_voiced else 0.0
            )
            items[item["item_id"]] = {
                "f0": {"status": "ok", "frames": frames, "provenance": provenance}
            }

    pipeline_names = {
        "autocorrelation": "baseline-v1-autocorrelation-f0",
        "yin": "candidate-v1-yin-f0",
        "multi_agree": "candidate-v1-multi-estimator-f0",
    }
    revisions = {
        "audio_features_sha256": sha256_of(Path(audio_features.__file__)),
        "pitch_period_sha256": sha256_of(Path(pitch_period.__file__)),
        "numpy": numpy.__version__,
        "python": platform.python_version(),
    }
    settings: dict[str, object] = {"time_reference": time_reference}
    if estimator != "autocorrelation":
        revisions["f0_octave_sha256"] = sha256_of(Path(f0_octave.__file__))
        settings["estimator"] = estimator
        if estimator == "multi_agree":
            settings["tolerance_cents"] = tolerance_cents

    run = {
        "pipeline": pipeline_names[estimator],
        "revisions": revisions,
        "settings": settings,
        "stages_not_run": list(NOT_RUN_STAGES),
    }
    return {"schema_version": PREDICTION_SCHEMA_VERSION, "run": run, "items": items}


# {
#   "責務": "compare_estimators: 同一 manifest で複数 F0 推定モードを実行・評価し、比較結果を返す",
#   "引数": ["manifest_path: gold の manifest.json", "time_reference: 時刻基準", "tolerance_cents: 一致許容差(セント)"],
#   "戻り値": ["comparison: モード別の evaluation レポートと採用率サマリー"]
# }
def compare_estimators(
    manifest_path: Path,
    time_reference: str = "window_start",
    tolerance_cents: float = f0_octave.DEFAULT_TOLERANCE_CENTS,
) -> dict:
    from evaluate import evaluate

    comparison: dict[str, dict] = {}
    for mode in ESTIMATOR_MODES:
        predictions = run_baseline(
            manifest_path,
            time_reference=time_reference,
            estimator=mode,
            tolerance_cents=tolerance_cents,
        )
        report = evaluate(manifest_path, predictions)
        entry: dict[str, object] = {"report": report, "predictions": predictions}
        if mode == "multi_agree":
            rates = [
                out["f0"]["provenance"]["adoption_rate"]
                for out in predictions["items"].values()
                if out["f0"].get("status") == "ok" and "provenance" in out["f0"]
            ]
            entry["mean_adoption_rate"] = sum(rates) / len(rates) if rates else 0.0
        comparison[mode] = entry
    return comparison


# {
#   "責務": "main: F0 の予測を作って保存する",
#   "処理": ["引数を読む", "予測を保存する"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は保存完了"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--time-reference", choices=sorted(TIME_REFERENCES), default="window_start")
    parser.add_argument("--estimator", choices=ESTIMATOR_MODES, default="autocorrelation")
    parser.add_argument("--tolerance-cents", type=float, default=f0_octave.DEFAULT_TOLERANCE_CENTS)
    arguments = parser.parse_args(argv)
    predictions = run_baseline(
        arguments.manifest,
        arguments.time_reference,
        estimator=arguments.estimator,
        tolerance_cents=arguments.tolerance_cents,
    )
    arguments.output.write_text(json.dumps(predictions), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
