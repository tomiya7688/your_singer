import random
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from your_singer_ml.vocal_separation import DEMUCS_RANDOM_SEED, DemucsVocalSeparator


# {
#   責務: [FakeDemucsEnvironment: 偽のdemucsモジュールを登録し、分離中の乱数に依存する歌声を出力する]
#   フィールド: [
#     fail: 真なら分離中に例外を投げる
#   ]
#   処理: [
#     1: demucs.audio と demucs.separate を sys.modules へ一時的に登録する
#     2: 分離時にpythonのrandomでずらし量を決め、その値を歌声ファイルへ書く
#   ]
#   副作用: [sys.modules を終了時に元へ戻す]
# }
class FakeDemucsEnvironment:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self._patcher = None

    # {
    #   責務: [__enter__: 偽のdemucsモジュールを登録する]
    #   引数: []
    #   戻り値: [self]
    #   副作用: [sys.modules へ demucs・demucs.audio・demucs.separate を登録する]
    # }
    def __enter__(self):
        demucs = types.ModuleType("demucs")
        audio = types.ModuleType("demucs.audio")
        audio.ta = types.SimpleNamespace(save=lambda *a, **k: None)
        separate = types.ModuleType("demucs.separate")
        separate.main = self._main
        demucs.audio = audio
        demucs.separate = separate
        self._patcher = mock.patch.dict(
            sys.modules,
            {"demucs": demucs, "demucs.audio": audio, "demucs.separate": separate},
        )
        self._patcher.start()
        return self

    # {
    #   責務: [__exit__: 偽のdemucsモジュールを取り除く]
    #   引数: [exc_type, exc, traceback: 例外情報]
    #   戻り値: []
    #   副作用: [sys.modules を元へ戻す]
    # }
    def __exit__(self, exc_type, exc, traceback):
        self._patcher.stop()

    # {
    #   責務: [_main: 偽のDemucs本体として、乱数依存のずらし量を歌声ファイルへ書く]
    #   処理: [1: --out の下へ htdemucs/<stem>/vocals.wav を作る 2: random.randint で値を決めて書く]
    #   引数: [argv: Demucsの引数リスト]
    #   戻り値: []
    #   エラー: [fail が真なら RuntimeError を投げる]
    # }
    def _main(self, argv):
        if self.fail:
            raise RuntimeError("偽のDemucsの失敗")
        out = Path(argv[argv.index("--out") + 1])
        source = Path(argv[-1])
        target = out / "htdemucs" / source.stem
        target.mkdir(parents=True, exist_ok=True)
        shift = random.randint(0, 1_000_000)
        (target / "vocals.wav").write_bytes(f"vocals-shift={shift}".encode("ascii"))


class VocalSeparationDeterminismTests(unittest.TestCase):
    # {
    #   責務: [setUp: 一時フォルダと入力音声の仮ファイルを用意する]
    #   処理: [1: 一時フォルダを作る 2: 入力ファイルを置く]
    #   副作用: [一時フォルダを作成する]
    # }
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.input_path = self.root / "mix.wav"
        self.input_path.write_bytes(b"RIFF-fake-input")

    # {
    #   責務: [tearDown: 一時フォルダを削除する]
    #   副作用: [一時フォルダを削除する]
    # }
    def tearDown(self) -> None:
        self._temp.cleanup()

    # {
    #   責務: [test_same_input_gives_identical_vocals: 同じ入力の2回の分離結果が一致することを確かめる]
    #   処理: [1: 1回目を分離する 2: 2回目を別の出力先へ分離する 3: 2つのバイト列を比べる]
    #   引数: []
    #   戻り値: []
    #   エラー: [不一致の場合に失敗する]
    # }
    def test_same_input_gives_identical_vocals(self) -> None:
        with FakeDemucsEnvironment():
            first = self.root / "first" / "vocals.wav"
            second = self.root / "second" / "vocals.wav"
            DemucsVocalSeparator.separate_vocals(self.input_path, first)
            # 呼び出し元の乱数が違っても、分離結果は固定の種で決まる。
            random.seed(999)
            DemucsVocalSeparator.separate_vocals(self.input_path, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    # {
    #   責務: [test_caller_random_state_is_restored: 分離の前後で呼び出し元の乱数状態が変わらないことを確かめる]
    #   処理: [1: 乱数状態を取る 2: 分離する 3: 乱数状態を比べる]
    #   引数: []
    #   戻り値: []
    #   エラー: [状態が変わった場合に失敗する]
    # }
    def test_caller_random_state_is_restored(self) -> None:
        with FakeDemucsEnvironment():
            random.seed(12345)
            before = random.getstate()
            DemucsVocalSeparator.separate_vocals(self.input_path, self.root / "out" / "vocals.wav")
            self.assertEqual(before, random.getstate())

    # {
    #   責務: [test_caller_random_state_is_restored_after_failure: 分離が失敗しても乱数状態が戻ることを確かめる]
    #   処理: [1: 乱数状態を取る 2: 失敗する分離を行う 3: 例外後の乱数状態を比べる]
    #   引数: []
    #   戻り値: []
    #   エラー: [例外が出ない、または状態が変わる場合に失敗する]
    # }
    def test_caller_random_state_is_restored_after_failure(self) -> None:
        with FakeDemucsEnvironment(fail=True):
            random.seed(777)
            before = random.getstate()
            with self.assertRaises(RuntimeError):
                DemucsVocalSeparator.separate_vocals(
                    self.input_path, self.root / "out" / "vocals.wav"
                )
            self.assertEqual(before, random.getstate())

    # {
    #   責務: [test_fake_output_depends_on_random_seed: 偽のDemucsが乱数に依存することを確かめ、上の試験の有効性を示す]
    #   処理: [1: 種の違う2つの乱数で偽の出力を直接作る 2: 内容が違うことを確かめる]
    #   引数: []
    #   戻り値: []
    #   エラー: [同じ内容になった場合に失敗する]
    # }
    def test_fake_output_depends_on_random_seed(self) -> None:
        with FakeDemucsEnvironment():
            outputs = []
            for seed in (1, 2):
                random.seed(seed)
                target = self.root / f"raw-{seed}"
                from demucs import separate  # 偽のモジュール

                separate.main(["--out", str(target), str(self.input_path)])
                outputs.append(next(target.rglob("vocals.wav")).read_bytes())
            self.assertNotEqual(outputs[0], outputs[1])

    # {
    #   責務: [test_seed_constant_is_recorded: 分離の種が定数として固定されていることを確かめる]
    #   引数: []
    #   戻り値: []
    #   エラー: [種が想定の定数でない場合に失敗する]
    # }
    def test_seed_constant_is_recorded(self) -> None:
        self.assertEqual(230, DEMUCS_RANDOM_SEED)


if __name__ == "__main__":
    unittest.main()
