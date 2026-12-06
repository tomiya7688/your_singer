"""現行の単一路線を正解付き評価セットに当て、固定の Baseline 記録(JSON)を作る。"""

from __future__ import annotations

import argparse
import array
import bisect
import hashlib
import importlib
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import gold_set
from gold_schema import ANNOTATIONS, SPLITS

RECORD_VERSION = "1"
BASELINE_ID = "current-single-path"
# 比較の許容差。時刻は F0 フレームの間隔(10 ms)に合わせ、音高は 50 セント(半音の半分)を誤りとする。
TIME_TOLERANCE_SEC = 0.010
GROSS_PITCH_ERROR_CENTS = 50.0
# 現行 audio_features.py の F0 推定の設定。変えたら record の config_sha256 も変わる。
F0_PARAMETERS = {
    "estimator": "autocorrelation_shortest_peak_with_yin_octave_check",
    "frame_ms": 40,
    "hop_ms": 10,
    "min_hz": 60.0,
    "max_hz": 1200.0,
    "rms_floor": 250.0,
    "correlation_threshold": 0.45,
    "confidence_threshold": 0.55,
    "peak_threshold_ratio": 0.9,
    "peak_window_ratio": 0.125,
}
WORKER_DIR = Path("src/process/YourSinger.Process/processing/ml/worker")
# 実行器を接続していない区間。記録は未実行として残し、数値を推定で埋めない。
NOT_RUN = {
    "transcript_cer": "文字起こし(Faster-Whisper)の実行器をこのrunnerへ接続していません。",
    "speaker_der": "話者の実行器をこのrunnerへ接続していません。",
    "boundaries": "区間境界の比較をこのrunnerでは実装していません。",
}


# {
#   "責務": "repo_root: リポジトリの根のフォルダを返す",
#   "処理": ["このファイルの位置から tools/quality の2階層上を返す"],
#   "引数": [],
#   "戻り値": ["root: リポジトリの根のパス"]
# }
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


# {
#   "責務": "git_head: 記録に残す実行元のコミットを返す。取得できなければ unknown",
#   "処理": ["git rev-parse HEAD を実行する", "失敗時は unknown とする"],
#   "引数": [],
#   "戻り値": ["head: コミットのhash または unknown"]
# }
def git_head() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root(),
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


# {
#   "責務": "load_pipeline: 現行の worker の音響特徴モジュールを読み込む",
#   "処理": ["worker フォルダを import 経路へ加える", "モジュールを読む", "失敗は例外の種類名だけを返す"],
#   "引数": ["worker_dir: worker のフォルダ"],
#   "戻り値": ["module: 読み込んだモジュールか None", "error: 失敗の種類名か None"]
# }
def load_pipeline(worker_dir: Path) -> tuple[object | None, str | None]:
    # 指定フォルダに現行モジュールが無ければ、読み込み済みの別フォルダのモジュールを返さない。
    package_file = worker_dir / "your_singer_ml" / "audio_features.py"
    if not package_file.is_file():
        return None, "FileNotFoundError"
    if str(worker_dir) not in sys.path:
        sys.path.insert(0, str(worker_dir))
    try:
        module = importlib.import_module("your_singer_ml.audio_features")
    except Exception as error:  # 依存の欠損を含め、実行環境の詳細は記録しない。
        return None, type(error).__name__
    if Path(str(module.__file__)).resolve() != package_file.resolve():
        return None, "WorkerMismatch"
    return module, None


# {
#   "責務": "read_pcm16_wav: モノラル16bit PCMのWAVを読む",
#   "処理": ["チャンネル数と標本のビット数を確認する", "標本を配列へ読む", "ビッグエンディアンの環境では並びを直す"],
#   "引数": ["path: WAVのパス"],
#   "戻り値": ["samples: PCM16の配列", "rate: 標本化周波数"],
#   "エラー": ["形式が違う場合 ValueError"]
# }
def read_pcm16_wav(path: Path) -> tuple[array.array, int]:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError("モノラル16bit PCMではありません。")
        rate = handle.getframerate()
        samples = array.array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, rate


