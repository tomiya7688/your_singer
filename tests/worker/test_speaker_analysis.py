from __future__ import annotations

import unittest

import numpy as np

from your_singer_ml import speaker_analysis as sa

# 合成ベクトルだけを使う(実音声・実モデル・モデルのダウンロードは行わない)。
DIM = 8


def unit(values: list[float]) -> np.ndarray:
    vector = np.zeros(DIM, dtype=np.float32)
    vector[: len(values)] = values
    return vector / np.linalg.norm(vector)


SPEAKER_A = unit([1.0, 0.0, 0.0])
SPEAKER_B = unit([0.0, 1.0, 0.0])


def noisy(base: np.ndarray, index: int, scale: float = 0.02) -> np.ndarray:
    # 決定的な小さな揺らぎを加えた正規化ベクトル。
    rng = np.random.default_rng(index)
    jitter = rng.normal(0.0, scale, size=DIM).astype(np.float32)
    vector = base + jitter
    return vector / np.linalg.norm(vector)


def windows_of(vectors: list[np.ndarray], duration: float) -> list[sa.WindowEmbedding]:
    # 窓を等間隔に並べ、各窓の時刻と埋め込みを組み立てる。
    step = duration / len(vectors)
    return [
        sa.WindowEmbedding(start_sec=i * step, end_sec=(i + 1) * step, vector=v)
        for i, v in enumerate(vectors)
    ]


def segment(segment_id: str, duration: float, vectors: list[np.ndarray]) -> sa.SegmentWindows:
    return sa.SegmentWindows(
        segment_id=segment_id,
        duration_sec=duration,
        windows=tuple(windows_of(vectors, duration)),
    )


class PlanWindowsTests(unittest.TestCase):
    # 窓の切り方(短い区間・長い区間・無効値)を確認する。

    def test_short_segment_becomes_single_window(self) -> None:
        self.assertEqual(sa.plan_windows(1.0), [(0.0, 1.0)])

    def test_long_segment_uses_overlapping_windows_and_covers_tail(self) -> None:
        windows = sa.plan_windows(4.0)
        self.assertGreater(len(windows), 2)
        self.assertEqual(windows[0][0], 0.0)
        self.assertAlmostEqual(windows[-1][1], 4.0)
        for start, end in windows:
            self.assertAlmostEqual(end - start, sa.WINDOW_SEC, places=6)
        # 隣り合う窓は重なる(重複窓)。
        self.assertLess(windows[1][0], windows[0][1])

    def test_invalid_duration_returns_no_windows(self) -> None:
        self.assertEqual(sa.plan_windows(0.0), [])
        self.assertEqual(sa.plan_windows(-1.0), [])
        self.assertEqual(sa.plan_windows(float("nan")), [])


class ClusterTests(unittest.TestCase):
    # 平均連結クラスタの結果と決定性を確認する。

    def test_two_groups_are_separated(self) -> None:
        matrix = np.stack([SPEAKER_A, noisy(SPEAKER_A, 1), SPEAKER_B, noisy(SPEAKER_B, 2)])
        labels = sa.cluster_average_linkage(matrix, threshold=0.30)
        self.assertEqual(labels[0], labels[1])
        self.assertEqual(labels[2], labels[3])
        self.assertNotEqual(labels[0], labels[2])
        # ラベルは最初に現れた要素の順に0から振られる(決定的)。
        self.assertEqual(labels[0], 0)

    def test_single_item_gets_label_zero(self) -> None:
        labels = sa.cluster_average_linkage(np.stack([SPEAKER_A]), threshold=0.30)
        self.assertEqual(labels.tolist(), [0])


