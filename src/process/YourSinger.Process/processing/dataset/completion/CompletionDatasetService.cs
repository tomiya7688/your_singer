using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Dataset.Completion;

// {
//   "責務": {"CompletionDatasetService": "学習データの区間を補完エンジンの入力へ変換し、worker の build_completion_dataset で判定を得る"},
//   "処理": [
//     "話者と内容種別が確定した区間だけを入力にする",
//     "信頼度を校正状態つきの記録へ写す",
//     "worker へ要求し、応答を検証して結果にする"
//   ],
//   "補足": "測定済みの信頼度には校正データIDが記録されていないため、固定の識別子を付ける（既知の未接続事項）。"
// }
public sealed class CompletionDatasetService
{
    // 測定済み信頼度の由来を示す固定の識別子。校正データのIDは未記録のため、この値で区別する。
    public const string PipelineMeasurementId = "pipeline-measured-unrecorded";
    public const string Command = "build_completion_dataset";

    private readonly Func<string, object, CancellationToken, Task<JsonElement>> _send;

    public CompletionDatasetService(Func<string, object, CancellationToken, Task<JsonElement>>? send = null) =>
        _send = send ?? ((command, payload, token) => new MlWorkerClient().SendAsync(command, payload, token));

    // {
    //   "責務": {"BuildRequest": "区間を補完エンジンの入力へ変換し、渡せない区間を理由つきで返す"},
    //   "処理": [
    //     "話者が無い区間と内容が曖昧な区間を除く",
    //     "残りを区間ID昇順に並べ、信頼度と音素と音高を写す"
    //   ],
    //   "引数": {"dataset": "学習データ", "enabled": "補完のON/OFF"},
    //   "戻り値": {"payload": "worker へ送る要求データ", "skipped": "渡さなかった区間と理由"},
    //   "副作用": ["なし"]
    // }
    public static (object Payload, List<CompletionSkippedSegment> Skipped) BuildRequest(
        UniversalVoiceDatasetRecord dataset, bool enabled)
    {
        var skipped = new List<CompletionSkippedSegment>();
        var segments = new List<object>();
        foreach (var segment in dataset.Segments.OrderBy(x => x.SegmentId, StringComparer.Ordinal))
        {
            if (string.IsNullOrWhiteSpace(segment.SpeakerId))
            {
                skipped.Add(new CompletionSkippedSegment(segment.SegmentId, "speaker_unassigned"));
                continue;
            }
            var domain = DomainOf(segment.ContentType);
            if (domain is null)
            {
                skipped.Add(new CompletionSkippedSegment(segment.SegmentId, "content_ambiguous"));
                continue;
            }
            segments.Add(ToEngineSegment(segment, domain));
        }
        var payload = new
        {
            segments,
            enabled,
            core_phonemes = JapaneseCoverageCatalog.CorePhonemes.Order(StringComparer.Ordinal).ToArray()
        };
        return (payload, skipped);
    }

    // {
    //   "責務": {"RunAsync": "学習データを補完エンジンで判定し、検証済みの結果を返す"},
    //   "処理": ["要求を作る", "worker へ送る", "応答を検証して結果にする"],
    //   "引数": {"dataset": "学習データ", "enabled": "補完のON/OFF", "cancellationToken": "中断"},
    //   "戻り値": {"result": "検証済みの判定結果"},
    //   "エラー": {"InvalidDataException": "応答が不正な場合", "InvalidOperationException": "worker が失敗した場合"},
    //   "副作用": ["worker を1回呼び出す"]
    // }
    public async Task<CompletionDatasetResult> RunAsync(
        UniversalVoiceDatasetRecord dataset, bool enabled, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var (payload, skipped) = BuildRequest(dataset, enabled);
        var response = await _send(Command, payload, cancellationToken);
        return CompletionDatasetResultReader.Read(response, skipped);
    }

    // {
    //   "責務": {"DomainOf": "内容種別を補完エンジンの領域名へ写す"},
    //   "引数": {"type": "内容種別"},
    //   "戻り値": {"domain": "talk または singing。曖昧な場合は null"}
    // }
    internal static string? DomainOf(SegmentContentType type) => type switch
    {
        SegmentContentType.Speech => "talk",
        SegmentContentType.Singing => "singing",
        _ => null
    };

    // {
    //   "責務": {"ToEngineSegment": "区間1件を補完エンジンの入力dictへ写す"},
    //   "処理": [
    //     "信頼度を校正状態つきの記録へ写す",
    //     "音素の信頼度は未校正として渡す",
    //     "音高と長さを写す（0以下は欠損扱い）"
    //   ],
    //   "引数": {"segment": "学習データの区間", "domain": "talk または singing"},
    //   "戻り値": {"input": "補完エンジンの入力"}
    // }
    internal static object ToEngineSegment(UniversalVoiceSegment segment, string domain)
    {
        var duration = segment.Phonemes.Count == 0
            ? (double?)null
            : segment.Phonemes.Max(x => x.EndSec) - segment.Phonemes.Min(x => x.StartSec);
        return new
        {
            segment_id = segment.SegmentId,
            speaker_id = segment.SpeakerId,
            domain,
            source_id = segment.SourceId,
            exclusion_reason = (string?)null,
            asr_confidence = ToConfidenceRecord(segment.AsrConfidence, segment.AsrConfidenceStatus, "asr_confidence", domain),
            alignment_confidence = ToConfidenceRecord(segment.AlignmentConfidence, segment.AlignmentConfidenceStatus, "alignment_confidence", domain),
            phonemes = segment.Phonemes.Select(x => new
            {
                phoneme = x.Phoneme,
                confidence = new { raw_score = x.Confidence, score_kind = "phoneme_confidence", calibration_status = "uncalibrated" }
            }).ToArray(),
            f0_median_hz = segment.MeanF0Hz > 0 ? segment.MeanF0Hz : (double?)null,
            duration_s = duration is > 0 ? duration : null,
            condition = (string?)null,
            speaker_embedding = segment.SpeakerEmbedding.Count > 0 ? segment.SpeakerEmbedding.ToArray() : null
        };
    }

    // {
    //   "責務": {"ToConfidenceRecord": "信頼度1件を校正状態つきの記録へ写す。未計測は記録を作らない"},
    //   "処理": [
    //     "measured は校正データIDを固定値として付ける",
    //     "uncalibrated と invalid は値を確率として扱わない形で渡す",
    //     "unavailable と legacy_unknown は記録を作らない（未計測扱い）"
    //   ],
    //   "引数": {"value": "信頼度", "status": "校正状態", "scoreKind": "スコアの種類", "domain": "領域"},
    //   "戻り値": {"record": "記録。無ければ null"}
    // }
    internal static object? ToConfidenceRecord(double value, string status, string scoreKind, string domain) => status switch
    {
        ConfidenceStatus.Measured => new
        {
            raw_score = value,
            score_kind = scoreKind,
            calibration_status = "measured",
            calibration_dataset_id = PipelineMeasurementId,
            calibration_domain = domain
        },
        ConfidenceStatus.Uncalibrated => new { raw_score = value, score_kind = scoreKind, calibration_status = "uncalibrated" },
        ConfidenceStatus.Invalid => new { raw_score = (double?)null, score_kind = scoreKind, calibration_status = "invalid" },
        _ => null
    };
}
