"""公開できる合成の評価素材と manifest を、指定フォルダへ再生成する。"""

from __future__ import annotations

import array
import json
import math
import random
import sys
import wave
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from gold_audio import sha256_of

RATE = 8000
SECONDS = 4.0
# F0 の正解点の間隔(秒)。区間ごとに1点では指標の件数が足りないため、一定間隔で持つ。
F0_STEP_SECONDS = 0.1
# item_id, 乱数の種, 内容, 層, 分割
RECIPE = (
    ("tone_speech_a", 11, "speech", ["clear_speech"], "gold"),
    ("tone_singing_b", 23, "singing", ["bgm_live"], "validation"),
    ("tone_speech_c", 37, "speech", ["low_data"], "holdout"),
)


# {
#   "責務": "synthesize: 種から決まる長さと高さの音の並びを作り、正解の区間と F0 を返す",
#   "処理": ["乱数で音と無音の区間を決める", "区間ごとの正弦波を並べる"],
#   "引数": ["seed: 乱数の種"],
#   "戻り値": ["samples: 標本列", "spans: (開始秒, 終了秒, 周波数か None) の一覧"]
# }
def synthesize(seed: int) -> tuple[list[float], list[tuple[float, float, int | None]]]:
    generator = random.Random(seed)
    total = round(RATE * SECONDS)
    samples: list[float] = []
    spans = []
    while len(samples) < total:
        length = min(generator.randrange(800, 3200), total - len(samples))
        hz = generator.choice((None, 130, 220, 330, 440, 620))
        gain = generator.uniform(0.15, 0.7)
        start = len(samples)
        samples += [
            0.0 if hz is None else gain * math.sin(2 * math.pi * hz * i / RATE)
            for i in range(length)
        ]
        spans.append((start / RATE, len(samples) / RATE, hz))
    return samples, spans


# {
#   "責務": "write_wav: 標本列を 16bit PCM のモノラル WAV に保存する",
#   "処理": ["範囲内に丸めて書き込む"],
#   "引数": ["path: 保存先", "samples: 標本列", "rate: 標本化周波数"],
#   "戻り値": []
# }
def write_wav(path: Path, samples: list[float], rate: int = RATE) -> None:
    values = array.array("h", (max(-32767, min(32767, round(x * 32767))) for x in samples))
    if sys.byteorder == "big":
        values.byteswap()
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(values.tobytes())


# {
#   "責務": "_f0_points: 合成の区間から一定間隔の F0 の正解点を作る",
#   "処理": ["各時刻を含む区間の周波数を使う", "無音は無声にする"],
#   "引数": ["spans: (開始秒, 終了秒, 周波数か None) の一覧"],
#   "戻り値": ["points: time・voiced・hz の一覧"]
# }
def _f0_points(spans: list[tuple[float, float, int | None]]) -> list[dict]:
    points = []
    for index in range(round(SECONDS / F0_STEP_SECONDS)):
        time = round((index + 0.5) * F0_STEP_SECONDS, 3)
        hz = next(value for start, end, value in spans if start <= time < end)
        points.append({"time": time, "voiced": hz is not None, "hz": hz})
    return points


# {
#   "責務": "build: 合成素材と manifest を生成する",
#   "処理": ["素材を保存する", "合成の既知値を正解として記録する", "書き起こしは正解が無いので注釈不可にする"],
#   "引数": ["output: 生成先フォルダ"],
#   "戻り値": ["manifest_path: 生成した manifest.json"]
# }
def build(output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    items = []
    for item_id, seed, content, strata, split in RECIPE:
        samples, spans = synthesize(seed)
        path = output / f"{item_id}.wav"
        write_wav(path, samples)
        none = {"status": "not_annotatable", "source": None, "value": None}
        truth = {"status": "annotated", "source": "synthetic_truth"}
        f0 = _f0_points(spans)
        boundaries = [
            {"start": start, "end": end, "label": "silence" if hz is None else "tone"}
            for start, end, hz in spans
        ]
        items.append(
            {
                "item_id": item_id,
                "source_id": f"synthetic_{seed}",
                "session_id": f"synthetic_session_{seed}",
                "phrase_group": None,
                "speaker_id": None,
                "content": content,
                "strata": strata,
                "split": split,
                "visibility": "public_synthetic",
                "audio": {
                    "path": path.name,
                    "sha256": sha256_of(path),
                    "duration_seconds": len(samples) / RATE,
                    "codec": "pcm_s16le",
                    "derivation": "raw",
                    "derived_from": None,
                },
                "annotations": {
                    "transcript": none,
                    "reading": none,
                    "f0": {**truth, "value": f0},
                    "boundaries": {**truth, "value": boundaries},
                },
            }
        )
    manifest = {
        "schema_version": "1",
        "set_id": "public-synthetic",
        "set_version": "2",
        "items": items,
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("使い方: python tools/quality/build_synthetic_gold.py <生成先フォルダ>")
    print(build(Path(sys.argv[1])))
