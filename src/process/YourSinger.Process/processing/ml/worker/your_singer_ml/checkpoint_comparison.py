from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

# 固定仕様（docs/design/packets/training-a20-a35.md の「#105 固定仕様」と一致させる）。
# 値を変える場合は版を上げ、旧結果と直接比べない。
METRIC_SET_VERSION = "checkpoint-compare-v1"
RULE_VERSION = "rule-v1"
RECORD_VERSION = 1
# 同点とみなす順位差（単位: ln の平均フレーム距離）。差がこれ以下なら自動 best を保留する。
TIE_TOLERANCE = 0.01
# ゲートのしきい値。文ごとに判定し、1文でも外れれば候補全体を不適格にする。
MAX_CLIP_RATE = 0.001
MIN_DURATION_SECONDS = 0.5
MAX_DURATION_SECONDS = 30.0
MIN_RMS_DBFS = -40.0
MAX_RMS_DBFS = -6.0
# 参照音声と出力の距離を測る前に、両方をこのRMS(dBFS)へ揃える。
REFERENCE_RMS_DBFS = -20.0
# 距離の計算に使うlog-melの固定パラメータ。
MEL_SAMPLE_RATE = 16000
N_FFT = 512
WIN_LENGTH = 400
HOP_LENGTH = 160
N_MELS = 80
MEL_FMAX = 8000.0
MEL_FLOOR = 1e-5
# 比較条件キー。候補はこの3つが全て一致したときだけ比べられる。
EXPECTED_KEY_FIELDS = ("eval_set_id", "metric_set_version", "target")
# ゲート判定に使う文ごとの測定値の名前。
GATE_FIELDS = ("decodable", "nonfinite_samples", "duration_s", "rms_dbfs", "clip_rate")
# 順位付けに使う文ごとの測定値の名前。
RANK_FIELD = "mel_dtw_distance"


# {
#   責務: [_gate_failures: 1文の測定値をゲートで判定し、不合格の理由と未計測の項目を分けて返す]
#   処理: [1: 必要な測定値の欠損(None・キー無し)を未計測として集める 2: 欠損が無ければ各ゲートを判定する]
#   引数: [measures: 文ごとの測定値の辞書]
#   戻り値: [(不合格の理由の一覧, 未計測の項目名の一覧)]
#   エラー: [なし。欠損は例外にせず未計測として返す]
#   補足: [欠損を0や合格扱いにしない。NaNの距離はゲート判定で不合格になる]
# }
def _gate_failures(measures: dict) -> tuple[list[str], list[str]]:
    missing = [name for name in GATE_FIELDS + (RANK_FIELD,) if measures.get(name) is None]
    if missing:
        return [], missing
    failures: list[str] = []
    if measures["decodable"] is not True:
        failures.append("WAVを復号できません")
    if measures["nonfinite_samples"] != 0:
        failures.append(f"NaN/infを{measures['nonfinite_samples']}個含みます")
    duration = measures["duration_s"]
    if not (MIN_DURATION_SECONDS <= duration <= MAX_DURATION_SECONDS):
        failures.append(f"長さ{duration}秒が範囲外です")
    rms = measures["rms_dbfs"]
    if not (MIN_RMS_DBFS <= rms <= MAX_RMS_DBFS):
        failures.append(f"音量{rms}dBFSが範囲外です")
    clip_rate = measures["clip_rate"]
    if not (clip_rate <= MAX_CLIP_RATE):
        failures.append(f"音割れ率{clip_rate}が上限{MAX_CLIP_RATE}を超えます")
    return failures, []


