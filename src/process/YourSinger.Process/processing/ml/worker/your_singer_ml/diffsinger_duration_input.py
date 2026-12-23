from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import shutil
import tempfile
import wave
from pathlib import Path

from .mfa_boundary_quality import phoneme_sequence_sha256

SCHEMA = "your-singer-diffsinger-duration-v1"
# Duration教師として受理する唯一の音素時刻の方式。DiffSingerAudioClip と同じ値を使う。
MFA_ALIGNMENT_METHOD = "mfa-japanese-phone-forced-alignment-v1"
# 固定ソースの取得情報。Duration入力の来歴に sha256 を残し、どの固定版から作ったかを辿れるようにする。
SOURCE_LOCK = Path(__file__).resolve().parent.parent / "resources" / "diffsinger-source.lock.json"
# 公式 variance binarizer(v2.5.1, predict_dur=true)が要求する列: name, ph_seq, ph_dur, ph_num。
CSV_COLUMNS = ["name", "ph_seq", "ph_dur", "ph_num"]
GROUPING_METHOD = "mora-v1"
VOWELS = frozenset({"a", "i", "u", "e", "o"})
# 単独で1語(拍)になる音素。無音/息は測定ではなく入力に含まれる場合のみ許可する。
STANDALONE = frozenset({"N", "cl", ":", "SP", "AP"})
CONSONANTS = frozenset(
    {
        "k", "s", "t", "n", "h", "m", "y", "r", "w", "g", "z", "d", "b", "p",
        "ky", "gy", "sh", "j", "ch", "ny", "hy", "by", "py", "my", "ry",
        "f", "v", "ts", "ty", "dy", "kw", "gw",
    }
)  # fmt: skip
# 切り出し音声の長さと音素長合計の許容差(サンプル数)。
SAMPLE_TOLERANCE = 2


# {
#   責務: [group_moras: 音素列を拍(子音+母音、または単独音素)に分け、公式の ph_num(語ごとの音素数)を返す]
#   処理: [子音は直後の母音と1語にする。N/cl/長音/無音は1音素で1語。子音の後に母音が無い列は未対応として拒否する]
#   引数: [phones: 音素列]
#   戻り値: [ph_num: 語ごとの音素数(合計は音素数と一致)]
#   エラー: [未知の音素、母音の無い子音、列末の子音で ValueError]
#   補足: [語境界は測定値ではなく、拍で導出した値。provenance に導出方式を残す]
# }
def group_moras(phones: list[str]) -> list[int]:
    groups: list[int] = []
    pending = 0
    for phone in phones:
        if phone in CONSONANTS:
            pending += 1
            if pending > 1:
                raise ValueError(f"子音が連続しています(未対応): {phone}")
        elif phone in VOWELS:
            groups.append(pending + 1)
            pending = 0
        elif phone in STANDALONE:
            if pending:
                raise ValueError(f"子音の後に母音がありません: {phone}")
            groups.append(1)
        else:
            raise ValueError(f"未対応の音素です: {phone}")
    if pending:
        raise ValueError("列末の子音に母音がありません。")
    return groups


# {
#   責務: [_wav_seconds: PCMのWAVの長さ(秒)とサンプルレートを返す]
#   処理: [バイト列をメモリ上のWAVとして開き、PCM16モノラルとサンプルレートを確かめる]
#   引数: [data: WAVファイルの全バイト列]
#   戻り値: [seconds: 長さ(秒), rate: サンプルレート]
#   エラー: [読めない・非PCM16モノラル・サンプルレート不正で ValueError]
# }
def _wav_seconds(data: bytes) -> tuple[float, int]:
    try:
        with wave.open(io.BytesIO(data), "rb") as stream:
            if stream.getnchannels() != 1 or stream.getsampwidth() != 2:
                raise ValueError("音声がPCM16モノラルではありません。")
            rate = stream.getframerate()
            if rate <= 0:
                raise ValueError("音声のサンプルレートが不正です。")
            return stream.getnframes() / rate, rate
    except wave.Error as error:
        raise ValueError(f"音声を読めません: {error}") from error


# { 責務: [_sha256: ファイルのsha256] }
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# {
#   責務: [_read_verified_wav: 音響入力の記録と一致する音声だけを読む]
#   処理: [1: 記録された sha256 の形式を確かめる 2: 音声を読み、hashが一致するか照合する]
#   引数: [path: 音響入力の音声, expected: 音響入力の provenance に残した sha256]
#   戻り値: [data: 照合済みの音声の全バイト列]
#   エラー: [記録の欠落・形式不正・hash不一致で ValueError。読めない場合は OSError]
#   補足: [音響入力の作成後に変更された音声を、推定や再利用で通さないための照合]
# }
def _read_verified_wav(path: Path, expected: object) -> bytes:
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("音響入力に音声のsha256がありません。音響入力を再生成してください。")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("音声が音響入力の作成後に変更されています。")
    return data


