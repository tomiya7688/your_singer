from __future__ import annotations

import os
import subprocess
import wave
from pathlib import Path

import numpy as np

from .separation_weights import MDX_REVISION, WEIGHTS, weights_directory

# {
#   責務: [MDX_MODEL_FILES: 分離器の名前と、取得済みの重みファイル名の対応]
#   処理: [分離器を選ぶ環境変数の値と、読み込むONNXの保存名を結びつける]
#   補足: [ファイル名は separation_weights.WEIGHTS の name と一致させる]
# }
MDX_MODEL_FILES = {
    "mdx-kim": "Kim_Vocal_2.onnx",
    "mdx-voc": "UVR-MDX-NET-Voc_FT.onnx",
}

# {
#   責務: [MDX-Netの信号処理の定数: モデル入力 [batch, 4, 3072, 256] に合わせた値]
#   処理: [STFTの窓長・ホップ・周波数ビン数・1回の入力フレーム数を決める]
#   補足: [既定値は公開のMDX-Net実装の値。compensateは配布元の既定値で、実音源での最適化はしていない]
# }
SAMPLE_RATE = 44100
N_FFT = 6144
HOP = 1024
DIM_F = 3072
DIM_T = 256
OVERLAP_FRAMES = 64
COMPENSATE = 1.035
SEGMENT_SECONDS = 30
SEGMENT_OVERLAP_SECONDS = 2
WINDOW = np.hanning(N_FFT + 1)[:-1]

_SESSIONS: dict[str, object] = {}


# {
#   責務: [_stft_channel: 1チャンネルの音声を複素スペクトルへ変換する]
#   処理: [1: 両端を反射パディングする 2: Hann窓を掛けてフレームごとにrfftする]
#   引数: [x: 1次元の音声]
#   戻り値: [(N_FFT//2+1, フレーム数) の複素配列]
#   補足: [center=True 相当で、_istft_channel と組にして使う]
# }
def _stft_channel(x: np.ndarray) -> np.ndarray:
    pad = N_FFT // 2
    padded = np.pad(x, pad, mode="reflect")
    frames = 1 + (len(padded) - N_FFT) // HOP
    index = np.arange(N_FFT)[None, :] + HOP * np.arange(frames)[:, None]
    return np.fft.rfft(padded[index] * WINDOW, axis=1).T


# {
#   責務: [_istft_channel: _stft_channel の結果を音声へ戻す]
#   処理: [1: フレームごとに逆変換して窓を掛ける 2: 窓の二乗和で重ね合わせを正規化する 3: 先頭のパディングを除く]
#   引数: [spec: 複素スペクトル, length: 戻す音声の長さ(サンプル)]
#   戻り値: [長さ length の1次元音声]
# }
def _istft_channel(spec: np.ndarray, length: int) -> np.ndarray:
    frames = np.fft.irfft(spec.T, n=N_FFT, axis=1) * WINDOW
    count = frames.shape[0]
    total = N_FFT + HOP * (count - 1)
    signal = np.zeros(total)
    weight = np.zeros(total)
    for i in range(count):
        start = i * HOP
        signal[start : start + N_FFT] += frames[i]
        weight[start : start + N_FFT] += WINDOW**2
    signal /= np.maximum(weight, 1e-8)
    pad = N_FFT // 2
    return signal[pad : pad + length]