# {
#   "責務": "run_f0_pipeline: 現行の F0 推定を通し、フレームごとの時刻・有声・Hz を返す",
#   "処理": ["_extract_frame_features で系列を得る", "有声の判定を音響特徴の有声値から取る", "無声の Hz は None にする"],
#   "引数": ["module: 音響特徴モジュール", "samples: PCM16の配列", "rate: 標本化周波数"],
#   "戻り値": ["frames: (時刻秒, 有声, Hz か None) の並び"]
# }
def run_f0_pipeline(
    module: object, samples: array.array, rate: int
) -> list[tuple[float, bool, float | None]]:
    f0_values, _, voicing = module._extract_frame_features(samples, rate)
    frames = []
    for f0, vox in zip(f0_values, voicing):
        voiced = vox["value"] == 1.0
        frames.append((f0["time_sec"], voiced, f0["value"] if voiced else None))
    return frames


# {
#   "責務": "_nearest_index: 時刻に最も近いフレームの位置を返す",
#   "処理": ["二分探索で前後の候補を求める", "差の小さい方を返す"],
#   "引数": ["times: 昇順の時刻", "value: 探す時刻"],
#   "戻り値": ["index: 位置。空なら None"]
# }
def _nearest_index(times: list[float], value: float) -> int | None:
    if not times:
        return None
    place = bisect.bisect_left(times, value)
    candidates = [j for j in (place - 1, place) if 0 <= j < len(times)]
    return min(candidates, key=lambda j: abs(times[j] - value))


# {
#   "責務": "compare_f0: 正解の F0 点を現行のフレームと照合し、件数を数える",
#   "処理": ["有声が不明な点は欠損として数え、推定しない", "許容差内の最も近いフレームと組にする", "有声一致・有声の再現・誤有声・音高誤りを数える"],
#   "引数": ["truth: manifest の F0 点の一覧", "frames: 現行の出力"],
#   "戻り値": ["counts: 件数の辞書(率は _rates で作る)"]
# }
def compare_f0(truth: list[dict], frames: list[tuple[float, bool, float | None]]) -> dict:
    times = [frame[0] for frame in frames]
    counts = {
        "points": len(truth),
        "label_missing": 0,
        "no_frame": 0,
        "matched": 0,
        "agree": 0,
        "truth_voiced": 0,
        "voiced_recalled": 0,
        "truth_unvoiced": 0,
        "false_voiced": 0,
        "both_voiced": 0,
        "gross_errors": 0,
        "cents_abs_sum": 0.0,
    }
    for point in truth:
        if point["voiced"] is None or (point["voiced"] is True and point["hz"] is None):
            counts["label_missing"] += 1
            continue
        index = _nearest_index(times, point["time"])
        if index is None or abs(times[index] - point["time"]) > TIME_TOLERANCE_SEC:
            counts["no_frame"] += 1
            continue
        counts["matched"] += 1
        _, voiced, hz = frames[index]
        counts["agree"] += int(voiced == point["voiced"])
        if point["voiced"]:
            counts["truth_voiced"] += 1
            counts["voiced_recalled"] += int(voiced)
            if voiced:
                counts["both_voiced"] += 1
                cents = abs(1200.0 * math.log2(hz / point["hz"]))
                counts["cents_abs_sum"] += cents
                counts["gross_errors"] += int(cents > GROSS_PITCH_ERROR_CENTS)
        else:
            counts["truth_unvoiced"] += 1
            counts["false_voiced"] += int(voiced)
    return counts


# {
#   "責務": "add_counts: 件数の辞書を合算する",
#   "処理": ["同じキーの値を足す"],
#   "引数": ["total: 合算先", "part: 加える件数"],
#   "戻り値": ["total: 合算後の辞書"]
# }
def add_counts(total: dict, part: dict) -> dict:
    for key, value in part.items():
        total[key] = total.get(key, 0) + value
    return total


