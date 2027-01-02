using NAudio;
using NAudio.Wave;
using YourSinger.Process.Processing.Audio;

namespace YourSinger.App;

// {
//   責務: [SamplePlayer: アプリ内で音声ファイルを1つずつ再生し、停止・破棄できるようにする]
//   処理: [1: 再生前に SampleAudioSource で再生可能なファイルか確かめる 2: 前の再生を止めてから NAudio で再生する]
//   補足: [
//     再生は1つだけ(新しい再生を始めると前の再生は止まる)。
//     音声装置が無い環境では Play が例外になるため、呼び出し側で状態欄に理由を出す。
//   ]
// }
internal sealed class SamplePlayer : IDisposable
{
    private WaveOutEvent? _output;
    private AudioFileReader? _reader;

    internal string? PlayingPath { get; private set; }

    internal bool IsPlaying => _output?.PlaybackState == PlaybackState.Playing;

    // {
    //   責務: [Play: 指定の音声ファイルをアプリ内で再生する]
    //   引数: [path: 再生するファイルのパス]
    //   エラー: [SampleAudioSource の判定失敗、または音声装置の初期化失敗]
    //   副作用: [実行中の再生があれば止めてから、新しい再生を始める]
    // }
    internal void Play(string? path)
    {
        var file = SampleAudioSource.RequirePlayable(path);
        Stop();
        var reader = new AudioFileReader(file);
        var output = new WaveOutEvent();
        try
        {
            output.Init(reader);
            output.Play();
        }
        catch
        {
            output.Dispose();
            reader.Dispose();
            throw;
        }
        _reader = reader;
        _output = output;
        PlayingPath = file;
    }

    // {
    //   責務: [Stop: 実行中の再生を止め、使った資源を片付ける]
    //   副作用: [再生中のファイルと出力を手放す。何も再生していない時は何もしない]
    // }
    internal void Stop()
    {
        var output = _output;
        var reader = _reader;
        _output = null;
        _reader = null;
        PlayingPath = null;
        if (output is not null)
        {
            try
            {
                output.Stop();
            }
            catch (Exception exception) when (exception is MmException or InvalidOperationException)
            {
                // 既に止まっている・装置が外れた場合でも、後片付けは続ける。
            }
            output.Dispose();
        }
        reader?.Dispose();
    }

    public void Dispose() => Stop();
}
