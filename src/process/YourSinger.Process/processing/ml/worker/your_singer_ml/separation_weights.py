"""分離モデルの重みを、固定したrevisionとSHA-256で取得して配置する。

重みはリポジトリとアプリに同梱しない。初回に、取得元のrevisionとSHA-256が一致したものだけを使う。
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .model_catalog import get_entry, license_notice

# 取得元。revisionは固定し、取得元が変わっても別物を使わないようにする。
MIRROR_RESOLVE = "https://huggingface.co/aaatmy/uvr-mdx-net-onnx/resolve"
MDX_REVISION = "1d1cf7c799e578a6ba1167c6ecbb010fe4c92649"
# 重み名からモデルカタログのidへの対応（ライセンス通知に使う）。
CATALOG_IDS = {
    "UVR-MDX-NET-Voc_FT.onnx": "separation-mdx-voc-ft",
    "Kim_Vocal_2.onnx": "separation-mdx-kim-vocal-2",
}
WEIGHTS_ENV = "YOURSINGER_SEPARATION_WEIGHTS"


@dataclass(frozen=True)
class SeparationWeight:
    """取得する重み1件の情報。

    責務: 取得元URL・保存名・期待するSHA-256を保持する
    フィールド:
        name: 保存先のファイル名
        url: 取得元のURL（revisionに固定）
        sha256: 期待するSHA-256（小文字16進）
    補足: [配布条件は取得元の表記に依る。元の作者の条件は未確認。同梱せず取得する方針]
    """

    name: str
    url: str
    sha256: str


WEIGHTS: tuple[SeparationWeight, ...] = (
    SeparationWeight(
        name="UVR-MDX-NET-Voc_FT.onnx",
        url=f"{MIRROR_RESOLVE}/{MDX_REVISION}/UVR-MDX-NET-Voc_FT.onnx",
        sha256="534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111",
    ),
    SeparationWeight(
        name="Kim_Vocal_2.onnx",
        url=f"{MIRROR_RESOLVE}/{MDX_REVISION}/Kim_Vocal_2.onnx",
        sha256="ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b",
    ),
)


def weights_directory() -> Path:
    """重みの保存先を返す。

    責務: 環境変数の指定があればそれを、無ければワーカー内の既定の場所を返す
    処理: [
        1: 環境変数 YOURSINGER_SEPARATION_WEIGHTS があればそのパスを使う
        2: 無ければ worker/models/separation を使う
    ]
    戻り値: [重みを置くディレクトリのパス]
    """
    configured = os.environ.get(WEIGHTS_ENV)
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[1] / "models" / "separation"


def sha256_of(path: Path) -> str:
    """ファイル全体のSHA-256を返す。

    責務: ファイルのSHA-256を計算する
    処理: [チャンク単位で読み、ハッシュを更新する]
    引数: [path: 対象ファイル]
    戻り値: [小文字16進のSHA-256]
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_opener(url: str):
    """URLを開く既定の関数を返す。

    責務: 通常の通信でURLを開く（テストでは差し替える）
    引数: [url: 取得元]
    戻り値: [読み取り可能な応答オブジェクト]
    """
    return urllib.request.urlopen(url, timeout=600)


def ensure_weight(
    weight: SeparationWeight,
    directory: Path,
    opener: Callable[[str], object] = _default_opener,
) -> str:
    """重み1件を用意する。

    責務: 正しいファイルが既にあれば何もせず、無ければ取得してSHA-256を検証する
    処理: [
        1: 既存ファイルのSHA-256が一致すれば「既存」を返す
        2: 取得して一時ファイルへ保存する
        3: SHA-256が一致したら本ファイルへ置き「取得」を返す
        4: 一致しなければ一時ファイルを削除し「不一致」を返す
    ]
    引数: [weight: 対象, directory: 保存先, opener: URLを開く関数]
    戻り値: ["existing"（既存）・"downloaded"（取得）・"mismatch"（SHA-256不一致、使わない）のいずれか]
    副作用: [directory に一時ファイルと本ファイルを書く]
    エラー: [通信の失敗は例外として呼び出し元へ伝える]
    """
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / weight.name
    if target.exists() and sha256_of(target) == weight.sha256:
        return "existing"
    temp = directory / (weight.name + ".part")
    with opener(weight.url) as response, temp.open("wb") as out:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            out.write(chunk)
    if sha256_of(temp) != weight.sha256:
        temp.unlink(missing_ok=True)
        return "mismatch"
    temp.replace(target)
    return "downloaded"


def ensure_separation_weights(
    directory: Path | None = None,
    opener: Callable[[str], object] = _default_opener,
) -> dict[str, str]:
    """分離モデルの重みを全件用意する。

    責務: 学習データを作る前に、全ての分離モデルの重みを揃える。取得に失敗しても例外にせず、結果を返す
    処理: [
        1: 保存先（既定、または引数）を決める
        2: 各重みについて ensure_weight を呼ぶ
        3: 通信の失敗は "error: 理由" として記録し、次の重みへ進む
    ]
    引数: [directory: 保存先（省略時は既定）, opener: URLを開く関数]
    戻り値: [ファイル名から状態（existing / downloaded / mismatch / error: 理由）への対応]
    補足: [取得できなくても既存の分離経路（Demucs）は止めない。呼び出し元が結果を記録する]
    """
    target_dir = directory or weights_directory()
    status: dict[str, str] = {}
    for weight in WEIGHTS:
        catalog_id = CATALOG_IDS.get(weight.name)
        if catalog_id:
            print(license_notice(get_entry(catalog_id)), file=sys.stderr)
        try:
            status[weight.name] = ensure_weight(weight, target_dir, opener)
        except Exception as error:  # 通信・I/Oの失敗は記録して次へ進める
            status[weight.name] = f"error: {type(error).__name__}"
            print(f"分離モデルの取得に失敗: {weight.name}: {error}", file=sys.stderr)
    return status
