"""既存のDuration入力に対して、公式DiffSingerのDuration variance binarizationをCPUで実行し、結果をresult.jsonへ書く開発用スクリプト。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/process/YourSinger.Process/processing/ml/worker"))

from your_singer_ml import diffsinger_duration_binarize  # noqa: E402

DEFAULT_TRAINER = Path("/home/user/openvpi/diffsinger")
DEFAULT_PYTHON = ROOT / "artifacts/diffsinger-venv/bin/python"
DEFAULT_OUTPUT = ROOT / "artifacts/duration-binarize-check"
ARTIFACTS = ROOT / "artifacts"


# {
#   責務: [make_trainer_shim: 公式ソースを、worker が期待する trainer_root の形(runtime/python.exe と source/)で見せる]
#   処理: [
#     1: runtime/python.exe を、専用Pythonを exec する小さなシェルラッパーとして作る(pyvenv.cfg を正しく解決するため、シンボリックリンクにしない)
#     2: source を公式ソースへのシンボリックリンクにする(既にあれば作らない)
#   ]
#   引数: [output_dir: 出力先(artifacts 配下), trainer_root: 公式DiffSingerのソース, python: CPU実行に使うPython]
#   戻り値: [trainer_root の shim パス]
#   副作用: [output_dir/trainer-root 以下にファイルとシンボリックリンクを作る]
# }
def make_trainer_shim(output_dir: Path, trainer_root: Path, python: Path) -> Path:
    shim = output_dir / "trainer-root"
    runtime = shim / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    wrapper = runtime / "python.exe"
    # venv の pyvenv.cfg は実行ファイルの見た目のパスから探すため、解決せず絶対パスのまま exec する。
    python = python.absolute()
    if not python.is_file():
        raise FileNotFoundError(f"CPU実行用Pythonがありません: {python}")
    wrapper.write_text(f'#!/bin/sh\nexec "{python}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    source = shim / "source"
    if not source.exists():
        source.symlink_to(trainer_root.resolve(strict=True))
    return shim


# {
#   責務: [run_check: 既存のDuration入力(duration-input)を持つ歌唱jobに、公式binarizationを実行する]
#   処理: [
#     1: job_dir から project_root と job_id を導き、trainer_root の shim を用意する
#     2: diffsinger_duration_binarize.binarize_diffsinger_duration を、子孫プロセスごと実行する
#     3: 成功・失敗のどちらでも、結果を output_dir/result.json に書く
#   ]
#   引数: [job_dir: <project>/training/diffsinger/<job_id> の形の歌唱job, output_dir: 結果の出力先(artifacts 配下), trainer_root, python, timeout: 段階のタイムアウト秒]
#   戻り値: [exit_code: 公式binarizationが成功し binary ができれば0、それ以外は1]
#   副作用: [job_dir/duration-training.yaml・binary-duration を書く(既存なら拒否)、output_dir/trainer-root と result.json を書く]
#   エラー: [job_dir の形が不正、output_dir が artifacts 外の場合は例外で終了する(結果ファイルは作らない)]
# }
def run_check(
    job_dir: Path, output_dir: Path, trainer_root: Path, python: Path, timeout: int
) -> int:
    if job_dir.parent.name != "diffsinger" or job_dir.parent.parent.name != "training":
        raise ValueError("job_dir は <project>/training/diffsinger/<job_id> の形にしてください。")
    output_dir = output_dir.resolve()
    if not output_dir.resolve().is_relative_to(ARTIFACTS.resolve()):
        raise ValueError("出力先は artifacts 配下にしてください。")
    output_dir.mkdir(parents=True, exist_ok=True)
    shim = make_trainer_shim(output_dir, trainer_root, python)
    payload = dict(
        project_root=str(job_dir.parents[2]),
        job_id=job_dir.name,
        trainer_root=str(shim),
        speaker_id="duration-check",
        stage_timeout_seconds=timeout,
    )
    result: dict = dict(
        job_dir=str(job_dir),
        trainer_root=str(shim),
        python=str(python),
        timeout_seconds=timeout,
    )
    exit_code = 1
    try:
        summary = diffsinger_duration_binarize.binarize_diffsinger_duration(payload)
        binary_dir = Path(summary["binary_data_dir"])
        result.update(
            ok=True,
            summary=summary,
            held_count=summary["held_count"],
            item_count=summary["item_count"],
            binary_data_dir=summary["binary_data_dir"],
            binary_files=sorted(p.name for p in binary_dir.iterdir()),
        )
        exit_code = 0
    except Exception as error:  # noqa: BLE001 - 失敗内容を結果に残して非0で返す
        tail = traceback.format_exception(error)[-8:]
        result.update(
            ok=False,
            error_type=type(error).__name__,
            error_message=str(error),
            traceback_tail="".join(tail).splitlines(),
        )
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print("ok:", result["ok"], "exit code:", exit_code)
    return exit_code


# {
#   責務: [main: コマンドライン引数を読み、Duration入力のbinarization確認を実行する]
#   引数: [なし(コマンドライン: --job-dir, --output-dir, --trainer-root, --python, --timeout)]
#   戻り値: [exit_code: 0は公式binarizationが成功しbinaryができたとき、1はそれ以外]
#   副作用: [run_check と同じ]
# }
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--job-dir",
        type=Path,
        required=True,
        help="歌唱jobの領域(<project>/training/diffsinger/<job_id>。duration-input を含む)",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT, help="出力先(artifacts以下)"
    )
    parser.add_argument("--trainer-root", type=Path, default=DEFAULT_TRAINER)
    parser.add_argument("--python", type=Path, default=DEFAULT_PYTHON)
    parser.add_argument("--timeout", type=int, default=1800, help="段階のタイムアウト秒")
    args = parser.parse_args()
    os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
    return run_check(
        args.job_dir.resolve(strict=True),
        args.output_dir,
        args.trainer_root.resolve(strict=True),
        args.python,
        args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
