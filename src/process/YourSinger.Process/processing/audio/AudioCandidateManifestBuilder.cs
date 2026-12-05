using System.Security.Cryptography;
using System.Text;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Audio;

// {
//   責務: [AudioCandidateManifestBuilder: 前処理の結果(原音・分離・整音の各パス)から音声候補manifestを組み立てる]
//   処理: [1: 原音を親のない候補にする 2: 分離・整音をそれぞれ直前の段の子として登録する 3: 各音声のhashとWAVのサンプルレートを記録する 4: 経路選択の判断を routing として記録する]
//   補足: [候補IDはAudioCandidateManifestService.DeriveCandidateIdで決める。パスは作業フォルダからの相対で保存する]
// }
public static class AudioCandidateManifestBuilder
{
    private const string DecodeMethod = "decode";
    private const string SeparationMethod = "vocal_separation";
    private const string CleaningMethod = "cleaning";
    // 経路選択の判断を記録するタスク名。
    private const string RoutingTask = "routing";

    // {
    //   責務: [Build: 前処理結果から候補manifestを作る]
    //   引数: [sourceId: 元素材ID, workspaceRoot: 作業フォルダ, record: 前処理の結果, stageVersion: 前処理の版(設定hashの代わり)]
    //   戻り値: [manifest: 保存前の候補manifest]
    //   エラー: [原音ファイルが無い・WAVとして読めない場合は例外。黙って既定値を使わない]
    // }
    public static AudioCandidateManifest Build(string sourceId, string workspaceRoot, AudioPreprocessingRecord record, string stageVersion)
    {
        var rawHash = HashOf(workspaceRoot, record.RawAudioPath);
        var rawRate = ReadWavSampleRate(Path.Combine(workspaceRoot, record.RawAudioPath));
        var candidates = new List<AudioCandidate>();

        var rawId = AudioCandidateManifestService.DeriveCandidateId(sourceId, null, DecodeMethod, null, stageVersion);
        candidates.Add(new AudioCandidate
        {
            CandidateId = rawId,
            Method = DecodeMethod,
            AudioPath = record.RawAudioPath,
            AudioSha256 = rawHash,
            SampleRate = rawRate,
        });

        var previousId = rawId;
        var previousHash = rawHash;
        if (!string.IsNullOrEmpty(record.SeparatedAudioPath))
        {
            var sepHash = HashOf(workspaceRoot, record.SeparatedAudioPath);
            var sepId = AudioCandidateManifestService.DeriveCandidateId(sourceId, previousHash, SeparationMethod, stageVersion, stageVersion);
            candidates.Add(Child(sepId, previousId, SeparationMethod, record.SeparatedAudioPath, sepHash, rawRate, workspaceRoot));
            previousId = sepId;
            previousHash = sepHash;
        }

        if (!string.IsNullOrEmpty(record.CleanedAudioPath))
        {
            var cleanHash = HashOf(workspaceRoot, record.CleanedAudioPath);
            var cleanId = AudioCandidateManifestService.DeriveCandidateId(sourceId, previousHash, CleaningMethod, stageVersion, stageVersion);
            candidates.Add(Child(cleanId, previousId, CleaningMethod, record.CleanedAudioPath, cleanHash, rawRate, workspaceRoot));
        }

        return new AudioCandidateManifest
        {
            SourceId = sourceId,
            SourceSha256 = rawHash,
            CanonicalAudio = new AudioCanonicalAudio { Path = record.RawAudioPath, SampleRate = rawRate },
            Candidates = candidates,
            TaskDecisions = new Dictionary<string, AudioTaskDecision>
            {
                [RoutingTask] = RoutingDecision(rawId, record),
            },
        };
    }

