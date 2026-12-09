"""補完エンジンを worker の要求(build_completion_dataset)から呼び出す受け口。

純粋関数の completion_engine を、要求データの検証と結果の整形だけで包む。
ファイルやモデルには触れず、同じ要求なら同じ結果を返す。
"""

from __future__ import annotations

from .completion_engine import build_completion_dataset


# {
#   "責務": {"build_completion_dataset": "worker 要求の payload を検証し、補完エンジンで学習候補を作る"},
#   "処理": [
#     "segments が配列か確認する",
#     "enabled が真偽値か確認する",
#     "core_phonemes が配列か確認する",
#     "label_corrections は省略時に空配列とする",
#     "補完エンジンへ渡し、結果を返す"
#   ],
#   "引数": {"payload": "segments, enabled, core_phonemes, 任意で label_corrections を持つ dict"},
#   "戻り値": {"result": "build_completion_dataset の結果（指紋・区間・学習候補・推定・要約）"},
#   "エラー": {"ValueError": "payload の型や必須項目が不正な場合"},
#   "副作用": ["なし（ファイル・ネットワーク・乱数を使わない）"]
# }
def build_completion_dataset_command(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("補完データの要求が不正です。")
    segments = payload.get("segments")
    if not isinstance(segments, list):
        raise ValueError("segments は配列で指定してください。")
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise ValueError("enabled は真偽値で指定してください。")
    core_phonemes = payload.get("core_phonemes")
    if not isinstance(core_phonemes, list):
        raise ValueError("core_phonemes は配列で指定してください。")
    label_corrections = payload.get("label_corrections", [])
    if not isinstance(label_corrections, list):
        raise ValueError("label_corrections は配列で指定してください。")
    return build_completion_dataset(
        segments,
        enabled=enabled,
        core_phonemes=core_phonemes,
        label_corrections=label_corrections,
    )