class MembershipTests(unittest.TestCase):
    # 所属判定の境界(同点・僅差・明確)を確認する。

    def test_clear_membership_is_assigned(self) -> None:
        decision = sa.decide_membership(
            SPEAKER_A, own_label=0, centroids={0: SPEAKER_A, 1: SPEAKER_B}
        )
        self.assertEqual(decision.kind, "assigned")
        self.assertIsNotNone(decision.cluster_margin)
        self.assertGreater(decision.cluster_margin, 0.5)

    def test_tie_between_two_centroids_is_review(self) -> None:
        midpoint = unit([1.0, 1.0, 0.0])
        decision = sa.decide_membership(
            midpoint, own_label=0, centroids={0: SPEAKER_A, 1: SPEAKER_B}
        )
        self.assertEqual(decision.kind, "review")
        self.assertIn("tied_score", decision.reasons)

    def test_small_margin_is_review(self) -> None:
        # 2つの中心にほぼ等距離なベクトルは僅差として確定しない。
        near_midpoint = unit([1.0, 0.98, 0.0])
        decision = sa.decide_membership(
            near_midpoint, own_label=0, centroids={0: SPEAKER_A, 1: SPEAKER_B}
        )
        self.assertEqual(decision.kind, "review")
        self.assertIn("small_margin", decision.reasons)

    def test_single_cluster_has_no_margin_and_is_assigned(self) -> None:
        decision = sa.decide_membership(SPEAKER_A, own_label=0, centroids={0: SPEAKER_A})
        self.assertEqual(decision.kind, "assigned")
        self.assertIsNone(decision.cluster_margin)


class OverlapAndLowInfoTests(unittest.TestCase):
    # 二人の重なり疑い・低情報区間がレビュー候補へ回ることを確認する。

    def test_two_speaker_overlap_is_review_candidate(self) -> None:
        # 窓ごとに話者Aと話者Bが入れ替わる区間は重なりとして扱う。
        vectors = [SPEAKER_A, SPEAKER_B, SPEAKER_A, SPEAKER_B]
        result = sa.analyze_segment_embeddings([segment("seg_overlap", 6.0, vectors)])
        self.assertEqual(result["assignments"], [])
        self.assertEqual(len(result["review_candidates"]), 1)
        candidate = result["review_candidates"][0]
        self.assertEqual(candidate["segment_id"], "seg_overlap")
        self.assertIn("overlap_suspected", candidate["reasons"])

    def test_low_information_short_segment_is_review_candidate(self) -> None:
        result = sa.analyze_segment_embeddings([segment("seg_short", 0.5, [SPEAKER_A])])
        self.assertEqual(result["assignments"], [])
        self.assertEqual(result["review_candidates"][0]["reasons"], ["low_information"])

    def test_segment_without_windows_is_low_information(self) -> None:
        empty = sa.SegmentWindows(segment_id="seg_empty", duration_sec=3.0, windows=())
        result = sa.analyze_segment_embeddings([empty])
        self.assertEqual(result["review_candidates"][0]["reasons"], ["low_information"])


class AnalyzeSegmentEmbeddingsTests(unittest.TestCase):
    # 二人・長短・同一話者の区間を合成埋め込みで通して、出力契約を確認する。

    def build_two_speakers(self) -> list[sa.SegmentWindows]:
        long_a = [noisy(SPEAKER_A, i) for i in range(6)]
        long_a_2 = [noisy(SPEAKER_A, 10 + i) for i in range(5)]
        short_b = [noisy(SPEAKER_B, 20 + i) for i in range(2)]
        long_b = [noisy(SPEAKER_B, 30 + i) for i in range(6)]
        return [
            segment("seg_a1", 6.0, long_a),
            segment("seg_a2", 4.0, long_a_2),
            segment("seg_b_short", 2.0, short_b),
            segment("seg_b1", 6.0, long_b),
        ]

    def test_two_speakers_are_separated_with_contract_fields(self) -> None:
        result = sa.analyze_segment_embeddings(self.build_two_speakers())
        by_segment = {item["segment_id"]: item for item in result["assignments"]}
        self.assertEqual(by_segment["seg_a1"]["speaker_id"], by_segment["seg_a2"]["speaker_id"])
        self.assertEqual(
            by_segment["seg_b_short"]["speaker_id"], by_segment["seg_b1"]["speaker_id"]
        )
        self.assertNotEqual(by_segment["seg_a1"]["speaker_id"], by_segment["seg_b1"]["speaker_id"])
        self.assertEqual(len(result["speakers"]), 2)

        for item in result["assignments"]:
            self.assertEqual(item["score_kind"], "cosine_similarity_clamped")
            self.assertEqual(item["calibration_status"], "uncalibrated")
            self.assertGreaterEqual(item["confidence"], 0.0)
            self.assertLessEqual(item["confidence"], 1.0)
            self.assertIn("duration_sec", item)
            self.assertIn("cluster_margin", item)

    def test_speaker_duration_is_sum_of_assigned_segments(self) -> None:
        result = sa.analyze_segment_embeddings(self.build_two_speakers())
        speaker_id = next(
            a["speaker_id"] for a in result["assignments"] if a["segment_id"] == "seg_a1"
        )
        speaker_a = next(s for s in result["speakers"] if s["speaker_id"] == speaker_id)
        self.assertAlmostEqual(speaker_a["total_duration_sec"], 10.0, places=6)
        self.assertEqual(speaker_a["usable_duration_sec"], speaker_a["total_duration_sec"])

    def test_empty_input_returns_contract_with_empty_review(self) -> None:
        result = sa.analyze_segment_embeddings([])
        self.assertEqual(result["speakers"], [])
        self.assertEqual(result["assignments"], [])
        self.assertEqual(result["review_candidates"], [])


