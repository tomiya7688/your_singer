from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from your_singer_ml.mfa_alignment_result import (
    MfaAlignmentResultReader,
    MfaLyricError,
    MfaPronunciation,
)
from your_singer_ml.mfa_boundary_quality import (
    MEASUREMENT_SCHEMA_VERSION,
    phoneme_sequence_sha256,
    select_segments_for_remeasure,
)
from your_singer_ml.universal_features import _align_training_phonemes


# {
#   責務: [架空の測定結果のdocumentを作る]
#   引数: [phones: 有声音素のMFA表記列]
#   戻り値: [document: 無音を含むMFA形式の架空JSON]
# }
def _document(phones: list[str]) -> dict:
    entries = [[0.0, 0.1, "sil"]]
    start = 0.1
    for phone in phones:
        entries.append([start, start + 0.2, phone])
        start += 0.2
    entries.append([start, start + 0.1, "sil"])
    return {"tiers": {"phones": {"entries": entries}}}


# {
#   責務: [MfaLyricStatusStorageTests: MFA結果の歌詞状態を型付きの例外で伝え、特徴recordへ保存する経路を架空データで確認する]
#   処理: [1: 歌詞不一致・未対応音素・形式不正を歌詞状態として区別する 2: 歌詞由来でない失敗は未評価にする 3: 実測成功はmatchedにする]
# }
class MfaLyricStatusStorageTests(unittest.TestCase):
    # {
    #   責務: [test_reader_reports_lyric_mismatch: 音素列が歌詞と違う時にlyric_mismatchを返す]
    #   処理: [1: 架空のMFA結果を歌詞と違う期待音素で読む 2: MfaLyricErrorのlyric_statusを確認する]
    # }
    def test_reader_reports_lyric_mismatch(self):
        document = _document(["g", "a"])
        with self.assertRaises(MfaLyricError) as context:
            MfaAlignmentResultReader.read(document, ["g", "i"], 1.0)
        self.assertEqual("lyric_mismatch", context.exception.lyric_status)
        self.assertIsInstance(context.exception, ValueError)

    # {
    #   責務: [test_reader_reports_invalid_format: 時刻が逆転したMFA結果をinvalid_formatとして返す]
    #   処理: [1: 終了時刻が開始時刻以前の区間を含む結果を読む 2: invalid_formatを確認する]
    # }
    def test_reader_reports_invalid_format(self):
        document = _document(["g", "a"])
        document["tiers"]["phones"]["entries"][1] = [0.3, 0.2, "g"]
        with self.assertRaises(MfaLyricError) as context:
            MfaAlignmentResultReader.read(document, ["g", "a"], 1.0)
        self.assertEqual("invalid_format", context.exception.lyric_status)

    # {
    #   責務: [test_encode_reports_unsupported_phoneme: 促音などMFAへ対応できない音素をunsupported_phonemeとして返す]
    #   処理: [1: 対応表にない音素を変換する 2: unsupported_phonemeを確認する]
    # }
    def test_encode_reports_unsupported_phoneme(self):
        with self.assertRaises(MfaLyricError) as context:
            MfaPronunciation.encode(["g", "Q"])
        self.assertEqual("unsupported_phoneme", context.exception.lyric_status)

    # {
    #   責務: [test_align_stores_lyric_mismatch: 歌詞不一致の失敗が特徴recordの歌詞状態へ入ることを確認する]
    #   処理: [1: MFA測定を歌詞不一致で失敗させる 2: 推定経路の戻り値の歌詞状態がlyric_mismatchになることを確認する]
    # }
    def test_align_stores_lyric_mismatch(self):
        error = MfaLyricError("MFA実測音素列が指定した発音列と一致しません。", "lyric_mismatch")
        with (
            patch(
                "your_singer_ml.universal_features.MfaForcedAligner.measure",
                side_effect=error,
            ),
            patch(
                "your_singer_ml.universal_features._align_phonemes",
                return_value=([], 0.0, "asr-word-boundary-proportional"),
            ),
        ):
            result = _align_training_phonemes(
                Path("audio.wav"), Path("workspace"), ["g", "a"], 1.0, 0.9, []
            )
        self.assertEqual("lyric_mismatch", result[5])
        self.assertIsNone(result[4])

    # {
    #   責務: [test_unrelated_failure_has_no_lyric_status: 歌詞由来でない失敗を歌詞状態にしないことを確認する]
    #   処理: [1: 音声長不正の失敗を発生させる 2: 歌詞状態がNoneになることを確認する]
    # }
    def test_unrelated_failure_has_no_lyric_status(self):
        with (
            patch(
                "your_singer_ml.universal_features.MfaForcedAligner.measure",
                side_effect=ValueError("音声長が不正です。"),
            ),
            patch(
                "your_singer_ml.universal_features._align_phonemes",
                return_value=([], 0.0, "asr-word-boundary-proportional"),
            ),
        ):
            result = _align_training_phonemes(
                Path("audio.wav"), Path("workspace"), ["g", "a"], 1.0, 0.9, []
            )
        self.assertIsNone(result[5])

    # {
    #   責務: [test_success_stores_matched: 実測に成功した区間の歌詞状態がmatchedになることを確認する]
    #   処理: [1: 実測成功の偽結果を返す 2: 歌詞状態がmatchedで、参照が保存されることを確認する]
    # }
    def test_success_stores_matched(self):
        class _Measurement:
            timings = [{"phoneme": "g", "start_sec": 0.0, "end_sec": 0.1}]

            def reference(self, workspace):
                return {"path": "measurements/ref.json"}

        with patch(
            "your_singer_ml.universal_features.MfaForcedAligner.measure",
            return_value=_Measurement(),
        ):
            result = _align_training_phonemes(
                Path("audio.wav"), Path("workspace"), ["g"], 1.0, 0.9, []
            )
        self.assertEqual("matched", result[5])
        self.assertEqual({"path": "measurements/ref.json"}, result[4])

    # {
    #   責務: [test_no_phonemes_has_no_lyric_status: 音素が無い区間は歌詞状態を評価しないことを確認する]
    #   処理: [1: 空の音素列で呼ぶ 2: 歌詞状態がNoneになることを確認する]
    # }
    def test_no_phonemes_has_no_lyric_status(self):
        result = _align_training_phonemes(Path("audio.wav"), Path("workspace"), [], 1.0, 0.9, [])
        self.assertIsNone(result[5])


