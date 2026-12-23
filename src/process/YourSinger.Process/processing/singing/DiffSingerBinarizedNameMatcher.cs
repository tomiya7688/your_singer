using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [DiffSingerBinarizedNameMatcher: 公式binarizationが記録した学習item名を、区間・入力位置・元音声hash・重みと突き合わせる]
//   補足: [名前は音響入力(Python diffsinger_acoustic_input.py)と同じ規則 "segment_" + SHA-256(segment_id) で作る。正本: docs/design/v1-training/training-modes-and-backends.md]
// }
public static class DiffSingerBinarizedNameMatcher
{
    public const string NamesFileName = "train.names.json";
    private const string ClipNamePrefix = "segment_";

    // {
    //   責務: [ClipNameOf: 区間IDから、音響入力と公式binarizationで使うclip名を作る]
    //   引数: [segmentId: 区間ID]
    //   戻り値: [clip名("segment_" + 区間IDのUTF-8 SHA-256の小文字16進)]
    // }
    public static string ClipNameOf(string segmentId) =>
        ClipNamePrefix + Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(segmentId)));

    // {
    //   責務: [ReadTrainNamesAsync: 公式binarizationが書いた学習item名の記録(train.names.json)を読む]
    //   処理: [
    //     1: ファイルの存在を確認する
    //     2: names配列の各要素が空でない文字列であることを確認する
    //   ]
    //   引数: [path: 学習item名の記録の絶対パス, cancellationToken: 中断通知]
    //   戻り値: [学習itemの名前(item番号順)]
    //   エラー: [記録が無い・形式が不正・空の名前があるとき InvalidDataException]
    // }
    public static async Task<IReadOnlyList<string>> ReadTrainNamesAsync(string path, CancellationToken cancellationToken)
    {
        if (!File.Exists(path))
            throw new InvalidDataException("学習item名の記録(train.names.json)がありません。重みとitemを結び付けられないため続行しません。");
        await using var stream = File.OpenRead(path);
        using var document = await JsonDocument.ParseAsync(stream, cancellationToken: cancellationToken);
        if (!document.RootElement.TryGetProperty("names", out var names) || names.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("学習item名の記録の形式が不正です。");
        var result = new List<string>();
        foreach (var element in names.EnumerateArray())
        {
            var name = element.ValueKind == JsonValueKind.String ? element.GetString() : null;
            if (string.IsNullOrEmpty(name))
                throw new InvalidDataException("学習item名が空、または文字列ではありません。");
            result.Add(name);
        }
        return result;
    }

    // {
    //   責務: [VerifyTrainNames: 公式binarizationの学習item名が、保存済みdatasetと区間Weight manifestの同じ区間を指すことを確認する]
    //   処理: [
    //     1: 入力itemのclip名が重複しないことを確認する
    //     2: 学習item名が空でなく、重複せず、入力に存在することを確認する
    //     3: 各学習itemについて、同じ区間の重みがあり、入力位置と元音声hashが一致することを確認する
    //   ]
    //   引数: [trainNames: 公式が学習に使った項目名(検証用を除く), record: 保存済みdataset, manifest: 保存済みの区間Weight manifest]
    //   エラー: [名前の欠落・重複・未知、重みの欠落、位置・元音声hashの不一致で InvalidDataException]
    //   補足: [検証用(test_prefixes)の選び方はPython側の記録数で確認する。ここでは名前の対応だけを確認する]
    // }
    public static void VerifyTrainNames(IReadOnlyList<string> trainNames, DiffSingerDatasetRecord record, TrainingWeightManifest manifest)
    {
        if (trainNames.Count == 0)
            throw new InvalidDataException("学習item名の記録が空です。");
        var itemByName = new Dictionary<string, DiffSingerTrainingItem>(StringComparer.Ordinal);
        foreach (var item in record.Items)
        {
            var name = ClipNameOf(item.SegmentId);
            if (!itemByName.TryAdd(name, item))
                throw new InvalidDataException($"入力itemのclip名が重複しています: {item.SegmentId}");
        }
        var weightBySegment = manifest.Items.ToDictionary(x => x.SegmentId, StringComparer.Ordinal);
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var name in trainNames)
        {
            if (string.IsNullOrEmpty(name) || !seen.Add(name))
                throw new InvalidDataException($"学習item名が空または重複しています: {name}");
            if (!itemByName.TryGetValue(name, out var item))
                throw new InvalidDataException($"公式binarizationの学習item {name} が入力に存在しません。");
            if (!weightBySegment.TryGetValue(item.SegmentId, out var weight))
                throw new InvalidDataException($"学習item {item.SegmentId} に対応する重みがありません(等重みで続行しません)。");
            if (weight.DatasetIndex != item.Index)
                throw new InvalidDataException($"学習item {item.SegmentId} の入力位置が重みと一致しません。");
            if (!string.Equals(weight.SourceAudioSha256, item.SourceAudioSha256, StringComparison.Ordinal))
                throw new InvalidDataException($"学習item {item.SegmentId} の元音声hashが重みと一致しません。");
        }
    }

    // {
    //   責務: [VerifyBinarizedAsync: 保存済みの歌唱job・dataset・重みmanifest・公式の学習item名を読み直して突き合わせる]
    //   処理: [
    //     1: dataset.jsonを読み、重みmanifestのhashを照合して読み込む
    //     2: job領域のbinary/train.names.jsonを読む
    //     3: VerifyTrainNamesで区間・位置・元音声hash・重みの対応を確認する
    //   ]
    //   引数: [workspace: 作業領域, job: binarizationを実行した歌唱job, cancellationToken: 中断通知]
    //   エラー: [dataset・manifest・名前記録の欠落、hash不一致、対応の不一致で InvalidDataException]
    // }
    public static async Task VerifyBinarizedAsync(ProjectWorkspace workspace, TrainingJobRecord job, CancellationToken cancellationToken)
    {
        var jobDirectory = Path.Combine(workspace.RootPath, "training", "diffsinger", TrainingInputDirectory.RequireComponent(job.JobId));
        var datasetPath = Path.Combine(jobDirectory, "dataset.json");
        if (!File.Exists(datasetPath))
            throw new InvalidDataException("音響学習入力のdataset.jsonがありません。");
        await using var stream = File.OpenRead(datasetPath);
        var record = await JsonSerializer.DeserializeAsync<DiffSingerDatasetRecord>(stream,
            new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }, cancellationToken)
            ?? throw new InvalidDataException("dataset.jsonが空です。");
        if (record.WeightManifestFile != TrainingWeightManifest.FileName || record.WeightManifestSha256 is null)
            throw new InvalidDataException("歌唱学習入力に重みmanifestの記録がありません(等重みで続行しません)。");
        var manifest = await TrainingWeightManifestService.VerifyAsync(
            Path.Combine(jobDirectory, TrainingWeightManifest.FileName), record.WeightManifestSha256,
            record.Items.Select(x => Path.GetFileName(x.AudioPath)).ToArray(), cancellationToken);
        var names = await ReadTrainNamesAsync(Path.Combine(jobDirectory, "binary", NamesFileName), cancellationToken);
        VerifyTrainNames(names, record, manifest);
    }
}
