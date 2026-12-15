"""音響モデル学習に必要なvocoder（NSF-HiFiGAN）を、固定したrevisionとSHA-256で取得して配置する。

vocoderはリポジトリとアプリに同梱しない。学習開始時に、取得元のrevisionで固定したファイルを取得し、
SHA-256とサイズが一致したものだけを使う。失敗したときに別のvocoderで代用しない。
ライセンスはCC BY-NC-SA 4.0（非商用、OpenVPI提供）。同梱のNOTICE.txtをmodel.ckptの隣へ保存する。
公式のGitHubリリース（openvpi/vocoders の pc-nsf-hifigan-44.1k-hop512-128bin-2025.02）と同じバイト列を
SHA-256で確認したHuggingFaceのミラーから取得する。
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .model_catalog import get_entry, license_notice

# 取得元。revision（コミット）で固定し、ブランチ名では固定しない。
MIRROR_RESOLVE = "https://huggingface.co/Nevertree/PC-NSF-HIFIGAN/resolve"
VOCODER_REVISION = "2a1028d486643d4964b04f3e7bd6321a1eb7da7b"
# モデルカタログ上のid（ライセンス通知に使う）。
VOCODER_CATALOG_ID = "vocoder-pc-nsf-hifigan-2025-02"
# trainer配下の保存先（C#側の SingingTrainingPipeline.VocoderRelativePath と一致させる）。
VOCODER_RELATIVE_DIRECTORY = ("models", "vocoder", "nsf_hifigan")


@dataclass(frozen=True)
class VocoderFile:
    """取得するvocoder関連ファイル1件の情報。

    責務: 取得元URL・保存名・期待するサイズとSHA-256を保持する
    フィールド:
        name: 保存先のファイル名
        url: 取得元のURL（revisionに固定）
        size: 期待するバイト数
        sha256: 期待するSHA-256（小文字16進）。None のときはサイズと存在だけ検査する
    """

    name: str
    url: str
    size: int
    sha256: str | None


FILES: tuple[VocoderFile, ...] = (
    VocoderFile(
        name="model.ckpt",
        url=f"{MIRROR_RESOLVE}/{VOCODER_REVISION}/model.ckpt",
        size=56663267,
        sha256="d6dd28909d2a1a2dcf74b3e3aa0b82b48695b87979fdf41561940aeecd85c67f",
    ),
    VocoderFile(
        name="config.json",
        url=f"{MIRROR_RESOLVE}/{VOCODER_REVISION}/config.json",
        size=607,
        sha256="983bb78f45f6790e573033bfab46163743e0182d564fc5eca6938743cca6a2ea",
    ),
    VocoderFile(
        name="NOTICE.txt",
        url=f"{MIRROR_RESOLVE}/{VOCODER_REVISION}/NOTICE.txt",
        size=4103,
        sha256=None,
    ),
)


class VocoderFetchError(RuntimeError):
    """vocoderの取得または検査に失敗したことを表す例外。

    責務: 通信失敗・サイズ不一致・SHA-256不一致を、利用者向けの説明つきで伝える
    """


def vocoder_directory(trainer_root: Path) -> Path:
    """vocoderの保存先を返す。

    責務: trainer配下の models/vocoder/nsf_hifigan を返す
    引数: [trainer_root: 固定版trainerの配置先]
    戻り値: [vocoderを置くディレクトリのパス]
    """
    return Path(trainer_root).joinpath(*VOCODER_RELATIVE_DIRECTORY)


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


def _is_valid(path: Path, item: VocoderFile) -> bool:
    """ファイルが期待どおりかを返す。

    責務: サイズと（指定があれば）SHA-256を検査する
    引数: [path: 対象ファイル, item: 期待する情報]
    戻り値: [一致すれば True]
    """
    if not path.is_file() or path.stat().st_size != item.size:
        return False
    return item.sha256 is None or sha256_of(path) == item.sha256


def ensure_vocoder_file(
    item: VocoderFile,
    directory: Path,
    opener: Callable[[str], object] = _default_opener,
) -> str:
    """vocoder関連ファイル1件を用意する。

    責務: 正しいファイルが既にあれば何もせず、無ければ（または不一致なら）取得して検査する
    処理: [
        1: 既存ファイルがサイズ・SHA-256とも一致すれば "existing" を返す
        2: 不一致の既存ファイルは削除する
        3: 取得して一時ファイルへ保存する
        4: サイズとSHA-256を検査し、一致したときだけ本ファイルへ置き換える
    ]
    引数: [item: 対象, directory: 保存先, opener: URLを開く関数]
    戻り値: ["existing"（既存）または "downloaded"（取得）]
    副作用: [directory に一時ファイルと本ファイルを書く。不一致の古いファイルを消す]
    エラー: [通信の失敗は元の例外、検査の失敗は VocoderFetchError。いずれも一時ファイルを残さない]
    """
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / item.name
    if _is_valid(target, item):
        return "existing"
    target.unlink(missing_ok=True)
    temp = directory / (item.name + ".part")
    try:
        with opener(item.url) as response, temp.open("wb") as out:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                out.write(chunk)
        if not _is_valid(temp, item):
            raise VocoderFetchError(
                f"vocoderの検査に失敗しました（サイズまたはSHA-256が不一致）: {item.name}"
            )
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return "downloaded"


def ensure_vocoder(
    trainer_root: Path,
    opener: Callable[[str], object] = _default_opener,
) -> dict[str, str]:
    """vocoderを全件用意する。

    責務: 音響モデルの学習前に、model.ckpt・config.json・NOTICE.txt を揃える
    処理: [
        1: 保存先を trainer_root から決める
        2: 各ファイルについて ensure_vocoder_file を呼ぶ
        3: 失敗は VocoderFetchError にまとめて止める（別のvocoderで代用しない）
    ]
    引数: [trainer_root: 固定版trainerの配置先, opener: URLを開く関数]
    戻り値: [ファイル名から状態（existing / downloaded）への対応]
    エラー: [通信・検査の失敗は VocoderFetchError]
    """
    directory = vocoder_directory(trainer_root)
    # 取得開始時にライセンス通知を1回出す。
    print(license_notice(get_entry(VOCODER_CATALOG_ID)), file=sys.stderr)
    status: dict[str, str] = {}
    for item in FILES:
        try:
            result = ensure_vocoder_file(item, directory, opener)
        except VocoderFetchError:
            raise
        except Exception as error:
            raise VocoderFetchError(
                f"vocoderの取得に失敗しました: {item.name}: {type(error).__name__}: {error}"
            ) from error
        status[item.name] = result
        label = "既存を使用" if result == "existing" else "取得して検査済み"
        print(f"vocoder {item.name}: {label}", file=sys.stderr)
    return status


def fetch_vocoder(payload: dict) -> dict:
    """ワーカーのコマンド fetch_vocoder の入口。

    責務: payload の trainer_root を使って vocoder を用意する
    引数: [payload: trainer_root を含む辞書]
    戻り値: [files: ファイル名から状態への対応, directory: 保存先]
    エラー: [取得・検査の失敗は VocoderFetchError]
    """
    trainer_root = Path(str(payload["trainer_root"]))
    files = ensure_vocoder(trainer_root)
    return {"files": files, "directory": str(vocoder_directory(trainer_root))}