class AnalyzeSpeakersWiringTests(unittest.TestCase):
    # 音声読込と窓埋め込みの注入点を通したpayloadからの結果を確認する(音声・モデルは使わない)。

    def test_injected_loader_and_embedder_drive_windows(self) -> None:
        # 各区間の先頭サンプルを話者コードにし、embedderはそれを話者ベクトルへ変換する。
        codes = {"seg_1": 0.0, "seg_2": 1.0, "seg_3": 0.0}
        durations = {"seg_1": 4.0, "seg_2": 4.0, "seg_3": 4.0}
        vectors_by_code = {0.0: SPEAKER_A, 1.0: SPEAKER_B}

        def loader(path: str) -> np.ndarray:
            segment_id = path.split("/")[-1].removesuffix(".wav")
            return np.full(
                int(durations[segment_id] * sa.SAMPLE_RATE), codes[segment_id], dtype=np.float32
            )

        def embedder(samples: np.ndarray) -> np.ndarray:
            return vectors_by_code[float(samples[0])]

        payload = {
            "stage_version": "test",
            "segments": [
                {"segment_id": sid, "audio_path": f"/x/{sid}.wav", "duration_sec": durations[sid]}
                for sid in ("seg_1", "seg_2", "seg_3")
            ],
        }
        result = sa.analyze_speakers(payload, loader=loader, embedder=embedder)
        by_segment = {item["segment_id"]: item["speaker_id"] for item in result["assignments"]}
        self.assertEqual(by_segment["seg_1"], by_segment["seg_3"])
        self.assertNotEqual(by_segment["seg_1"], by_segment["seg_2"])
        self.assertEqual(result["stage_version"], "test")
        self.assertEqual(result["review_candidates"], [])

    def test_analyze_speakers_without_segments_returns_empty_contract(self) -> None:
        result = sa.analyze_speakers({"stage_version": "test", "segments": []})
        self.assertEqual(result["review_candidates"], [])
        self.assertEqual(result["excluded_segment_ids"], [])


class ManualOverrideTests(unittest.TestCase):
    def _result(self) -> dict:
        segs = [segment(f"a{i}", 4.0, [noisy(SPEAKER_A, i)] * 3) for i in range(3)]
        segs += [segment(f"b{i}", 3.0, [noisy(SPEAKER_B, 10 + i)] * 3) for i in range(3)]
        return sa.analyze_segment_embeddings(segs)

    def test_excluded_segment_survives_recluster(self) -> None:
        result = sa.apply_manual_overrides(self._result(), {"excluded_segment_ids": ["a0"]})
        self.assertNotIn("a0", [a["segment_id"] for a in result["assignments"]])
        self.assertIn("a0", result["excluded_segment_ids"])

    def test_same_speaker_group_is_merged_and_recorded(self) -> None:
        result = sa.apply_manual_overrides(self._result(), {"same_speaker_groups": [["a0", "b0"]]})
        by_id = {a["segment_id"]: a for a in result["assignments"]}
        self.assertEqual(by_id["a0"]["speaker_id"], by_id["b0"]["speaker_id"])
        self.assertTrue(by_id["b0"]["user_selected"])
        self.assertEqual(len(result["merge_history"]), 1)
        self.assertIn("confidence", by_id["b0"])

    def test_none_and_legacy_overrides_are_noop(self) -> None:
        base = self._result()
        self.assertEqual(sa.apply_manual_overrides(base, None), base)
        self.assertEqual(sa.apply_manual_overrides(base, {}), base)

    def test_tied_duration_picks_smaller_speaker_id(self) -> None:
        segs = [segment("x", 3.0, [SPEAKER_A] * 3), segment("y", 3.0, [SPEAKER_B] * 3)]
        base = sa.analyze_segment_embeddings(segs)
        result = sa.apply_manual_overrides(base, {"same_speaker_groups": [["x", "y"]]})
        self.assertEqual({a["speaker_id"] for a in result["assignments"]}, {"spk_01"})


