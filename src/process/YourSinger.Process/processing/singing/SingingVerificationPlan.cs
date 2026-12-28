namespace YourSinger.Process.Processing.Singing;

// { 責務: [SingingTestNote: 歌唱検証フレーズ内の音符1件] フィールド: [Lyric: 歌詞, Midi: MIDIノート番号, DurationSec: 長さ(秒)] }
public sealed record SingingTestNote(string Lyric, int Midi, double DurationSec);

// { 責務: [SingingTestPhrase: 歌唱実レンダリング検証の固定フレーズ1件] フィールド: [Id: 識別子, Lyrics: 歌詞連結, Notes: 音符列, MinDurationSec: 最小秒数] }
public sealed record SingingTestPhrase(string Id, string Lyrics, IReadOnlyList<SingingTestNote> Notes, double MinDurationSec);

// {
//   責務: [SingingVerificationPlan: 歌唱推論検証の固定フレーズと判定基準を版つきで持つ]
//   フィールド: [RunnerVersion: 判定基準の版, PhraseSetVersion: 試験フレーズの版, MinMidiNote/MaxMidiNote: 許容MIDI範囲, Phrases: 固定試験フレーズ]
//   補足: [未学習歌詞の確認に IsSeen を使い、基準やフレーズを変える場合は版も上げる]
// }
public static class SingingVerificationPlan
{
    public const string RunnerVersion = "singing-inference-check-1";
    public const string PhraseSetVersion = "singing-verify-phrases-1";
    public const int MinMidiNote = 21;
    public const int MaxMidiNote = 108;

    public static IReadOnlyList<SingingTestPhrase> Phrases { get; } =
    [
        Phrase("scale_c4", [new("ら", 60, 0.4), new("ら", 62, 0.4), new("ら", 64, 0.4), new("ら", 65, 0.4)]),
        Phrase("arpeggio_a4", [new("あ", 69, 0.4), new("い", 73, 0.4), new("う", 76, 0.4), new("え", 81, 0.5)])
    ];

    // {
    //   責務: [IsSeen: 試験フレーズの歌詞が学習に使った歌詞に含まれるか判定する]
    //   引数: [lyrics: 試験歌詞, trainingLyrics: 学習歌詞一覧]
    //   戻り値: [seen: 含まれるなら true]
    // }
    public static bool IsSeen(string lyrics, IEnumerable<string> trainingLyrics)
    {
        var target = Normalize(lyrics);
        return trainingLyrics.Select(Normalize).Any(x => x == target || (target.Length >= 4 && x.Contains(target, StringComparison.Ordinal)));
    }

    // {
    //   責務: [ValidatePhrase: フレーズの音符範囲と長さが妥当か検査する]
    //   引数: [phrase: 検査対象フレーズ]
    //   戻り値: [reason: 不正なら理由コード、妥当なら null]
    // }
    public static string? ValidatePhrase(SingingTestPhrase phrase)
    {
        if (string.IsNullOrWhiteSpace(phrase.Id) || string.IsNullOrWhiteSpace(phrase.Lyrics) || phrase.Notes.Count == 0)
            return "invalid_phrase";
        foreach (var note in phrase.Notes)
        {
            if (string.IsNullOrWhiteSpace(note.Lyric) || note.Midi < MinMidiNote || note.Midi > MaxMidiNote || note.DurationSec <= 0)
                return "note_out_of_range";
        }
        return null;
    }

    private static SingingTestPhrase Phrase(string id, IReadOnlyList<SingingTestNote> notes)
    {
        var lyrics = string.Concat(notes.Select(x => x.Lyric));
        var total = notes.Sum(x => x.DurationSec);
        return new(id, lyrics, notes, Math.Max(0.3, total * 0.5));
    }

    private static string Normalize(string text) => new(text.Where(char.IsLetterOrDigit).ToArray());
}
