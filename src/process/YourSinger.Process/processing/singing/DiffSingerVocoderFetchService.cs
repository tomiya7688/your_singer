using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [DiffSingerVocoderFetchService: 音響学習に必要なvocoderを、ML workerで固定revisionから取得しSHA-256で検査する]
//   フィールド: [workerClient: 取得を実行するML worker]
//   補足: [vocoderはCC BY-NC-SA 4.0・非商用のため同梱せず、学習開始時だけ取得する。失敗しても別のvocoderで代用しない]
// }
public sealed class DiffSingerVocoderFetchService(MlWorkerClient workerClient)
{
    // {
    //   責務: [FetchAsync: vocoderが無い、または検査に通らなければ取得し直す]
    //   引数: [trainerRoot: 固定版trainerの配置先]
    //   エラー: [通信・検査の失敗は worker 例外として伝わる]
    // }
    public async Task FetchAsync(string trainerRoot, CancellationToken cancellationToken = default) =>
        await workerClient.SendAsync("fetch_vocoder", new { trainer_root = trainerRoot }, cancellationToken);
}