# {
#   責務: [evaluate_candidate: 1候補を比較条件・読み込み・文ごとのゲート・距離の有無で判定する]
#   処理: [1: 比較条件キーを照合する 2: 読み込み・推論の失敗を broken にする 3: ゲート不合格を rejected にする 4: 未計測を not_run にする 5: 合格なら文の距離の平均を score にする]
#   引数: [candidate: 名前・key・load_error・utterances(文ごとの測定値)を持つ辞書, expected_key: 比較条件キーの辞書]
#   戻り値: [status(eligible/rejected/broken/incomparable/not_run)・score・reasons・utterance_count を持つ辞書]
#   エラー: [例外は投げず、理由を残して状態で返す]
#   補足: [不合格の証拠がある候補は、未計測があっても rejected を優先する。checkpoint の情報と入力文は状態に関係なく残す]
# }
def evaluate_candidate(candidate: dict, expected_key: dict) -> dict:
    name = candidate["name"]
    checkpoint = candidate.get("checkpoint")
    texts = [str(item.get("text")) for item in candidate.get("utterances") or []]
    result: dict = dict(
        name=name,
        status=None,
        score=None,
        reasons=[],
        utterance_count=0,
        checkpoint=dict(checkpoint) if checkpoint else None,
        utterance_texts=texts,
    )
    key = candidate.get("key") or {}
    mismatched = [
        field for field in EXPECTED_KEY_FIELDS if key.get(field) != expected_key.get(field)
    ]
    if mismatched:
        result.update(
            status="incomparable", reasons=[f"比較条件が違います: {', '.join(mismatched)}"]
        )
        return result
    if candidate.get("load_error"):
        result.update(status="broken", reasons=[f"読み込みに失敗: {candidate['load_error']}"])
        return result
    utterances = candidate.get("utterances") or []
    result["utterance_count"] = len(utterances)
    if not utterances:
        result.update(status="not_run", reasons=["評価文がありません"])
        return result
    broken = [str(item.get("error")) for item in utterances if item.get("error")]
    if broken:
        result.update(status="broken", reasons=[f"推論に失敗: {message}" for message in broken])
        return result
    failures: list[str] = []
    missing: list[str] = []
    distances: list[float] = []
    for position, item in enumerate(utterances):
        measures = item.get("measures") or {}
        utterance_failures, utterance_missing = _gate_failures(measures)
        failures.extend(f"文{position}: {reason}" for reason in utterance_failures)
        missing.extend(f"文{position}: {field}" for field in utterance_missing)
        if not utterance_missing:
            distances.append(float(measures[RANK_FIELD]))
    if failures:
        result.update(status="rejected", reasons=failures)
        return result
    if missing:
        result.update(status="not_run", reasons=[f"未計測: {', '.join(missing)}"])
        return result
    result.update(status="eligible", score=sum(distances) / len(distances))
    return result


# {
#   責務: [rank_candidates: 全候補を固定の規則(rule-v1)で判定し、順位と自動 best の選定または保留を決める]
#   処理: [1: 各候補を判定する 2: 未計測があれば自動 best を保留する 3: 合格0件・同点は保留する 4: 合格1件はそれを選ぶ 5: 2件以上は score 昇順の1位を選ぶ(1位と2位の差が許容内なら保留)]
#   引数: [candidates: 候補の辞書の一覧, expected_key: 比較条件キーの辞書]
#   戻り値: [指標版・規則版・候補の判定・順位・不適格の理由・未計測・選定名(無ければnull)・判断の種類と理由を持つ辞書]
#   エラー: [なし。保留は選定せず、理由を残して返す]
#   補足: [判定は入力の順序に依存しない。最後の epoch やファイル名は使わない]
# }
def rank_candidates(candidates: list[dict], expected_key: dict) -> dict:
    results = [evaluate_candidate(candidate, expected_key) for candidate in candidates]
    rejected = [r for r in results if r["status"] in ("rejected", "broken", "incomparable")]
    not_run = [r for r in results if r["status"] == "not_run"]
    eligible = sorted(
        (r for r in results if r["status"] == "eligible"),
        key=lambda r: (r["score"], r["name"]),
    )
    ranking = [r["name"] for r in eligible]
    gap = None
    selected = None
    if not_run:
        decision = "held_not_run"
        reason = "未計測の候補があるため、自動 best を保留します。"
    elif not eligible:
        decision = "held_no_eligible"
        reason = "合格した候補がないため、選定しません。"
    elif len(eligible) == 1:
        selected = eligible[0]["name"]
        decision = "selected_single"
        reason = "合格した候補が1件のため、それを選びました。比較対象は1件です。"
    else:
        gap = round(eligible[1]["score"] - eligible[0]["score"], 9)
        if gap <= TIE_TOLERANCE:
            decision = "held_tie"
            reason = (
                f"1位と2位の差{gap}が同点の許容{TIE_TOLERANCE}以内のため、自動 best を保留します。"
            )
        else:
            selected = eligible[0]["name"]
            decision = "selected"
            reason = f"最小の平均距離{eligible[0]['score']:.6f}の候補を選びました。2位との差は{gap}です。"
    return dict(
        metric_set_version=METRIC_SET_VERSION,
        rule_version=RULE_VERSION,
        expected_key=dict(expected_key),
        tie_tolerance=TIE_TOLERANCE,
        candidates=results,
        ranking=ranking,
        rejected=[dict(name=r["name"], status=r["status"], reasons=r["reasons"]) for r in rejected],
        not_run=[dict(name=r["name"], reasons=r["reasons"]) for r in not_run],
        selected=selected,
        decision=decision,
        decision_reason=reason,
        gap=gap,
    )


