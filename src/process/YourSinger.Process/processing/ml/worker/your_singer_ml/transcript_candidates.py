from __future__ import annotations

import copy
import difflib
import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

# SNRがこの値未満の入力から得た一致は、低SNRの観測として確証扱いにしない。
LOW_SNR_DB = 10.0
# 現行のavg_logprobは確率校正を経ていないため、常にこの状態で保存する。
CALIBRATION_STATUS = "uncalibrated"
# 長音記号の表記ゆれ。NFKC後に残るものを長音記号「ー」へそろえる。
_LONG_VOWEL_VARIANTS = ("〜", "~", "−", "-", "―")


# {
#   "責務": {"normalize_japanese_text": "比較用に日本語文字列の表記ゆれをそろえる（原文は変更しない）"},
#   "処理": [
#     "NFKCで全角英数字・半角カナ・互換の長音記号をそろえる",
#     "長音記号の表記ゆれを「ー」へ置き換える",
#     "空白・句読点・記号を除き、カタカナをひらがなへ寄せる"
#   ],
#   "引数": {"text": "正規化する文字列（Noneは空文字として扱う）"},
#   "戻り値": {"normalized": "比較専用の正規化文字列"},
#   "補足": [
#     "漢字は読みに変換しない。漢字と仮名の同一読みの照合は音素化の段階で行う。",
#     "ハイフンも長音として扱うため、歌詞内の区切りとしての使用は想定しない。"
#   ]
# }
def normalize_japanese_text(text: str) -> str:
    # NFKCで全角英数字や半角カナ、互換用の長音記号をそろえる。
    value = unicodedata.normalize("NFKC", text or "")
    for variant in _LONG_VOWEL_VARIANTS:
        value = value.replace(variant, "ー")

    chars: list[str] = []
    for ch in value:
        category = unicodedata.category(ch)
        # 空白・句読点・記号（♪など）は読みに影響しないため比較から除く。
        if ch.isspace() or category[0] in ("P", "S"):
            continue
        code = ord(ch)
        # カタカナ（ァ〜ヶ）をひらがなへ寄せ、キッテときってを同じ読みとして比べられるようにする。
        if 0x30A1 <= code <= 0x30F6:
            ch = chr(code - 0x60)
        chars.append(ch)
    return "".join(chars)


# {
#   "責務": {"TranscriptCandidate": "1つの入力音声に1つのASR方式を当てた文字起こし候補の記録"},
#   "フィールド": {
#     "source_kind": "raw・sep・cleanedのいずれかの入力種別",
#     "input_audio_sha256": "認識に使った候補音声のSHA-256",
#     "model_id": "ASR方式の識別子。同一方式の別入力は1票として数える",
#     "model_revision": "モデル版。不明なら未固定と分かる文字列",
#     "text": "認識結果の原文",
#     "score_kind": "生スコアの種類（例: avg_logprob）。無ければNone",
#     "score_value": "生スコアの値。確率ではない",
#     "input_snr_db": "入力のSNR（dB）。不明ならNone",
#     "alignment_units": "ASR単語の文字列と開始・終了時刻の一覧"
#   },
#   "処理": [
#     "候補の内容から決定的な候補IDを作る",
#     "正規化文字列・生スコア・校正状態を含む記録へ変換する"
#   ],
#   "補足": [
#     "生スコアは正解確率ではない。calibration_statusは常にuncalibratedとする。"
#   ]
# }
@dataclass
class TranscriptCandidate:
    source_kind: str
    input_audio_sha256: str
    model_id: str
    model_revision: str
    text: str
    score_kind: str | None = None
    score_value: float | None = None
    input_snr_db: float | None = None
    alignment_units: list[dict] = field(default_factory=list)

    # {
    #   "責務": {"candidate_id": "候補の内容から決まる決定的な識別子を返す"},
    #   "処理": ["入力種別・入力hash・方式・版・原文をJSON化してSHA-256の先頭16桁にする"],
    #   "戻り値": {"candidate_id": "16桁の16進文字列"}
    # }
    @property
    def candidate_id(self) -> str:
        # 同じ入力・同じ方式・同じ版・同じ文字列は同じIDになり、重複を1候補として扱える。
        key = json.dumps(
            [
                self.source_kind,
                self.input_audio_sha256,
                self.model_id,
                self.model_revision,
                self.text,
            ],
            ensure_ascii=False,
        )
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    # {
    #   "責務": {"to_record": "候補を保存用の辞書へ変換する"},
    #   "処理": [
    #     "生スコアがあれば校正状態uncalibratedを付けて格納する",
    #     "比較用の正規化文字列を添える"
    #   ],
    #   "戻り値": {"record": "候補の保存用辞書。確率を表すキーは含まない"}
    # }
    def to_record(self) -> dict:
        score = None
        if self.score_kind is not None and self.score_value is not None:
            score = {
                "kind": self.score_kind,
                "value": float(self.score_value),
                "calibration_status": CALIBRATION_STATUS,
            }
        return {
            "candidate_id": self.candidate_id,
            "source_kind": self.source_kind,
            "input_audio_sha256": self.input_audio_sha256,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "text": self.text,
            "normalized_text": normalize_japanese_text(self.text),
            "score": score,
            "input_snr_db": self.input_snr_db,
            "alignment_units": [dict(unit) for unit in self.alignment_units],
        }


