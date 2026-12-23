from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from your_singer_ml.mfa_alignment_result import MfaLyricError
from your_singer_ml.mfa_boundary_quality import MEASUREMENT_SCHEMA_VERSION, phoneme_sequence_sha256
from your_singer_ml.mfa_measurement import audio_fingerprint
from your_singer_ml.mfa_remeasure import remeasure_changed_segments


# {
#   責務: [_FakeMeasurement: MFA実測の結果を架空の時刻と参照で置き換える]
#   フィールド: [timings: 架空の音素時刻, sha256: 架空の記録hash]
# }
class _FakeMeasurement:
    def __init__(self, phonemes: list[str]):
        self.timings = [
            {"phoneme": phone, "start_sec": index * 0.1, "end_sec": (index + 1) * 0.1}
            for index, phone in enumerate(phonemes)
        ]

    # {
    #   責務: [reference: 架空の測定参照を返す]
    #   引数: [workspace: Voice Projectのルート]
    #   戻り値: [reference: 架空の保存先とhashを持つ参照]
    # }
    def reference(self, workspace: Path) -> dict:
        return {"path": "alignment/measurements/new.json", "sha256": "f" * 64}


# {
#   責務: [RemeasureChangedSegmentsTests: 歌詞修正後に変わった区間だけをMFAで再測定し、変わらない区間は旧記録を使うことを架空データで確認する]
#   処理: [1: 一部だけ歌詞を変えた入力を作る 2: MFAをスタブにして呼出し対象を数える 3: 再測定と旧記録利用の結果を照合する]
# }
class RemeasureChangedSegmentsTests(unittest.TestCase):
    # {
    #   責務: [setUp: 一時的なVoice Projectと架空の音声・旧測定記録を用意する]
    #   処理: [1: 音声ファイルを作る 2: 音声hashと一致する旧測定記録を作る]
    # }
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve()
        self.audio = self.workspace / "audio.wav"
        self.audio.write_bytes(b"synthetic audio; MFA is stubbed in tests")
        self.audio_sha256 = audio_fingerprint(self.audio)
        self.record_dir = self.workspace / "alignment" / "measurements"
        self.record_dir.mkdir(parents=True)

    # {
    #   責務: [_write_record: 旧測定記録をVoice Project内へ保存する]
    #   引数: [name: 記録ファイル名, phonemes: 保存時の音素列, audio_sha256: 保存時の音声hash]
    #   戻り値: [path: 作業領域からの相対パス]
    # }
    def _write_record(self, name: str, phonemes: list[str], audio_sha256: str) -> str:
        record = {
            "schema_version": MEASUREMENT_SCHEMA_VERSION,
            "audio_sha256": audio_sha256,
            "phoneme_sha256": phoneme_sequence_sha256(phonemes),
            "phonemes": [],
        }
        (self.record_dir / name).write_text(json.dumps(record), encoding="utf-8")
        return f"alignment/measurements/{name}"

    # {
    #   責務: [_segment: 架空の区間入力を作る]
    #   引数: [segment_id: 区間ID, previous: 前回の歌詞状態, current: 今回の歌詞状態, phonemes: 今回の音素列, measurement_path: 旧記録の相対パス（Noneで無し）]
    #   戻り値: [segment: remeasure_changed_segmentsへ渡す区間dict]
    # }
    def _segment(self, segment_id, previous, current, phonemes, measurement_path=None):
        return {
            "segment_id": segment_id,
            "audio_path": str(self.audio),
            "duration_sec": 1.0,
            "previous_lyric_status": previous,
            "lyric_status": current,
            "phonemes": phonemes,
            "measurement_path": measurement_path,
        }

    # {
    #   責務: [test_only_changed_stale_segments_are_measured: 歌詞を一部だけ変えた入力で、変わった区間だけ再測定し変わらない区間は旧記録を使うことを確認する]
    #   処理: [1: 変わらない区間・変わった区間（音素が違う旧記録）・変わった区間（旧記録が再利用可能）を用意する 2: MFAスタブの呼出し回数と引数を確認する 3: 旧記録の区間がkeepに残ることを確認する]
    # }
    def test_only_changed_stale_segments_are_measured(self):
        old_path = self._write_record("old-a.json", ["g", "u"], self.audio_sha256)
        reusable_path = self._write_record("old-c.json", ["g", "a"], self.audio_sha256)
        segments = [
            self._segment("a", "matched", "matched", ["g", "a"], old_path),
            self._segment("b", "lyric_mismatch", "matched", ["g", "a"], old_path),
            self._segment("c", "lyric_mismatch", "matched", ["g", "a"], reusable_path),
        ]
        with patch(
            "your_singer_ml.mfa_remeasure.MfaForcedAligner.measure",
            side_effect=lambda audio, phonemes, duration, workspace: _FakeMeasurement(phonemes),
        ) as measure:
            result = remeasure_changed_segments(
                {"workspace_path": str(self.workspace), "segments": segments}
            )
        measure.assert_called_once()
        self.assertEqual(["g", "a"], measure.call_args.args[1])
        self.assertEqual(["b"], result["remeasured"])
        self.assertEqual(["a", "c"], result["kept"])
        by_id = {item["segment_id"]: item for item in result["segments"]}
        self.assertEqual("lyric_status_unchanged", by_id["a"]["reason"])
        self.assertEqual(old_path, by_id["a"]["measurement_path"])
        self.assertEqual("stale_phonemes", by_id["b"]["reason"])
        self.assertEqual("matched", by_id["b"]["lyric_status"])
        self.assertEqual("alignment/measurements/new.json", by_id["b"]["measurement_path"])
        self.assertEqual("reusable", by_id["c"]["reason"])
        self.assertEqual(reusable_path, by_id["c"]["measurement_path"])

    # {
    #   責務: [test_lyric_mismatch_is_recorded_without_timings: MFAが歌詞不一致を返した再測定区間を未校正の不一致として記録することを確認する]
    #   処理: [1: 歌詞不一致を投げるスタブで再測定する 2: 区間の歌詞状態がlyric_mismatchで、時刻と記録が無いことを確認する]
    # }
    def test_lyric_mismatch_is_recorded_without_timings(self):
        segments = [self._segment("d", "matched", "lyric_mismatch", ["g", "i"], None)]
        error = MfaLyricError("MFA実測音素列が指定した発音列と一致しません。", "lyric_mismatch")
        with patch("your_singer_ml.mfa_remeasure.MfaForcedAligner.measure", side_effect=error):
            result = remeasure_changed_segments(
                {"workspace_path": str(self.workspace), "segments": segments}
            )
        item = result["segments"][0]
        self.assertEqual(["d"], result["remeasured"])
        self.assertEqual("lyric_mismatch", item["lyric_status"])
        self.assertEqual([], item["timings"])
        self.assertIsNone(item["measurement_path"])
        self.assertFalse(item["duration_teacher_usable"])

    # {
    #   責務: [test_duplicate_segment_id_is_rejected: 同じ区間IDを含む入力をMFA実行前に拒否することを確認する]
    #   処理: [1: 同じIDの区間を2件入力する 2: ValueErrorになり、MFAが呼ばれないことを確認する]
    # }
    def test_duplicate_segment_id_is_rejected(self):
        segments = [
            self._segment("e", "lyric_mismatch", "matched", ["g"]),
            self._segment("e", "lyric_mismatch", "matched", ["g"]),
        ]
        with patch("your_singer_ml.mfa_remeasure.MfaForcedAligner.measure") as measure:
            with self.assertRaises(ValueError):
                remeasure_changed_segments(
                    {"workspace_path": str(self.workspace), "segments": segments}
                )
        measure.assert_not_called()

    # {
    #   責務: [test_measurement_outside_workspace_is_rejected: Voice Project外の旧記録を読まないことを確認する]
    #   処理: [1: 領域外を指す旧記録パスを入力する 2: ValueErrorになりMFAが呼ばれないことを確認する]
    # }
    def test_measurement_outside_workspace_is_rejected(self):
        segments = [self._segment("f", "lyric_mismatch", "matched", ["g"], "../outside.json")]
        with patch("your_singer_ml.mfa_remeasure.MfaForcedAligner.measure") as measure:
            with self.assertRaises(ValueError):
                remeasure_changed_segments(
                    {"workspace_path": str(self.workspace), "segments": segments}
                )
        measure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
