from __future__ import annotations

import importlib.util
import os
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

from .mdx_separation import MDX_MODEL_FILES, MdxVocalSeparator, weights_path_for
from .separation_weights import WEIGHTS, sha256_of
from .vocal_separation import DemucsVocalSeparator

# 分離器を選ぶ環境変数名と既定値。前処理（preprocessing.py）と同じ値を使い、既定の挙動を変えない。
SEPARATOR_ENV = "YOURSINGER_VOCAL_SEPARATOR"
DEFAULT_SEPARATOR = "mdx-kim"

# 候補の状態。成功（ok）・失敗（failed）・GPU不足などの予算超過（budget_limited）のいずれか。
STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_BUDGET_LIMITED = "budget_limited"

# 候補音声の期待する形式。前処理の分離出力（PCM16・44.1kHz）と同じ。
EXPECTED_SAMPLE_RATE = 44100
# 入力と出力の長さの許容差（秒）。時刻合わせの失敗（長さの欠落・余分）を検出する。
MAX_DURATION_DRIFT_SEC = 0.05
# 候補の一時ファイルの接頭辞。失敗時は残さず、成功時だけ候補名へ置き換える。
_TEMP_PREFIX = "."


# {
#   責務: [SeparationOutcome: 分離候補1件の結果（成功・失敗・予算超過）を記録する]
#   フィールド: [
#     method: 候補名（demucs・mdx-kim・mdx-voc など）,
#     status: ok・failed・budget_limitedのいずれか,
#     output_path: 成功時の候補WAVの場所（それ以外はNone）,
#     sha256: 成功時の候補WAVのSHA-256（それ以外はNone）,
#     sample_rate: 候補WAVのサンプルレート（それ以外はNone）,
#     time_offset_sec: 入力に対する時刻のずれ（分離器は先頭を揃えるため0.0）,
#     model_id: 分離器の識別子,
#     model_revision: 分離器の版（不明ならNone）,
#     reason: 失敗・予算超過の理由（成功時はNone）
#   ]
#   補足: [失敗した候補も記録し、空の分離結果を成功として扱わないために使う]
# }
@dataclass(frozen=True)
class SeparationOutcome:
    method: str
    status: str
    output_path: str | None = None
    sha256: str | None = None
    sample_rate: int | None = None
    time_offset_sec: float = 0.0
    model_id: str | None = None
    model_revision: str | None = None
    reason: str | None = None

    # {
    #   責務: [to_dict: 結果を保存用の辞書にする]
    #   処理: [1: 全フィールドを辞書へ写す]
    #   戻り値: [フィールド名から値への辞書]
    # }
    def to_dict(self) -> dict:
        return asdict(self)


# {
#   責務: [VocalSeparatorAdapter: 歌声分離器の共通契約（確認・実行・情報）を定める]
#   フィールド: [
#     method: 候補名,
#     required_vram_mb: 必要なVRAM（MB、CPUだけで動くなら0）
#   ]
#   処理: [1: preflightで実行前に資源を確認する 2: runで候補WAVを書く 3: model_infoで版を返す]
#   補足: [モデルの取得は行わない。重みが無ければpreflightで理由を返し、実行を止める]
# }
class VocalSeparatorAdapter:
    method: str = ""
    required_vram_mb: int = 0

    # {
    #   責務: [preflight: 実行の前に分離器が使えるかを確かめる]
    #   処理: [1: 重みや依存の有無を確かめる 2: 使えなければ理由を返す]
    #   戻り値: [使えない理由（使える場合はNone）]
    # }
    def preflight(self) -> str | None:
        return None

    # {
    #   責務: [model_info: 分離器の識別子・版・ハッシュを返す]
    #   戻り値: [model_id・model_revision・sha256を含む辞書]
    # }
    def model_info(self) -> dict:
        return {"model_id": self.method, "model_revision": None, "sha256": None}

    # {
    #   責務: [run: 入力音声から歌声を分離し、output_pathへ書く]
    #   引数: [source_path: 入力音声, output_path: 書き出す一時パス]
    #   エラー: [分離できない場合は例外を送出する]
    #   副作用: [output_pathへWAVを書く]
    # }
    def run(self, source_path: Path, output_path: Path) -> None:
        raise NotImplementedError


# {
#   責務: [DemucsAdapter: 既存のDemucs分離器を共通契約で扱う]
#   処理: [1: demucsの導入を確かめる 2: 既存のDemucsVocalSeparatorへ委譲する]
#   補足: [Demucsの挙動は変えない。重みはDemucs側の既存の仕組みに任せる]
# }
class DemucsAdapter(VocalSeparatorAdapter):
    method = "demucs"
    required_vram_mb = 0

    # {
    #   責務: [preflight: Demucsのパッケージが導入されているかを確かめる]
    #   処理: [1: demucsのモジュールを探す 2: 無ければ理由を返す]
    #   戻り値: [使えない理由（使える場合はNone）]
    # }
    def preflight(self) -> str | None:
        if importlib.util.find_spec("demucs") is None:
            return "歌声分離に必要なDemucsが利用できません"
        return None

    # {
    #   責務: [model_info: Demucsの識別子と版を返す]
    #   戻り値: [DemucsVocalSeparator.model_infoの結果に sha256 を足した辞書]
    # }
    def model_info(self) -> dict:
        info = DemucsVocalSeparator.model_info()
        return {**info, "sha256": None}

    # {
    #   責務: [run: Demucsで歌声を分離して output_path へ書く]
    #   引数: [source_path: 入力音声, output_path: 書き出す一時パス]
    #   副作用: [output_pathへWAVを書く]
    # }
    def run(self, source_path: Path, output_path: Path) -> None:
        DemucsVocalSeparator.separate_vocals(source_path, output_path)


