import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from your_singer_ml import vocoder_weights
from your_singer_ml.vocoder_weights import (
    VocoderFetchError,
    VocoderFile,
    ensure_vocoder,
    ensure_vocoder_file,
    vocoder_directory,
)

PAYLOAD = b"fake-vocoder" * 50
ITEM = VocoderFile(
    "model.ckpt",
    "https://example.invalid/model.ckpt",
    len(PAYLOAD),
    hashlib.sha256(PAYLOAD).hexdigest(),
)


def _serving(data: bytes, calls: list | None = None):
    """テスト用に、与えたバイト列を返す関数を作る。

    責務: 通信せずに取得元の応答を模擬する
    引数: [data: 返すバイト列, calls: 呼出URLの記録先]
    戻り値: [URLを受けて応答を返す関数]
    """

    def opener(url: str):
        if calls is not None:
            calls.append(url)
        return io.BytesIO(data)

    return opener


def _failing(url: str):
    """テスト用に、必ず通信失敗になる関数。

    責務: 取得に失敗する状況を模擬する
    例外: [OSError]
    """
    raise OSError("network down")


class VocoderWeightsTests(unittest.TestCase):
    """vocoder取得の分岐（既存・取得・不一致・失敗）を通信なしで確認する。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_pinned_constants(self):
        self.assertIn("2a1028d486643d4964b04f3e7bd6321a1eb7da7b", vocoder_weights.FILES[0].url)
        self.assertEqual(vocoder_weights.FILES[0].size, 56663267)
        self.assertEqual(vocoder_weights.FILES[1].size, 607)

    def test_downloads_when_missing(self):
        calls: list = []
        self.assertEqual(
            ensure_vocoder_file(ITEM, self.root, _serving(PAYLOAD, calls)), "downloaded"
        )
        self.assertEqual((self.root / "model.ckpt").read_bytes(), PAYLOAD)
        self.assertEqual(len(calls), 1)
        self.assertFalse((self.root / "model.ckpt.part").exists())

    def test_existing_valid_file_is_not_fetched(self):
        (self.root / "model.ckpt").write_bytes(PAYLOAD)
        self.assertEqual(ensure_vocoder_file(ITEM, self.root, _failing), "existing")

    def test_corrupt_existing_is_replaced(self):
        (self.root / "model.ckpt").write_bytes(b"x" * len(PAYLOAD))
        self.assertEqual(ensure_vocoder_file(ITEM, self.root, _serving(PAYLOAD)), "downloaded")
        self.assertEqual((self.root / "model.ckpt").read_bytes(), PAYLOAD)

    def test_mismatch_leaves_nothing(self):
        (self.root / "model.ckpt").write_bytes(b"old")
        bad = b"y" * len(PAYLOAD)
        with self.assertRaises(VocoderFetchError):
            ensure_vocoder_file(ITEM, self.root, _serving(bad))
        self.assertFalse((self.root / "model.ckpt").exists())
        self.assertFalse((self.root / "model.ckpt.part").exists())

    def test_size_mismatch_is_rejected(self):
        with self.assertRaises(VocoderFetchError):
            ensure_vocoder_file(ITEM, self.root, _serving(PAYLOAD + b"z"))

    def test_notice_checks_size_only(self):
        notice = VocoderFile("NOTICE.txt", "https://example.invalid/n", 5, None)
        self.assertEqual(ensure_vocoder_file(notice, self.root, _serving(b"hello")), "downloaded")
        with self.assertRaises(VocoderFetchError):
            ensure_vocoder_file(notice, self.root / "other", _serving(b"hi"))

    def test_ensure_vocoder_places_all_files_under_trainer(self):
        files = (
            ITEM,
            VocoderFile(
                "config.json", "https://example.invalid/c", 2, hashlib.sha256(b"{}").hexdigest()
            ),
        )
        with patch.object(vocoder_weights, "FILES", files):

            def opener(url: str):
                return io.BytesIO(PAYLOAD if url.endswith("model.ckpt") else b"{}")

            status = ensure_vocoder(self.root, opener)
        self.assertEqual(status, {"model.ckpt": "downloaded", "config.json": "downloaded"})
        self.assertTrue((vocoder_directory(self.root) / "config.json").is_file())

    def test_network_failure_raises_without_fallback(self):
        with self.assertRaises(VocoderFetchError) as ctx:
            ensure_vocoder(self.root, _failing)
        self.assertIn("model.ckpt", str(ctx.exception))
        self.assertFalse((vocoder_directory(self.root) / "model.ckpt").exists())


if __name__ == "__main__":
    unittest.main()
