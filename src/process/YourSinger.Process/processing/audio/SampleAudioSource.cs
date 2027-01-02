namespace YourSinger.Process.Processing.Audio;

// {
//   責務: [SampleAudioSource: アプリ内で再生できる音声ファイルかを確かめ、再生に使う実パスを返す]
//   処理: [1: パスが空でないか確かめる 2: ファイルが実在するか確かめる 3: アプリ内再生に対応した拡張子か確かめる]
//   補足: [
//     再生そのものは画面側の再生器(NAudio)が行う。ここは音声装置に依存しない判定だけを持つ。
//     対応外の形式は失敗にし、呼び出し側は OS の既定プレイヤーで開く導線を使う。
//   ]
// }
public static class SampleAudioSource
{
    // 画面側の再生器(AudioFileReader)が読める形式だけを対応とする。
    public static readonly IReadOnlyList<string> SupportedExtensions = [".wav", ".mp3", ".aiff", ".aif"];

    // {
    //   責務: [RequirePlayable: 再生に使える音声ファイルの実パスを返す]
    //   引数: [path: 対象の音声ファイルのパス]
    //   戻り値: [fullPath: 絶対パス]
    //   エラー: [空は InvalidOperationException、無いファイルは FileNotFoundException、対応外の拡張子は InvalidOperationException]
    // }
    public static string RequirePlayable(string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw new InvalidOperationException("再生する音声ファイルが選ばれていません。");
        if (!File.Exists(path))
            throw new FileNotFoundException($"再生する音声ファイルが見つかりません: {path}", path);
        var extension = Path.GetExtension(path);
        if (!SupportedExtensions.Contains(extension, StringComparer.OrdinalIgnoreCase))
            throw new InvalidOperationException(
                $"この形式はアプリ内で再生できません({extension})。OSの既定プレイヤーで開いてください: {path}");
        return Path.GetFullPath(path);
    }
}
