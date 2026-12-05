from __future__ import annotations

import random
import re
import tempfile
import threading
import wave
from functools import partial
from pathlib import Path


# {
#   責務: [
#     DemucsVocalSeparator: Demucsの保存形式を制御し、歌声ファイルを安全に分離する
#   ]
#   フィールド: [
#     _AUDIO_SAVE_LOCK: Demucs共有保存関数の一時差し替えを直列化するロック
#   ]
#   処理: [
#     1: Demucs出力を互換性のあるPCM16 WAVで保存する
#     2: 一時出力先を使い、完成した歌声ファイルだけを公開する
#   ]
# }
# {
#   責務: [DEMUCS_RANDOM_SEED: Demucs分離中に使う乱数の種(shifts=1 のずらし量を同じ入力で固定する)]
#   処理: [分離の直前に種を設定し、終了後に呼び出し元の乱数状態へ戻す]
#   補足: [Demucsのshiftsはpythonのrandomでずらし量を決めるため、種を固定しないと同じ入力でも出力が変わる(#230)]
# }
DEMUCS_RANDOM_SEED = 230


class DemucsVocalSeparator:
    MODEL_NAME = "htdemucs"
    _AUDIO_SAVE_LOCK = threading.Lock()

    # {
    #   "責務": "model_info: 使う分離モデルの名前と、導入済みパッケージが指定する版を返す",
    #   "処理": ["1: Demucsの版と同梱のモデル定義を読む", "2: 重みのsignatureとchecksumを版にする", "3: 読めない場合は版を不明にする"],
    #   "引数": [],
    #   "戻り値": ["info: model_idとmodel_revision(不明ならNone)"]
    # }
    @classmethod
    def model_info(cls) -> dict:
        try:
            import demucs

            remote = Path(demucs.__file__).parent / "remote"
            definition = (remote / f"{cls.MODEL_NAME}.yaml").read_text(encoding="utf-8")
            files = (remote / "files.txt").read_text(encoding="utf-8").split()
            # 定義が挙げる重みは、取得時にファイル名のchecksumと照合される。
            weights = [
                name.removesuffix(".th")
                for signature in re.findall(r"'([0-9a-f]{8})'", definition)
                for name in files
                if name.startswith(f"{signature}-")
            ]
            revision = f"demucs-{demucs.__version__}:{'+'.join(weights)}" if weights else None
        except (ImportError, OSError, AttributeError, UnicodeError):
            revision = None
        return {"model_id": cls.MODEL_NAME, "model_revision": revision}

    # {
    #   責務: [_save_demucs_audio: Demucs出力をPCM16 WAVまたは元の保存関数へ渡す]
    #   処理: [1: WAV以外を元処理へ委譲する 2: WAVを形式検査し標準waveで保存する]
    #   引数: [path: 保存先, waveform: Demucs音声, sample_rate: サンプルレート, original_save: 元保存関数]
    #   戻り値: []
    #   エラー: [非対応形式または不正な音声形状の場合に失敗する]
    # }
    @staticmethod
    def _save_demucs_audio(
        path: str | Path,
        waveform,
        sample_rate: int,
        *,
        original_save,
        **kwargs,
    ) -> None:
        # WAV以外はDemucsが元から利用する保存実装へ委譲する。
        if Path(path).suffix.lower() != ".wav":
            original_save(path, waveform, sample_rate=sample_rate, **kwargs)
            return

        encoding = kwargs.get("encoding", "PCM_S")
        bits_per_sample = kwargs.get("bits_per_sample", 16)
        if encoding != "PCM_S" or bits_per_sample != 16:
            raise RuntimeError("Demucs出力はPCM16 WAVで保存する必要があります。")

        import torch

        samples = waveform.detach().to(device="cpu", dtype=torch.float32)
        if samples.ndim == 1:
            samples = samples.unsqueeze(0)
        if samples.ndim != 2:
            raise ValueError("Demucs出力の音声テンソルは[channels, frames]である必要があります。")

        # チャンネル別音声をwaveが要求するPCM16フレーム配列へ変換する。
        pcm = (
            samples.clamp(-1.0, 1.0)
            .mul(32768.0)
            .round()
            .clamp(-32768, 32767)
            .to(dtype=torch.int16)
            .transpose(0, 1)
            .contiguous()
        )
        with wave.open(str(path), "wb") as output:
            output.setnchannels(int(samples.shape[0]))
            output.setsampwidth(2)
            output.setframerate(int(sample_rate))
            output.writeframes(pcm.numpy().astype("<i2", copy=False).tobytes())

    # {
    #   責務: [separate_vocals: Demucsで入力音声から歌声トラックを作る]
    #   処理: [1: Demucsを確認する 2: 一意な一時領域で分離する 3: 歌声だけを出力先へ置く]
    #   引数: [input_path: 分離する音声, output_path: 歌声の保存先]
    #   戻り値: []
    #   エラー: [Demucsが利用できない場合または歌声出力が一意でない場合に失敗する]
    #   副作用: [output_pathへ分離した歌声を書き込む]
    # }
    @classmethod
    def separate_vocals(cls, input_path: Path, output_path: Path) -> None:
        try:
            from demucs import audio as demucs_audio
            from demucs import separate as demucs_separate
        except ImportError as error:
            raise RuntimeError(
                "歌声分離に必要なDemucsが利用できません。伴奏入り音声を分離済みとして扱わないため、処理を中止しました。"
            ) from error

        # 同名出力の並行実行でも既存ファイルを消さないよう親フォルダを用意する。
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with cls._AUDIO_SAVE_LOCK:
            # 呼び出し元の乱数状態を退避し、分離中だけ固定の種で実行する(shifts のずらし量を同じ入力で一定にする)。
            caller_random_state = random.getstate()
            # 前処理の保存フックを退避し、Demucs実行中だけPCM16対応の保存処理へ差し替える。
            original_save = demucs_audio.ta.save
            demucs_audio.ta.save = partial(
                cls._save_demucs_audio,
                original_save=original_save,
            )
            try:
                random.seed(DEMUCS_RANDOM_SEED)
                with tempfile.TemporaryDirectory(
                    prefix=f".demucs-{output_path.stem}-",
                    dir=output_path.parent,
                ) as temporary_output_dir:
                    demucs_separate.main(
                        [
                            "--two-stems=vocals",
                            f"--name={cls.MODEL_NAME}",
                            "--out",
                            temporary_output_dir,
                            str(input_path),
                        ]
                    )

                    vocal_candidates = list(Path(temporary_output_dir).glob("*/**/vocals.wav"))
                    if len(vocal_candidates) != 1:
                        raise RuntimeError("Demucsは歌声ファイルを1件だけ生成する必要があります。")

                    # 一時領域と同じ親から完成済みファイルだけを置き換える。
                    vocal_candidates[0].replace(output_path)
            finally:
                demucs_audio.ta.save = original_save
                random.setstate(caller_random_state)