class EncoderComparisonTests(unittest.TestCase):
    def test_scores_are_kept_per_model_not_averaged(self) -> None:
        out = sa.compare_encoder_scores({"m1": {"s": 0.9}, "m2": {"s": 0.5}})
        self.assertEqual(out["s"]["per_model"], {"m1": 0.9, "m2": 0.5})
        self.assertTrue(out["s"]["disagreement"])

    def test_single_model_has_no_disagreement(self) -> None:
        out = sa.compare_encoder_scores({"m1": {"s": 0.9}})
        self.assertFalse(out["s"]["disagreement"])


class TalkSingingAndShortSpeakerTests(unittest.TestCase):
    # 同一話者の話し声と歌唱の差(ドメイン差)、短い話者、同点scoreの扱いを合成ベクトルで確認する。

    def shifted(self, index: int, shift: float = 0.3) -> np.ndarray:
        # 話者Aの歌唱ドメインを模擬する。別の次元へ小さくずらした後に揺らぎを加える。
        base = unit([1.0, 0.0, 0.0])
        offset = np.zeros(DIM, dtype=np.float32)
        offset[3] = shift
        return noisy(base + offset, index, scale=0.01)

    def test_talk_and_singing_of_same_speaker_stay_together(self) -> None:
        segs = [
            segment("talk_a1", 4.0, [noisy(SPEAKER_A, i) for i in range(3)]),
            segment("talk_a2", 4.0, [noisy(SPEAKER_A, 5 + i) for i in range(3)]),
            segment("sing_a1", 4.0, [self.shifted(20 + i) for i in range(3)]),
            segment("talk_b1", 4.0, [noisy(SPEAKER_B, 40 + i) for i in range(3)]),
        ]
        result = sa.analyze_segment_embeddings(segs)
        by_segment = {item["segment_id"]: item["speaker_id"] for item in result["assignments"]}
        self.assertEqual(by_segment["sing_a1"], by_segment["talk_a1"])
        self.assertNotEqual(by_segment["talk_b1"], by_segment["talk_a1"])
        self.assertEqual(len(result["speakers"]), 2)

    def test_short_only_speaker_is_not_confirmed_as_speaker(self) -> None:
        # 1秒未満の区間しか持たない話者は話者として確定せず、レビュー候補へ回す。
        segs = [
            segment("long_a1", 4.0, [noisy(SPEAKER_A, i) for i in range(3)]),
            segment("long_a2", 4.0, [noisy(SPEAKER_A, 5 + i) for i in range(3)]),
            segment("short_b1", 0.6, [noisy(SPEAKER_B, 50)]),
            segment("short_b2", 0.4, [noisy(SPEAKER_B, 51)]),
        ]
        result = sa.analyze_segment_embeddings(segs)
        assigned = {item["segment_id"] for item in result["assignments"]}
        self.assertEqual(assigned, {"long_a1", "long_a2"})
        self.assertEqual(len(result["speakers"]), 1)
        reasons = {r["segment_id"]: r["reasons"] for r in result["review_candidates"]}
        self.assertEqual(reasons["short_b1"], ["low_information"])
        self.assertEqual(reasons["short_b2"], ["low_information"])

    def test_tied_score_is_review_not_assigned_in_full_pipeline(self) -> None:
        # 2話者の中心に等距離な区間は、パイプライン全体でも確定せずtied_scoreのレビューになる。
        segs = [
            segment("a1", 4.0, [SPEAKER_A] * 3),
            segment("a2", 4.0, [SPEAKER_A] * 3),
            segment("b1", 4.0, [SPEAKER_B] * 3),
            segment("b2", 4.0, [SPEAKER_B] * 3),
            segment("tie", 4.0, [unit([1.0, 1.0, 0.0])] * 3),
        ]
        result = sa.analyze_segment_embeddings(segs)
        self.assertNotIn("tie", {item["segment_id"] for item in result["assignments"]})
        reasons = {r["segment_id"]: r["reasons"] for r in result["review_candidates"]}
        self.assertEqual(reasons["tie"], ["tied_score"])

    def test_assignments_keep_cluster_margin_and_score_kind(self) -> None:
        # 割り当てはcos類似度の意味(score_kind)と未校正の状態を必ず持つ。確率とはみなさない。
        segs = [
            segment("a1", 4.0, [noisy(SPEAKER_A, i) for i in range(3)]),
            segment("b1", 4.0, [noisy(SPEAKER_B, 40 + i) for i in range(3)]),
        ]
        result = sa.analyze_segment_embeddings(segs)
        for item in result["assignments"]:
            self.assertEqual(item["score_kind"], sa.SCORE_KIND)
            self.assertEqual(item["calibration_status"], sa.CALIBRATION_STATUS)
            self.assertIsNotNone(item["cluster_margin"])