# {
#   責務: [_verify_measurement: 採用候補のクリップが、MFA実測の測定記録と同じ音素列・音素長であることを確かめる]
#   処理: [
#     1: 来歴の測定方式がMFA実測か確かめる(記録が無い・別方式は拒否する)
#     2: 測定記録のsha256を照合してから読む
#     3: 測定記録の音素列・音素列のsha256・各音素長をクリップと照合する
#   ]
#   引数: [source: 音響入力の領域, record: 音響入力の来歴の1件, phones: クリップの音素列, durations: クリップの音素長(秒)]
#   エラー: [方式の欠落・別方式、測定記録の欠落・hash不一致・音素列/音素長の不一致で ValueError]
#   補足: [未校正の境界は拒否しない。測定方式と照合の規則は既存の DiffSingerAudioClip に従う]
# }
def _verify_measurement(
    source: Path, record: dict, phones: list[str], durations: list[float]
) -> None:
    method = record.get("alignment_method")
    if method is None:
        raise ValueError("音響入力に測定方式が記録されていません。音響入力を再生成してください。")
    if method != MFA_ALIGNMENT_METHOD:
        raise ValueError("MFA実測ではないため Duration 教師に使えません。")
    reference = record.get("measurement")
    name = record["name"]
    if (
        not isinstance(reference, dict)
        or reference.get("path") != f"measurements/{name}.json"
        or not isinstance(reference.get("sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", reference["sha256"])
    ):
        raise ValueError("音素の測定記録がありません。音響入力を再生成してください。")
    data = (source / "measurements" / f"{name}.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != reference["sha256"]:
        raise ValueError("音素の測定記録が音響入力の作成後に変更されています。")
    document = json.loads(data.decode("utf-8"))
    timings = document.get("phonemes")
    if not isinstance(timings, list) or not all(isinstance(t, dict) for t in timings):
        raise ValueError("測定記録の音素区間が不正です。")
    if [t.get("phoneme") for t in timings] != phones:
        raise ValueError("測定記録の音素列がクリップの音素列と一致しません。")
    if document.get("phoneme_sha256") != phoneme_sequence_sha256(phones):
        raise ValueError("測定記録の音素列のsha256が一致しません。")
    for timing, duration_sec in zip(timings, durations, strict=True):
        start, end = timing.get("start_sec"), timing.get("end_sec")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end)):
            raise ValueError("測定記録の音素時刻に有限な数値が必要です。")
        if not math.isclose(end - start, duration_sec, abs_tol=1e-6):
            raise ValueError("測定記録の音素長がクリップの音素長と一致しません。")


# {
#   責務: [_boundary_flags: 音素列から長音・促音の測定方式に関わる境界フラグを導出する]
#   処理: [促音(cl)を含めば boundary_quality を low にする。同じ母音が隣接すれば長音の内部は測定していないとする。該当が無ければ空にする]
#   引数: [phones: 採用クリップの音素列]
#   戻り値: [flags: 該当するフラグだけを持つ辞書(無ければ空の辞書)]
#   補足: [母音判定は VOWELS を使う。値は provenance の boundary_flags に残す(D-31)]
# }
def _boundary_flags(phones: list[str]) -> dict:
    flags: dict = {}
    if "cl" in phones:
        flags["boundary_quality"] = "low"
    # 同じ母音が隣接する箇所(例: "a a")は長音の内部を測定していない。
    if any(a == b and a in VOWELS for a, b in zip(phones, phones[1:])):
        flags["long_vowel_internal_measured"] = False
    return flags