# {
#   責務: [RemeasureSelectionTests: 歌詞状態が変わった区間だけを、measurement_reuse_statusで判定して再測定対象に選ぶことを架空データで確認する]
#   処理: [1: 状態が同じ区間は測定が古くても選ばないことを確認する 2: 変わった区間で再利用できない測定だけ選ぶ 3: 旧記録と重複IDを扱う]
# }
class RemeasureSelectionTests(unittest.TestCase):
    # {
    #   責務: [_segment: 架空の区間入力を作る]
    #   引数: [segment_id: 区間ID, previous: 前回の歌詞状態, current: 今回の歌詞状態, phonemes: 今回の音素列, record_phonemes: 保存時の音素列（Noneで測定なし）, audio: 保存時の音声hash]
    #   戻り値: [segment: select_segments_for_remeasureへ渡す区間dict]
    # }
    @staticmethod
    def _segment(segment_id, previous, current, phonemes, record_phonemes, audio="1" * 64):
        measurement = None
        if record_phonemes is not None:
            measurement = {
                "schema_version": MEASUREMENT_SCHEMA_VERSION,
                "audio_sha256": audio,
                "phoneme_sha256": phoneme_sequence_sha256(record_phonemes),
            }
        return {
            "segment_id": segment_id,
            "previous_lyric_status": previous,
            "lyric_status": current,
            "measurement": measurement,
            "audio_sha256": "1" * 64,
            "phonemes": phonemes,
        }

    # {
    #   責務: [test_unchanged_status_is_kept: 歌詞状態が同じ区間は古い測定でも再測定しないことを確認する]
    #   処理: [1: 音素が違う古い測定を持つ区間を入力する 2: 再測定に入らず理由がlyric_status_unchangedになることを確認する]
    # }
    def test_unchanged_status_is_kept(self):
        segment = self._segment("a", "matched", "matched", ["g", "a"], ["g", "u"])
        selection = select_segments_for_remeasure([segment])
        self.assertEqual([], selection["remeasure"])
        self.assertEqual(["a"], selection["keep"])
        self.assertEqual("lyric_status_unchanged", selection["reasons"]["a"])

    # {
    #   責務: [test_changed_stale_segment_is_remeasured: 歌詞状態が変わり音素が違う区間だけを再測定することを確認する]
    #   処理: [1: 変わった区間と変わらない区間を混ぜて入力する 2: 変わった区間だけがremeasureに入ることを確認する]
    # }
    def test_changed_stale_segment_is_remeasured(self):
        changed = self._segment("b", "lyric_mismatch", "matched", ["g", "a"], ["g", "u"])
        unchanged = self._segment("c", "matched", "matched", ["g", "a"], ["g", "a"])
        selection = select_segments_for_remeasure([changed, unchanged])
        self.assertEqual(["b"], selection["remeasure"])
        self.assertEqual(["c"], selection["keep"])
        self.assertEqual("stale_phonemes", selection["reasons"]["b"])

    # {
    #   責務: [test_changed_reusable_segment_is_kept: 状態が変わっても保存済み測定が今回の入力に一致すれば再利用することを確認する]
    #   処理: [1: 音素と音声が一致する測定を持つ変化区間を入力する 2: keepに入りreusableになることを確認する]
    # }
    def test_changed_reusable_segment_is_kept(self):
        segment = self._segment("d", "lyric_mismatch", "matched", ["g", "a"], ["g", "a"])
        selection = select_segments_for_remeasure([segment])
        self.assertEqual([], selection["remeasure"])
        self.assertEqual("reusable", selection["reasons"]["d"])

    # {
    #   責務: [test_missing_or_legacy_measurement_is_remeasured: 測定が無い区間と旧記録を再利用せず再測定することを確認する]
    #   処理: [1: 測定なしの変化区間と、旧版の記録を持つ不明状態の区間を入力する 2: 両方が再測定に入ることを確認する]
    # }
    def test_missing_or_legacy_measurement_is_remeasured(self):
        missing = self._segment("e", "lyric_mismatch", "matched", ["g", "a"], None)
        legacy = self._segment("f", None, "matched", ["g", "a"], ["g", "a"])
        legacy["measurement"] = {
            "schema_version": MEASUREMENT_SCHEMA_VERSION,
            "audio_sha256": "1" * 64,
        }
        selection = select_segments_for_remeasure([missing, legacy])
        self.assertEqual(["e", "f"], selection["remeasure"])
        self.assertEqual("schema_mismatch", selection["reasons"]["e"])
        self.assertEqual("legacy_unverified", selection["reasons"]["f"])

    # {
    #   責務: [test_stale_audio_is_remeasured: 音声hashが違う変化区間を再利用せず再測定することを確認する]
    #   処理: [1: 音声hashが違う測定を持つ区間を入力する 2: stale_audioの理由で再測定に入ることを確認する]
    # }
    def test_stale_audio_is_remeasured(self):
        segment = self._segment("g", "lyric_mismatch", "matched", ["g", "a"], ["g", "a"], "2" * 64)
        selection = select_segments_for_remeasure([segment])
        self.assertEqual(["g"], selection["remeasure"])
        self.assertEqual("stale_audio", selection["reasons"]["g"])

    # {
    #   責務: [test_duplicate_segment_id_is_rejected: 同じ区間IDの重複を拒否することを確認する]
    #   処理: [1: 同じIDの区間を2件入力する 2: ValueErrorになることを確認する]
    # }
    def test_duplicate_segment_id_is_rejected(self):
        first = self._segment("h", "matched", "matched", ["g"], ["g"])
        second = self._segment("h", "matched", "matched", ["g"], ["g"])
        with self.assertRaises(ValueError):
            select_segments_for_remeasure([first, second])


if __name__ == "__main__":
    unittest.main()
