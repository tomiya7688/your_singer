"""利用するモデル（vocoderと歌声分離）の情報を1か所に集めるカタログ。

取得時の通知とライセンス表示に使う。正式なライセンス文が無いモデルは「ライセンス未明示」と表示する。
同じ役割に、商用可の候補と非商用で高精度の候補を並べて置ける。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

ROLE_VOCODER = "vocoder"
ROLE_SEPARATION = "separation"


@dataclass(frozen=True)
class ModelCatalogEntry:
    """モデル1件のカタログ情報。

    責務: 取得元・ライセンス・商用利用の可否を保持する
    フィールド:
        id: 一意の識別子
        role: 役割（"vocoder" または "separation"）
        display_name: 表示名
        source: 配布元の名前とURL
        license_label: 表示用の短いライセンス文字列
        license_status: "licensed"（明示あり）または "unstated"（未明示）
        commercial_use: "allowed" / "non_commercial_only" / "unknown"
        notes: 1行の補足
    """

    id: str
    role: str
    display_name: str
    source: str
    license_label: str
    license_status: str
    commercial_use: str
    notes: str


_UNSTATED_NOTES = "正式なライセンス文なし。"

CATALOG: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry(
        id="vocoder-pc-nsf-hifigan-2025-02",
        role=ROLE_VOCODER,
        display_name="PC-NSF-HiFiGAN 44.1k（OpenVPI, 2025.02）",
        source="OpenVPI（ミラー: HuggingFace Nevertree/PC-NSF-HIFIGAN）",
        license_label="CC BY-NC-SA 4.0",
        license_status="licensed",
        commercial_use="non_commercial_only",
        notes="重みの商用製品への同梱・自動取得には通知と帰属表示が必要。商用の成果物には制限なし。",
    ),
    ModelCatalogEntry(
        id="separation-mdx-kim-vocal-2",
        role=ROLE_SEPARATION,
        display_name="MDX-Net Kim_Vocal_2",
        source="UVR（ミラー: aaatmy/uvr-mdx-net-onnx）",
        license_label="ライセンス未明示",
        license_status="unstated",
        commercial_use="unknown",
        notes=_UNSTATED_NOTES
        + "この区分はモデル本体の扱い。分離した音声や作成した音声モデルには及ばない。",
    ),
    ModelCatalogEntry(
        id="separation-mdx-voc-ft",
        role=ROLE_SEPARATION,
        display_name="MDX-Net Voc_FT",
        source="UVR（ミラー: aaatmy/uvr-mdx-net-onnx）",
        license_label="ライセンス未明示",
        license_status="unstated",
        commercial_use="unknown",
        notes=_UNSTATED_NOTES
        + "この区分はモデル本体の扱い。分離した音声や作成した音声モデルには及ばない。",
    ),
    ModelCatalogEntry(
        id="separation-demucs-htdemucs",
        role=ROLE_SEPARATION,
        display_name="Demucs htdemucs",
        source="Meta（facebookresearch/demucs）",
        license_label="MIT（リポジトリ表記）",
        license_status="licensed",
        commercial_use="allowed",
        notes="リポジトリのライセンス表記に従う。重みの個別の明記は未確認。この区分はモデル本体の扱い。分離した音声や作成した音声モデルには及ばない。",
    ),
)


def get_entry(entry_id: str) -> ModelCatalogEntry:
    """カタログからエントリを取り出す。

    責務: id でモデルの情報を引く
    引数: [entry_id: エントリのid]
    戻り値: [一致したエントリ]
    エラー: [存在しないidは KeyError]
    """
    for entry in CATALOG:
        if entry.id == entry_id:
            return entry
    raise KeyError(f"モデルカタログに無いidです: {entry_id}")


def license_notice(entry: ModelCatalogEntry) -> str:
    """取得時に出す通知文を作る。

    責務: ライセンス種別と、条件に応じた注意書きを1つの文にする
    処理: [
        1: 表示名・ライセンス・取得元を並べる
        2: 非商用限定なら、商用製品への組み込み時の通知・取得元リンク・帰属表示の条件を添える
        3: 商用可否が不明・未明示なら、「ライセンス未明示」と表示する
    ]
    引数: [entry: 対象のエントリ]
    戻り値: [通知文]
    """
    text = f"{entry.display_name}: {entry.license_label}（取得元: {entry.source}）"
    if entry.commercial_use == "non_commercial_only":
        text += (
            "。このモデルは非商用限定の条件です。商用製品へ組み込み配布・自動取得させる場合は、"
            "非商用の部品であることの通知、取得元リンク、帰属表示が必要です"
        )
    if entry.commercial_use == "unknown" or entry.license_status == "unstated":
        text += "。ライセンス未明示"
    return text + f"。{entry.notes}"


def list_models(payload: dict) -> dict:
    """ワーカーのコマンド list_models の入口。

    責務: カタログの全エントリを表示用の辞書のリストにして返す
    引数: [payload: 使わない（空の辞書でよい）]
    戻り値: [models: id・role・display_name・source・license_label・license_status・commercial_use・notes を持つ辞書のリスト]
    """
    return {"models": [asdict(entry) for entry in CATALOG]}
