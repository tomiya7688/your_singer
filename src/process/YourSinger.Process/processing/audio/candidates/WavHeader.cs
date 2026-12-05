namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "WavHeader: 候補検証に使うWAVの形式と標本数を保持する",
//   "フィールド": ["SampleRate: 標本化周波数", "Channels: チャンネル数", "Frames: 1チャンネルあたりの標本数"]
// }
public sealed record WavHeader(int SampleRate, int Channels, long Frames)
{
    private const ushort Pcm = 1;
    private const ushort Float = 3;
    private const ushort Extensible = 0xFFFE;

    // 拡張形式のsubformatは、先頭2バイトが形式番号で残りがこの固定値になる。
    private static readonly byte[] SubFormatSuffix =
        [0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71];

    // {
    //   "責務": "TryRead: WAVヘッダを読み、切り詰めや未対応形式を理由つきで拒否する",
    //   "処理": ["1: RIFFの各chunkを順に読む", "2: dataの宣言長が実体より長ければ拒否する"],
    //   "引数": ["path: WAVファイル"],
    //   "戻り値": ["header: 読めた場合の内容", "reason: 読めない場合の理由コード"]
    // }
    public static (WavHeader? Header, string? Reason) TryRead(string path)
    {
        try
        {
            using var reader = new BinaryReader(File.OpenRead(path));
            var stream = reader.BaseStream;
            if (stream.Length < 12 || ReadId(reader) != "RIFF") return (null, "not_wav");
            reader.ReadUInt32();
            if (ReadId(reader) != "WAVE") return (null, "not_wav");
            (int Rate, int Channels, int BlockAlign)? format = null;
            while (stream.Position + 8 <= stream.Length)
            {
                var id = ReadId(reader);
                long size = reader.ReadUInt32();
                var next = stream.Position + size + (size & 1);
                if (id == "data") return ReadData(format, size, stream.Length - stream.Position);
                if (id == "fmt ")
                {
                    format = ReadFormat(reader, size);
                    if (format is null) return (null, "unsupported_format");
                }

                stream.Position = next;
            }

            return (null, "no_data");
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            return (null, "unreadable");
        }
    }

    private static string ReadId(BinaryReader reader) => System.Text.Encoding.ASCII.GetString(reader.ReadBytes(4));

    // {
    //   "責務": "ReadData: dataの長さがfmtと実体に合うか確認して標本数を求める",
    //   "処理": ["1: 欠け・空・端数の順に拒否する"],
    //   "引数": ["format: 読み取った形式", "size: 宣言長", "available: 残りの実体長"],
    //   "戻り値": ["header: 合えば内容", "reason: 合わない理由コード"]
    // }
    private static (WavHeader?, string?) ReadData((int Rate, int Channels, int BlockAlign)? format, long size, long available)
    {
        if (format is not { } value) return (null, "no_format");
        if (size > available) return (null, "truncated");
        if (size == 0) return (null, "empty");
        if (size % value.BlockAlign != 0) return (null, "partial_frame");
        return (new WavHeader(value.Rate, value.Channels, size / value.BlockAlign), null);
    }

    // {
    //   "責務": "ReadFormat: PCM・浮動小数・拡張形式のfmtを読む",
    //   "処理": ["1: 拡張形式はsubformatのGUID全体を確認して実形式を判定する", "2: 矛盾する値と32・64bit以外の浮動小数は拒否する"],
    //   "引数": ["reader: fmtの先頭にある読取位置", "size: chunkの長さ"],
    //   "戻り値": ["format: 標本化周波数・チャンネル数・block長。未対応は null"]
    // }
    private static (int Rate, int Channels, int BlockAlign)? ReadFormat(BinaryReader reader, long size)
    {
        if (size < 16) return null;
        var tag = reader.ReadUInt16();
        int channels = reader.ReadUInt16();
        var rate = reader.ReadInt32();
        reader.ReadUInt32();
        int blockAlign = reader.ReadUInt16();
        int bits = reader.ReadUInt16();
        if (tag == Extensible)
        {
            if (size < 40) return null;
            reader.ReadBytes(8);
            tag = reader.ReadUInt16();
            if (!reader.ReadBytes(SubFormatSuffix.Length).AsSpan().SequenceEqual(SubFormatSuffix)) return null;
        }

        var supported = tag == Pcm || (tag == Float && bits is 32 or 64);
        var consistent = channels > 0 && rate > 0 && bits % 8 == 0 && blockAlign > 0 && blockAlign == channels * bits / 8;
        return supported && consistent ? (rate, channels, blockAlign) : null;
    }
}
