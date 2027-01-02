using YourSinger.Process.Processing.Audio;

namespace YourSinger.Process.Tests;

// アプリ内再生に使える音声ファイルかの判定を確認する。音声装置は使わない。
public sealed class SampleAudioSourceTests : IDisposable
{
    private readonly string _root = Path.Combine(
        Path.GetTempPath(), "your-singer-playback-test", Guid.NewGuid().ToString("N"));

    public SampleAudioSourceTests() => Directory.CreateDirectory(_root);

    public void Dispose()
    {
        if (Directory.Exists(_root))
            Directory.Delete(_root, recursive: true);
    }

    // {
    //   責務: [Wav_file_returns_full_path: 対応形式の実在ファイルは絶対パスで返す]
    // }
    [Fact]
    public void Wav_file_returns_full_path()
    {
        var path = Path.Combine(_root, "sample.wav");
        File.WriteAllBytes(path, [0]);

        Assert.Equal(Path.GetFullPath(path), SampleAudioSource.RequirePlayable(path));
    }

    // {
    //   責務: [Unsupported_extension_is_rejected: アプリ内再生に対応しない拡張子は理由つきで失敗する]
    // }
    [Fact]
    public void Unsupported_extension_is_rejected()
    {
        var path = Path.Combine(_root, "sample.flac");
        File.WriteAllBytes(path, [0]);

        var error = Assert.Throws<InvalidOperationException>(() => SampleAudioSource.RequirePlayable(path));
        Assert.Contains("既定プレイヤー", error.Message);
    }

    // {
    //   責務: [Missing_file_is_rejected: ファイルが無い場合は FileNotFoundException にする]
    // }
    [Fact]
    public void Missing_file_is_rejected()
    {
        var path = Path.Combine(_root, "missing.wav");

        Assert.Throws<FileNotFoundException>(() => SampleAudioSource.RequirePlayable(path));
    }

    // {
    //   責務: [Empty_path_is_rejected: パスが空の場合は失敗する]
    // }
    [Fact]
    public void Empty_path_is_rejected()
    {
        Assert.Throws<InvalidOperationException>(() => SampleAudioSource.RequirePlayable(" "));
        Assert.Throws<InvalidOperationException>(() => SampleAudioSource.RequirePlayable(null));
    }
}
