"""評価用 WAV の読込と、符号化や音量が違う近似重複を見つけるための指紋。"""

from __future__ import annotations

import array
import hashlib
import math
import sys
import wave
from pathlib import Path

FINGERPRINT_VERSION = "envelope-zcr-corr-v1"
FRAME_SECONDS = 0.05
# 重なりがこの長さ未満の比較は、偶然の一致と区別できないので行わない。
MINIMUM_OVERLAP_FRAMES = 40
SIMILARITY_THRESHOLD = 0.97
# 特徴の揺れがこれ未満の信号(定常音や無音)は、相関で同一性を判定できない。
MINIMUM_DEVIATION = 1e-3


# {
#   "責務": "sha256_of: ファイル内容の SHA-256 を返す",
#   "処理": ["分割して読み、hash を計算する"],
#   "引数": ["path: 対象ファイル"],
#   "戻り値": ["digest: 16進の小文字"]
# }
def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# {
#   "責務": "read_wav: 16bit PCM の WAV をモノラルの標本列として読む",
#   "処理": ["形式を確認する", "複数チャンネルは平均する"],
#   "引数": ["path: WAV ファイル"],
#   "戻り値": ["samples: -1 から 1 の標本列", "rate: 標本化周波数"],
#   "エラー": ["16bit PCM でない、または壊れた WAV は ValueError"]
# }
def read_wav(path: Path) -> tuple[list[float], int]:
    try:
        with wave.open(str(path), "rb") as reader:
            if reader.getsampwidth() != 2:
                raise ValueError("評価用の音声は 16bit PCM の WAV にします。")
            channels, rate = reader.getnchannels(), reader.getframerate()
            raw = reader.readframes(reader.getnframes())
    except (wave.Error, EOFError) as error:
        raise ValueError("WAV として読めません。") from error
    values = array.array("h", raw[: len(raw) - len(raw) % 2])
    if sys.byteorder == "big":
        values.byteswap()
    frames = len(values) // channels
    mono = [
        sum(values[i * channels : (i + 1) * channels]) / channels / 32768 for i in range(frames)
    ]
    return mono, rate


# {
#   "責務": "fingerprint: 一定時間ごとの音量と零交差率の並びを作る",
#   "処理": ["秒を基準にフレームを切るので標本化周波数の違いを吸収する", "対数音量と毎秒の零交差数を求める"],
#   "引数": ["samples: 標本列", "rate: 標本化周波数"],
#   "戻り値": ["frames: (音量, 零交差) の一覧"]
# }
def fingerprint(samples: list[float], rate: int) -> list[tuple[float, float]]:
    size = max(1, round(rate * FRAME_SECONDS))
    frames = []
    for start in range(0, len(samples) - size + 1, size):
        block = samples[start : start + size]
        energy = math.log10(sum(x * x for x in block) / size + 1e-8)
        crossings = sum((a < 0) != (b < 0) for a, b in zip(block, block[1:])) / FRAME_SECONDS
        frames.append((energy, math.log10(crossings + 1)))
    return frames


# {
#   "責務": "similarity: 2つの指紋を時間をずらしながら比べ、最も高い一致度を返す",
#   "処理": ["短い方を長い方の上でずらす", "音量と零交差の相関の低い方をその位置の一致度にする"],
#   "引数": ["first: 指紋", "second: 指紋"],
#   "戻り値": ["score: 最大の一致度。短すぎる、または揺れが無く判定できないときは None"]
# }
def similarity(first: list[tuple[float, float]], second: list[tuple[float, float]]) -> float | None:
    short, long = sorted((first, second), key=len)
    if len(short) < MINIMUM_OVERLAP_FRAMES:
        return None
    best = None
    for offset in range(len(long) - len(short) + 1):
        window = long[offset : offset + len(short)]
        scores = [
            _correlation([x[axis] for x in short], [x[axis] for x in window]) for axis in (0, 1)
        ]
        usable = [x for x in scores if x is not None]
        if usable and (best is None or min(usable) > best):
            best = min(usable)
    return best


def _correlation(first: list[float], second: list[float]) -> float | None:
    mean_a, mean_b = sum(first) / len(first), sum(second) / len(second)
    a = [x - mean_a for x in first]
    b = [x - mean_b for x in second]
    power_a, power_b = sum(x * x for x in a), sum(x * x for x in b)
    if min(power_a, power_b) / len(a) < MINIMUM_DEVIATION**2:
        return None
    return sum(x * y for x, y in zip(a, b)) / math.sqrt(power_a * power_b)