# {
#   "責務": "_rates: 件数から率を作る。分母が0の率は None にして推定しない",
#   "処理": ["有声一致・有声再現・誤有声・音高誤りの率を計算する", "分母が0なら None"],
#   "引数": ["counts: compare_f0 の件数"],
#   "戻り値": ["metrics: 率と件数の辞書"]
# }
def _rates(counts: dict) -> dict:
    def ratio(numerator: float, denominator: float) -> float | None:
        return round(numerator / denominator, 6) if denominator else None

    return {
        **counts,
        "voicing_accuracy": ratio(counts["agree"], counts["matched"]),
        "voiced_recall": ratio(counts["voiced_recalled"], counts["truth_voiced"]),
        "false_voiced_rate": ratio(counts["false_voiced"], counts["truth_unvoiced"]),
        "gross_pitch_error_rate": ratio(counts["gross_errors"], counts["both_voiced"]),
        "mean_abs_cents_error": (
            round(counts["cents_abs_sum"] / counts["both_voiced"], 6)
            if counts["both_voiced"]
            else None
        ),
    }


# {
#   "責務": "evaluate_items: 各 item の F0 を現行で測り、音声の重複を1回だけ数える",
#   "処理": ["同じ sha256 の音声は1回だけ評価し、以降は duplicate_of を残す", "F0 の正解が annotated 以外なら欠損として数える", "音声を読めない item は理由を残す"],
#   "引数": ["items: manifest の item 一覧", "root: manifest のフォルダ", "module: 音響特徴モジュールか None", "pipeline_error: 読込失敗の種類名か None"],
#   "戻り値": ["results: item_id から記録への辞書", "totals: 分割ごとと全体の件数"]
# }
def evaluate_items(
    items: list[dict], root: Path, module: object | None, pipeline_error: str | None
) -> tuple[dict, dict]:
    results: dict[str, dict] = {}
    first_by_digest: dict[str, str] = {}
    totals: dict[str, dict] = {"all": {}, **{split: {} for split in SPLITS}}
    for item in sorted(items, key=lambda x: x["item_id"]):
        item_id = item["item_id"]
        status = item["annotations"]["f0"]["status"]
        digest = item["audio"]["sha256"]
        entry: dict = {"split": item["split"], "f0_status": status}
        if digest in first_by_digest:
            entry["duplicate_of"] = first_by_digest[digest]
            results[item_id] = entry
            continue
        first_by_digest[digest] = item_id
        if status != "annotated":
            entry["f0"] = {"status": "missing", "reason": f"F0の正解が{status}です。"}
            results[item_id] = entry
            continue
        if module is None:
            entry["f0"] = {
                "status": "not_run",
                "reason": f"現行モジュールを読めません({pipeline_error})。",
            }
            results[item_id] = entry
            continue
        try:
            samples, rate = read_pcm16_wav(root / item["audio"]["path"])
        except (OSError, ValueError, EOFError, wave.Error):
            entry["f0"] = {"status": "not_run", "reason": "音声を読めません。"}
            results[item_id] = entry
            continue
        counts = compare_f0(
            item["annotations"]["f0"]["value"], run_f0_pipeline(module, samples, rate)
        )
        entry["f0"] = _rates(counts)
        results[item_id] = entry
        for key in ("all", item["split"]):
            add_counts(totals[key], counts)
    return results, totals


# {
#   "責務": "annotation_coverage: 注釈の状態ごとの件数を数え、欠損を見える形にする",
#   "処理": ["各注釈の種類で status を数える"],
#   "引数": ["items: manifest の item 一覧"],
#   "戻り値": ["coverage: 注釈の種類ごとの状態の件数"]
# }
def annotation_coverage(items: list[dict]) -> dict:
    coverage = {}
    for name in ANNOTATIONS:
        counts: dict[str, int] = {}
        for item in items:
            state = item["annotations"][name]["status"]
            counts[state] = counts.get(state, 0) + 1
        coverage[name] = dict(sorted(counts.items()))
    return coverage


# {
#   "責務": "config_hash: 実行設定と入力の識別子から、再現性を確かめる hash を作る",
#   "処理": ["設定を並び順を固定した JSON にする", "sha256 を返す"],
#   "引数": ["config: 設定の辞書"],
#   "戻り値": ["digest: 64桁の16進数"]
# }
def config_hash(config: dict) -> str:
    text = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# {