# {
#   責務: [MdxAdapter: 既存のMDX-Net分離器（Kim_Vocal_2・Voc_FT）を共通契約で扱う]
#   フィールド: [model_key: mdx-kim または mdx-voc]
#   処理: [1: 重みの有無とSHA-256を確かめる 2: 既存のMdxVocalSeparatorへ委譲する]
#   補足: [重みが無ければ既存の前処理のようにDemucsへ戻さず、失敗として記録する]
# }
class MdxAdapter(VocalSeparatorAdapter):
    required_vram_mb = 0

    # {
    #   責務: [__init__: 分離器の名前を受け取り、候補名に使う]
    #   引数: [model_key: mdx-kim または mdx-voc]
    #   エラー: [未知の名前はValueErrorにする]
    # }
    def __init__(self, model_key: str) -> None:
        if model_key not in MDX_MODEL_FILES:
            raise ValueError(f"未知の分離器です: {model_key}")
        self.method = model_key
        self._expected_sha256 = next(
            w.sha256 for w in WEIGHTS if w.name == MDX_MODEL_FILES[model_key]
        )

    # {
    #   責務: [preflight: MDX-Netの重みが存在し、期待するSHA-256と一致するかを確かめる]
    #   処理: [1: 重みの有無を見る 2: SHA-256を計算して期待値と比べる]
    #   戻り値: [使えない理由（使える場合はNone）]
    #   補足: [取得はしない。不一致のファイルも使わず、理由を返す]
    # }
    def preflight(self) -> str | None:
        path = weights_path_for(self.method)
        if not path.exists():
            return f"分離の重みがありません: {path}"
        if sha256_of(path) != self._expected_sha256:
            return f"分離の重みのSHA-256が一致しません: {path}"
        return None

    # {
    #   責務: [model_info: MDX-Netの識別子・版・期待するSHA-256を返す]
    #   戻り値: [MdxVocalSeparator.model_infoの結果]
    # }
    def model_info(self) -> dict:
        return MdxVocalSeparator.model_info(self.method)

    # {
    #   責務: [run: MDX-Netで歌声を分離して output_path へ書く]
    #   引数: [source_path: 入力音声, output_path: 書き出す一時パス]
    #   副作用: [output_pathへWAVを書く]
    # }
    def run(self, source_path: Path, output_path: Path) -> None:
        MdxVocalSeparator.separate_vocals(source_path, output_path, self.method)


# {
#   責務: [adapter_for: 分離器の名前から共通契約の分離器を作る]
#   処理: [1: demucsならDemucsAdapterを作る 2: MDX-Netの名前ならMdxAdapterを作る 3: 未知の名前は拒否する]
#   引数: [name: demucs・mdx-kim・mdx-voc のいずれか]
#   戻り値: [VocalSeparatorAdapterの具象クラスの実体]
#   エラー: [未知の名前はValueErrorにする]
# }
def adapter_for(name: str) -> VocalSeparatorAdapter:
    if name == "demucs":
        return DemucsAdapter()
    if name in MDX_MODEL_FILES:
        return MdxAdapter(name)
    raise ValueError(f"未知の歌声分離器です: {name}")


# {
#   責務: [selected_adapter_name: 環境変数で選ばれた分離器の名前を返す]
#   処理: [1: 環境変数を読む 2: 未設定なら既定の mdx-kim を返す]
#   戻り値: [分離器の名前]
# }
def selected_adapter_name() -> str:
    return os.environ.get(SEPARATOR_ENV, DEFAULT_SEPARATOR)


# {
#   責務: [validate_vocal_wav: 候補WAVが形式・長さ・内容の点で使えるかを確かめる]
#   処理: [
#     1: WAVとして開けるか確かめる
#     2: サンプルレートと長さが入力と一致するか確かめる
#     3: 全サンプルが無音でないか確かめる（声の欠落）
#   ]
#   引数: [path: 候補WAV, expected_seconds: 入力の長さ（不明ならNone）]
#   戻り値: [使えない理由（使える場合はNone）]
# }
def validate_vocal_wav(path: Path, expected_seconds: float | None) -> str | None:
    try:
        with wave.open(str(path), "rb") as audio:
            rate = audio.getframerate()
            frames = audio.getnframes()
            if rate != EXPECTED_SAMPLE_RATE:
                return f"サンプルレートが{EXPECTED_SAMPLE_RATE}Hzではありません: {rate}"
            if frames <= 0:
                return "候補音声が空です"
            if expected_seconds is not None:
                drift = abs(frames / rate - expected_seconds)
                if drift > MAX_DURATION_DRIFT_SEC:
                    return f"出力の長さが入力と一致しません（時刻合わせ）: 差 {drift:.3f} 秒"
            # 全バイトが0の区間だけなら無音とみなす。大きい音源でも一定のメモリで読む。
            silent = True
            while block := audio.readframes(65536):
                if block.count(0) != len(block):
                    silent = False
                    break
            if silent:
                return "候補音声が無音です（声の欠落の可能性）"
    except (OSError, EOFError, wave.Error) as error:
        return f"候補音声を読めません: {error}"
    return None


