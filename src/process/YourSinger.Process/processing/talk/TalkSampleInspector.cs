using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace YourSinger.Process.Processing.Talk;

// { 責務: [TalkSampleInspection: 保存された試験音声1件の検査結果] フィールド: [Problem: 不合格の理由コード(合格なら null), Sha256: 内容のhash(ファイルが無ければ null), DurationSec: 秒数] }
public sealed record TalkSampleInspection(string? Problem, string? Sha256, double DurationSec);

// {
//   責務: [TalkSampleInspector: 推論が保存したWAVと重みファイルを、報告を信用せず実ファイルで検査する]
//   処理: [WAVの復号・長さ・ほぼ無音、safetensorsのヘッダとサイズの整合を確認する]
// }
public static class TalkSampleInspector
{
    private const long MaxSampleBytes = 64 * 1024 * 1024;
    private const ulong MaxHeaderBytes = 16 * 1024 * 1024;

    // {
    //   責務: [Inspect: 試験音声がモノラルPCM16として読め、長さと音量が基準内かを調べる]
    //   引数: [path: WAVの絶対パス, minDurationSec: この文に必要な最短の秒数]
    //   戻り値: [inspection: 理由コード missing_audio / decode_failed / too_short / too_long / silent_output、合格なら Problem=null]
    //   エラー: [読み取りの権限や入出力の失敗は decode_failed にする]
    // }
    public static TalkSampleInspection Inspect(string path, double minDurationSec)
    {
        try
        {
            var info = new FileInfo(path);
            if (!info.Exists) return new("missing_audio", null, 0);
            if (info.Length > MaxSampleBytes) return new("too_long", null, 0);
            var bytes = File.ReadAllBytes(path);
            var sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes));
            if (!TryReadPcm16(bytes, out var rate, out var data)) return new("decode_failed", sha256, 0);
            var duration = (double)(data.Length / 2) / rate;
            if (duration < minDurationSec) return new("too_short", sha256, duration);
            if (duration > TalkVerificationPlan.MaxDurationSec) return new("too_long", sha256, duration);
            return new(IsNearSilence(data.Span) ? "silent_output" : null, sha256, duration);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            return new("decode_failed", null, 0);
        }
    }

    // {
    //   責務: [IsSafetensors: 重みファイルがsafetensorsとして整合しているかを、読み込まずに調べる]
    //   処理: [1: 先頭8バイトのヘッダ長を読む 2: JSONヘッダを解析する 3: テンソルのデータ範囲がファイル内に収まることを確認する]
    //   引数: [path: 重みの絶対パス]
    //   戻り値: [valid: テンソルが1件以上あり、範囲が整合していれば true]
    // }
    public static bool IsSafetensors(string path)
    {
        try
        {
            using var stream = File.OpenRead(path);
            using var reader = new BinaryReader(stream);
            if (stream.Length < 10) return false;
            var length = reader.ReadUInt64();
            if (length < 2 || length > MaxHeaderBytes || length > (ulong)(stream.Length - 8)) return false;
            using var header = JsonDocument.Parse(reader.ReadBytes((int)length));
            var available = stream.Length - 8 - (long)length;
            var tensors = 0;
            foreach (var entry in header.RootElement.EnumerateObject().Where(x => x.Name != "__metadata__"))
            {
                var offsets = entry.Value.GetProperty("data_offsets");
                var (start, end) = (offsets[0].GetInt64(), offsets[1].GetInt64());
                if (start < 0 || end <= start || end > available || end - start != DeclaredBytes(entry.Value)) return false;
                tensors++;
            }
            return tensors > 0;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException
            or InvalidOperationException or KeyNotFoundException or IndexOutOfRangeException or FormatException
            or OverflowException)
        {
            return false;
        }
    }

    // {
    //   責務: [DeclaredBytes: テンソルのdtypeとshapeが必要とするバイト数を求める]
    //   引数: [tensor: ヘッダのテンソル記述]
    //   戻り値: [bytes: 必要なバイト数。未知のdtypeや負の次元は -1]
    //   エラー: [積が表せない大きさは OverflowException]
    // }
    private static long DeclaredBytes(JsonElement tensor)
    {
        long bytes = tensor.GetProperty("dtype").GetString() switch
        {
            "F64" or "I64" or "U64" => 8,
            "F32" or "I32" or "U32" => 4,
            "F16" or "BF16" or "I16" or "U16" => 2,
            "I8" or "U8" or "BOOL" => 1,
            _ => -1
        };
        if (bytes < 0) return -1;
        foreach (var dimension in tensor.GetProperty("shape").EnumerateArray())
        {
            var size = dimension.GetInt64();
            if (size < 0) return -1;
            bytes = checked(bytes * size);
        }
        return bytes;
    }

    private static bool IsNearSilence(ReadOnlySpan<byte> data)
    {
        double sum = 0, peak = 0;
        var count = data.Length / 2;
        for (var i = 0; i < count; i++)
        {
            var value = BitConverter.ToInt16(data.Slice(i * 2, 2)) / 32768.0;
            sum += value * value;
            peak = Math.Max(peak, Math.Abs(value));
        }
        return Math.Sqrt(sum / count) < TalkVerificationPlan.MinRms || peak < TalkVerificationPlan.MinPeak;
    }

    // {
    //   責務: [TryReadPcm16: RIFF/WAVEからモノラルPCM16のdata部分を取り出す]
    //   引数: [bytes: ファイル全体, rate: サンプリング周波数(出力), data: 波形の部分(出力)]
    //   戻り値: [ok: 形式が正しく、波形が1サンプル以上ある場合 true]
    // }
    private static bool TryReadPcm16(byte[] bytes, out int rate, out ReadOnlyMemory<byte> data)
    {
        rate = 0;
        data = default;
        if (bytes.Length < 44 || Tag(bytes, 0) != "RIFF" || Tag(bytes, 8) != "WAVE") return false;
        var formatOk = false;
        long offset = 12;
        while (offset + 8 <= bytes.Length)
        {
            var start = (int)offset;
            long size = BitConverter.ToUInt32(bytes, start + 4);
            if (offset + 8 + size > bytes.Length) return false;
            if (Tag(bytes, start) == "fmt " && size >= 16)
            {
                rate = BitConverter.ToInt32(bytes, start + 12);
                formatOk = BitConverter.ToUInt16(bytes, start + 8) == 1 && BitConverter.ToUInt16(bytes, start + 10) == 1
                    && BitConverter.ToUInt16(bytes, start + 22) == 16 && rate >= 8000 && rate <= 192000;
            }
            else if (Tag(bytes, start) == "data")
            {
                data = bytes.AsMemory(start + 8, (int)size);
                return formatOk && size >= 2 && size % 2 == 0;
            }
            offset += 8 + size + (size & 1);
        }
        return false;
    }

    private static string Tag(byte[] bytes, int offset) => Encoding.ASCII.GetString(bytes, offset, 4);
}