#   "責務": "_file_sha256: 現行モジュールの版を示す hash を返す。無ければ missing",
#   "処理": ["ファイルを読めれば sha256 を返す", "読めなければ missing と記す"],
#   "引数": ["path: 現行モジュールのパス"],
#   "戻り値": ["digest: 64桁の16進数か missing"]
# }
def _file_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "missing"


# {
#   "責務": "build_record: 検証・測定・未実行を1つの Baseline 記録にまとめる",
#   "処理": ["manifest を検証し、失敗なら測定せず理由を残す", "F0 を測り分割ごとの値を作る", "CER・DER・境界は未実行として残す", "実行設定の hash を付ける"],
#   "引数": ["manifest_path: manifest.json", "public_only: 非公開素材を拒否するか", "worker_dir: 現行 worker のフォルダ"],
#   "戻り値": ["record: JSON にできる辞書", "exit_code: gold_set と同じ終了コード"]
# }
def build_record(manifest_path: Path, public_only: bool, worker_dir: Path) -> tuple[dict, int]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = gold_set.validate(manifest_path, public_only)
    items = manifest.get("items", []) if isinstance(manifest, dict) else []
    dataset = {
        "set_id": manifest.get("set_id"),
        "set_version": manifest.get("set_version"),
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "validation_status": report["status"],
        "item_count": len(items),
        "annotation_coverage": annotation_coverage(items),
    }
    pipeline_path = worker_dir / "your_singer_ml" / "audio_features.py"
    pipeline = {
        "name": BASELINE_ID,
        "module": "your_singer_ml.audio_features",
        "source_sha256": _file_sha256(pipeline_path),
        "f0": F0_PARAMETERS,
    }
    thresholds = {
        "time_tolerance_sec": TIME_TOLERANCE_SEC,
        "gross_pitch_error_cents": GROSS_PITCH_ERROR_CENTS,
    }
    record: dict = {
        "record_version": RECORD_VERSION,
        "baseline_id": BASELINE_ID,
        "git_head": git_head(),
        "pipeline": pipeline,
        "dataset": dataset,
        "thresholds": thresholds,
        "config_sha256": config_hash(
            {"pipeline": pipeline, "thresholds": thresholds, "dataset": dataset["manifest_sha256"]}
        ),
        "not_run": NOT_RUN,
    }
    if report["status"] == "fail":
        record["metrics"] = None
        record["reason"] = "manifest の検証に失敗したため測定していません。"
        return record, 1
    module, error = load_pipeline(worker_dir)
    results, totals = evaluate_items(items, manifest_path.parent, module, error)
    record["items"] = results
    record["metrics"] = {
        "f0": {key: _rates(totals[key]) if totals[key] else None for key in ("all", *SPLITS)},
        "transcript_cer": {"status": "not_run", "reason": NOT_RUN["transcript_cer"]},
        "speaker_der": {"status": "not_run", "reason": NOT_RUN["speaker_der"]},
        "boundaries": {"status": "not_run", "reason": NOT_RUN["boundaries"]},
    }
    return record, {"pass": 0, "insufficient_evidence": 3}.get(report["status"], 1)


# {
#   "責務": "main: 引数の manifest から Baseline 記録を作り、JSON として保存する",
#   "処理": ["manifest を読み、記録を作る", "記録を整形して書く", "終了コードを返す"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は合格、1 は問題あり、2 は読込失敗、3 は重複判定の根拠不足"],
#   "エラー": ["manifest が読めない場合は内容を出さず 2 を返す"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--public-only", action="store_true")
    parser.add_argument("--worker-dir", type=Path, default=repo_root() / WORKER_DIR)
    arguments = parser.parse_args(argv)
    try:
        record, code = build_record(arguments.manifest, arguments.public_only, arguments.worker_dir)
    except (OSError, ValueError):
        # 非公開素材の内容を出さないため、例外の詳細は表示しない。
        print("manifest を読めません。", file=sys.stderr)
        return 2
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {"status": record.get("reason") or "written", "out": str(arguments.out)},
            ensure_ascii=False,
        )
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
