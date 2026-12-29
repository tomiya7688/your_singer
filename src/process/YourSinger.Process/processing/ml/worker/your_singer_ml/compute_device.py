from __future__ import annotations


# {
#   責務: [pick_device: cudaが使えればGPU、無ければCPUを返す(CPU実行を引き続き維持する)]
#   処理: [1: torchの取り込みを試す 2: cuda利用可否を問い合わせる 3: 失敗時はcpuにする]
#   引数: [torch_module: 差し替え用のtorch互換オブジェクト。Noneなら実物を使う]
#   戻り値: ["cuda" または "cpu"]
#   エラー: [torch未導入や問い合わせ失敗は例外にせずcpuへ落とす]
# }
def pick_device(torch_module=None) -> str:
    try:
        torch = torch_module
        if torch is None:
            import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"
