"""評価用 WAV の読込と、符号化や音量が違う近似重複を見つけるための指紋。"""

from __future__ import annotations

import array
import hashlib
import math
import sys
import wave
from itertools import accumulate
from operator import mul
from pathlib import Path

FINGERPRINT_VERSION = "envelope-zcr-corr-v2"
# 窓は 50 ms(10 ms の hop 5個)。非可逆符号化の遅延がフレーム境界とずれても比べられるようにする。
HOP_SECONDS = 0.01
HOPS_PER_FRAME = 5
FRAME_SECONDS = HOP_SECONDS * HOPS_PER_FRAME
# 最大音量から 40 dB 下より静かな窓は、符号化雑音で値が変わるので無音として揃える。
SILENCE_RANGE = 4.0
# 重なりがこの長さ未満の比較は、偶然の一致と区別できないので行わない。
MINIMUM_OVERLAP_FRAMES = 40
# 合成素材の再符号化(最小 0.948)と別素材(最大 0.47)の測定値の間に置く。実素材では未校正。
SIMILARITY_THRESHOLD = 0.90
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
#   "責務": "fingerprint_wav: 16bit PCM の WAV を hop ずつ読み、指紋と長さを返す",
#   "処理": ["秒を基準に hop を切るので標本化周波数の違いを吸収する", "全標本を保持せず hop の集計から窓の特徴を作る"],
#   "引数": ["path: WAV ファイル"],
#   "戻り値": ["frames: 10 ms ごとの (音量, 零交差) の一覧", "seconds: 実際に読めた長さ(秒)"],
#   "エラー": ["16bit PCM でない、または壊れた WAV は ValueError"]
# }
def fingerprint_wav(path: Path) -> tuple[list[tuple[float, float]], float]:
    try:
        with wave.open(str(path), "rb") as reader:
            if reader.getsampwidth() != 2:
                raise ValueError("評価用の音声は 16bit PCM の WAV にします。")
            channels, rate = reader.getnchannels(), reader.getframerate()
            if rate * HOP_SECONDS < 1:
                raise ValueError("標本化周波数が低すぎます。")
            hops, total, previous = [], 0, 0.0
            while True:
                # 端数のある標本化周波数でも時刻がずれないよう、境界は通し番号から求める。
                size = round((len(hops) + 1) * rate * HOP_SECONDS) - total
                block = _mono(reader.readframes(size), channels)
                total += len(block)
                if len(block) < size:
                    break
                hops.append(_summarize(block, previous))
                previous = block[-1]
    except (wave.Error, EOFError) as error:
        raise ValueError("WAV として読めません。") from error
    return _frames(hops), total / rate


# {
#   "責務": "_summarize: 1つの hop の二乗和と零交差数を集計する",
#   "処理": ["直前の標本との間の反転は別に数える"],
#   "引数": ["block: hop の標本列", "previous: 直前の標本"],
#   "戻り値": ["summary: (二乗和, 標本数, hop 内の反転数, 境界の反転数)"]
# }
def _summarize(block: list[float], previous: float) -> tuple[float, int, int, int]:
    inside = sum((a < 0) != (b < 0) for a, b in zip(block, block[1:]))
    return sum(x * x for x in block), len(block), inside, int((previous < 0) != (block[0] < 0))


# {
#   "責務": "_frames: hop の集計から重なる窓の特徴を作る",
#   "処理": ["窓の対数音量と毎秒の零交差数を求める", "静かな窓は最大音量基準の下限と零交差0に揃える"],
#   "引数": ["hops: hop の集計の一覧"],
#   "戻り値": ["frames: (音量, 零交差) の一覧"]
# }
def _frames(hops: list[tuple[float, int, int, int]]) -> list[tuple[float, float]]:
    frames = []
    for start in range(len(hops) - HOPS_PER_FRAME + 1):
        window = hops[start : start + HOPS_PER_FRAME]
        energy = math.log10(sum(x[0] for x in window) / sum(x[1] for x in window) + 1e-8)
        crossings = sum(x[2] + x[3] for x in window) - window[0][3]
        frames.append((energy, math.log10(crossings / FRAME_SECONDS + 1)))
    floor = max((x[0] for x in frames), default=0.0) - SILENCE_RANGE
    return [(energy, rate) if energy > floor else (floor, 0.0) for energy, rate in frames]


# {
#   "責務": "_mono: 16bit の生データをモノラルの標本列にする",
#   "処理": ["バイト順を合わせる", "複数チャンネルは平均する"],
#   "引数": ["raw: 生データ", "channels: チャンネル数"],
#   "戻り値": ["samples: -1 から 1 の標本列"]
# }
def _mono(raw: bytes, channels: int) -> list[float]:
    values = array.array("h", raw[: len(raw) - len(raw) % 2])
    if sys.byteorder == "big":
        values.byteswap()
    return [
        sum(values[i : i + channels]) / channels / 32768
        for i in range(0, len(values) - channels + 1, channels)
    ]


# {
#   "責務": "similarity: 2つの指紋を 10 ms 単位でずらしながら比べ、最も高い一致度を返す",
#   "処理": ["短い方は 50 ms ごとの窓を使い、長い方の各位置に当てる", "音量と零交差の相関の低い方をその位置の一致度にする"],
#   "引数": ["first: 指紋", "second: 指紋"],
#   "戻り値": ["score: 最大の一致度。短すぎる、または揺れが無く判定できないときは None"]
# }
def similarity(first: list[tuple[float, float]], second: list[tuple[float, float]]) -> float | None:
    short, long = sorted((first, second), key=len)
    probe = short[::HOPS_PER_FRAME]
    if len(probe) < MINIMUM_OVERLAP_FRAMES:
        return None
    best = None
    for phase in range(HOPS_PER_FRAME):
        target = long[phase::HOPS_PER_FRAME]
        # 位相によって長い方が1窓短くなるので、比べる長さを揃える。
        part = probe[: len(target)]
        axes = [_correlations([x[i] for x in part], [x[i] for x in target]) for i in (0, 1)]
        for scores in zip(*axes):
            usable = [x for x in scores if x is not None]
            if usable and (best is None or min(usable) > best):
                best = min(usable)
    return best


# {
#   "責務": "_correlations: 短い並びを長い並びの各位置に当てたときの相関係数を順に返す",
#   "処理": ["短い方の中心化は一度だけ行う", "窓の分散は累積和から求める", "揺れが無い位置は None にする"],
#   "引数": ["short: 短い方の値", "long: 長い方の値"],
#   "戻り値": ["scores: 位置ごとの相関係数か None"]
# }
def _correlations(short: list[float], long: list[float]) -> list[float | None]:
    size = len(short)
    mean = sum(short) / size
    centered = [x - mean for x in short]
    power = sum(x * x for x in centered)
    totals = list(accumulate(long, initial=0.0))
    squares = list(accumulate((x * x for x in long), initial=0.0))
    floor = size * MINIMUM_DEVIATION**2
    scores: list[float | None] = []
    for offset in range(len(long) - size + 1):
        total = totals[offset + size] - totals[offset]
        window = squares[offset + size] - squares[offset] - total * total / size
        if power < floor or window < floor:
            scores.append(None)
            continue
        # 短い方は中心化済みで和が0なので、長い方の平均は引かなくてよい。
        dot = sum(map(mul, centered, long[offset : offset + size]))
        scores.append(dot / math.sqrt(power * window))
    return scores
