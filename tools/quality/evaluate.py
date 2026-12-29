"""正解付き評価データと予測を突き合わせ、状態と指標を報告するコマンド。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import gold_audio
import gold_set
import metrics

PREDICTION_SCHEMA_VERSION = "1"
# 正解の注釈名と、予測側の項目名。DER は話者区間の正解が manifest に無いので常に missing になる。
TASKS = {"f0": "f0", "cer": "transcript", "der": None, "boundaries": "boundaries"}
STATUSES = ("measured", "missing", "not_run", "failed")


# {
#   "責務": "config_hash: 実行設定を順序に依存しない形で hash にする",
#   "処理": ["鍵を並べ替えた JSON にして SHA-256 を取る"],
#   "引数": ["run: 実行設定の辞書"],
#   "戻り値": ["digest: 16進の hash"]
# }
def config_hash(run: dict) -> str:
    canonical = json.dumps(run, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# {
#   "責務": "evaluate: gold を検証してから、item ごとの状態と分割ごとの集計を作る",
#   "処理": ["gold が不合格なら評価しない", "予測の版と item を確認する", "派生と同一音声は集計から除く"],
#   "引数": ["manifest_path: gold の manifest.json", "predictions: 予測の辞書"],
#   "戻り値": ["report: 版・hash・items・splits を持つ辞書"],
#   "エラー": ["gold や予測の形式が不正な場合 ValueError"]
# }
def evaluate(manifest_path: Path, predictions: dict) -> dict:
    gold = gold_set.validate(manifest_path)
    if gold["status"] == "fail":
        raise ValueError("評価データの検証に失敗しました。gold_set.py で確認してください。")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run, outputs = _check_predictions(predictions, {x["item_id"] for x in manifest["items"]})
    results, seen = [], set()
    for item in manifest["items"]:
        audio = item["audio"]
        # 派生や同じ音声を重ねて数えると、同じ収録の誤りが集計を偏らせる。
        pooled = audio["derived_from"] is None and audio["sha256"] not in seen
        # 派生を登録すると、後ろに並ぶ同じ内容の元音声が集計から外れる。
        if audio["derived_from"] is None:
            seen.add(audio["sha256"])
        scored = {task: _score(task, item, outputs.get(item["item_id"], {})) for task in TASKS}
        results.append(
            {"item_id": item["item_id"], "split": item["split"], "pooled": pooled, "tasks": scored}
        )
    return {
        "metric_version": metrics.METRIC_VERSION,
        "set_id": manifest["set_id"],
        "set_version": manifest["set_version"],
        "manifest_sha256": gold_audio.sha256_of(manifest_path),
        "gold_status": gold["status"],
        "run": run,
        "config_hash": config_hash(run),
        "items": results,
        "splits": {x: _pool([r for r in results if r["split"] == x]) for x in gold_set.SPLITS},
    }


# {
#   "責務": "_check_predictions: 予測の版・実行設定・item を確認する",
#   "処理": ["知らない item の予測は拒否する"],
#   "引数": ["predictions: 予測の辞書", "known: gold の item_id"],
#   "戻り値": ["run: 実行設定", "outputs: item_id から予測への辞書"],
#   "エラー": ["形式が不正な場合 ValueError"]
# }
def _check_predictions(predictions: object, known: set[str]) -> tuple[dict, dict]:
    if not isinstance(predictions, dict):
        raise ValueError("予測がオブジェクトではありません。")
    if predictions.get("schema_version") != PREDICTION_SCHEMA_VERSION:
        raise ValueError("予測の schema_version が対応していない版です。")
    run, outputs = predictions.get("run"), predictions.get("items")
    if not isinstance(run, dict) or not run or not isinstance(outputs, dict):
        raise ValueError("予測には空でない run と items が必要です。")
    if set(outputs) - known or any(not isinstance(x, dict) for x in outputs.values()):
        raise ValueError("予測の items が評価データと対応していません。")
    return run, outputs


# {
#   "責務": "_score: 1件の1指標について状態を決め、測れる場合は件数を出す",
#   "処理": ["正解が無ければ missing", "予測が無ければ not_run", "実行失敗は failed"],
#   "引数": ["task: 指標名", "item: gold の item", "output: その item の予測"],
#   "戻り値": ["result: status と、measured の場合の counts"],
#   "エラー": ["予測の値の形式が不正な場合 ValueError"]
# }
def _score(task: str, item: dict, output: dict) -> dict:
    name = TASKS[task]
    if name is None or item["annotations"][name]["status"] != "annotated":
        return {"status": "missing"}
    predicted = output.get(name)
    if predicted is not None and not isinstance(predicted, dict):
        raise ValueError(f"{item['item_id']}: 予測の値がオブジェクトではありません。")
    if predicted is None or predicted.get("status") == "not_run":
        return {"status": "not_run"}
    if predicted.get("status") == "failed":
        return {"status": "failed"}
    truth = item["annotations"][name]["value"]
    if predicted.get("status") != "ok":
        raise ValueError(f"{item['item_id']}: 予測の status が不正です。")
    if task == "cer":
        if not isinstance(predicted.get("text"), str):
            raise ValueError(f"{item['item_id']}: 予測の text がありません。")
        return {"status": "measured", "counts": metrics.character_counts(truth, predicted["text"])}
    if task == "boundaries":
        items = predicted.get("boundaries")
        if not isinstance(items, list):
            raise ValueError(f"{item['item_id']}: 予測の boundaries がありません。")
        return {"status": "measured", "counts": metrics.boundary_counts(truth, items)}
    frames = predicted.get("frames")
    _check_frames(item["item_id"], frames)
    return {"status": "measured", "counts": metrics.f0_counts(truth, frames)}


# {
#   "責務": "_check_frames: 予測 F0 の時刻順と有声の値を確認する",
#   "処理": ["時刻は昇順にする", "有声は正の Hz にする"],
#   "引数": ["item_id: 識別子", "frames: 予測の一覧"],
#   "戻り値": [],
#   "エラー": ["不正な場合 ValueError"]
# }
def _check_frames(item_id: str, frames: object) -> None:
    previous = -1.0
    for frame in frames if isinstance(frames, list) else [None]:
        valid = isinstance(frame, dict) and isinstance(frame.get("time"), (int, float))
        valid = valid and frame["time"] > previous and isinstance(frame.get("voiced"), bool)
        if valid and frame["voiced"]:
            hz = frame.get("hz")
            valid = isinstance(hz, (int, float)) and math.isfinite(hz) and hz > 0
        if not valid:
            raise ValueError(f"{item_id}: 予測の F0 frames が不正です。")
        previous = frame["time"]


# {
#   "責務": "_pool: 分割内の件数を足して指標にし、状態の内訳も残す",
#   "処理": ["重複でない measured だけを足す", "失敗率は実行した件数を分母にする"],
#   "引数": ["results: 同じ分割の item の結果"],
#   "戻り値": ["summary: 指標名から状態の件数・失敗率・指標への辞書"]
# }
def _pool(results: list[dict]) -> dict:
    summary = {}
    for task in TASKS:
        scored = [r["tasks"][task] for r in results if r["pooled"]]
        statuses = {s: sum(x["status"] == s for x in scored) for s in STATUSES}
        counts: dict = {}
        for result in scored:
            for key, value in result.get("counts", {}).items():
                counts[key] = counts.get(key, 0) + value
        attempted = statuses["measured"] + statuses["failed"]
        entry = {
            "statuses": statuses,
            "failure_rate": statuses["failed"] / attempted if attempted else None,
            "counts": counts,
        }
        if counts and task == "f0":
            entry["rates"] = metrics.f0_rates(counts)
        if counts and task == "cer":
            total = counts["characters"]
            entry["rates"] = {"cer": counts["errors"] / total if total else None}
        if counts and task == "boundaries":
            entry["rates"] = metrics.boundary_rates(counts)
        summary[task] = entry
    return summary


# {
#   "責務": "main: manifest と予測を読み、報告を JSON で出力する",
#   "処理": ["評価する", "出力先があれば保存する"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は評価完了、2 は入力の不正"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args(argv)
    try:
        predictions = json.loads(arguments.predictions.read_text(encoding="utf-8"))
        report = evaluate(arguments.manifest, predictions)
    except (OSError, ValueError):
        # 非公開素材の内容を出さないため、例外の詳細は表示しない。
        print("評価できません。評価データと予測の形式を確認してください。", file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
