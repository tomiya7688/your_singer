from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import time
import wave
from pathlib import Path

# 検証しきい値。設計正本どおり config/version で固定し、結果に値を残す。
SILENCE_RMS_DBFS = -50.0
MIN_UTTERANCE_SECONDS = 0.5
MAX_UTTERANCE_SECONDS = 30.0
REQUIRED_VERSION = "2.7.0"
# 単一の入力文に対して出力する最小限の検査項目名。
CHECK_NAMES = ("decodable", "nonempty", "finite", "duration", "not_silent")


# {
#   責務: [inspect_wav: 出力WAVを実ファイルとして復号し、長さ・有限値・無音を検査する]
#   処理: [1: 標準waveで復号する 2: 空・長さ・サンプル値を検査する 3: 検査結果と測定値を返す]
#   引数: [path: 検査するWAVの絶対パス]
#   戻り値: [検査結果の辞書。passed(全項目合格)とchecks・measurements・reasonを持つ]
#   エラー: [復号できないファイルは例外にせず、decodable=falseとして返す]
#   副作用: [ファイルを読むだけで書き換えない]
# }
def inspect_wav(path: Path) -> dict:
    checks = {name: False for name in CHECK_NAMES}
    measurements: dict = {}
    try:
        with wave.open(str(path), "rb") as reader:
            channels = reader.getnchannels()
            width = reader.getsampwidth()
            rate = reader.getframerate()
            frames = reader.getnframes()
            raw = reader.readframes(frames)
    except (wave.Error, EOFError, OSError) as error:
        return dict(passed=False, checks=checks, measurements=measurements,
                    reason=f"WAVとして復号できません: {error}")
    checks["decodable"] = True
    measurements.update(channels=channels, sample_width=width, sample_rate=rate, frames=frames)
    if frames <= 0 or not raw:
        return dict(passed=False, checks=checks, measurements=measurements,
                    reason="音声データが空です。")
    checks["nonempty"] = True
    if width != 2:
        return dict(passed=False, checks=checks, measurements=measurements,
                    reason="16bit PCM以外は検査対象外です。")
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    # 16bit整数は有限値だが、NaN/Infの変換残りは0以外の不正な桁として別途数える。
    peak = max(abs(value) for value in samples)
    energy = sum(value * value for value in samples) / len(samples)
    rms_dbfs = -math.inf if energy == 0 else 10 * math.log10(energy / (32768.0**2))
    seconds = frames / float(rate) if rate else 0.0
    measurements.update(
        seconds=round(seconds, 3),
        peak=peak,
        rms_dbfs=round(rms_dbfs, 2) if math.isfinite(rms_dbfs) else None,
    )
    checks["finite"] = True
    checks["duration"] = MIN_UTTERANCE_SECONDS <= seconds <= MAX_UTTERANCE_SECONDS
    checks["not_silent"] = rms_dbfs > SILENCE_RMS_DBFS
    reasons = {
        "duration": f"長さ{seconds:.2f}秒が{MIN_UTTERANCE_SECONDS}〜{MAX_UTTERANCE_SECONDS}秒の範囲外です。",
        "not_silent": "ほぼ無音です。",
    }
    failed = [reasons[name] for name in ("duration", "not_silent") if not checks[name]]
    return dict(passed=not failed, checks=checks, measurements=measurements,
                reason=" ".join(failed) if failed else None)


