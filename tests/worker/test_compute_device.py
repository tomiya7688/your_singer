import unittest
from types import SimpleNamespace

from your_singer_ml import compute_device as cd


# { 責務: [fake_torch: cudaとbf16の可否を指定できる検証用torch互換オブジェクトを作る] 引数: [cuda: cuda可否, bf16: bf16可否] 戻り値: [SimpleNamespace] }
def fake_torch(cuda: bool, bf16: bool):
    return SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: cuda, is_bf16_supported=lambda: bf16)
    )


# {
#   責務: [ComputeDeviceTests: GPUとCPUの選択を確認する]
#   処理: [torchをモックしてCUDAの利用可否を切り替える]
# }
class ComputeDeviceTests(unittest.TestCase):
    def test_device_gpu_or_cpu(self):
        self.assertEqual(cd.pick_device(fake_torch(True, False)), "cuda")
        self.assertEqual(cd.pick_device(fake_torch(False, False)), "cpu")
