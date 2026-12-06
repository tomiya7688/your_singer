"""正規化自己相関から基本周期の遅延を選ぶ。"""

from __future__ import annotations

from collections.abc import Sequence

# 周期音では整数倍の遅延もほぼ同じ高さになるので、全体最大のこの割合以上の山は同じ強さとみなす。
STRONG_PEAK_RATIO = 0.9
# 山の確認範囲を遅延の割合で決める。雑音による小さな山を本来の周期の山として選ばないため。
PEAK_RADIUS_RATIO = 0.125


# {
#   "責務": "select_period: 全体最大に近い高さの山のうち最も短い遅延を選ぶ",
#   "処理": ["範囲内の全体最大を求める", "短い遅延から、全体最大の90%以上で、遅延の±12.5%で最大となる山を探す", "該当する山が無ければ全体最大の遅延にする"],
#   "引数": ["correlations: first_lag から1刻みの正規化相関", "first_lag: 先頭の遅延", "min_lag: 選べる最小の遅延", "max_lag: 選べる最大の遅延"],
#   "戻り値": ["lag: 選んだ遅延(整数)", "best: 範囲内の全体最大の相関。有声判定と信頼度に使う"]
# }
def select_period(
    correlations: Sequence[float], first_lag: int, min_lag: int, max_lag: int
) -> tuple[int, float]:
    start, stop = min_lag - first_lag, max_lag - first_lag + 1
    best_index = max(range(start, stop), key=correlations.__getitem__)
    best = correlations[best_index]
    threshold = STRONG_PEAK_RATIO * best
    for index in range(max(start, 1), min(stop, len(correlations) - 1)):
        value = correlations[index]
        if value < threshold:
            continue
        # 倍周期の相関は基音とほぼ同じ高さになるため、短い周期の山を先に採る。
        # 山の判定は遅延の±12.5%の範囲で行い、2倍の遅延の山と混ざらないようにする。
        radius = max(1, round((first_lag + index) * PEAK_RADIUS_RATIO))
        window = correlations[max(0, index - radius) : index + radius + 1]
        if value >= max(window):
            return first_lag + index, best
    return first_lag + best_index, best


# {
#   "責務": "refine_lag: 整数の遅延の両隣との放物線補間で、山の頂点の小数の遅延を求める",
#   "処理": ["両隣が無い、または平坦な場合は補正を0とする", "両隣の値から放物線の頂点の位置を求め、±0.5に収める", "整数の遅延に補正を足して返す"],
#   "引数": ["lag: 選んだ整数の遅延", "correlations: 遅延ごとの正規化相関", "index: lag に対応する correlations の位置"],
#   "戻り値": ["refined: 小数を含む遅延。量子化による誤差を小さくする"]
# }
def refine_lag(lag: int, correlations: Sequence[float], index: int) -> float:
    if index <= 0 or index + 1 >= len(correlations):
        return float(lag)
    left = float(correlations[index - 1])
    center = float(correlations[index])
    right = float(correlations[index + 1])
    curvature = left - 2.0 * center + right
    if abs(curvature) < 1e-12:
        return float(lag)
    return lag + max(-0.5, min(0.5, 0.5 * (left - right) / curvature))