# {
#   責務: [apply_user_selection: 合格した候補をユーザーが選んだことを、自動推薦と分けて記録した新しい記録を返す]
#   処理: [1: 名前が候補にあり合格(eligible)か確認する 2: 入力の記録を複製する 3: 自動推薦(selected)と並べて user_selection を入れる 4: selected・decision は変えない]
#   引数: [record: rank_candidates の戻り値, name: 選ぶ候補の名前, reason: 選んだ理由(自由記述)]
#   戻り値: [user_selection(name・reason・auto_recommendation)を加えた新しい記録の辞書]
#   エラー: [候補が無い、または合格していない候補を選ぼうとすると ValueError にする]
#   副作用: [なし。入力の記録は書き換えない]
#   補足: [ユーザーが選んでも自動推薦の結果は消さない。未計測や不適格の候補は選べない]
# }
def apply_user_selection(record: dict, name: str, reason: str) -> dict:
    eligible_names = {r["name"] for r in record["candidates"] if r["status"] == "eligible"}
    if name not in eligible_names:
        raise ValueError(f"合格していない候補はユーザーが選べません: {name}")
    chosen = copy.deepcopy(record)
    chosen["user_selection"] = dict(
        name=name, reason=reason, auto_recommendation=record["selected"]
    )
    return chosen