# {
#   "責務": {"TranscriptSource": "ASR方式を差し替えるための取り決め。faster-whisper以外の方式や辞書制約付きの方式を追加できる"},
#   "フィールド": {
#     "model_id": "ASR方式の識別子",
#     "model_revision": "モデル版"
#   },
#   "処理": ["音声ファイルを受け取り、文字列・生の平均logprob・単語時刻を返す"]
# }
class TranscriptSource(Protocol):
    model_id: str
    model_revision: str

    # {
    #   "責務": {"transcribe": "1つの候補音声から文字起こしを得る"},
    #   "処理": ["実装ごとの認識を行い、文字列・生スコア・単語時刻を返す"],
    #   "引数": {"audio_path": "認識する候補音声"},
    #   "戻り値": {"result": "認識文字列、生の平均logprobまたはNone、ASR単語時刻の3要素"},
    #   "エラー": {"例外": "認識に失敗した場合。呼出元がその候補だけ失敗として記録する"}
    # }
    def transcribe(self, audio_path: Path) -> tuple[str, float | None, list[dict]]: ...


# {
#   "責務": {"collect_candidates": "全ASR方式を全入力へ当て、候補と失敗を分けて返す"},
#   "処理": [
#     "入力ごとに全方式を実行する",
#     "方式の失敗は失敗記録に残し、他の候補は保持する",
#     "成功した結果を入力hashと種別付きの候補にする"
#   ],
#   "引数": {
#     "sources": "ASR方式の一覧",
#     "inputs": "source_kind・audio_path・input_audio_sha256・任意のinput_snr_dbを持つ入力の一覧"
#   },
#   "戻り値": {"candidates": "成功した候補の一覧", "failures": "失敗した方式・入力の記録一覧"},
#   "エラー": {"個別の例外": "失敗記録へ移し、この関数からは送出しない"}
# }
def collect_candidates(
    sources: list[TranscriptSource], inputs: list[dict]
) -> tuple[list[TranscriptCandidate], list[dict]]:
    candidates: list[TranscriptCandidate] = []
    failures: list[dict] = []
    for item in inputs:
        for source in sources:
            try:
                text, avg_logprob, units = source.transcribe(Path(item["audio_path"]))
            except Exception as error:
                # 失敗を成功扱いにせず、どの方式・入力で失敗したかを残す。
                failures.append(
                    {
                        "source_kind": item["source_kind"],
                        "model_id": source.model_id,
                        "reason": str(error),
                    }
                )
                continue
            candidates.append(
                TranscriptCandidate(
                    source_kind=item["source_kind"],
                    input_audio_sha256=item["input_audio_sha256"],
                    model_id=source.model_id,
                    model_revision=source.model_revision,
                    text=text,
                    score_kind="avg_logprob" if avg_logprob is not None else None,
                    score_value=avg_logprob,
                    input_snr_db=item.get("input_snr_db"),
                    alignment_units=list(units or []),
                )
            )
    return candidates, failures


