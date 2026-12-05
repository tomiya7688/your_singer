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
        var (header, reason, _, _) = Read(path);
        return (header, reason);
    }

    // {
    //   "責務": "IsDigitalSilence: 全標本が無音値のWAVか調べる",
    //   "処理": ["1: ヘッダを読む", "2: dataを少しずつ読み、無音値以外があれば打ち切る(8bit PCMの無音は0x80)"],
    //   "引数": ["path: WAVファイル"],
    //   "戻り値": ["silent: 完全な無音なら真、音があれば偽、読めない場合は null"]
    // }
    public static bool? IsDigitalSilence(string path)
    {
        var (header, _, offset, blockAlign) = Read(path);
        if (header is null) return null;
        var quiet = blockAlign == header.Channels ? (byte)0x80 : (byte)0;
        try
        {
            using var stream = File.OpenRead(path);
            stream.Position = offset;
            var buffer = new byte[65536];
            for (var remaining = header.Frames * blockAlign; remaining > 0;)
            {
                var read = stream.Read(buffer, 0, (int)Math.Min(buffer.Length, remaining));
                if (read == 0) return null;
                if (buffer.AsSpan(0, read).IndexOfAnyExcept(quiet) >= 0) return false;
                remaining -= read;
            }

            return true;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    // {
    //   "責務": "Read: WAVの形式とdataの位置を読む",
    //   "処理": ["1: RIFFの各chunkを順に読む"],
    //   "引数": ["path: WAVファイル"],
    //   "戻り値": ["header: 読めた場合の内容", "reason: 読めない場合の理由コード", "offset: dataの開始位置", "blockAlign: 1時刻分のbyte数"]
    // }
    private static (WavHeader? Header, string? Reason, long Offset, int BlockAlign) Read(string path)
    {
        try
        {
            using var reader = new BinaryReader(File.OpenRead(path));
            var stream = reader.BaseStream;
            if (stream.Length < 12 || ReadId(reader) != "RIFF") return (null, "not_wav", 0, 0);
            reader.ReadUInt32();
            if (ReadId(reader) != "WAVE") return (null, "not_wav", 0, 0);
            (int Rate, int Channels, int BlockAlign)? format = null;
            while (stream.Position + 8 <= stream.Length)
            {
                var id = ReadId(reader);
                long size = reader.ReadUInt32();
                var next = stream.Position + size + (size & 1);
                if (id == "data")
                {
                    var (header, reason) = ReadData(format, size, stream.Length - stream.Position);
                    return (header, reason, stream.Position, format?.BlockAlign ?? 0);
                }
                if (id == "fmt ")
                {
                    format = ReadFormat(reader, size);
                    if (format is null) return (null, "unsupported_format", 0, 0);
                }

                stream.Position = next;
            }

            return (null, "no_data", 0, 0);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            return (null, "unreadable", 0, 0);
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
