from __future__ import annotations

import contextlib
import importlib
import json
import signal
import sys
import traceback

# SIGTERMを一度受け付けたかどうか。回収中の再送で後始末が途中で止まらないようにする。
_stop_requested = False


def _configure_stdio() -> None:
    # PyInstaller化したWindows workerをPowerShell等から直接起動しても、
    # 日本語JSONとログが既定コードページへ落ちないよう明示的にUTF-8へ固定する。
    for stream, errors in (
        (sys.stdin, "strict"),
        (sys.stdout, "strict"),
        (sys.stderr, "backslashreplace"),
    ):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors=errors)


# {
#   責務: [_request_cancellation_on_sigterm: SIGTERMを取消として扱い、実行中のTrainerを子孫ごと回収させる]
#   処理: [初回のSIGTERMで SystemExit(128 + シグナル番号) を送出する。送出は run_reclaiming の待機中に起きるため、既存の except BaseException 経路で kill_tree が走る。2回目以降は無視する]
#   引数: [signum: 受け取ったシグナル番号, frame: 割り込まれたフレーム(未使用)]
#   戻り値: [なし(初回は例外を送出する)]
#   エラー: [SystemExit(143) を送出する。通常の Exception では捕捉されず、後始末の後に終了する]
#   補足: [既定の SIGTERM は終了処理を走らせず、孫が残る。この関数で取消経路へ変換する]
# }
def _request_cancellation_on_sigterm(signum, frame) -> None:
    global _stop_requested
    if _stop_requested:
        return
    _stop_requested = True
    raise SystemExit(128 + signum)


# {
#   責務: [_install_sigterm_handler: 作業者の起動時にSIGTERMの取消ハンドラを登録する]
#   処理: [signal.signal で SIGTERM を _request_cancellation_on_sigterm へ置き換える]
#   引数: [なし]
#   戻り値: [なし]
#   エラー: [メインスレッド以外から呼ばれた場合は ValueError を握りつぶし、既定動作のまま続ける]
#   補足: [Windowsでの SIGTERM 配送方式は本環境では未検証]
# }
def _install_sigterm_handler() -> None:
    global _stop_requested
    _stop_requested = False
    try:
        signal.signal(signal.SIGTERM, _request_cancellation_on_sigterm)
    except ValueError:
        pass


COMMANDS = {
    "preprocess_audio": ("preprocessing", "preprocess_audio"),
    "analyze_speakers": ("speaker_analysis", "analyze_speakers"),
    "classify_content": ("content_classification", "classify_content"),
    "extract_universal_features": ("universal_features", "extract_universal_features"),
    "forced_alignment_preflight": ("mfa_alignment", "check_forced_alignment_runtime"),
    "remeasure_changed_segments": ("mfa_remeasure", "remeasure_changed_segments"),
    "prepare_diffsinger_acoustic": ("diffsinger_acoustic_input", "prepare_diffsinger_acoustic"),
    "prepare_diffsinger_duration": ("diffsinger_duration_input", "prepare_diffsinger_duration"),
    "prepare_diffsinger_variance": ("diffsinger_variance_input", "prepare_diffsinger_variance"),
    "binarize_diffsinger": ("diffsinger_binarize", "binarize_diffsinger"),
    "binarize_diffsinger_duration": (
        "diffsinger_duration_binarize",
        "binarize_diffsinger_duration",
    ),
    "binarize_diffsinger_variance": (
        "diffsinger_variance_binarize",
        "binarize_diffsinger_variance",
    ),
    "fetch_vocoder": ("vocoder_weights", "fetch_vocoder"),
    "list_models": ("model_catalog", "list_models"),
    "train_diffsinger": ("diffsinger_training", "train_diffsinger"),
    "train_style_bert_vits2": ("style_bert_vits2_training", "train_style_bert_vits2"),
    "verify_singing_model": ("singing_inference", "verify_singing_model"),
    "verify_talk_model": ("style_bert_vits2_inference", "verify_talk_model"),
    "compare_checkpoints": ("checkpoint_comparison", "compare_checkpoints_command"),
    "generate_phoneme_candidate": ("phoneme_supplement", "generate_phoneme_candidate"),
    "phoneme_supplement_preflight": ("runtime_preflight", "check_phoneme_supplement_runtime"),
    "review_transcript": ("transcript_correction", "review_transcript"),
    "build_completion_dataset": ("completion_dataset", "build_completion_dataset_command"),
}


def main() -> None:
    _configure_stdio()
    _install_sigterm_handler()
    line = sys.stdin.readline()
    if not line:
        return
    request_id = "unknown"
    try:
        request = json.loads(line)
        if not isinstance(request, dict) or not isinstance(request.get("request_id"), str):
            raise ValueError("要求IDがありません。")
        request_id = request["request_id"]
        command = request.get("command")
        payload = request.get("payload")
        if not isinstance(command, str) or command not in COMMANDS or not isinstance(payload, dict):
            raise ValueError("コマンドまたは要求データが不正です。")
        module, function = COMMANDS[command]
        with contextlib.redirect_stdout(sys.stderr):
            handler = getattr(importlib.import_module("." + module, __package__), function)
            result = handler(payload)
        response = json.dumps(
            dict(request_id=request_id, status="ok", result=result, error=None),
            ensure_ascii=False,
            allow_nan=False,
        )
    except Exception as exception:
        traceback.print_exc(file=sys.stderr)
        response = json.dumps(
            dict(request_id=request_id, status="error", result=None, error=str(exception)),
            ensure_ascii=False,
            allow_nan=False,
        )
    sys.stdout.write(response + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
