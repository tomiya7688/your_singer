using System.Buffers.Binary;
using System.Text;
using YourSinger.Process.Processing.Audio.Candidates;

namespace YourSinger.Process.Tests;

// { "責務": "CandidateWavFixture: 候補音声の試験に使う無音WAVを作る" }
internal static class CandidateWavFixture
{
    // {
    //   "責務": "Write: 指定した形式の無音WAVを保存し、相対パスを返す",
    //   "処理": ["1: fmtとdataを組み立てる", "2: 欠けを指定した場合は末尾を書かない"],
    //   "引数": ["root: 作業領域", "name: 相対パス", "header: 周波数・チャンネル数・標本数", "bits: 量子化幅", "tag: 形式", "extensible: 拡張形式にするか", "missing: 末尾から欠く長さ"],
    //   "戻り値": ["name: 相対パス"]
    // }
    internal static string Write(
        string root, string name, WavHeader header, int bits, int tag, bool extensible, int missing)
    {
        var block = header.Channels * bits / 8;
        var length = checked((int)header.Frames * block);
        var format = new byte[extensible ? 40 : 16];
        BinaryPrimitives.WriteUInt16LittleEndian(format, (ushort)(extensible ? 0xFFFE : tag));
        BinaryPrimitives.WriteUInt16LittleEndian(format.AsSpan(2), (ushort)header.Channels);
        BinaryPrimitives.WriteInt32LittleEndian(format.AsSpan(4), header.SampleRate);
        BinaryPrimitives.WriteInt32LittleEndian(format.AsSpan(8), header.SampleRate * block);
        BinaryPrimitives.WriteUInt16LittleEndian(format.AsSpan(12), (ushort)block);
        BinaryPrimitives.WriteUInt16LittleEndian(format.AsSpan(14), (ushort)bits);
        if (extensible)
        {
            BinaryPrimitives.WriteUInt16LittleEndian(format.AsSpan(16), 22);
            BinaryPrimitives.WriteUInt16LittleEndian(format.AsSpan(18), (ushort)bits);
            new Guid(tag, 0x0000, 0x0010, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71).ToByteArray().CopyTo(format, 24);
        }

        var path = Path.Combine(root, name);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        using var writer = new BinaryWriter(File.Create(path));
        writer.Write(Encoding.ASCII.GetBytes("RIFF"));
        writer.Write(20 + format.Length + length);
        writer.Write(Encoding.ASCII.GetBytes("WAVEfmt "));
        writer.Write(format.Length);
        writer.Write(format);
        writer.Write(Encoding.ASCII.GetBytes("data"));
        writer.Write(length);
        writer.Write(new byte[length - missing]);
        return name;
    }
}