# {
#   責務: [run_candidate: 分離器1件を実行し、候補を成功・失敗・予算超過のいずれかとして記録する]
#   処理: [
#     1: VRAMの予算を確かめ、足りなければ実行せずbudget_limitedにする
#     2: preflightで使えるかを確かめ、使えなければ実行せずfailedにする
#     3: 一時ファイルへ分離し、長さと内容を検査する
#     4: 合格したら候補名のWAVへ置き換え、SHA-256を記録する
#     5: 失敗なら一時ファイルを消し、既存の候補と入力には触れない
#   ]
#   引数: [
#     adapter: 分離器,
#     source_path: 入力音声,
#     output_dir: 候補を置くフォルダ,
#     available_vram_mb: 使えるVRAM（MB、CPUならNone）,
#     source_seconds: 入力の長さ（秒、不明ならNone）
#   ]
#   戻り値: [SeparationOutcome]
#   副作用: [成功時はoutput_dir/vocal-<method>.wavを作る。失敗時は一時ファイルを消す]
#   補足: [例外は握って失敗として記録する。結果が無いまま成功扱いにはしない]
# }
def run_candidate(
    adapter: VocalSeparatorAdapter,
    source_path: Path,
    output_dir: Path,
    *,
    available_vram_mb: int | None = None,
    source_seconds: float | None = None,
) -> SeparationOutcome:
    identity = adapter.model_info()
    base = {
        "method": adapter.method,
        "model_id": identity.get("model_id"),
        "model_revision": identity.get("model_revision"),
    }
    if available_vram_mb is not None and available_vram_mb < adapter.required_vram_mb:
        return SeparationOutcome(
            **base,
            status=STATUS_BUDGET_LIMITED,
            reason=(
                f"VRAMが不足しています: 必要 {adapter.required_vram_mb}MB、"
                f"使用可能 {available_vram_mb}MB"
            ),
        )
    reason = adapter.preflight()
    if reason is not None:
        return SeparationOutcome(**base, status=STATUS_FAILED, reason=reason)

    output_dir.mkdir(parents=True, exist_ok=True)
    temporary = output_dir / f"{_TEMP_PREFIX}{adapter.method}.tmp.wav"
    final = output_dir / f"vocal-{adapter.method}.wav"
    try:
        adapter.run(source_path, temporary)
        reason = validate_vocal_wav(temporary, source_seconds)
        if reason is not None:
            _discard(temporary)
            return SeparationOutcome(**base, status=STATUS_FAILED, reason=reason)
        digest = sha256_of(temporary)
        os.replace(temporary, final)
    except (Exception, SystemExit) as error:
        _discard(temporary)
        message = str(error) or f"分離に失敗しました({type(error).__name__})"
        return SeparationOutcome(**base, status=STATUS_FAILED, reason=message)
    return SeparationOutcome(
        **base,
        status=STATUS_OK,
        output_path=str(final),
        sha256=digest,
        sample_rate=EXPECTED_SAMPLE_RATE,
    )


# {
#   責務: [_discard: 失敗した候補の一時ファイルを消す]
#   処理: [1: 一時WAVと、分離器が作る中間ファイル(.part.wav)を消す]
#   引数: [path: 一時WAVのパス]
#   副作用: [存在するファイルを削除する。存在しなければ何もしない]
# }
def _discard(path: Path) -> None:
    for leftover in (path, path.with_suffix(".part.wav")):
        leftover.unlink(missing_ok=True)


# {
#   責務: [separate_candidates: 複数の分離器を順に実行し、すべての候補の結果を返す]
#   処理: [1: 分離器ごとに run_candidate を呼ぶ 2: 1件の失敗で他を止めない 3: 結果を順に集める]
#   引数: [source_path: 入力音声, output_dir: 候補を置くフォルダ, adapters: 分離器の並び, available_vram_mb: 使えるVRAM, source_seconds: 入力の長さ]
#   戻り値: [分離器の順に並んだSeparationOutcomeのリスト]
#   補足: [比較のために全候補を残す。どれを採用するかはここでは決めない（Q04/Q11）]
# }
def separate_candidates(
    source_path: Path,
    output_dir: Path,
    adapters: list[VocalSeparatorAdapter],
    *,
    available_vram_mb: int | None = None,
    source_seconds: float | None = None,
) -> list[SeparationOutcome]:
    return [
        run_candidate(
            adapter,
            source_path,
            output_dir,
            available_vram_mb=available_vram_mb,
            source_seconds=source_seconds,
        )
        for adapter in adapters
    ]