# {
#   "責務": {"_alignment_status": "ASR単語の音素をつないだ結果が候補全体の音素列と一致するかを、成功か失敗の理由付きで調べる"},
#   "処理": [
#     "時刻の長さが0以下の単語を除く",
#     "有効な単語が無い・音素列が空なら、その理由を付けて失敗とする",
#     "各単語の文字列を音素化してつなぎ、全体の音素列と比べる"
#   ],
#   "引数": {
#     "units": "ASR単語と時刻の一覧",
#     "phonemes": "候補全体の音素列",
#     "phonemize": "文字列を音素列へ変換する関数"
#   },
#   "戻り値": {"status": "aligned・failedのいずれか", "reason": "成功はaligned、失敗は no_units・no_valid_units・no_phonemes・phoneme_mismatchのいずれか"},
#   "補足": ["音素化の例外は握りつぶさず呼出元へ送る。"]
# }
def _alignment_status(
    units: list[dict], phonemes: list[str], phonemize: Callable[[str], list[str]]
) -> tuple[str, str]:
    if not units:
        return "failed", "no_units"
    valid = [
        unit
        for unit in units
        if float(unit.get("end_sec", 0.0)) > float(unit.get("start_sec", 0.0))
    ]
    if not valid:
        return "failed", "no_valid_units"
    if not phonemes:
        return "failed", "no_phonemes"
    joined: list[str] = []
    for unit in valid:
        joined.extend(phonemize(normalize_japanese_text(str(unit.get("text", "")))))
    if joined != phonemes:
        return "failed", "phoneme_mismatch"
    return "aligned", "aligned"


# {
#   "責務": {"_units_match_phonemes": "ASR単語の音素が候補全体の音素列と一致するかを真偽で返す"},
#   "処理": ["_alignment_statusの結果が成功かどうかを返す"],
#   "引数": {
#     "units": "ASR単語と時刻の一覧",
#     "phonemes": "候補全体の音素列",
#     "phonemize": "文字列を音素列へ変換する関数"
#   },
#   "戻り値": {"matched": "一致すればTrue"}
# }
def _units_match_phonemes(
    units: list[dict], phonemes: list[str], phonemize: Callable[[str], list[str]]
) -> bool:
    status, _ = _alignment_status(units, phonemes, phonemize)
    return status == "aligned"


# {
#   "責務": {"_phoneme_difference": "基準の音素列と別グループの音素列の違いを列挙する"},
#   "処理": [
#     "差分オペコードを求める",
#     "等しくない区間を基準側と比較側の音素で記録する"
#   ],
#   "引数": {
#     "selected": "基準の音素列",
#     "other": "比較する音素列"
#   },
#   "戻り値": {"differences": "op・selected・otherを持つ差分の一覧"}
# }
def _phoneme_difference(selected: list[str], other: list[str]) -> list[dict]:
    matcher = difflib.SequenceMatcher(None, selected, other, autojunk=False)
    return [
        {"op": tag, "selected": selected[i1:i2], "other": other[j1:j2]}
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]


# {
#   "責務": {"_group_by_reading": "候補を音素列（読み）ごとのグループにまとめ、同一ASR方式の重複を1票にする"},
#   "処理": [
#     "空文字の候補と同一candidate_idの重複を除く",
#     "正規化文字列を音素化し、同じ音素列の候補を1グループにまとめる",
#     "グループごとに票数（方式と版の組の数）と単語整合の有無を記録する",
#     "候補ごとに音素整合の成功・失敗と理由を記録する"
#   ],
#   "引数": {
#     "candidates": "文字起こし候補",
#     "phonemize": "文字列を音素列へ変換する関数"
#   },
#   "戻り値": {"groups": "音素・候補・票数・整合の有無・候補ごとの整合結果を持つグループの一覧"},
#   "補足": ["単語整合は同じASRの時刻から作られるため、票数には加えない。"]
# }
def _group_by_reading(
    candidates: list[TranscriptCandidate], phonemize: Callable[[str], list[str]]
) -> list[dict]:
    unique: dict[str, TranscriptCandidate] = {}
    for candidate in candidates:
        if not normalize_japanese_text(candidate.text):
            continue
        unique.setdefault(candidate.candidate_id, candidate)

    groups: dict[tuple, dict] = {}
    for candidate in unique.values():
        normalized = normalize_japanese_text(candidate.text)
        phones = list(phonemize(normalized))
        # 音素が得られない場合は正規化文字列そのものを鍵にして別グループとして残す。
        key = tuple(phones) if phones else ("text", normalized)
        group = groups.setdefault(
            key,
            {
                "phonemes": phones,
                "normalized_text": normalized,
                "candidates": [],
                "backends": set(),
                "alignment_supported": False,
                "candidate_alignments": [],
            },
        )
        group["candidates"].append(candidate)
        group["backends"].add((candidate.model_id, candidate.model_revision))
        status, reason = _alignment_status(candidate.alignment_units, phones, phonemize)
        if status == "aligned":
            group["alignment_supported"] = True
        group["candidate_alignments"].append(
            {
                "candidate_id": candidate.candidate_id,
                "source_kind": candidate.source_kind,
                "model_id": candidate.model_id,
                "alignment_status": status,
                "alignment_reason": reason,
                "selected": False,
            }
        )
    return list(groups.values())