# {
#   責務: [prepare_diffsinger_duration: 生成済みの音響学習入力から、公式 variance binarizer 用のDuration入力を作る]
#   処理: [
#     1: acoustic-input の provenance とjob識別情報を照合する
#     2: 各クリップの音素列・音素長・音声長を検証し、拍で ph_num を導出する
#     3: 音響入力の sha256 と一致する音声だけを読み、音素長を検証できたクリップだけを duration-input へ配置する。保留は理由を provenance に残す(採用ごとに boundary_flags を付す)
#     4: 辞書(dictionary-ja.txt)は採用クリップの音素だけから作る
#   ]
#   引数: [payload: project_root, job_id, dataset_fingerprint]
#   戻り値: [summary: raw_data_dir・採用数・保留数]
#   エラー: [入力欠落・job不一致・既存出力・採用0件で失敗(元入力は変更しない)]
#   補足: [保留は破棄ではない。再解析・補完後に新しいjobで再生成できる。Duration trainer の起動は含まない]
# }
def prepare_diffsinger_duration(payload: dict) -> dict:
    job_id = payload["job_id"]
    if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job_id):
        raise ValueError("歌唱jobの識別子が不正です。")
    project_root = Path(payload["project_root"]).resolve(strict=True)
    dataset_root = (project_root / "training/diffsinger" / job_id).resolve(strict=True)
    if not dataset_root.is_relative_to(project_root):
        raise ValueError("歌唱jobが作業領域外です。")
    source = dataset_root / "acoustic-input"
    destination = dataset_root / "duration-input"
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Duration入力は作成済みです。新しいjobを作成してください。")
    provenance = json.loads((source / "provenance.json").read_text(encoding="utf-8"))
    if (
        provenance.get("job_id") != job_id
        or provenance.get("dataset_fingerprint") != payload.get("dataset_fingerprint")
        or provenance.get("schema") != "your-singer-diffsinger-acoustic-v1"
    ):
        raise ValueError("音響学習入力が、要求のjobまたはfingerprintと一致しません。")
    with (source / "transcriptions.csv").open(encoding="utf-8", newline="") as stream:
        listed = list(csv.DictReader(stream))
    names = [row["name"] for row in listed]
    if len(set(names)) != len(names):
        raise ValueError("transcriptions.csv のクリップ名が重複しています。")
    rows = {row["name"]: row for row in listed}
    provenance_names = [record["name"] for record in provenance["items"]]
    if len(set(provenance_names)) != len(provenance_names):
        raise ValueError("来歴のクリップ名が重複しています。")
    staging = Path(tempfile.mkdtemp(prefix=".duration-", dir=dataset_root))
    try:
        (staging / "wavs").mkdir()
        accepted, held = [], []
        # 辞書へ入れる音素。transcriptions.csv に書いた採用クリップの音素だけを集める。
        accepted_phones: set[str] = set()
        with (staging / "transcriptions.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(CSV_COLUMNS)
            for record in provenance["items"]:
                name = record["name"]
                try:
                    row = rows[name]
                    phones = row["ph_seq"].split()
                    durations = [float(value) for value in row["ph_dur"].split()]
                    # 音響入力の作成後に変わった音声は、複写の前に hash で保留する。
                    data = _read_verified_wav(
                        source / "wavs" / f"{name}.wav", record.get("wav_sha256")
                    )
                    _validate_clip(data, phones, durations)
                    # MFA実測の測定記録と音素列・音素長が一致するクリップだけをDuration教師にする。
                    _verify_measurement(source, record, phones, durations)
                    ph_num = group_moras(phones)
                except (KeyError, ValueError, OSError) as error:
                    # 推測値を実測として通さず、理由を残して保留する(素材は消さない)。
                    held.append(dict(name=name, segment_id=record["segment_id"], reason=str(error)))
                    continue
                (staging / "wavs" / f"{name}.wav").write_bytes(data)
                writer.writerow(
                    [name, row["ph_seq"], row["ph_dur"], " ".join(str(n) for n in ph_num)]
                )
                accepted_phones.update(phones)
                accepted.append(
                    dict(
                        name=name,
                        segment_id=record["segment_id"],
                        training_weight=record["training_weight"],
                        measurement=record["measurement"],
                        wav_sha256=_sha256(staging / "wavs" / f"{name}.wav"),
                        boundary_flags=_boundary_flags(phones),
                    )
                )
        if not accepted:
            raise ValueError(
                "Duration入力に使えるクリップがありません: " + json.dumps(held, ensure_ascii=False)
            )
        # 辞書は採用クリップの音素だけから作る(保留クリップ専用の音素を入れると公式 check_coverage で失敗する)。
        (staging / "dictionary-ja.txt").write_text(
            "".join(f"{phone}\t{phone}\n" for phone in sorted(accepted_phones)),
            encoding="utf-8",
        )
        result = dict(
            schema=SCHEMA,
            job_id=job_id,
            dataset_fingerprint=provenance["dataset_fingerprint"],
            weight_manifest_sha256=provenance["weight_manifest_sha256"],
            source_acoustic_provenance_sha256=_sha256(source / "provenance.json"),
            official_binarizer="openvpi/DiffSinger v2.5.1 preprocessing/variance_binarizer.py (predict_dur=true)",
            source_lock_sha256=_sha256(SOURCE_LOCK),
            word_grouping=dict(method=GROUPING_METHOD, measured=False),
            items=accepted,
            held=held,
            training_run=False,
            source_audio_unchanged=True,
        )
        (staging / "provenance.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        staging.rename(destination)
    finally:
        # staging は本関数が job 配下に作った一時領域だけを対象に削除する。
        if staging.is_relative_to(dataset_root) and staging.exists():
            shutil.rmtree(staging)
    return dict(
        raw_data_dir=str(destination),
        item_count=len(accepted),
        held_count=len(held),
        training_run=False,
    )


# {
#   責務: [_validate_clip: 音素長と切り出し音声の長さを検証する]
#   引数: [data: 切り出し音声の全バイト列, phones: 音素列, durations: 音素長(秒)]
#   エラー: [個数不一致・空・非有限/負/ゼロ長・音声長との不一致で ValueError]
# }
def _validate_clip(data: bytes, phones: list[str], durations: list[float]) -> None:
    if not phones or len(phones) != len(durations):
        raise ValueError("音素列と音素長の個数が一致しない、または空です。")
    if any(not math.isfinite(d) or d <= 0 for d in durations):
        raise ValueError("音素長が有限の正数ではありません。")
    seconds, rate = _wav_seconds(data)
    if abs(sum(durations) - seconds) > SAMPLE_TOLERANCE / rate:
        raise ValueError("音素長の合計が切り出し音声の長さと一致しません。")
