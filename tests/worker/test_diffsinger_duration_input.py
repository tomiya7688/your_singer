import csv
import hashlib
import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from your_singer_ml import diffsinger_duration_input as duration

RATE = 1000


def write_wav(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(struct.pack("<h", 0) * round(seconds * RATE))


# {
#   責務: [DiffSingerDurationInputTests: 拍の語分割・保留理由・公式列・来歴・既存出力の拒否を確認する]
#   補足: [合成の音響学習入力で確認する。公式binarizer・実Trainerでの実行は未検証]
# }
class DiffSingerDurationInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.job = self.root / "training" / "diffsinger" / "job-1"
        (self.job / "acoustic-input" / "wavs").mkdir(parents=True)
        self.payload = dict(project_root=str(self.root), job_id="job-1", dataset_fingerprint="fp")

    # {
    #   責務: [wav_hash: 音声ファイルのsha256を返す]
    #   引数: [path: 音声ファイル]
    #   戻り値: [digest: 16進のsha256]
    # }
    def wav_hash(self, path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    # {
    #   責務: [refresh_hash: 音響入力の provenance の sha256 を、現在の音声に合わせて更新する]
    #   処理: [音声を書き換えた後の保留理由を、ヘッダ検査など別の理由で確かめるために使う]
    #   引数: [name: クリップ名]
    # }
    def refresh_hash(self, name: str) -> None:
        source = self.job / "acoustic-input"
        path = source / "provenance.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        for item in record["items"]:
            if item["name"] == name:
                item["wav_sha256"] = self.wav_hash(source / "wavs" / f"{name}.wav")
        path.write_text(json.dumps(record), encoding="utf-8")

    def build(self, clips):
        # clips: name -> (phones, durations, wav_seconds)
        source = self.job / "acoustic-input"
        with (source / "transcriptions.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["name", "ph_seq", "ph_dur"])
            for name, (phones, durations, seconds) in clips.items():
                writer.writerow([name, " ".join(phones), " ".join(str(d) for d in durations)])
                write_wav(source / "wavs" / f"{name}.wav", seconds)
        # 音響入力の作成時に残す clip の sha256 を、書いた音声から記録する。
        hashes = {name: self.wav_hash(source / "wavs" / f"{name}.wav") for name in clips}
        provenance = dict(
            schema="your-singer-diffsinger-acoustic-v1",
            job_id="job-1",
            dataset_fingerprint="fp",
            weight_manifest_sha256="w" * 64,
            items=[
                dict(
                    name=n,
                    segment_id="seg-" + n,
                    training_weight=1.0,
                    wav_sha256=hashes[n],
                    measurement=dict(path="m", sha256="0" * 64),
                )
                for n in clips
            ],
        )
        (source / "provenance.json").write_text(json.dumps(provenance), encoding="utf-8")

    def test_moras_group_consonant_with_vowel_and_standalone_phonemes(self):
        self.assertEqual(
            duration.group_moras(["k", "a", "N", "sh", "i", "cl", "t", "e", "a"]),
            [2, 1, 2, 1, 2, 1],
        )
        for bad in (["k"], ["k", "k", "a"], ["k", "N"], ["x"]):
            with self.assertRaises(ValueError):
                duration.group_moras(bad)

    def test_valid_clips_are_written_with_ph_num_and_provenance(self):
        self.build({"c1": (["k", "a", "N"], [0.2, 0.3, 0.5], 1.0)})
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual(
            (result["item_count"], result["held_count"], result["training_run"]), (1, 0, False)
        )
        out = self.job / "duration-input"
        with (out / "transcriptions.csv").open(encoding="utf-8", newline="") as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(list(row), duration.CSV_COLUMNS)
        self.assertEqual(row["ph_num"], "2 1")
        record = json.loads((out / "provenance.json").read_text(encoding="utf-8"))
        self.assertFalse(record["word_grouping"]["measured"])
        self.assertEqual(record["items"][0]["segment_id"], "seg-c1")
        self.assertTrue((out / "wavs" / "c1.wav").is_file())

    def test_boundary_flags_follow_cl_and_adjacent_vowels(self):
        # 促音 cl を含むクリップは low、同じ母音が隣接するクリップは長音の内部が未測定、通常クリップは空になる。
        self.build(
            {
                "sokuon": (["a", "cl", "t", "a"], [0.2, 0.2, 0.2, 0.4], 1.0),
                "long": (["k", "a", "a"], [0.2, 0.3, 0.5], 1.0),
                "plain": (["k", "a", "N"], [0.2, 0.3, 0.5], 1.0),
            }
        )
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (3, 0))
        record = json.loads(
            (self.job / "duration-input" / "provenance.json").read_text(encoding="utf-8")
        )
        flags = {item["name"]: item["boundary_flags"] for item in record["items"]}
        self.assertEqual(flags["sokuon"]["boundary_quality"], "low")
        self.assertIs(flags["long"]["long_vowel_internal_measured"], False)
        self.assertEqual(flags["plain"], {})
        self.assertFalse(record["word_grouping"]["measured"])

    def test_dictionary_contains_only_phones_of_accepted_clips(self):
        # 保留クリップ("n g a")にしか無い n と g は辞書に入らず、採用クリップの k と a だけが入る。
        self.build(
            {
                "ok": (["k", "a"], [0.3, 0.7], 1.0),
                "held": (["n", "g", "a"], [0.1, 0.1, 0.8], 1.0),
            }
        )
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 1))
        dictionary = (self.job / "duration-input" / "dictionary-ja.txt").read_text(encoding="utf-8")
        self.assertEqual(dictionary, "a\ta\nk\tk\n")

    def test_bad_clips_are_held_with_reasons_and_not_discarded_silently(self):
        self.build(
            {
                "ok": (["a"], [1.0], 1.0),
                "unknown": (["x"], [1.0], 1.0),
                "dangling": (["k"], [1.0], 1.0),
                "negative": (["a"], [-1.0], 1.0),
                "zero": (["a", "i"], [0.0, 1.0], 1.0),
                "overrun": (["a"], [1.5], 1.0),
            }
        )
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 5))
        record = json.loads(
            (self.job / "duration-input" / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            {h["name"] for h in record["held"]},
            {"unknown", "dangling", "negative", "zero", "overrun"},
        )
        self.assertTrue(all(h["reason"] for h in record["held"]))

    def test_duplicate_names_are_rejected_and_a_zero_sample_rate_wav_is_held(self):
        self.build({"a": (["a"], [1.0], 1.0)})
        source = self.job / "acoustic-input"
        with (source / "transcriptions.csv").open("a", encoding="utf-8", newline="") as stream:
            stream.write("a,a,1.0\n")
        with self.assertRaises(ValueError):
            duration.prepare_diffsinger_duration(self.payload)
        self.assertFalse((self.job / "duration-input").exists())
        # 先頭のWAVヘッダのサンプルレートを0にした不正な音声は、処理全体を止めずに保留する。
        self.build({"ok": (["a"], [1.0], 1.0), "zero": (["a"], [1.0], 1.0)})
        wav = source / "wavs" / "zero.wav"
        data = bytearray(wav.read_bytes())
        data[24:28] = (0).to_bytes(4, "little")
        wav.write_bytes(bytes(data))
        self.refresh_hash("zero")
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 1))

    def test_clip_changed_after_acoustic_stage_is_held_with_reason(self):
        # 音響入力の作成後に書き換えた音声は、推定や再利用で通さず保留する。他のクリップは残る。
        self.build({"ok": (["a"], [1.0], 1.0), "changed": (["a"], [1.0], 1.0)})
        wav = self.job / "acoustic-input" / "wavs" / "changed.wav"
        data = bytearray(wav.read_bytes())
        data[-2:] = (1234).to_bytes(2, "little", signed=True)
        wav.write_bytes(bytes(data))
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 1))
        record = json.loads(
            (self.job / "duration-input" / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual([h["name"] for h in record["held"]], ["changed"])
        self.assertIn("変更されています", record["held"][0]["reason"])
        self.assertFalse((self.job / "duration-input" / "wavs" / "changed.wav").exists())

    def test_clip_without_acoustic_hash_is_held_not_discarded_silently(self):
        # 古い音響入力(sha256 無し)から作った clip は、照合できないため理由付きで保留する。
        self.build({"ok": (["a"], [1.0], 1.0), "old": (["a"], [1.0], 1.0)})
        path = self.job / "acoustic-input" / "provenance.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        for item in record["items"]:
            if item["name"] == "old":
                del item["wav_sha256"]
        path.write_text(json.dumps(record), encoding="utf-8")
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 1))
        held = json.loads(
            (self.job / "duration-input" / "provenance.json").read_text(encoding="utf-8")
        )["held"]
        self.assertIn("sha256がありません", held[0]["reason"])

    def test_provenance_records_source_lock_hash_and_no_held_clip_is_copied(self):
        # 固定ソースの取得情報の sha256 を来歴に残す。保留したクリップの音声は出力へ入らない。
        self.build({"ok": (["a"], [1.0], 1.0), "bad": (["x"], [1.0], 1.0)})
        result = duration.prepare_diffsinger_duration(self.payload)
        self.assertEqual((result["item_count"], result["held_count"]), (1, 1))
        out = self.job / "duration-input"
        record = json.loads((out / "provenance.json").read_text(encoding="utf-8"))
        lock = Path(duration.__file__).resolve().parent.parent / "resources"
        expected = hashlib.sha256((lock / "diffsinger-source.lock.json").read_bytes()).hexdigest()
        self.assertEqual(record["source_lock_sha256"], expected)
        self.assertEqual(sorted(p.name for p in (out / "wavs").iterdir()), ["ok.wav"])
        self.assertEqual(record["items"][0]["wav_sha256"], self.wav_hash(out / "wavs" / "ok.wav"))

    def test_job_mismatch_existing_output_and_no_usable_clip_fail_without_output(self):
        self.build({"bad": (["x"], [1.0], 1.0)})
        with self.assertRaises(ValueError):
            duration.prepare_diffsinger_duration(self.payload)
        self.assertFalse((self.job / "duration-input").exists())
        self.assertEqual([p.name for p in self.job.iterdir()], ["acoustic-input"])
        with self.assertRaises(ValueError):
            duration.prepare_diffsinger_duration({**self.payload, "dataset_fingerprint": "other"})
        (self.job / "duration-input").mkdir()
        with self.assertRaises(FileExistsError):
            duration.prepare_diffsinger_duration(self.payload)


if __name__ == "__main__":
    unittest.main()
