from __future__ import annotations

import json
import subprocess
from pathlib import Path

# 公式の鍵の一覧は、学習後に保存された ckpt の state_dict から得る。
# 理由: base_task.py の load_finetune_ckpt は task 全体(self)へ strict=False で読むため、
# 保存 ckpt の state_dict の鍵が比較対象として同じ名前空間になり、公式モデルを組み立てる必要がない。
_READ_KEYS_SCRIPT = (
    "import json,sys,torch;"
    "c=torch.load(sys.argv[1],map_location='cpu');"
    "print(json.dumps(sorted(c['state_dict'].keys())))"
)


# {
#   責務: [compare_keys: 初期重みの鍵と公式モデルの鍵を比べ、欠けた鍵と余剰の鍵を返す(純粋関数)]
#   処理: [1: 公式にあって初期重みに無い鍵を missing にする, 2: 初期重みにあって公式に無い鍵を unexpected にする]
#   引数: [initial_keys: 初期重みの鍵の集合, model_keys: 公式モデルの鍵の集合]
#   戻り値: [(missing, unexpected): それぞれ昇順の鍵リスト]
# }
def compare_keys(initial_keys, model_keys) -> tuple[list[str], list[str]]:
    initial = set(initial_keys)
    model = set(model_keys)
    return sorted(model - initial), sorted(initial - model)


# {
#   責務: [read_checkpoint_keys: 学習用Pythonで ckpt を開き、state_dict の鍵を返す]
#   引数: [python: 学習用Python, checkpoint: ckpt のパス, environment: 実行環境変数, timeout: 秒]
#   戻り値: [keys: 鍵のリスト。読めなければ None]
# }
def read_checkpoint_keys(python, checkpoint: Path, environment: dict, timeout: float = 300):
    try:
        completed = subprocess.run(
            [str(python), "-c", _READ_KEYS_SCRIPT, str(checkpoint)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=timeout,
            check=False,
        )
        if completed.returncode != 0:
            return None
        return json.loads(completed.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


# {
#   責務: [write_key_audit: 初期重みと学習後ckptの鍵を比べて key_audit.json に記録する。学習は止めない]
#   処理: [1: 両方の鍵を読む, 2: 読めなければ status=not_run で理由を記録, 3: 比較結果を書く]
#   引数: [python: 学習用Python, initial: 初期重み, trained: 学習後ckpt, output_dir: 実行フォルダ, environment: 環境変数]
#   戻り値: [audit: 記録内容(status, missing, unexpected, missing_count)]
#   副作用: [output_dir が無ければフォルダを作る, output_dir/key_audit.json を書く]
# }
def write_key_audit(python, initial: Path, trained: Path, output_dir: Path, environment: dict):
    initial_keys = read_checkpoint_keys(python, initial, environment)
    model_keys = read_checkpoint_keys(python, trained, environment)
    if initial_keys is None or model_keys is None:
        audit = dict(status="not_run", reason="ckptの鍵を読めませんでした(未実施)", missing_count=0)
    else:
        missing, unexpected = compare_keys(initial_keys, model_keys)
        audit = dict(
            status="done", missing=missing, unexpected=unexpected, missing_count=len(missing)
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "key_audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return audit
