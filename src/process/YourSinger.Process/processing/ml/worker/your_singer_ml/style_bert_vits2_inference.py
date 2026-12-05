from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .process_tree import run_reclaiming
from .style_bert_vits2_bundle import SOURCE_REVISION, StyleBertVits2Bundle
from .style_bert_vits2_runtime import isolated_environment

BERT_DIRECTORY = "bert/deberta-v2-large-japanese-char-wwm"
DEFAULT_TIMEOUT_SECONDS = 600
# 公式の推論APIは読み込み時にpyworldを要求します。学習だけの古いruntimeには入っていません。
PYWORLD_DIRECTORY = "runtime/Lib/site-packages/pyworld"
VERIFICATION_SEED = 0


# {
#   責務: [parse_sentences: 検証する文の指定が、保存名として安全な形か確認する]
#   引数: [value: id と text の一覧]
#   戻り値: [sentences: 確認済みの一覧]
#   エラー: [空・重複id・保存名に使えないid・空の文は ValueError]
# }
def parse_sentences(value) -> list[dict]:
    if not isinstance(value, list) or not value:
        raise ValueError("検証する文がありません。")
    seen: set[str] = set()
    sentences = []
    for item in value:
        identifier = item.get("id") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", identifier)
            or identifier.lower() in seen
            or not isinstance(text, str)
            or not text.strip()
        ):
            raise ValueError("検証する文の指定が不正です。")
        seen.add(identifier.lower())
        sentences.append(dict(id=identifier, text=text))
    return sentences


# {
#   責務: [runtime_problem: 固定版の専用runtimeが使える状態かを調べる]
#   引数: [trainer: 同梱公式ソース]
#   戻り値: [problem: 使えない理由。使えるなら None]
# }
def runtime_problem(trainer: Path) -> str | None:
    required = (trainer / "runtime" / "python.exe", trainer / "style_bert_vits2" / "constants.py")
    if not all(path.is_file() for path in required) or not (trainer / BERT_DIRECTORY).is_dir():
        return "Style-Bert-VITS2 2.7.0の専用runtime・公式ソース・日本語BERTが同梱されていません。"
    if not (trainer / PYWORLD_DIRECTORY).is_dir():
        return "読み上げに必要なpyworldが専用runtimeにありません。専用runtimeを再構築してください。"
    try:
        StyleBertVits2Bundle(trainer).validate()
    except (OSError, ValueError) as exception:
        return str(exception)
    return None


# {
#   責務: [verify_talk_model: 学習済みトークモデルを固定版の専用runtimeで読み込み、指定の文を読み上げる]
#   処理: [1: 入力を確認する 2: runtimeの有無を調べる 3: 専用Pythonを子プロセスごと管理して起動する 4: 報告を返す]
#   引数: [payload: trainer_root・model_dir・weights_path・output_dir・sentences・speaker(省略可)・timeout_seconds(省略可)]
#   戻り値: [result: status は completed / runtime_unavailable / inference_failed。音声の合否はここでは判定しない]
#   副作用: [output_dir(新規)へ要求・ログ・WAV・report.jsonを書く]
#   エラー: [入力の不備や既存の出力先は例外にする]
# }
def verify_talk_model(payload: dict) -> dict:
    trainer = Path(payload["trainer_root"]).resolve()
    model = Path(payload["model_dir"]).resolve()
    weights = Path(payload["weights_path"]).resolve()
    output = Path(payload["output_dir"]).resolve()
    sentences = parse_sentences(payload.get("sentences"))
    if weights.parent != model or weights.suffix != ".safetensors":
        raise ValueError("検証する重みはモデルフォルダ内のsafetensorsを指定してください。")
    if output == trainer or trainer in output.parents:
        raise ValueError("検証の出力先はTrainer資源の外へ配置してください。")
    problem = runtime_problem(trainer)
    if problem is not None:
        return dict(status="runtime_unavailable", reason=problem)
    output.mkdir(parents=True, exist_ok=False)
    (output / "request.json").write_text(
        json.dumps(
            dict(
                model_dir=str(model),
                weights_path=str(weights),
                sentences=sentences,
                speaker=payload.get("speaker"),
                seed=VERIFICATION_SEED,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    python = trainer / "runtime" / "python.exe"
    entry = Path(__file__).with_name("style_bert_vits2_inference_entry.py")
    log_path = output / "inference.log"
    base = dict(log_path=str(log_path), target_revision=SOURCE_REVISION)
    try:
        with log_path.open("wb") as log:
            completed = run_reclaiming(
                [str(python), str(entry), str(trainer), str(output)],
                timeout=payload.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS,
                cwd=output,
                env=isolated_environment(output, trainer, python),
                check=False,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    except TimeoutError as exception:
        return dict(base, status="inference_failed", reason=str(exception))
    report = output / "report.json"
    if completed.returncode != 0 or not report.is_file():
        return dict(
            base,
            status="inference_failed",
            reason=f"推論が終了コード{completed.returncode}で失敗しました。",
        )
    return dict(base, status="completed", **json.loads(report.read_text(encoding="utf-8")))
