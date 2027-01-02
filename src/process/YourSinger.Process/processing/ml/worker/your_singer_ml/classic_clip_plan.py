"""実測音素境界から classic 声庫の切り出し候補を計画する。"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ClipPlan:
    alias: str
    start_sample: int
    end_sample: int
    sample_rate: int

    @property
    def duration_ms(self) -> float:
        return (self.end_sample - self.start_sample) * 1000 / self.sample_rate


def plan_phone_clips(
    phones: list[str],
    starts: list[float],
    ends: list[float],
    *,
    sample_rate: int,
    frame_count: int,
) -> list[ClipPlan]:
    """各音素の実測範囲を PCM サンプルへ変換する。oto.ini の推定値は生成しない。"""
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError("正のサンプルレートが必要です。")
    if type(frame_count) is not int or frame_count <= 0:
        raise ValueError("正のフレーム数が必要です。")
    if not phones or len(phones) != len(starts) or len(phones) != len(ends):
        raise ValueError("音素と境界の数が一致しません。")
    plans = []
    previous_end = 0.0
    for phone, start, end in zip(phones, starts, ends, strict=True):
        if not isinstance(phone, str) or not phone.strip():
            raise ValueError("空の音素は使用できません。")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end)):
            raise ValueError("境界には有限の秒数が必要です。")
        if start < previous_end or end <= start:
            raise ValueError("音素境界が逆転または重複しています。")
        if start < 0 or end > frame_count / sample_rate:
            raise ValueError("音素区間が音声範囲外です。")
        first, last = round(start * sample_rate), round(end * sample_rate)
        if first < 0 or last > frame_count or first >= last:
            raise ValueError("音素区間が音声範囲外または空です。")
        plans.append(ClipPlan(phone.strip(), first, last, sample_rate))
        previous_end = end
    return plans