# {
#   "責務": {"evaluate_candidates": "文字起こし候補の一致を観測として評価し、採用・要確認・未解決を決める"},
#   "処理": [
#     "候補を音素列ごとのグループにまとめ、票数を数える",
#     "1グループなら票数と低SNRから採用または要確認を決める",
#     "複数グループなら多数の方式が支持する候補だけを要確認として残し、同数なら未解決とする",
#     "歌詞教師に使ってよいかと、音声特徴に使えるかを分けて返す"
#   ],
#   "引数": {
#     "candidates": "同じ区間の文字起こし候補一覧",
#     "phonemize": "日本語文字列を音素列へ変換する関数"
#   },
#   "戻り値": {
#     "result": "decision（agreed・needs_review・unresolved）、reasons、選択候補、票数、グループ、accuracy、usable_for"
#   },
#   "補足": [
#     "accuracyは常に未計測。一致は正解の証明ではない。",
#     "音声は歌詞が不明でも音声特徴に使えるため、voice_featuresは常にTrueにする。"
#   ]
# }
def evaluate_candidates(
    candidates: list[TranscriptCandidate], phonemize: Callable[[str], list[str]]
) -> dict:
    groups = _group_by_reading(candidates, phonemize)
    if not groups:
        return _evaluation(
            decision="unresolved",
            reasons=["no_text"],
            selected=None,
            votes=0,
            groups=[],
            selection_reason="no_text",
            candidate_alignments=[],
        )

    # 票数が多い順に並べ、同数なら単語整合のあるグループを先にする。
    groups.sort(
        key=lambda g: (-len(g["backends"]), not g["alignment_supported"], g["normalized_text"])
    )
    top = groups[0]
    top_votes = len(top["backends"])
    second_votes = len(groups[1]["backends"]) if len(groups) > 1 else 0

    reasons: list[str] = []
    selection_reason = "candidates_disagree"
    if top["alignment_supported"]:
        reasons.append("alignment_supported")
    low_snr = any(
        c.input_snr_db is not None and c.input_snr_db < LOW_SNR_DB for c in top["candidates"]
    )

    if len(groups) == 1:
        if top_votes >= 2:
            reasons.append("independent_backends_agree")
        else:
            reasons.append("single_backend")
        if low_snr:
            reasons.append("low_snr")
        decision = "agreed" if top_votes >= 2 and not low_snr else "needs_review"
        selected = top
        selection_reason = "independent_backends_agree" if top_votes >= 2 else "single_backend"
    elif top_votes >= 2 and top_votes > second_votes:
        # 多数の独立方式が支持する候補だけを、確認が必要な候補として残す。
        reasons.extend(["candidates_disagree", "majority_backend_support"])
        if low_snr:
            reasons.append("low_snr")
        decision = "needs_review"
        selected = top
        selection_reason = "majority_backend_support"
    else:
        reasons.append("candidates_disagree")
        decision = "unresolved"
        selected = None
        selection_reason = "no_majority"

    group_views = [_group_view(group, top) for group in groups]
    selected_candidate = min(top["candidates"], key=lambda c: c.candidate_id) if selected else None
    # 選ばれた候補だけselectedを真にし、候補ごとの整合結果を候補ID順に並べる。
    selected_id = selected_candidate.candidate_id if selected_candidate else None
    alignments = sorted(
        (
            {**item, "selected": item["candidate_id"] == selected_id}
            for group in groups
            for item in group["candidate_alignments"]
        ),
        key=lambda item: item["candidate_id"],
    )
    return _evaluation(
        decision=decision,
        reasons=reasons,
        selected=selected_candidate,
        votes=top_votes,
        groups=group_views,
        selection_reason=selection_reason,
        candidate_alignments=alignments,
    )


