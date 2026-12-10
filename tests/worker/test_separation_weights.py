import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from your_singer_ml.separation_weights import (
    SeparationWeight,
    ensure_separation_weights,
    ensure_weight,
    sha256_of,
)

PAYLOAD = b"fake-onnx-weights" * 100
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


def _opener_serving(data: bytes):
    """テスト用に、与えたバイト列を返す関数を作る。

    責務: 通信せずに取得元の応答を模擬する
    引数: [data: 返すバイト列]
    戻り値: [URLを受けて応答を返す関数]
    """

    def opener(url: str):
        return io.BytesIO(data)

    return opener


def _failing_opener(url: str):
    """テスト用に、必ず通信失敗になる関数を作る。

    責務: 取得に失敗する状況を模擬する
    引数: [url: 取得元]
    例外: [OSError]
    """
    raise OSError("network down")


class SeparationWeightsTest(unittest.TestCase):
    def test_downloads_and_keeps_file_when_sha_matches(self):
        weight = SeparationWeight("m.onnx", "https://example.invalid/m.onnx", PAYLOAD_SHA)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(
                ensure_weight(weight, directory, _opener_serving(PAYLOAD)), "downloaded"
            )
            self.assertEqual(sha256_of(directory / "m.onnx"), PAYLOAD_SHA)
            self.assertFalse((directory / "m.onnx.part").exists())

    def test_existing_valid_file_is_not_downloaded_again(self):
        weight = SeparationWeight("m.onnx", "https://example.invalid/m.onnx", PAYLOAD_SHA)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "m.onnx").write_bytes(PAYLOAD)
            self.assertEqual(ensure_weight(weight, directory, _failing_opener), "existing")

    def test_sha_mismatch_is_rejected_and_partial_file_removed(self):
        weight = SeparationWeight("m.onnx", "https://example.invalid/m.onnx", PAYLOAD_SHA)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(
                ensure_weight(weight, directory, _opener_serving(b"tampered")), "mismatch"
            )
            self.assertFalse((directory / "m.onnx").exists())
            self.assertFalse((directory / "m.onnx.part").exists())

    def test_network_failure_is_recorded_without_raising(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = ensure_separation_weights(Path(tmp), _failing_opener)
            self.assertTrue(status)
            self.assertTrue(all(value == "error: OSError" for value in status.values()))


if __name__ == "__main__":
    unittest.main()
