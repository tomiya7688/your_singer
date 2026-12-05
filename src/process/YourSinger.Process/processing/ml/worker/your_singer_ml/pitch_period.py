"""正規化自己相関から基本周期の遅延を選ぶ。"""

from __future__ import annotations

from collections.abc import Sequence

# 周期音では整数倍の遅延もほぼ同じ高さになるので、全体最大のこの割合以上の山は同じ強さとみなす。
STRONG_PEAK_RATIO = 0.9


# {
#   "責務": "select_period: 全体最大に近い高さの山のうち最も短い遅延を選ぶ",
#   "処理": ["範囲内の全体最大を求める", "短い遅延から山を調べ、放物線で補った高さがしきい値以上の最初の山を選ぶ", "該当する山が無ければ全体最大の遅延にする"],
#   "引数": ["correlations: first_lag から1刻みの正規化相関", "first_lag: 先頭の遅延", "min_lag: 選べる最小の遅延", "max_lag: 選べる最大の遅延"],
#   "戻り値": ["lag: 選んだ遅延", "best: 範囲内の全体最大の相関。有声判定と信頼度に使う"]
# }
def select_period(
    correlations: Sequence[float], first_lag: int, min_lag: int, max_lag: int
) -> tuple[int, float]:
    start, stop = min_lag - first_lag, max_lag - first_lag + 1
    best_index = max(range(start, stop), key=correlations.__getitem__)
    best = correlations[best_index]
    for index in range(max(start, 1), min(stop, len(correlations) - 1)):
        left, center, right = correlations[index - 1 : index + 2]
        if not left < center >= right:
            continue
        # 本来の周期は整数の遅延の間に落ちることがあるので、比較だけは山の頂点の高さを推定する。
        curvature = left - 2 * center + right
        offset = 0.5 * (left - right) / curvature
        if center - 0.25 * (left - right) * offset >= STRONG_PEAK_RATIO * best:
            return first_lag + index, best
    return first_lag + best_index, best