class RecordingAndLongSpeakerTests(unittest.TestCase):
    # 別録音の同一話者、長い区間の話者、パイプライン上の重なり区間を合成ベクトルで確認する。

    def test_same_speaker_across_two_recordings_clusters_together(self) -> None:
        # 録音(別ファイル)が違っても同じ話者は1話者にまとまり、録音の違いで話者を分けない。
        # 値は 話者コード*1000 + 区間の揺らぎseed で表し、embedderがそれを読み戻す。
        specs = {
            "rec1_a": (0, 1),
            "rec1_b": (1, 2),
            "rec2_a": (0, 3),
            "rec2_b": (1, 4),
        }
        vectors_by_code = {0: SPEAKER_A, 1: SPEAKER_B}

        def loader(path: str) -> np.ndarray:
            segment_id = path.split("/")[-1].removesuffix(".wav")
            code, seed = specs[segment_id]
            return np.full(4 * sa.SAMPLE_RATE, code * 1000 + seed, dtype=np.float32)

        def embedder(samples: np.ndarray) -> np.ndarray:
            value = int(samples[0])
            return noisy(vectors_by_code[value // 1000], value % 1000)

        payload = {
            "stage_version": "test",
            "segments": [
                {
                    "segment_id": sid,
                    "audio_path": f"/recordings/{sid.split('_')[0]}/{sid}.wav",
                    "duration_sec": 4.0,
                }
                for sid in specs
            ],
        }
        result = sa.analyze_speakers(payload, loader=loader, embedder=embedder)
        by_segment = {item["segment_id"]: item["speaker_id"] for item in result["assignments"]}
        self.assertEqual(by_segment["rec1_a"], by_segment["rec2_a"])
        self.assertEqual(by_segment["rec1_b"], by_segment["rec2_b"])
        self.assertNotEqual(by_segment["rec1_a"], by_segment["rec1_b"])
        self.assertEqual(len(result["speakers"]), 2)
        self.assertEqual(result["review_candidates"], [])

    def test_long_speaker_is_not_split_and_covers_full_duration(self) -> None:
        # 60秒の長い区間は多数の窓になっても1話者として確定し、話者の合計時間が区間長と一致する。
        self.assertEqual(sa.plan_windows(60.0)[-1][1], 60.0)
        segs = [
            segment("long_a", 60.0, [noisy(SPEAKER_A, i) for i in range(40)]),
            segment("long_b", 60.0, [noisy(SPEAKER_B, 100 + i) for i in range(40)]),
        ]
        result = sa.analyze_segment_embeddings(segs)
        by_segment = {item["segment_id"]: item["speaker_id"] for item in result["assignments"]}
        self.assertEqual(set(by_segment), {"long_a", "long_b"})
        self.assertNotEqual(by_segment["long_a"], by_segment["long_b"])
        self.assertEqual(result["review_candidates"], [])
        for speaker in result["speakers"]:
            self.assertAlmostEqual(speaker["total_duration_sec"], 60.0, places=6)

    def test_overlap_inside_pipeline_is_not_confirmed_as_speaker(self) -> None:
        # 前半は話者A、後半は話者Bの音が入る区間は、窓の判定を通しても重なりとしてレビューへ回る。
        # 話者Aの区間は通常どおり確定し、重なり区間は単一話者の割り当てに入らない。
        codes = {"clean_a": 0.0, "mixed": 2.0}

        def loader(path: str) -> np.ndarray:
            segment_id = path.split("/")[-1].removesuffix(".wav")
            samples = np.zeros(4 * sa.SAMPLE_RATE, dtype=np.float32)
            if segment_id == "clean_a":
                samples[:] = codes["clean_a"]
            else:
                half = 2 * sa.SAMPLE_RATE
                samples[:half] = 0.0
                samples[half:] = 1.0
            return samples

        def embedder(samples: np.ndarray) -> np.ndarray:
            # 窓の先頭サンプルが0ならA、1ならBの話者として埋め込む。
            return SPEAKER_A if float(samples[0]) == 0.0 else SPEAKER_B

        payload = {
            "stage_version": "test",
            "segments": [
                {"segment_id": sid, "audio_path": f"/x/{sid}.wav", "duration_sec": 4.0}
                for sid in ("clean_a", "mixed")
            ],
        }
        result = sa.analyze_speakers(payload, loader=loader, embedder=embedder)
        assigned = {item["segment_id"] for item in result["assignments"]}
        self.assertEqual(assigned, {"clean_a"})
        reasons = {r["segment_id"]: r["reasons"] for r in result["review_candidates"]}
        self.assertEqual(reasons["mixed"], ["overlap_suspected"])


class DomainAndChangePointTests(unittest.TestCase):
    # domain別閾値と連続窓の話者交代検出(#288)を確認する。

    def test_detect_speaker_change_points_finds_switch(self) -> None:
        win = windows_of([SPEAKER_A, SPEAKER_A, SPEAKER_B, SPEAKER_B], duration=4.0)
        points = sa.detect_speaker_change_points(win, threshold=0.45)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["window_index"], 2)
        self.assertAlmostEqual(float(points[0]["time_sec"]), 2.0, places=4)
        self.assertEqual(
            sa.detect_speaker_change_points(windows_of([SPEAKER_A, SPEAKER_A], 2.0)),
            [],
        )

    def test_domain_profiles_differ_for_expressive_singing(self) -> None:
        # cos距離が 0.34 程度（speech=0.28では別、singing=0.38では同一）の同一歌手ペアを作る
        varied = unit([0.66, 0.7512656, 0.0])
        seg1 = segment("s1", 3.0, [SPEAKER_A, SPEAKER_A])
        seg2 = segment("s2", 3.0, [varied, varied])
        speech_res = sa.analyze_segment_embeddings([seg1, seg2], domain="speech")
        singing_res = sa.analyze_segment_embeddings([seg1, seg2], domain="singing")
        self.assertEqual(speech_res["domain"], "speech")
        self.assertEqual(singing_res["domain"], "singing")
        self.assertEqual(len(speech_res["speakers"]), 2)
        self.assertEqual(len(singing_res["speakers"]), 1)

    def test_domain_mode_records_change_point_reason(self) -> None:
        mixed = segment("seg_mix", 4.0, [SPEAKER_A, SPEAKER_A, SPEAKER_B, SPEAKER_B])
        res = sa.analyze_segment_embeddings([mixed], domain="speech")
        self.assertIn("seg_mix", res["change_points"])
        self.assertEqual(len(res["change_points"]["seg_mix"]), 1)
        reasons = {r["segment_id"]: r["reasons"] for r in res["review_candidates"]}
        self.assertIn("overlap_suspected", reasons["seg_mix"])
        self.assertIn("change_point_suspected", reasons["seg_mix"])

    def test_invalid_domain_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            sa.resolve_domain_thresholds(domain="unknown_domain")


if __name__ == "__main__":
    unittest.main()