# {
#   責務: [_separate_chunks: 1区間(2チャンネル)をMDX-Netのチャンクに分けて推論する]
#   処理: [1: STFTで実部・虚部の4面にする 2: 256フレームずつ重ねて推論する 3: 重みで合成し逆変換する]
#   引数: [session: ONNXのセッション, input_name: 入力名, mix: (2, T) の音声]
#   戻り値: [(2, T) のボーカル推定]
#   補足: [入力の並びは L実部・L虚部・R実部・R虚部。逆の並びでは再構成が崩れるため、テストで往復を確認する]
# }
def _separate_chunks(session, input_name: str, mix: np.ndarray) -> np.ndarray:
    length = mix.shape[1]
    specs = [_stft_channel(mix[c])[:DIM_F] for c in range(2)]
    frames = specs[0].shape[1]
    stacked = np.zeros((4, DIM_F, frames), np.float32)
    for c, spec in enumerate(specs):
        stacked[2 * c] = spec.real
        stacked[2 * c + 1] = spec.imag
    step = DIM_T - OVERLAP_FRAMES
    chunks = int(np.ceil(max(frames - OVERLAP_FRAMES, 1) / step))
    padded_frames = chunks * step + OVERLAP_FRAMES
    source = np.zeros((4, DIM_F, padded_frames), np.float32)
    source[:, :, :frames] = stacked
    output = np.zeros_like(source)
    weight = np.zeros(padded_frames, np.float32)
    fade = np.hanning(DIM_T + 2)[1:-1].astype(np.float32)
    for k in range(chunks):
        start = k * step
        block = source[:, :, start : start + DIM_T][None].copy()
        estimate = session.run(None, {input_name: block})[0][0]
        output[:, :, start : start + DIM_T] += estimate * fade
        weight[start : start + DIM_T] += fade
    output /= np.maximum(weight, 1e-6)
    output = output[:, :, :frames]
    channels = []
    for c in range(2):
        spec = np.zeros((N_FFT // 2 + 1, frames), complex)
        spec[:DIM_F] = (output[2 * c] + 1j * output[2 * c + 1]) * COMPENSATE
        channels.append(_istft_channel(spec, length))
    return np.stack(channels)


# {
#   責務: [separate_array: 長い音声を区間に分けて分離し、境界を重ねて連結する]
#   処理: [1: 30秒ごとに区間を作る 2: 前後2秒を線形に重ねる 3: 重みの合計で正規化する]
#   引数: [session: ONNXのセッション, input_name: 入力名, mix: (2, T) の音声, seg_sec: 区間の秒数, ov_sec: 重ねる秒数]
#   戻り値: [(2, T) のボーカル推定]
#   補足: [区間ごとに処理するため、長い曲でもスペクトルの一括確保によるメモリ不足を防ぐ]
# }
def separate_array(
    session,
    input_name: str,
    mix: np.ndarray,
    seg_sec: int = SEGMENT_SECONDS,
    ov_sec: int = SEGMENT_OVERLAP_SECONDS,
) -> np.ndarray:
    seg = seg_sec * SAMPLE_RATE
    overlap = ov_sec * SAMPLE_RATE
    total = mix.shape[1]
    if total <= seg:
        return _separate_chunks(session, input_name, mix)
    # 1時間の音源でメモリが足りなくなるため、累積は float32 にする。
    out = np.zeros((2, total), np.float32)
    weight = np.zeros(total, np.float32)
    start = 0
    while start < total:
        end = min(start + seg, total)
        estimate = _separate_chunks(session, input_name, mix[:, start:end])
        count = end - start
        ramp = np.ones(count, np.float32)
        k = min(overlap, count)
        if start > 0:
            ramp[:k] = np.linspace(0, 1, k, endpoint=False, dtype=np.float32) + 1.0 / k
        if end < total:
            ramp[count - k :] = np.minimum(
                ramp[count - k :],
                np.linspace(1, 0, k, endpoint=False, dtype=np.float32) + 1.0 / k,
            )
        out[:, start:end] += estimate * ramp
        weight[start:end] += ramp
        if end == total:
            break
        start = end - overlap
    return out / np.maximum(weight, np.float32(1e-8))


def _read_exact(stream, nbytes: int) -> bytes:
    # {
    #   責務: [_read_exact: パイプから指定バイト数を読み切る（途中で切れたらEOFまで）]
    #   処理: [1: 残りのバイト数を読む 2: 0バイトになったら終える]
    #   引数: [stream: 読み込み元, nbytes: 読むバイト数]
    #   戻り値: [読めたバイト列（EOFなら指定より短い）]
    # }
    chunks = []
    remaining = nbytes
    while remaining > 0:
        block = stream.read(remaining)
        if not block:
            break
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)


# {
#   責務: [separate_wav_streaming: 音声を先頭から少しずつ分離し、確定した部分からWAVへ書く]
#   処理: [1: ffmpegで順に復号する 2: 区間を前後の重なりつきで分離する 3: 次の区間に影響しない部分をint16で書き出す]
#   引数: [session: ONNXのセッション, input_name: 入力名, input_path: 入力音声, output_path: 出力WAV, seg_sec: 区間の秒数, ov_sec: 重ねる秒数]
#   戻り値: [なし（output_pathへPCM16ステレオの44.1kHzを書く）]
#   エラー: [ffmpegの復号が失敗したらRuntimeError]
#   補足: [全長の配列を持たないため、1時間を超える音源でもメモリが一定になる。separate_arrayと同じ重なりの計算を使う]
# }
def separate_wav_streaming(
    session,
    input_name: str,
    input_path: Path,
    output_path: Path,
    seg_sec: int = SEGMENT_SECONDS,
    ov_sec: int = SEGMENT_OVERLAP_SECONDS,
) -> None:
    seg = seg_sec * SAMPLE_RATE
    ov = ov_sec * SAMPLE_RATE
    hop = seg - ov
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(input_path),
        "-f",
        "f32le",
        "-ac",
        "2",
        "-ar",
        str(SAMPLE_RATE),
        "-",
    ]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def read_samples(count: int) -> np.ndarray:
        # 指定したサンプル数を読み、(2, n) の float32 にする（EOFなら少ない）。
        raw = _read_exact(proc.stdout, count * 2 * 4)
        return np.frombuffer(raw, dtype="<f4").reshape(-1, 2).T.copy()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".part.wav")
    buffer = read_samples(seg + 1)
    buffer_start = 0
    start = 0
    carry_out = np.zeros((2, ov), np.float32)
    carry_w = np.zeros(ov, np.float32)
    try:
        with wave.open(str(temporary), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            while True:
                # 区間の末尾（+1サンプル）まで読み、EOFかどうかを判断できるようにする。
                missing = start + seg + 1 - (buffer_start + buffer.shape[1])
                if missing > 0:
                    more = read_samples(missing)
                    if more.shape[1] > 0:
                        buffer = np.concatenate([buffer, more], axis=1)
                cut = start - buffer_start
                if cut > 0:
                    buffer = buffer[:, cut:]
                    buffer_start = start
                available = buffer.shape[1]
                length = min(seg, available)
                if length == 0:
                    break
                is_last = available <= seg
                window = buffer[:, :length].astype(np.float64)
                estimate = _separate_chunks(session, input_name, window).astype(np.float32)
                ramp = np.ones(length, np.float32)
                k = min(ov, length)
                if start > 0:
                    ramp[:k] = np.linspace(0, 1, k, endpoint=False, dtype=np.float32) + 1.0 / k
                if not is_last:
                    ramp[length - k :] = np.minimum(
                        ramp[length - k :],
                        np.linspace(1, 0, k, endpoint=False, dtype=np.float32) + 1.0 / k,
                    )
                win_out = np.zeros((2, length), np.float32)
                win_w = np.zeros(length, np.float32)
                carried = min(ov, length)
                win_out[:, :carried] += carry_out[:, :carried]
                win_w[:carried] += carry_w[:carried]
                win_out += estimate * ramp
                win_w += ramp
                normalized = win_out / np.maximum(win_w, np.float32(1e-8))
                if is_last:
                    final = normalized
                else:
                    final = normalized[:, :hop]
                    carry_out = win_out[:, hop:]
                    carry_w = win_w[hop:]
                pcm = (np.clip(final.T, -1.0, 1.0) * 32767).astype("<i2")
                handle.writeframes(pcm.tobytes())
                if is_last:
                    break
                start += hop
    finally:
        # 途中で例外になってもffmpegとパイプを確実に閉じる。
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
    stderr = proc.stderr.read()
    proc.stderr.close()
    if proc.wait() != 0:
        raise RuntimeError(f"音声の読み込みに失敗しました: {stderr.decode(errors='replace')}")
    os.replace(temporary, output_path)


# {
#   責務: [weights_path_for: 分離器名から取得済み重みのパスを返す]
#   処理: [1: 名前を検証する 2: 重みの保存先と保存名を結ぶ]
#   引数: [model_key: mdx-kim または mdx-voc]
#   戻り値: [重みファイルのパス]
#   エラー: [未知の名前はValueErrorにする]
# }
def weights_path_for(model_key: str) -> Path:
    if model_key not in MDX_MODEL_FILES:
        raise ValueError(f"未知の分離器です: {model_key}")
    return weights_directory() / MDX_MODEL_FILES[model_key]


# {
#   責務: [_session: 分離器のONNXセッションを作り、同じ名前では使い回す]
#   処理: [1: 重みの存在を確認する 2: onnxruntimeを遅延importしてCPUで読み込む 3: キャッシュへ保存する]
#   引数: [model_key: mdx-kim または mdx-voc]
#   戻り値: [入力名とセッションの組]
#   エラー: [重みが無い場合はFileNotFoundErrorにする]
#   副作用: [_SESSIONS へ読み込んだセッションを保存する]
# }
def _session(model_key: str) -> tuple[object, str]:
    path = weights_path_for(model_key)
    if not path.exists():
        raise FileNotFoundError(f"分離の重みがありません: {path}")
    if model_key not in _SESSIONS:
        import onnxruntime as ort

        _SESSIONS[model_key] = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    session = _SESSIONS[model_key]
    return session, session.get_inputs()[0].name


# {
#   責務: [_read_stereo_44k: ffmpegで音声を44.1kHzのステレオ(2, N)として読む]
#   処理: [1: ffmpegへf32le・ステレオ・44.1kHzの生データを要求する 2: 配列へ変換する]
#   引数: [path: 音声ファイル]
#   戻り値: [(2, N) の float64 配列]
#   エラー: [ffmpegが失敗した場合にRuntimeErrorを送出する]
#   補足: [既存の前処理もffmpegを使うため、新しい音声ライブラリを増やさない]
# }
def _read_stereo_44k(path: Path) -> np.ndarray:
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-f",
        "f32le",
        "-ac",
        "2",
        "-ar",
        str(SAMPLE_RATE),
        "-",
    ]
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if completed.returncode != 0:
        raise RuntimeError(
            f"音声の読み込みに失敗しました: {completed.stderr.decode(errors='replace')}"
        )
    samples = np.frombuffer(completed.stdout, dtype="<f4").reshape(-1, 2)
    # 1時間の音源で作業メモリが足りなくなるため、float32のまま返す。
    return samples.T