    // {
    //   責務: [RoutingDecision: 素材診断と候補計画から、経路選択の判断を作る。分離を試した素材は比較待ち、分離を省いた軽整音は支持、それ以外は不明とする]
    //   引数: [rawId: 原音候補のID, record: 前処理の結果]
    //   戻り値: [decision: 判断。CandidateIdは原音候補、Reasonsは診断種別と計画理由の順]
    //   処理: [1: 分離音声があれば needs_comparison 2: 分離が無く軽整音があれば supported 3: それ以外は unknown 4: 診断種別・計画理由を固定順に並べる]
    // }
    private static AudioTaskDecision RoutingDecision(string rawId, AudioPreprocessingRecord record)
    {
        var decision = !string.IsNullOrEmpty(record.SeparatedAudioPath) ? "needs_comparison"
            : !string.IsNullOrEmpty(record.CleanedAudioPath) ? "supported"
            : "unknown";
        var reasons = new List<string>();
        if (!string.IsNullOrEmpty(record.Diagnosis?.Kind)) reasons.Add("diagnosis:" + record.Diagnosis.Kind);
        if (!string.IsNullOrEmpty(record.CandidatePlan?.Reason)) reasons.Add("plan:" + record.CandidatePlan.Reason);
        return new AudioTaskDecision { CandidateId = rawId, Decision = decision, Reasons = reasons };
    }

    // {
    //   責務: [Child: 親を持つ派生候補を作る。基準音声のサンプルレートへ戻す時間変換を記録する]
    //   引数: [id: 候補ID, parentId: 親ID, method: 方法, path: 音声パス, hash: 音声hash, baseRate: 基準のサンプルレート, workspaceRoot: 作業フォルダ]
    //   戻り値: [candidate: 作った候補]
    //   処理: [候補のサンプルレートを読み、基準÷候補の比を既約分数で時間変換に入れる]
    // }
    private static AudioCandidate Child(
        string id, string parentId, string method, string path, string hash, int baseRate, string workspaceRoot)
    {
        var rate = ReadWavSampleRate(Path.Combine(workspaceRoot, path));
        var divisor = Gcd(baseRate, rate);
        return new AudioCandidate
        {
            CandidateId = id,
            ParentCandidateId = parentId,
            Method = method,
            AudioPath = path,
            AudioSha256 = hash,
            SampleRate = rate,
            TimeTransform = new AudioTimeTransform { ScaleNum = baseRate / divisor, ScaleDen = rate / divisor },
        };
    }

    // {
    //   責務: [Gcd: 最大公約数を求め、比を既約分数にするために使う]
    //   引数: [a: 正の整数, b: 正の整数]
    //   戻り値: [gcd: 最大公約数]
    // }
    private static int Gcd(int a, int b) => b == 0 ? a : Gcd(b, a % b);

    // {
    //   責務: [HashOf: 作業フォルダ内の音声ファイルのSHA-256を返す]
    //   引数: [workspaceRoot: 作業フォルダ, relative: 相対パス]
    //   戻り値: [hash: 16進小文字]
    //   エラー: [ファイルが無い場合は例外]
    // }
    private static string HashOf(string workspaceRoot, string relative)
    {
        using var stream = File.OpenRead(Path.Combine(workspaceRoot, relative));
        return Convert.ToHexStringLower(SHA256.HashData(stream));
    }

    // {
    //   責務: [ReadWavSampleRate: RIFFヘッダのfmtチャンクからサンプルレートを読む]
    //   引数: [path: WAVファイル]
    //   戻り値: [sampleRate: Hzの整数]
    //   エラー: [RIFF/WAVEとして読めない場合はInvalidDataExceptionで失敗する]
    // }
    public static int ReadWavSampleRate(string path)
    {
        using var stream = File.OpenRead(path);
        Span<byte> header = stackalloc byte[12];
        if (stream.Read(header) != 12 || Encoding.ASCII.GetString(header[..4]) != "RIFF" || Encoding.ASCII.GetString(header[8..12]) != "WAVE")
            throw new InvalidDataException($"WAVとして読めません: {path}");
        Span<byte> chunk = stackalloc byte[8];
        while (stream.Read(chunk) == 8)
        {
            var id = Encoding.ASCII.GetString(chunk[..4]);
            var size = BitConverter.ToUInt32(chunk[4..8]);
            if (id == "fmt ")
            {
                Span<byte> fmt = stackalloc byte[8];
                if (stream.Read(fmt) != 8) break;
                return (int)BitConverter.ToUInt32(fmt[4..8]);
            }
            stream.Seek(size + (size & 1), SeekOrigin.Current);
        }
        throw new InvalidDataException($"WAVのfmtチャンクがありません: {path}");
    }
}