# {
#   "責務": {"_group_view": "グループを結果表示用の辞書へ変換し、基準との音素差分を付ける"},
#   "処理": [
#     "候補IDを整列して並べる",
#     "基準グループ以外には基準との音素差分を添える"
#   ],
#   "引数": {
#     "group": "対象グループ",
#     "top": "基準となる最有力グループ"
#   },
#   "戻り値": {"view": "表示用のグループ辞書"}
# }
def _group_view(group: dict, top: dict) -> dict:
    return {
        "normalized_text": group["normalized_text"],
        "phonemes": group["phonemes"],
        "candidate_ids": sorted(c.candidate_id for c in group["candidates"]),
        "backend_votes": len(group["backends"]),
        "alignment_supported": group["alignment_supported"],
        "mismatch_from_selected": []
        if group is top
        else _phoneme_difference(top["phonemes"], group["phonemes"]),
    }


# {
#   "責務": {"_evaluation": "評価結果の辞書を組み立てる"},
#   "処理": [
#     "教師利用は採用決定のときだけ許可する",
#     "音声特徴は歌詞の状態に関係なく利用可能とする",
#     "正解率は未計測として明示する"
#   ],
#   "引数": {
#     "decision": "判定",
#     "reasons": "理由の一覧",
#     "selected": "選ばれた候補。無ければNone",
#     "votes": "票数",
#     "groups": "グループ表示の一覧",
#     "selection_reason": "選択理由の短い識別子（例: majority_backend_support・no_majority）",
#     "candidate_alignments": "候補ごとの音素整合の成否と理由の一覧"
#   },
#   "戻り値": {"result": "評価結果の辞書"}
# }
def _evaluation(
    decision: str,
    reasons: list[str],
    selected,
    votes: int,
    groups: list[dict],
    selection_reason: str,
    candidate_alignments: list[dict],
) -> dict:
    return {
        "decision": decision,
        "reasons": reasons,
        "selected_candidate_id": selected.candidate_id if selected else None,
        "selected_text": selected.text if selected else None,
        "selection_reason": selection_reason,
        "independent_votes": votes,
        "groups": groups,
        "candidate_alignments": candidate_alignments,
        "accuracy": {"status": "not_measured"},
        "usable_for": {
            "voice_features": True,
            "lyric_training": decision == "agreed",
        },
    }


# {
#   "責務": {"character_error_rate": "正規化後の文字単位の編集距離を参照長で割り、文字誤り率を返す"},
#   "処理": [
#     "両方を正規化する",
#     "参照が空なら未計測としてNoneを返す",
#     "レーベンシュタイン距離を求め、参照長で割る"
#   ],
#   "引数": {
#     "reference": "正解文字列",
#     "hypothesis": "認識結果"
#   },
#   "戻り値": {"cer": "0以上の文字誤り率。未計測ならNone"}
# }
def character_error_rate(reference: str, hypothesis: str) -> float | None:
    ref = normalize_japanese_text(reference)
    hyp = normalize_japanese_text(hypothesis)
    if not ref:
        return None
    return _edit_distance(ref, hyp) / len(ref)


# {
#   "責務": {"compare_with_baseline": "基準と候補の文字誤り率と差分を並べて返す"},
#   "処理": [
#     "基準と候補それぞれのCERを求める",
#     "どちらかが未計測なら差分も未計測にする"
#   ],
#   "引数": {
#     "reference": "正解文字列",
#     "baseline_text": "基準方式の認識結果",
#     "candidate_text": "比較する候補の認識結果"
#   },
#   "戻り値": {"comparison": "baseline_cer・candidate_cer・delta_cer（候補から基準を引いた値）"}
# }
def compare_with_baseline(reference: str, baseline_text: str, candidate_text: str) -> dict:
    baseline = character_error_rate(reference, baseline_text)
    candidate = character_error_rate(reference, candidate_text)
    delta = None if baseline is None or candidate is None else candidate - baseline
    return {"baseline_cer": baseline, "candidate_cer": candidate, "delta_cer": delta}


# {
#   "責務": {"_edit_distance": "2つの文字列のレーベンシュタイン距離を求める"},
#   "処理": ["行単位の動的計画法で挿入・削除・置換の最小数を求める"],
#   "引数": {
#     "a": "比較元",
#     "b": "比較先"
#   },
#   "戻り値": {"distance": "最小編集回数"}
# }
def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        current = [i]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


