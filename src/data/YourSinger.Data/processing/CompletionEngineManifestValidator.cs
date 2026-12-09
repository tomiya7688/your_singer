using System.Text.RegularExpressions;
using YourSinger.Data.Models;

namespace YourSinger.Data.Processing;

// 補完・補正エンジンの結果を検証する。違反は日本語の原因付き InvalidDataException で返す。
public static partial class CompletionEngineManifestValidator
{
    // 区間の状態の語彙（worker の STATES と同じ）。
    public static readonly string[] States = ["observed", "weak_observed", "estimated", "corrected", "rejected"];
    // 適用状況の語彙（worker の APPLICATION_STATUSES と同じ）。
    public static readonly string[] ApplicationStatuses = ["unknown", "not_required", "applied", "deferred"];

    // {
    //   責務: [Validate: 補完・補正の結果が契約の語彙・範囲・ON/OFFの規則を満たすか検証する]
    //   処理: [
    //     1: 指紋の形式と語彙（状態・適用状況）を確認する
    //     2: 重みが有限で0〜1、除外は重み0、使える区間は重み正であることを確認する
    //     3: 学習候補が使える区間と一致することを確認する
    //     4: OFFの結果に推定・補正が無いことを確認する
    //   ]
    //   引数: [manifest: 読み込んだ結果]
    //   戻り値: [なし。違反時は InvalidDataException]
    // }
    public static void Validate(CompletionEngineManifest? manifest)
    {
        if (manifest is null) throw Invalid("補完・補正の結果がありません。");
        if (string.IsNullOrWhiteSpace(manifest.EngineVersion)) throw Invalid("engine_version がありません。");
        RequireDigest(manifest.InputFingerprint, "input_fingerprint");
        RequireDigest(manifest.DatasetFingerprint, "dataset_fingerprint");

        foreach (var segment in manifest.Segments)
        {
            RequireOneOf(segment.State, States, $"{segment.SegmentId} の state");
            RequireOneOf(segment.ApplicationStatus, ApplicationStatuses, $"{segment.SegmentId} の application_status");
            if (!double.IsFinite(segment.WeightFactor) || segment.WeightFactor < 0 || segment.WeightFactor > 1)
                throw Invalid($"{segment.SegmentId} の weight_factor は0以上1以下の有限値である必要があります。");
            if (segment.State == "rejected")
            {
                if (segment.Usable || segment.WeightFactor != 0)
                    throw Invalid($"{segment.SegmentId} は除外されているため、使用不可で重み0である必要があります。");
                if (string.IsNullOrWhiteSpace(segment.ExclusionReason))
                    throw Invalid($"{segment.SegmentId} の除外理由がありません。");
            }
            else
            {
                if (!segment.Usable || segment.WeightFactor <= 0)
                    throw Invalid($"{segment.SegmentId} は使用可能で、重みは正である必要があります。");
            }
            foreach (var record in segment.Records) RequireRecord(record);
        }

        var usable = manifest.Segments.Where(x => x.Usable).Select(x => x.SegmentId).ToHashSet(StringComparer.Ordinal);
        var items = manifest.TrainingItems.Select(x => x.SegmentId).ToList();
        if (items.Count != usable.Count || items.Any(x => !usable.Contains(x)))
            throw Invalid("training_items が使用可能な区間と一致しません。");

        foreach (var estimate in manifest.Estimates) RequireRecord(estimate);

        if (!manifest.Enabled)
        {
            // OFFは観測を優先するため、推定や補正を含んではならない。
            if (manifest.Estimates.Count > 0)
                throw Invalid("OFFの結果に推定記録があります。");
            if (manifest.Segments.Any(x => x.State is "corrected" or "estimated"))
                throw Invalid("OFFの結果に補正・推定された区間があります。");
        }
    }

    // {
    //   責務: [RequireRecord: 1件の記録の語彙と値の範囲を確認する]
    //   引数: [record: 記録]
    //   エラー: [語彙違い・非有限の値・重みの範囲外で InvalidDataException]
    // }
    private static void RequireRecord(CompletionRecordEntry record)
    {
        RequireOneOf(record.State, States, "記録の state");
        RequireOneOf(record.ApplicationStatus, ApplicationStatuses, "記録の application_status");
        if (string.IsNullOrWhiteSpace(record.Method)) throw Invalid("記録の method がありません。");
        if (string.IsNullOrWhiteSpace(record.Reason)) throw Invalid("記録の reason がありません。");
        if (record.WeightFactor is { } weight && (!double.IsFinite(weight) || weight < 0 || weight > 1))
            throw Invalid("記録の weight_factor は0以上1以下の有限値である必要があります。");
        if (record.Confidence is { } score && score.CalibrationStatus != "uncalibrated")
            throw Invalid("エンジンが出す信頼度は未校正（uncalibrated）として扱う必要があります。");
    }

    // {
    //   責務: [RequireOneOf: 値が語彙に含まれることを確認する]
    //   引数: [value: 確認する値, allowed: 語彙, label: 項目名]
    //   エラー: [語彙に無ければ InvalidDataException]
    // }
    private static void RequireOneOf(string value, string[] allowed, string label)
    {
        if (!allowed.Contains(value, StringComparer.Ordinal))
            throw Invalid($"{label} '{value}' は不正です(許可: {string.Join(", ", allowed)})。");
    }

    // {
    //   責務: [RequireDigest: 指紋が64桁の小文字16進数であることを確認する]
    //   引数: [value: 指紋, label: 項目名]
    //   エラー: [形式違いで InvalidDataException]
    // }
    private static void RequireDigest(string value, string label)
    {
        if (!DigestPattern().IsMatch(value)) throw Invalid($"{label} は64桁の16進SHA-256である必要があります。");
    }

    // {
    //   責務: [DigestPattern: 16進SHA-256の形式を表す正規表現を返す]
    // }
    [GeneratedRegex("^[0-9a-f]{64}$")]
    private static partial Regex DigestPattern();

    // {
    //   責務: [Invalid: 原因付きの InvalidDataException を作る]
    //   引数: [cause: 日本語の原因]
    //   戻り値: [例外]
    // }
    private static InvalidDataException Invalid(string cause) => new(cause);
}