# {
#   責務: [sha256_file: checkpointや成果物の内容hashを計算する(読み取りのみ)]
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
#   責務: [write_record: 比較結果のJSONを新規に書く。既存のファイルは上書きしない]
#   引数: [path: 出力先, record: 比較結果の辞書]
#   エラー: [同じパスが既にあれば FileExistsError にする(選定の根拠を消さない)]
#   副作用: [親ディレクトリを作り、UTF-8のJSONを書く]
# }
def write_record(path: Path, record: dict) -> None:
    if path.exists():
        raise FileExistsError(f"既存の比較結果は上書きしません: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


# {
#   責務: [normalize_rms: 信号を指定のRMS(dBFS)へ揃える。無音はそのまま返す]
#   引数: [signal: 浮動小数点の信号(-1〜1), target_dbfs: 目標のRMS]
#   戻り値: [揃えた信号]
# }
def normalize_rms(signal, target_dbfs: float = REFERENCE_RMS_DBFS):
    import numpy as np

    rms = float(np.sqrt(np.mean(np.square(signal))))
    if rms <= 0.0:
        return signal
    return signal * (10.0 ** (target_dbfs / 20.0) / rms)


# {
#   責務: [mel_filterbank: 固定パラメータのメルフィルタバンクを作る(HTK式の三角フィルタ)]
#   引数: [sample_rate: 周波数, n_fft: FFT長, n_mels: メルの本数, fmax: 上限周波数(Hz)]
#   戻り値: [形状(n_mels, n_fft//2+1)の行列]
# }
def mel_filterbank(sample_rate: int, n_fft: int, n_mels: int, fmax: float):
    import numpy as np

    def to_mel(hz):
        return 2595.0 * np.log10(1.0 + hz / 700.0)

    def to_hz(mel):
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    mel_points = np.linspace(to_mel(0.0), to_mel(fmax), n_mels + 2)
    hz_points = to_hz(mel_points)
    freqs = np.linspace(0.0, sample_rate / 2.0, n_fft // 2 + 1)
    bank = np.zeros((n_mels, n_fft // 2 + 1))
    for index in range(n_mels):
        left, center, right = hz_points[index : index + 3]
        rising = (freqs - left) / (center - left)
        falling = (right - freqs) / (right - center)
        bank[index] = np.maximum(0.0, np.minimum(rising, falling))
    return bank


# {
#   責務: [log_mel: 信号を固定パラメータのlog-mel行列(フレーム×メル)へ変換する]
#   引数: [signal: 16kHzの浮動小数点信号]
#   戻り値: [形状(フレーム数, N_MELS)のlog-mel行列]
#   エラー: [窓長より短い信号は ValueError にする]
# }
def log_mel(signal):
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view

    values = np.asarray(signal, dtype=np.float64)
    if values.shape[0] < WIN_LENGTH:
        raise ValueError("信号が短すぎてlog-melを計算できません。")
    frames = sliding_window_view(values, WIN_LENGTH)[::HOP_LENGTH]
    spectrum = np.fft.rfft(frames * np.hanning(WIN_LENGTH), n=N_FFT, axis=1)
    power = np.abs(spectrum) ** 2
    bank = mel_filterbank(MEL_SAMPLE_RATE, N_FFT, N_MELS, MEL_FMAX)
    return np.log(np.maximum(power @ bank.T, MEL_FLOOR))


# {
#   責務: [dtw_normalized_distance: 2つのフレーム列を全域DTWで整列し、フレーム間L1距離の正規化累積値を返す]
#   処理: [1: 各フレームの平均絶対差を行ごとに計算する 2: 累積距離の最小経路を動的計画法で求める 3: 累積距離を両系列の長さの和で割る]
#   引数: [a: 形状(n, d)のフレーム列, b: 形状(m, d)のフレーム列]
#   戻り値: [正規化した距離(小さいほど近い)]
#   エラー: [どちらかが空なら ValueError にする]
#   補足: [同じ音声なら0になる。長さの違う音声を比べるために整列する]
# }
def dtw_normalized_distance(a, b) -> float:
    import numpy as np

    n, m = len(a), len(b)
    if n == 0 or m == 0:
        raise ValueError("DTWには空でないフレーム列が必要です。")
    values = np.asarray(b, dtype=np.float64)
    infinite = float("inf")
    previous = [infinite] * m
    for i in range(n):
        local = np.abs(values - np.asarray(a[i], dtype=np.float64)).mean(axis=1).tolist()
        current = [0.0] * m
        for j in range(m):
            if i == 0 and j == 0:
                best = 0.0
            else:
                best = infinite
                if i > 0:
                    best = previous[j]
                    if j > 0 and previous[j - 1] < best:
                        best = previous[j - 1]
                if j > 0 and current[j - 1] < best:
                    best = current[j - 1]
            current[j] = local[j] + best
        previous = current
    return previous[m - 1] / (n + m)


# {
#   責務: [log_mel_distance: 合成音声と参照音声の距離を固定の手順で測る(両方をRMS揃え・log-mel・DTW)]
#   引数: [reference: 参照音声(16kHz・-1〜1), output: 合成音声(16kHz・-1〜1)]
#   戻り値: [正規化DTW距離(単位: ln。小さいほど近い)]
#   エラー: [窓長より短い信号は ValueError にする]
#   補足: [話者類似度や自然さを測るものではない。スペクトルの近さの参考値である]
# }
def log_mel_distance(reference, output) -> float:
    reference_mel = log_mel(normalize_rms(reference))
    output_mel = log_mel(normalize_rms(output))
    return dtw_normalized_distance(reference_mel, output_mel)


# {
#   責務: [compare_checkpoints_command: C#ワーカー要求を受け取り、複数checkpointの比較結果と任意のユーザー選択を返す]
#   引数: [payload: candidates・expected_key・user_selection(省略可) を含む辞書]
#   戻り値: [record: rank_candidates の結果（user_selection 指定時は適用済み）]
#   エラー: [必須フィールド欠落や不正なユーザー選択は ValueError]
# }
def compare_checkpoints_command(payload: dict) -> dict:
    candidates = payload.get("candidates")
    expected_key = payload.get("expected_key")
    if not isinstance(candidates, list) or not isinstance(expected_key, dict):
        raise ValueError("candidates と expected_key が必要です。")
    record = rank_candidates(candidates, expected_key)
    user_sel = payload.get("user_selection")
    if isinstance(user_sel, dict) and user_sel.get("name"):
        record = apply_user_selection(
            record,
            str(user_sel["name"]),
            str(user_sel.get("reason") or ""),
        )
    return record
