"""評価データへ文字起こし(CER) Baseline を実行し、evaluate.py 互換の予測JSONを作る。"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Callable
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import PREDICTION_SCHEMA_VERSION  # noqa: E402
from gold_audio import sha256_of  # noqa: E402

NOT_RUN_STAGES = ("separation", "f0", "speaker", "classifier")


# {
#   "責務": "_verify_audio: 評価音声が存在し manifest の SHA-256 と一致するか確認する",
#   "引数": ["audio_path: 音声パス", "expected_sha256: manifest記録のSHA-256"],
#   "エラー": ["欠損や改変がある場合は ValueError"]
# }
def _verify_audio(audio_path: Path, expected_sha256: str | None) -> None:
    if not audio_path.is_file():
        raise FileNotFoundError("評価音声が見つかりません。")
    if expected_sha256 and sha256_of(audio_path) != expected_sha256:
        raise ValueError("評価音声の SHA-256 が manifest と一致しません。")


# {
#   "責務": "run_baseline: 全 item へ文字起こしを実行し、evaluate.py 互換の予測JSONを返す",
#   "処理": ["transcriber未指定かつモデル不在なら not_run を記録する", "各itemでSHA-256検証後に実行する", "例外時は型名のみを記録する"],
#   "引数": ["manifest_path: gold manifest.json", "transcriber: 音声パスから文字列を返す実行器", "model_name: 記録するモデル名", "model_revision: 記録する版"],
#   "戻り値": ["predictions: evaluate.py互換辞書"]
# }
def run_baseline(
    manifest_path: Path,
    transcriber: Callable[[Path], str] | None = None,
    model_name: str = "faster-whisper",
    model_revision: str | None = None,
) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    items: dict[str, dict] = {}
    for item in manifest["items"]:
        item_id = item["item_id"]
        if transcriber is None:
            items[item_id] = {"transcript": {"status": "not_run", "reason": "model_missing"}}
            continue
        audio_info = item["audio"]
        audio_path = manifest_path.parent / audio_info["path"]
        try:
            _verify_audio(audio_path, audio_info.get("sha256"))
            text = transcriber(audio_path)
            if not isinstance(text, str):
                raise TypeError("文字起こし結果が文字列ではありません。")
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            items[item_id] = {"transcript": {"status": "failed", "error": type(error).__name__}}
            continue
        items[item_id] = {"transcript": {"status": "ok", "text": text}}

    run = {
        "pipeline": "baseline-v1-transcript-cer",
        "revisions": {
            "model_name": model_name,
            "model_revision": model_revision or "unavailable",
            "python": platform.python_version(),
        },
        "settings": {"model_name": model_name},
        "stages_not_run": list(NOT_RUN_STAGES),
    }
    return {"schema_version": PREDICTION_SCHEMA_VERSION, "run": run, "items": items}


# {
#   "責務": "main: 文字起こし Baseline 予測JSONを生成して保存する",
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model-name", default="faster-whisper")
    parser.add_argument("--model-revision", default=None)
    arguments = parser.parse_args(argv)
    predictions = run_baseline(
        arguments.manifest,
        transcriber=None,
        model_name=arguments.model_name,
        model_revision=arguments.model_revision,
    )
    arguments.output.write_text(
        json.dumps(predictions, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