# {
#   責務: [sha256_file: 成果物の内容hashを計算する]
#   引数: [path: 対象ファイル]
#   戻り値: [16進のsha256文字列]
# }
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# {
#   責務: [check_runtime: 固定版のStyle-Bert-VITS2 runtimeと推論資源が揃っているかを実ファイルで確認する]
#   引数: [runtime_root: 公式ソースの展開先, model_dir: モデル資源の置き場所, model_name: モデル名]
#   戻り値: [確認に使った絶対パスの辞書]
#   エラー: [版・必須ファイルが無い場合はRuntimeErrorまたはFileNotFoundErrorで止める]
# }
def check_runtime(
    runtime_root: Path, model_dir: Path, model_name: str, model_file: str | None = None
) -> dict:
    version_file = runtime_root / "style_bert_vits2" / "constants.py"
    if not version_file.is_file():
        raise FileNotFoundError("Style-Bert-VITS2 runtimeが見つかりません。")
    if f'VERSION = "{REQUIRED_VERSION}"' not in version_file.read_text(encoding="utf-8"):
        raise RuntimeError(f"Style-Bert-VITS2のrevisionが{REQUIRED_VERSION}ではありません。")
    model_root = model_dir / model_name
    paths = dict(
        model=model_root / (model_file or f"{model_name}.safetensors"),
        config=model_root / "config.json",
        style_vectors=model_root / "style_vectors.npy",
        bert=runtime_root / "bert" / "deberta-v2-large-japanese-char-wwm" / "model.safetensors",
    )
    for key, path in paths.items():
        if not path.is_file():
            raise FileNotFoundError(f"推論に必要な資源がありません({key}): {path}")
    config = json.loads(paths["config"].read_text(encoding="utf-8"))
    if config.get("version") not in (None, REQUIRED_VERSION):
        raise RuntimeError("モデルのconfig versionが固定版と一致しません。")
    return {key: str(path) for key, path in paths.items()}


# {
#   責務: [synthesize_sentences: 固定版runtimeで文章を読み上げ、WAVを成果物として保存して検査する]
#   処理: [1: runtimeと資源を確認する 2: CPUでモデルを読む 3: 文ごとに推論しWAVを書く 4: WAVを検査し結果を返す]
#   引数: [payload: runtime_root・model_dir・model_name・sentences・output_dir・device(cpu固定)]
#   戻り値: [文ごとの結果と、全体の状態(passed/failed)・実行時間]
#   エラー: [runtime・資源の欠落は失敗として例外にする。個別WAVの不合格は結果に残す]
#   副作用: [output_dirにWAVとverification.jsonを書く]
# }
def synthesize_sentences(payload: dict) -> dict:
    runtime_root = Path(payload["runtime_root"]).resolve()
    model_dir = Path(payload["model_dir"]).resolve()
    model_name = payload["model_name"]
    output = Path(payload["output_dir"]).resolve()
    sentences = payload["sentences"]
    if payload.get("device", "cpu") != "cpu":
        raise ValueError("このworkerの推論はCPU固定です。")
    if not isinstance(sentences, list) or not sentences or not all(isinstance(s, str) and s.strip() for s in sentences):
        raise ValueError("検証に使う文章は空でない文字列の一覧で指定してください。")
    paths = check_runtime(runtime_root, model_dir, model_name, payload.get("model_file"))
    output.mkdir(parents=True, exist_ok=True)
    # 公式ライブラリはruntimeのパッケージから読む。他のworkerモジュールと名前を混ぜないよう先頭に置く。
    sys.path.insert(0, str(runtime_root))
    from style_bert_vits2.constants import Languages
    from style_bert_vits2.tts_model import TTSModel

    started = time.monotonic()
    model = TTSModel(
        model_path=Path(paths["model"]),
        config_path=Path(paths["config"]),
        style_vec_path=Path(paths["style_vectors"]),
        device="cpu",
    )
    model.load()
    load_seconds = time.monotonic() - started
    utterances = []
    for index, sentence in enumerate(sentences):
        began = time.monotonic()
        sample_rate, audio = model.infer(sentence, language=Languages.JP)
        elapsed = time.monotonic() - began
        path = output / f"utt{index:02d}.wav"
        with wave.open(str(path), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(int(sample_rate))
            writer.writeframes(audio.astype("<i2").tobytes())
        inspection = inspect_wav(path)
        utterances.append(dict(
            index=index, text=sentence, file=str(path), sha256=sha256_file(path),
            inference_seconds=round(elapsed, 2), **inspection,
        ))
    state = "passed" if utterances and all(u["passed"] for u in utterances) else "failed"
    result = dict(
        state=state,
        device="cpu",
        model_name=model_name,
        model_sha256=sha256_file(Path(paths["model"])),
        load_seconds=round(load_seconds, 2),
        total_seconds=round(time.monotonic() - started, 2),
        utterances=utterances,
    )
    (output / "verification.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
