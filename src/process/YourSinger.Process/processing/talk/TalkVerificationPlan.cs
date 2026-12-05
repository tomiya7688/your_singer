namespace YourSinger.Process.Processing.Talk;

// { 責務: [TalkTestSentence: 読み上げ検証の文1件] フィールド: [Id: 識別子(保存名にも使う), Text: 文, MinDurationSec: 合格に必要な最短の秒数] }
public sealed record TalkTestSentence(string Id, string Text, double MinDurationSec);

// {
//   責務: [TalkVerificationPlan: 読み上げ検証の固定の試験文と判定基準を版つきで持つ]
//   フィールド: [RunnerVersion: 判定基準の版, SentenceSetVersion: 試験文の版, MaxDurationSec: 最長の秒数, MinRms/MinPeak: ほぼ無音とみなす下限, Sentences: 固定の試験文]
//   補足: [基準や文を変える場合は版も変える。閾値は壊れた出力を除くためのもので、品質の合格を意味しない]
// }
public static class TalkVerificationPlan
{
    public const string RunnerVersion = "talk-inference-check-1";
    public const string SentenceSetVersion = "talk-verify-sentences-1";
    public const double MaxDurationSec = 60;
    // -50 dBFS。これより小さい実効値は、ほぼ無音とみなす。
    public const double MinRms = 0.00316;
    public const double MinPeak = 0.01;
    private const double ShortMinSec = 0.2;
    private const double FloorMinSec = 0.3;
    // 1文字あたりの下限。通常の読み上げ(1拍およそ0.13秒)よりかなり緩く、途中で切れた出力だけを除く。
    private const double MinSecPerLetter = 0.04;

    public static IReadOnlyList<TalkTestSentence> Sentences { get; } =
    [
        new("short", "はい。", ShortMinSec),
        Sentence("long", "今朝は少し早く起きて、近くの公園をゆっくり散歩してから仕事に向かいました。"),
        Sentence("punctuation", "えっ、本当に？それは、すごいですね！"),
        Sentence("voiced", "ぎんいろの自転車で、図書館まで雑誌を返しに行きます。"),
        Sentence("contracted", "旅行の準備で、牛乳と茶碗を百貨店で注文しました。"),
        Sentence("rare", "ファンはティーカップを片手に、ヴァイオリンの演奏を聴きました。")
    ];

    // {
    //   責務: [IsSeen: 試験文が学習の書き起こしに含まれているかを調べる]
    //   処理: [記号と空白を除いて比べ、完全一致、または8文字以上の試験文が書き起こしに含まれる場合に既出とする]
    //   引数: [text: 試験文, transcripts: 学習に使った書き起こし]
    //   戻り値: [seen: 学習で使われていれば true]
    // }
    public static bool IsSeen(string text, IEnumerable<string> transcripts)
    {
        var target = Letters(text);
        return transcripts.Select(Letters).Any(x => x == target || (target.Length >= 8 && x.Contains(target, StringComparison.Ordinal)));
    }

    private static TalkTestSentence Sentence(string id, string text) =>
        new(id, text, Math.Max(FloorMinSec, Letters(text).Length * MinSecPerLetter));

    private static string Letters(string text) => new(text.Where(char.IsLetterOrDigit).ToArray());
}
