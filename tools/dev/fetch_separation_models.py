"""分離モデルの重みを、固定したrevisionとSHA-256で取得する開発用スクリプト。

重みはリポジトリに同梱しません。取得先・revision・SHA-256を下の一覧で固定し、
取得後にSHA-256が一致しないファイルは使わずに削除します。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# 取得対象。revisionは取得元のコミットIDに固定する。
MIRROR = "https://huggingface.co/aaatmy/uvr-mdx-net-onnx/resolve"
MDX_REVISION = "1d1cf7c799e578a6ba1167c6ecbb010fe4c92649"


@dataclass(frozen=True)
class ModelFile:
    """取得する重みファイル1件の情報。

    責務: 取得元URL・保存名・期待するSHA-256を保持する
    フィールド:
        name: 保存先のファイル名
        url: 取得元のURL（revisionに固定）
        sha256: 期待するSHA-256（小文字16進）
    補足: [重みの配布条件は取得元の表記に依る。元の作者の条件は未確認（docs/design/v1-quality/separation-model-candidates.md）]
    """

    name: str
    url: str
    sha256: str


MODELS: tuple[ModelFile, ...] = (
    ModelFile(
        name="UVR-MDX-NET-Voc_FT.onnx",
        url=f"{MIRROR}/{MDX_REVISION}/UVR-MDX-NET-Voc_FT.onnx",
        sha256="534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111",
    ),
    ModelFile(
        name="Kim_Vocal_2.onnx",
        url=f"{MIRROR}/{MDX_REVISION}/Kim_Vocal_2.onnx",
        sha256="ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b",
    ),
)


def sha256_of(path: Path) -> str:
    """ファイルのSHA-256を返す。

    責務: ファイル全体のSHA-256を計算する
    処理: [チャンク単位で読み、ハッシュを更新する]
    引数: [path: 対象ファイル]
    戻り値: [小文字16進のSHA-256]
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(model: ModelFile, out_dir: Path) -> bool:
    """重み1件を取得し、SHA-256を検証する。

    責務: 既に正しいファイルがあれば何もせず、無ければ取得して検証する
    処理: [
        1: 既存ファイルのSHA-256が一致すれば終了する
        2: 取得して一時ファイルへ保存する
        3: SHA-256が一致したら本ファイルへ置く。一致しなければ削除する
    ]
    引数: [model: 取得対象, out_dir: 保存先ディレクトリ]
    戻り値: [検証が通って使えるならTrue]
    副作用: [out_dir に一時ファイルと取得結果を書く。検証に失敗した一時ファイルは削除する]
    エラー: [通信エラーは例外として呼び出し元へ伝える]
    """
    target = out_dir / model.name
    if target.exists() and sha256_of(target) == model.sha256:
        print(f"ok (既存): {model.name}")
        return True
    temp = out_dir / (model.name + ".part")
    with urllib.request.urlopen(model.url, timeout=600) as response, temp.open("wb") as out:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            out.write(chunk)
    if sha256_of(temp) != model.sha256:
        temp.unlink(missing_ok=True)
        print(f"NG (SHA-256不一致): {model.name}", file=sys.stderr)
        return False
    temp.replace(target)
    print(f"ok (取得): {model.name}")
    return True


def main() -> int:
    """コマンドラインの入口。

    責務: 出力先を受け取り、全モデルを取得する
    引数: [--out-dir: 保存先（既定は artifacts/separation-models）]
    戻り値: [全件成功なら0、失敗があれば1]
    """
    parser = argparse.ArgumentParser(description="分離モデルの重みを固定revisionで取得する")
    parser.add_argument("--out-dir", type=Path, default=Path("artifacts/separation-models"))
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    results = [fetch(model, args.out_dir) for model in MODELS]
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
