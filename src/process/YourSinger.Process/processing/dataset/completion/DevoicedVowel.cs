namespace YourSinger.Process.Processing.Dataset.Completion;

// {
//   責務: [DevoicedVowel: 日本語の無声化母音の表記を、対応する母音にまとめる]
//   フィールド: []
// }
internal static class DevoicedVowel
{
    // {
    //   責務: [Normalize: 音素の数え上げと照合で使う表記を返す]
    //   処理: [1: I と U は i と u にする 2: それ以外はそのまま返す]
    //   引数: [phoneme: 音素]
    //   戻り値: [まとめた後の音素]
    // }
    public static string Normalize(string phoneme) => phoneme switch
    {
        "I" => "i",
        "U" => "u",
        _ => phoneme
    };
}
