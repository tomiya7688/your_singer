from __future__ import annotations

import importlib.util
import json
import sys
import wave
from pathlib import Path


# {
#   責務: [write_sample: 推論結果を、そのまま確認できるモノラルPCM16 WAVへ保存する]
#   処理: [1: 形と値を確認する 2: 16bit整数へそろえる 3: 書き込む]
#   引数: [path: 保存先, rate: サンプリング周波数, audio: 推論が返した波形]
#   戻り値: []
#   エラー: [空・多チャンネル・非有限値の音声は保存せず失敗する]
# }
def write_sample(path: Path, rate: int, audio) -> None:
    import numpy as np

    samples = np.asarray(audio)
    if samples.ndim != 1 or samples.size == 0 or int(rate) <= 0:
        raise ValueError("推論結果が空、またはモノラル音声ではありません。")
    if samples.dtype != np.int16:
        if not np.isfinite(samples).all():
            raise ValueError("推論結果に非有限値があります。")
        samples = np.round(np.clip(samples.astype(np.float64), -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(int(rate))
        stream.writeframes(samples.astype("<i2").tobytes())


# {
#   責務: [synthesize_all: 読み込み済みモデルで各文を読み上げ、文ごとの成否を残す]
#   処理: [1: 文ごとに推論する 2: WAVを保存する 3: 失敗した文は理由を記録して次へ進む]
#   引数: [tts: 読み込み済みのTTSModel, speaker: 話者ID, sentences: id と text の一覧, output: 保存先]
#   戻り値: [results: 文ごとの id と file または error]
# }
def synthesize_all(tts, speaker: int, sentences: list[dict], output: Path) -> list[dict]:
    results = []
    for sentence in sentences:
        name = f"{sentence['id']}.wav"
        try:
            rate, audio = tts.infer(
                text=sentence["text"],
                speaker_id=speaker,
                language="JP",
                style="Neutral",
                line_split=False,
            )
            write_sample(output / name, rate, audio)
            results.append(dict(id=sentence["id"], file=name, error=None))
        except Exception as exception:
            results.append(dict(id=sentence["id"], file=None, error=str(exception)[:500]))
    return results


# {
#   責務: [select_speaker: モデル設定の話者から、検証する話者IDを決める]
#   引数: [speakers: 話者名からIDへの対応, name: 指定の話者名(無ければ None)]
#   戻り値: [speaker: 話者ID]
#   エラー: [指定の話者が無い・指定が無いのに話者が1人ではない場合に失敗する(別の話者で合格させない)]
# }
def select_speaker(speakers: dict, name: str | None) -> int:
    if name is not None:
        if name not in speakers:
            raise ValueError("指定した話者がモデルにありません。")
        return speakers[name]
    if len(speakers) != 1:
        raise ValueError("話者を指定してください。")
    return next(iter(speakers.values()))


# {
#   責務: [require_complete_weights: 推論モデルの重みが、指定のcheckpointから全て読み込まれることを確認する]
#   処理: [固定版の読み込みは欠けた重みを警告だけで通すため、推論で使わない enc_q 以外の欠落を失敗にする]
#   引数: [expected: モデルが持つ重みの名前, saved: checkpointにある重みの名前]
#   戻り値: []
#   エラー: [欠落があれば RuntimeError(初期値のままの重みで合格させない)]
# }
def require_complete_weights(expected, saved) -> None:
    missing = sorted(set(expected) - set(saved))
    missing = [name for name in missing if not name.startswith("enc_q")]
    if missing:
        raise RuntimeError(f"checkpointに推論用の重みがありません({len(missing)}件): {missing[:3]}")


# {
#   責務: [main: 専用Pythonで固定版モデルを読み込み、依頼された文を読み上げて報告を書く]
#   処理: [1: 公式ソースの版を確認する 2: BERT・モデル・辞書を準備する 3: 読み上げる 4: report.json を保存する]
#   引数: []
#   戻り値: []
#   エラー: [版違い・読み込み失敗は終了コードで伝える]
# }
def main() -> None:
    trainer, output = (Path(argument).resolve() for argument in sys.argv[1:3])
    sys.path.insert(0, str(trainer))
    from style_bert_vits2 import constants

    if constants.VERSION != "2.7.0" or Path(constants.__file__).resolve().parent.parent != trainer:
        raise RuntimeError("同梱のStyle-Bert-VITS2 2.7.0ソースが必要です。")
    # user_dictモジュールのimportより前に指定し、同梱辞書の共有書込みを防ぐ。
    constants.DEFAULT_USER_DICT_DIR = output / "dict_data"
    request = json.loads((output / "request.json").read_text(encoding="utf-8"))

    import torch
    from style_bert_vits2.constants import Languages
    from style_bert_vits2.nlp import bert_models
    from style_bert_vits2.tts_model import TTSModel

    spec = importlib.util.spec_from_file_location(
        "style_bert_vits2_entry", Path(__file__).with_name("style_bert_vits2_entry.py")
    )
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    bert = str(trainer / "bert" / "deberta-v2-large-japanese-char-wwm")
    bert_models.load_model(Languages.JP, bert)
    bert_models.load_tokenizer(Languages.JP, bert)
    model = Path(request["model_dir"])
    tts = TTSModel(
        model_path=Path(request["weights_path"]),
        config_path=model / "config.json",
        style_vec_path=model / "style_vectors.npy",
        device=device,
    )
    torch.manual_seed(int(request["seed"]))
    with entry.isolated_dictionary_worker():
        tts.load()
        from safetensors import safe_open

        with safe_open(request["weights_path"], framework="pt") as stored:
            require_complete_weights(tts.net_g.state_dict().keys(), stored.keys())
        speaker = select_speaker(tts.spk2id, request.get("speaker"))
        results = synthesize_all(tts, speaker, request["sentences"], output)
    (output / "report.json").write_text(
        json.dumps(
            dict(
                device=device,
                runtime=dict(style_bert_vits2=constants.VERSION, torch=torch.__version__),
                sentences=results,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