# {
#   責務: [MdxVocalSeparator: MDX-Netの重みでボーカルを分離し、PCM16のステレオWAVとして保存する]
#   フィールド: [MODEL_NAME: 分離器の表示名の接頭辞]
#   処理: [1: 音声を読む 2: 区間ごとに推論する 3: 一時ファイルへ書いて差し替える]
#   補足: [重みは固定revisionとSHA-256で取得済みであることを前提にする]
# }
class MdxVocalSeparator:
    MODEL_NAME = "mdx-net"

    # {
    #   "責務": "model_info: 使う重みの名前・revision・SHA-256を返す",
    #   "処理": ["1: 分離器名から重みの定義を探す", "2: revisionと期待するSHA-256を添える"],
    #   "引数": ["model_key: mdx-kim または mdx-voc"],
    #   "戻り値": ["info: model_idとmodel_revisionとsha256"],
    #   "エラー": ["未知の名前はValueErrorにする"]
    # }
    @classmethod
    def model_info(cls, model_key: str) -> dict:
        file_name = MDX_MODEL_FILES.get(model_key)
        if file_name is None:
            raise ValueError(f"未知の分離器です: {model_key}")
        expected = next(w.sha256 for w in WEIGHTS if w.name == file_name)
        return {
            "model_id": f"{cls.MODEL_NAME}:{file_name}",
            "model_revision": MDX_REVISION,
            "sha256": expected,
        }

    # {
    #   "責務": "separate_vocals: 入力音声からボーカルを分離して保存する",
    #   "処理": ["1: 音声を44.1kHzステレオにそろえる", "2: 区間ごとにMDX-Netで推論する", "3: 一時ファイルへPCM16で書いて差し替える"],
    #   "引数": ["input_path: 入力音声", "output_path: 保存先", "model_key: mdx-kim または mdx-voc"],
    #   "戻り値": ["なし"],
    #   "エラー": ["重みが無い・読めない場合は例外をそのまま送出する"],
    #   "副作用": ["output_pathへWAVを書き込む"]
    # }
    @classmethod
    def separate_vocals(cls, input_path: Path, output_path: Path, model_key: str) -> None:
        session, input_name = _session(model_key)
        separate_wav_streaming(session, input_name, input_path, output_path)
