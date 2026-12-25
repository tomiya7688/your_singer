from __future__ import annotations

import os

# CPUスレッド数の既定値は「指定なし」。論理コア数の全コアを使う。
CPU_THREADS_DEFAULT = None
# 学習子プロセスへ渡すスレッド数の環境変数。torch の intra-op と BLAS 系の両方を揃える。
THREAD_ENVIRONMENT_VARIABLES = ("OMP_NUM_THREADS", "MKL_NUM_THREADS")


# {
#   責務: [resolve_cpu_threads: 利用者が指定したCPUコア数を、学習に使う実スレッド数へ解決する]
#   処理: [1: 未指定(None・空文字)なら論理コア数の全コアを返す 2: 整数・数字だけの文字列へ変換する 3: 1以上かつ論理コア数以下なら採用する]
#   引数: [requested: 利用者の指定(None・整数・数字文字列)、logical_cores: 論理コア数(未指定は os.cpu_count())]
#   戻り値: [解決後のスレッド数(1以上、論理コア数以下の整数)]
#   エラー: [非数・真偽値・小数は ValueError。範囲外(0以下、論理コア数超過)も ValueError。既定へは戻さず理由を文章で返す]
#   補足: [範囲外を既定へ黙って戻すと利用者の指定が無視されるため、理由付きで失敗させる]
# }
def resolve_cpu_threads(requested: object, logical_cores: int | None = None) -> int:
    available = logical_cores if logical_cores is not None else (os.cpu_count() or 1)
    if requested is None or (isinstance(requested, str) and requested.strip() == ""):
        return available
    if isinstance(requested, bool):
        raise ValueError("CPUコア数は整数で指定してください。真偽値は指定できません。")
    if isinstance(requested, int):
        value = requested
    elif isinstance(requested, str) and requested.strip().isdecimal():
        value = int(requested.strip())
    else:
        raise ValueError(f"CPUコア数は整数で指定してください: {requested!r}")
    if value < 1:
        raise ValueError(f"CPUコア数は1以上で指定してください: {value}")
    if value > available:
        raise ValueError(f"CPUコア数は論理コア数({available})以下で指定してください: {value}")
    return value


# {
#   責務: [apply_cpu_threads: 解決済みのスレッド数を、学習子プロセスの環境変数へ反映する]
#   処理: [1: 環境変数の辞書を複製する 2: OMP_NUM_THREADS と MKL_NUM_THREADS へ同じ値を入れる]
#   引数: [environment: 子プロセスへ渡す環境変数, threads: resolve_cpu_threads の戻り値]
#   戻り値: [スレッド数を反映した新しい環境変数の辞書(引数は変更しない)]
#   副作用: [なし]
#   補足: [torch.set_num_threads は学習を行う子プロセス内で呼ばれないため、torch が起動時に読む OMP_NUM_THREADS で反映する]
# }
def apply_cpu_threads(environment: dict[str, str], threads: int) -> dict[str, str]:
    updated = dict(environment)
    for name in THREAD_ENVIRONMENT_VARIABLES:
        updated[name] = str(threads)
    return updated
