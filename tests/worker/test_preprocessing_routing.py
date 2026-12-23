from __future__ import annotations

import array
import json
import math
import random
import tempfile
import unittest
from unittest.mock import patch
import wave
from pathlib import Path
from unittest import mock

from your_singer_ml import preprocessing


# 前処理のテストは分離モデルの取得（通信）をしない。
_NO_FETCH = patch("your_singer_ml.preprocessing.ensure_separation_weights", return_value={})


def setUpModule():
    _NO_FETCH.start()


def tearDownModule():
    _NO_FETCH.stop()


RATE = 16000


# {
#   責務: [PreprocessingRoutingTests: 素材の判定に応じて分離を掛ける・掛けないを切り替えることを確認する。Demucs・ffmpegは呼び出しだけ検証する]
#   処理: [1: 会話寄りでは分離を呼ばない 2: 音楽混入と判定不能では分離を呼ぶ 3: 分離を省いた場合は分離パスを空にする]
# }
class PreprocessingRoutingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    # {
    #   責務: [write_wav: PCM16モノラルのWAVを書く]
    #   引数: [name: ファイル名, samples: 音声, rate: サンプルレート]
    #   戻り値: [path: 書いたパス]
    # }
    def write_wav(self, name: str, samples: array.array, rate: int = RATE) -> Path:
        path = self.workspace / name
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(samples.tobytes())
        return path

    # {
    #   責務: [speech: 無調な雑音で会話寄りの素材を作る]
    # }
    @staticmethod
    def speech(seconds: float = 3.0) -> array.array:
        generator = random.Random(11)
        return array.array(
            "h",
            [
                int(
                    3000
                    * (0.5 + 0.5 * math.sin(2 * math.pi * 4 * i / RATE))
                    * generator.uniform(-1, 1)
                )
                for i in range(int(RATE * seconds))
            ],
        )

    # {
    #   責務: [tones: 倍音を含む持続音で音楽混入の素材を作る]
    # }
    @staticmethod
    def tones(seconds: float = 3.0) -> array.array:
        return array.array(
            "h",
            [
                int(
                    4000 * math.sin(2 * math.pi * 220 * i / RATE)
                    + 1500 * math.sin(2 * math.pi * 440 * i / RATE)
                )
                for i in range(int(RATE * seconds))
            ],
        )

    # {
    #   責務: [run: 前処理を、重い外部処理をすべて差し替えて実行する。呼び出しの有無を返す]
    #   引数: [input_path: 原音]
    #   戻り値: [result: 前処理の結果, separate: 分離の呼び出し, clean: 整音の呼び出し]
    # }
    def execute(self, input_path: Path, separate_error: Exception | None = None):
        separate_result = {
            "stage_version": "stub-v1",
            "separation_model": {"model_id": "stub"},
            "fallback_reason": None,
        }
        with (
            mock.patch.object(
                preprocessing,
                "_separate_vocals",
                return_value=separate_result,
                side_effect=separate_error,
            ) as separate,
            mock.patch.object(preprocessing, "_clean_audio") as clean,
            mock.patch.object(
                preprocessing.VoiceActivitySegmenter, "detect_and_export", return_value=[]
            ),
            mock.patch.object(
                preprocessing.AudioQualityAnalyzer, "analyze", return_value={"overall": 1.0}
            ),
        ):
            result = preprocessing.preprocess_audio(
                {
                    "source_id": "src_a",
                    "input_path": str(input_path),
                    "workspace_path": str(self.workspace),
                    "stage_version": "test",
                }
            )
        return result, separate, clean

    # {
    #   責務: [test_speech_skips_separation_and_projects_light_cleaned: 会話寄りの素材は分離を呼ばず、原音の軽整音を既定のcleanedへ投影する]
    # }
    def test_speech_skips_separation_and_projects_light_cleaned(self):
        path = self.write_wav("speech.wav", self.speech())
        result, separate, clean = self.execute(path)
        separate.assert_not_called()
        self.assertEqual(["raw", "light_cleaned"], result["candidate_plan"]["candidates"])
        # 既定の出力(cleaned)は原音から作った整音で、分離音は持たない。
        self.assertIsNone(result["separated_audio_path"])
        self.assertIsNone(result["separation_model"])
        self.assertIsNone(result["error_message"])
        # 原音の軽整音(raw候補)と既定の整音の2回。どちらも分離音ではなく原音を入力にする。
        self.assertEqual(2, clean.call_count)
        for call in clean.call_args_list:
            self.assertEqual(path.resolve(), Path(call.args[0]).resolve())
        self.assertEqual("cleaned", Path(clean.call_args.args[1]).parent.name)
        self.assertNotIn("separation", [x["stage"] for x in result["history"]])
        self.assertIn("denoise_normalize", [x["stage"] for x in result["history"]])
        manifest = {c["candidate_id"]: c for c in result["candidate_manifest"]["candidates"]}
        self.assertEqual("skipped", manifest["separated"]["status"])

    # {
    #   責務: [test_music_mixture_runs_separation: 音楽混入は分離を呼び、分離音を整音の入力にする]
    # }
    def test_music_mixture_runs_separation(self):
        path = self.write_wav("music.wav", self.tones())
        result, separate, clean = self.execute(path)
        separate.assert_called_once()
        self.assertEqual("music_present", result["diagnosis"]["kind"])
        self.assertIsNotNone(result["separated_audio_path"])

    # {
    #   責務: [test_undiagnosable_input_keeps_the_separation_path: 読めない入力は判定失敗として分離を通す(安全側)]
    # }
    def test_undiagnosable_input_keeps_the_separation_path(self):
        path = self.workspace / "broken.wav"
        path.write_bytes(b"not a wav")
        result, separate, _ = self.execute(path)
        separate.assert_called_once()
        self.assertEqual("unknown", result["diagnosis"]["kind"])

    # {
    #   責務: [test_zero_audio_fails_with_reason_and_keeps_raw: 無音は分離せず、理由を残して原音を保持する]
    # }
    def test_zero_audio_fails_with_reason_and_keeps_raw(self):
        path = self.write_wav("silence.wav", array.array("h", [0] * RATE * 2))
        result, separate, _ = self.execute(path)
        separate.assert_not_called()
        self.assertIn("有効な音量", result["error_message"])
        self.assertIsNone(result["separated_audio_path"])
        self.assertIsNone(result["cleaned_audio_path"])
        self.assertEqual(path.name, Path(result["raw_audio_path"]).name)
        manifest = {c["candidate_id"]: c for c in result["candidate_manifest"]["candidates"]}
        self.assertEqual("valid", manifest["raw"]["status"])
        self.assertEqual("failed", manifest["separated"]["status"])

    # {
    #   "責務": "test_window_segments_use_the_same_samples: 窓単位の判定が原音から1.0秒窓0.5秒刻みで作られ、暫定状態と記録形式の版を持つ",
    #   "処理": [
    #     "3秒の会話寄り素材を前処理する",
    #     "0.5秒刻みの窓数(末尾で止まる5件)を確認する",
    #     "区間の合計窓数と窓の件数が一致することを確認する",
    #     "暫定・未校正の印と記録形式の版を確認する"
    #   ],
    #   "引数": ["self: テストケース"],
    #   "戻り値": ["なし"],
    #   "エラー": ["期待と違う場合に失敗する"]
    # }
    def test_window_segments_use_the_same_samples(self):
        path = self.write_wav("speech.wav", self.speech())
        result, _, _ = self.execute(path)
        windows_record = result["window_segments"]
        self.assertEqual("computed", windows_record["status"])
        self.assertEqual("provisional_uncalibrated", windows_record["threshold_status"])
        self.assertEqual(1, windows_record["schema_version"])
        self.assertEqual(1.0, windows_record["window_seconds"])
        self.assertEqual(0.5, windows_record["hop_seconds"])
        # 3秒の入力では 0,0.5,1,1.5,2秒開始の5窓になり、末尾に届いた後は作らない。
        self.assertEqual(5, windows_record["window_count"])
        self.assertEqual(5, len(windows_record["windows"]))
        self.assertEqual(
            windows_record["window_count"],
            sum(segment["window_count"] for segment in windows_record["segments"]),
        )
        self.assertEqual(0.0, windows_record["windows"][0]["start_sec"])
        self.assertEqual(3.0, windows_record["windows"][-1]["end_sec"])

    # {
    #   "責務": "test_window_labels_follow_the_classifier_on_synthetic_signals: 合成信号で窓単位の判定が分類器の結果どおりに記録される。実素材の精度は確認しない",
    #   "処理": [
    #     "持続音の素材を前処理し、全窓が歌唱(singing)の1区間になることを確認する",
    #     "雑音の会話寄り素材を前処理し、全窓が曖昧(ambiguous)になることを確認する"
    #   ],
    #   "引数": ["self: テストケース"],
    #   "戻り値": ["なし"],
    #   "エラー": ["期待と違う場合に失敗する"]
    # }
    def test_window_labels_follow_the_classifier_on_synthetic_signals(self):
        tone_result, _, _ = self.execute(self.write_wav("tones.wav", self.tones()))
        self.assertEqual(
            [("singing", 5)],
            [(s["label"], s["window_count"]) for s in tone_result["window_segments"]["segments"]],
        )
        speech_result, _, _ = self.execute(self.write_wav("speech2.wav", self.speech()))
        self.assertEqual(
            [("ambiguous", 5)],
            [(s["label"], s["window_count"]) for s in speech_result["window_segments"]["segments"]],
        )

    # {
    #   "責務": "test_window_segments_are_json_safe:窓単位の判定がそのままJSONへ保存できる形である",
    #   "処理": ["前処理の結果をJSONへ変換できることを確認する"],
    #   "引数": ["self: テストケース"],
    #   "戻り値": ["なし"],
    #   "エラー": ["変換できない値があれば失敗する"]
    # }
    def test_window_segments_are_json_safe(self):
        path = self.write_wav("speech.wav", self.speech())
        result, _, _ = self.execute(path)
        json.dumps(result["window_segments"], ensure_ascii=False)

    # {
    #   "責務": "test_unreadable_input_has_no_window_segments: 読めない入力では窓単位の判定を作らずnullにする",
    #   "処理": ["WAVでない入力を前処理し、window_segmentsがNoneであることを確認する"],
    #   "引数": ["self: テストケース"],
    #   "戻り値": ["なし"],
    #   "エラー": ["nullでなければ失敗する"]
    # }
    def test_unreadable_input_has_no_window_segments(self):
        path = self.workspace / "broken.wav"
        path.write_bytes(b"not a wav")
        result, _, _ = self.execute(path)
        self.assertIsNone(result["window_segments"])

    # {
    #   "責務": "test_low_sample_rate_is_unavailable_with_reason: 判定の下限より低いサンプルレートは例外にせず理由付きで未取得にする",
    #   "処理": [
    #     "4kHzの短い会話寄り素材を前処理する",
    #     "status が unavailable で理由と空の窓一覧を持つことを確認する",
    #     "前処理そのものは完了し、分離は常に行われ、窓判定だけが unavailable になることを確認する"
    #   ],
    #   "引数": ["self: テストケース"],
    #   "戻り値": ["なし"],
    #   "エラー": ["期待と違う場合に失敗する"]
    # }
    def test_low_sample_rate_is_unavailable_with_reason(self):
        path = self.write_wav("low.wav", self.speech(seconds=2.0), rate=4000)
        result, separate, _ = self.execute(path)
        record = result["window_segments"]
        self.assertEqual("unavailable", record["status"])
        self.assertIn("8000Hz", record["reason"])
        self.assertEqual([], record["windows"])
        self.assertEqual([], record["segments"])
        # 会話寄りの素材は分離を省く。窓判定だけが unavailable になる。
        separate.assert_not_called()

    # {
    #   責務: [test_short_clip_keeps_separation_as_safe_side: 1秒未満は判定できないため安全側で分離を通す]
    # }
    def test_short_clip_keeps_separation_as_safe_side(self):
        path = self.write_wav("short.wav", self.speech(seconds=0.5))
        result, separate, _ = self.execute(path)
        separate.assert_called_once()
        self.assertEqual("too_short", result["diagnosis"]["kind"])
        self.assertEqual(["raw", "separated"], result["candidate_plan"]["candidates"])

    # {
    #   責務: [test_bgm_song_keeps_raw_and_separated_candidates: 音楽混入の歌唱は原音側と分離側の複数候補を残す(ライブ歌唱を想定した持続音で確認する)]
    # }
    def test_bgm_song_keeps_raw_and_separated_candidates(self):
        path = self.write_wav("live.wav", self.tones())
        result, separate, _ = self.execute(path)
        separate.assert_called_once()
        manifest = {c["candidate_id"]: c for c in result["candidate_manifest"]["candidates"]}
        for candidate_id in ("raw", "raw_light_cleaned", "separated", "separated_cleaned"):
            self.assertEqual("valid", manifest[candidate_id]["status"], candidate_id)
        self.assertIsNone(result["error_message"])

    # {
    #   責務: [test_missing_model_on_speech_does_not_fail: 会話素材は分離モデルが無くても分離を使わないため成功する]
    # }
    def test_missing_model_on_speech_does_not_fail(self):
        path = self.write_wav("speech.wav", self.speech())
        result, separate, _ = self.execute(path, separate_error=RuntimeError("モデルがありません"))
        separate.assert_not_called()
        self.assertIsNone(result["error_message"])

    # {
    #   責務: [test_separation_failure_keeps_raw_with_manifest_reason: 分離が失敗しても原音と失敗理由を候補manifestへ残す]
    # }
    def test_separation_failure_keeps_raw_with_manifest_reason(self):
        path = self.write_wav("live.wav", self.tones())
        with (
            mock.patch.object(
                preprocessing, "_separate_vocals", side_effect=RuntimeError("モデルがありません")
            ),
            mock.patch.object(preprocessing, "_clean_audio"),
        ):
            result = preprocessing.preprocess_audio(
                {
                    "source_id": "src_a",
                    "input_path": str(path),
                    "workspace_path": str(self.workspace),
                    "stage_version": "test",
                }
            )
        self.assertIn("モデルがありません", result["error_message"])
        self.assertEqual(path.name, Path(result["raw_audio_path"]).name)
        manifest = {c["candidate_id"]: c for c in result["candidate_manifest"]["candidates"]}
        self.assertEqual("valid", manifest["raw"]["status"])
        self.assertEqual("failed", manifest["separated"]["status"])
        self.assertIn("モデルがありません", manifest["separated"]["reason"])

    # {
    #   責務: [test_manifest_records_stage_hash_and_time: 候補は段階・版・モデルのhashと長さ・時刻の確認結果を持ち、同じ入力では同じhashになる]
    # }
    def test_manifest_records_stage_hash_and_time(self):
        path = self.write_wav("live.wav", self.tones())
        result, _, _ = self.execute(path)
        candidates = result["candidate_manifest"]["candidates"]
        for candidate in candidates:
            for key in ("stage", "stage_version", "model_hash", "status", "reason", "time_check"):
                self.assertIn(key, candidate)
            self.assertIn("completed_at", candidate)
        separated = next(c for c in candidates if c["candidate_id"] == "separated")
        self.assertEqual("valid", separated["status"])
        self.assertIsNotNone(separated["model_hash"])
        # 候補の長さは原音と同じ1秒程度で、時刻ずれとは判定しない。
        raw = next(c for c in candidates if c["candidate_id"] == "raw")
        self.assertEqual(raw["time_check"], "ok")
        json.dumps(result["candidate_manifest"], ensure_ascii=False)

    # {
    #   責務: [test_time_mismatch_marks_candidate_invalid: 候補の長さが原音と大きく違えば時刻ずれとして無効にする]
    # }
    def test_time_mismatch_marks_candidate_invalid(self):
        candidates = [
            {
                "candidate_id": "raw",
                "duration_sec": 3.0,
                "status": "valid",
                "reason": None,
                "time_check": "",
            },
            {
                "candidate_id": "separated",
                "duration_sec": 3.2,
                "status": "valid",
                "reason": None,
                "time_check": "",
            },
            {
                "candidate_id": "separated_cleaned",
                "duration_sec": 3.0004,
                "status": "valid",
                "reason": None,
                "time_check": "",
            },
            {
                "candidate_id": "light",
                "duration_sec": None,
                "status": "valid",
                "reason": None,
                "time_check": "",
            },
        ]
        preprocessing._check_time_alignment(candidates)
        by_id = {c["candidate_id"]: c for c in candidates}
        self.assertEqual("ok", by_id["raw"]["time_check"])
        self.assertEqual("mismatch", by_id["separated"]["time_check"])
        self.assertEqual("invalid", by_id["separated"]["status"])
        self.assertIn("時刻ずれ", by_id["separated"]["reason"])
        self.assertEqual("ok", by_id["separated_cleaned"]["time_check"])
        self.assertEqual("valid", by_id["separated_cleaned"]["status"])
        self.assertEqual("not_checked", by_id["light"]["time_check"])


if __name__ == "__main__":
    unittest.main()