# {
#   "責務": {"transcript_fingerprint": "文字起こしと入力・版から、後続解析の有効性を判定する指紋を作る"},
#   "処理": [
#     "原文・入力hash・モデル版・規則版をキー順のJSONにまとめる",
#     "SHA-256の16進文字列を返す"
#   ],
#   "引数": {
#     "transcript": "利用者修正を含む原文",
#     "input_audio_sha256": "候補音声hash",
#     "model_versions": "方式@版の一覧",
#     "rule_version": "評価規則の版"
#   },
#   "戻り値": {"fingerprint": "64桁の16進文字列"},
#   "補足": ["原文はそのまま入れるため、表記だけの修正でも指紋は変わる。"]
# }
def transcript_fingerprint(
    transcript: str, input_audio_sha256: str, model_versions: list[str], rule_version: str
) -> str:
    payload = json.dumps(
        {
            "transcript": transcript,
            "input_audio_sha256": input_audio_sha256,
            "model_versions": sorted(model_versions),
            "rule_version": rule_version,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# {
#   "責務": {"_locate_unit_spans": "ASR単語が正規化済み文字列のどこにあるかを順に探す"},
#   "処理": [
#     "単語を正規化し、直前に見つかった位置の後ろから探す",
#     "見つからない単語はNoneとして記録する"
#   ],
#   "引数": {
#     "normalized": "正規化済みの原文",
#     "units": "ASR単語の一覧"
#   },
#   "戻り値": {"spans": "(開始, 終了)の一覧。見つからない単語はNone"}
# }
def _locate_unit_spans(normalized: str, units: list[dict]) -> list[tuple[int, int] | None]:
    spans: list[tuple[int, int] | None] = []
    cursor = 0
    for unit in units:
        token = normalize_japanese_text(str(unit.get("text", "")))
        if not token:
            spans.append(None)
            continue
        position = normalized.find(token, cursor)
        if position < 0:
            spans.append(None)
            continue
        spans.append((position, position + len(token)))
        cursor = position + len(token)
    return spans


# {
#   "責務": {"plan_reanalysis": "歌詞修正で変わった区間だけを再解析対象にする計画を作る"},
#   "処理": [
#     "旧原文と新原文を正規化し、変わった文字範囲を求める",
#     "変わった範囲に重なるASR単語と、位置を特定できない単語を無効化する",
#     "有効な単語が残るかで、区間の再解析か全体の再解析かを決める"
#   ],
#   "引数": {
#     "old_transcript": "修正前の原文",
#     "new_transcript": "修正後の原文",
#     "old_units": "修正前のASR単語一覧"
#   },
#   "戻り値": {
#     "plan": "action（keep・reanalyze_changed_span・reanalyze_all）、無効・保持の単語番号、変更範囲"
#   },
#   "補足": ["音声は削除せず、元の候補音声は変更しない。"]
# }
def plan_reanalysis(old_transcript: str, new_transcript: str, old_units: list[dict]) -> dict:
    old_norm = normalize_japanese_text(old_transcript)
    new_norm = normalize_japanese_text(new_transcript)
    spans = _locate_unit_spans(old_norm, old_units)

    # 正規化後に同じなら音素列は変わらないため、変更範囲は空にする。
    changed: list[tuple[int, int]] = []
    if old_norm != new_norm:
        matcher = difflib.SequenceMatcher(None, old_norm, new_norm, autojunk=False)
        for tag, i1, i2, _, _ in matcher.get_opcodes():
            if tag != "equal":
                # 挿入は旧文字列上の位置として1文字幅に広げ、直後の単語を無効にする。
                changed.append((i1, max(i2, i1 + 1)))

    invalidated: list[int] = []
    kept: list[int] = []
    for index, span in enumerate(spans):
        overlaps = span is None or any(span[0] < end and start < span[1] for start, end in changed)
        (invalidated if overlaps else kept).append(index)

    # 変更も無効単語も無ければ保持し、有効な単語が残れば変更区間だけ、残らなければ全体を再解析する。
    if not changed and not invalidated:
        action = "keep"
    elif kept:
        action = "reanalyze_changed_span"
    else:
        action = "reanalyze_all"
    return {
        "action": action,
        "invalidated_unit_indices": invalidated,
        "kept_unit_indices": kept,
        "changed_ranges": [list(item) for item in changed],
    }


# 保存用マニフェストの版。候補・失敗・評価・投影の形が変わったら上げる。
MANIFEST_SCHEMA_VERSION = "transcript-manifest-1"
# 文字起こし指紋に含める評価規則の版。
RULE_VERSION = "transcript-candidates-1"


# {
#   "責務": {"build_transcript_manifest": "文字起こし候補・失敗・評価を1つの保存用マニフェストにまとめる"},
#   "処理": [
#     "同一candidate_idの候補は1件だけ保存する",
#     "候補一致の評価を行い、採用・要確認・未解決の結果を添える",
#     "従来フィールドへ投影する主候補の原文と判定を別に持つ",
#     "利用者の歌詞修正は未適用（null）として残す"
#   ],
#   "引数": {
#     "candidates": "同じ区間の文字起こし候補一覧（raw・sep・cleanedの別入力を含む）",
#     "failures": "失敗した方式・入力の記録一覧",
#     "phonemize": "日本語文字列を音素列へ変換する関数"
#   },
#   "戻り値": {
#     "manifest": "schema_version・candidates・failures・evaluation・projection・lyric_overrideを持つ辞書"
#   },
#   "補足": [
#     "候補の生スコアは正解確率ではなく、確率を表すキーは含めない。",
#     "音声は歌詞が不明でも音声特徴に使えるため、評価のusable_forにvoice_featuresを残す。"
#   ]
# }
def build_transcript_manifest(
    candidates: list[TranscriptCandidate],
    failures: list[dict],
    phonemize: Callable[[str], list[str]],
) -> dict:
    unique: dict[str, TranscriptCandidate] = {}
    for candidate in candidates:
        unique.setdefault(candidate.candidate_id, candidate)
    evaluation = evaluate_candidates(list(unique.values()), phonemize)
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "candidates": [unique[key].to_record() for key in sorted(unique)],
        "failures": [dict(item) for item in failures],
        "evaluation": evaluation,
        "projection": {
            "selected_text": evaluation["selected_text"],
            "decision": evaluation["decision"],
        },
        "lyric_override": None,
    }


# {
#   "責務": {"apply_lyric_correction": "利用者の歌詞修正を適用し、旧音素整合を無効化したマニフェストの写しを返す"},
#   "処理": [
#     "選ばれた候補の単語時刻と旧原文から再解析計画を作る",
#     "修正後の原文と指紋・計画を歌詞修正として記録する",
#     "計画が再解析を要する場合、候補ごとの音素整合を古いものとしてstaleにする",
#     "入力マニフェストと候補音声は変更しない"
#   ],
#   "引数": {
#     "manifest": "build_transcript_manifestが返した保存用マニフェスト",
#     "new_transcript": "利用者が修正した歌詞原文"
#   },
#   "戻り値": {
#     "manifest": "lyric_overrideとstaleにした整合を含む新しいマニフェスト"
#   },
#   "補足": [
#     "保持される単語の整合は再計算しない。無効な単語番号は計画のinvalidated_unit_indicesに残す。",
#     "表記だけの修正でも指紋は変わるが、計画がkeepなら整合はstaleにしない。"
#   ]
# }
def apply_lyric_correction(manifest: dict, new_transcript: str) -> dict:
    result = copy.deepcopy(manifest)
    evaluation = result["evaluation"]
    selected_id = evaluation["selected_candidate_id"]
    selected = next((c for c in result["candidates"] if c["candidate_id"] == selected_id), None)
    old_text = result["projection"]["selected_text"] or ""
    old_units = list(selected["alignment_units"]) if selected else []
    plan = plan_reanalysis(old_text, new_transcript, old_units)

    model_versions = sorted(
        {f"{c['model_id']}@{c['model_revision']}" for c in result["candidates"]}
    )
    input_sha = selected["input_audio_sha256"] if selected else ""
    result["lyric_override"] = {
        "transcript": new_transcript,
        "fingerprint": transcript_fingerprint(
            new_transcript, input_sha, model_versions, RULE_VERSION
        ),
        "reanalysis_plan": plan,
    }
    if plan["action"] != "keep":
        # 旧原文に対して作られた音素整合は、修正後の歌詞では使わない。
        for item in evaluation["candidate_alignments"]:
            item["alignment_status"] = "stale"
            item["alignment_reason"] = "lyric_corrected"
    return result
