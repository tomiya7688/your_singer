from __future__ import annotations

import hashlib
import json
from pathlib import Path

# schema_version 2: 実際に使われたモード(observed_mode)を追加した版。旧版(1)の記録は新仕様の成功として読み替えない。
SCHEMA_VERSION = "2"
# 観測されたモードとして認める値(auto は解決前の要求値なので含めない)。
OBSERVED_MODES = ("fine_tune", "from_scratch")
# 初期重みの観測で、欠けた鍵・余剰の鍵をそれぞれ記録する項目名(D-34: 合否だけにせず一覧で残す)。
KEY_OBSERVATION_FIELDS = ("missing_keys", "unexpected_keys")


# {
#   責務: [sha256_file: ファイルのsha256を16進文字列で返す]
#   引数: [path: 対象ファイル]
#   戻り値: [hex: 小文字16進のsha256]
# }
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# {
#   責務: [lock_revision: 資源lockファイルのsha256を資源revisionとして返す(D-34: commit hashではなくlockのIDで表す)]
#   処理: [1: lockファイルが存在し空でないことを確認する 2: ファイル名とsha256を組にする]
#   引数: [path: resources/*.lock.json のパス]
#   戻り値: [revision: {"lock": ファイル名, "sha256": 小文字16進のsha256}]
#   エラー: [ファイルが無い、または空のとき FileNotFoundError(revisionを偽装しない)]
# }
def lock_revision(path: Path) -> dict:
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"資源lockがありません、または空です: {path}")
    return dict(lock=path.name, sha256=sha256_file(path))


# {
#   責務: [normalize_key_observation: 初期重みの欠けた鍵と余剰の鍵を、重複を除いた昇順の一覧にする(D-34)]
#   処理: [1: 両方が文字列の一覧であることを確認する 2: 重複を除いて昇順にする 3: 件数を付ける]
#   引数: [observation: missing_keys(公式にあって初期重みに無い鍵)とunexpected_keys(初期重みにあって公式に無い鍵)を持つ辞書]
#   戻り値: [normalized: missing_keys・unexpected_keys・それぞれの件数]
#   エラー: [鍵が無い、または文字列の一覧でないとき ValueError(観測を偽装しない)]
#   補足: [合否は決めない。一覧を残して原因を追えるようにする。実際の load_state_dict の結果は GPU 実行時にだけ得られ、ここでは作らない]
# }
def normalize_key_observation(observation: dict) -> dict:
    normalized = {}
    for field in KEY_OBSERVATION_FIELDS:
        keys = observation.get(field)
        if not isinstance(keys, (list, tuple)) or not all(isinstance(key, str) for key in keys):
            raise ValueError(f"初期重みの観測 {field} は文字列の一覧である必要があります。")
        normalized[field] = sorted(set(keys))
    normalized["missing_count"] = len(normalized["missing_keys"])
    normalized["unexpected_count"] = len(normalized["unexpected_keys"])
    return normalized


# {
#   責務: [build_run_report: worker が実際に行った学習の記録(run_manifest.json)を作って保存する]
#   処理: [1: 成果物を出力先からの相対パスとsha256にする 2: 要求された値と観測した値を分けて書く 3: output_dir/run_manifest.json に保存する]
#   引数: [job_id: ジョブID, resolved_mode: 要求された解決済みモード, seed: 要求されたseed, exit_code: Trainer終了コード,
#          output_dir: ジョブの出力先, artifacts: (kind, path) の一覧, initialization_observed: 実際に読み込んだ初期重み(未観測はNone),
#          observed_mode: Trainerが実際に使ったモード(未観測はNone), resource_lock: 使った資源lockのパス(未指定はNone),
#          key_observation: 初期重みの欠けた鍵・余剰の鍵の一覧({missing_keys, unexpected_keys}。未観測はNone)]
#   戻り値: [report: 保存した記録]
#   エラー: [成果物が出力先の外・欠損・空のとき ValueError/FileNotFoundError(成功を偽装しない)]
#   補足: [initialization_observed が None のときは「未観測」を意味し、指定どおりに初期化したとは主張しない]
# }
def build_run_report(
    job_id: str,
    resolved_mode: str | None,
    seed: int | None,
    exit_code: int,
    output_dir: Path,
    artifacts: list[tuple[str, Path]],
    initialization_observed: dict | None = None,
    initialization_evidence: str | None = None,
    weight_sampling: dict | None = None,
    observed_mode: str | None = None,
    resource_lock: Path | None = None,
    key_observation: dict | None = None,
) -> dict:
    if observed_mode is not None and observed_mode not in OBSERVED_MODES:
        raise ValueError(f"観測されたモードが不正です: {observed_mode}")
    # 資源revisionは使った資源lockから得る。未指定は未記録(None)。
    revision = lock_revision(resource_lock) if resource_lock is not None else None
    # 初期重みの鍵の観測は、渡された実測の一覧だけを記録する。未観測は None。
    keys = normalize_key_observation(key_observation) if key_observation is not None else None
    root = output_dir.resolve()
    entries = []
    for kind, path in artifacts:
        resolved = path.resolve()
        if root not in resolved.parents:
            raise ValueError(f"成果物が出力先の外にあります: {path}")
        if not resolved.is_file() or resolved.stat().st_size == 0:
            raise FileNotFoundError(f"成果物がありません、または空です: {path}")
        entries.append(
            dict(
                kind=kind, path=resolved.relative_to(root).as_posix(), sha256=sha256_file(resolved)
            )
        )
    report = dict(
        schema_version=SCHEMA_VERSION,
        job_id=job_id,
        resolved_mode=resolved_mode,
        # observed_mode: Trainerの保存設定や初期化の実物から確認したモード。未観測は null(要求どおりとは主張しない)。
        observed_mode=observed_mode,
        seed=seed,
        trainer_exit_code=exit_code,
        initialization_observed=initialization_observed,
        # staged_before_launch: 起動前に置いた重みのhash確認。loaded: Trainerが読み込んだことの確認(現状は未実装)。
        initialization_evidence=initialization_evidence,
        # 重み付きサンプラーが実際に使われた記録(無効・旧形式は None)。
        weight_sampling=weight_sampling,
        # resource_revision: 使った資源lockのsha256(D-34)。未指定は null。
        resource_revision=revision,
        # initial_weight_keys: 欠けた鍵と余剰の鍵の一覧。未観測は null(一致したとは主張しない)。
        initial_weight_keys=keys,
        artifacts=sorted(entries, key=lambda item: item["path"]),
    )
    (root / "run_manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report
