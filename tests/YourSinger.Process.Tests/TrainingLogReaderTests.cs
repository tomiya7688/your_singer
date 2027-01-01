using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 学習ログの候補パスと末尾読み取りを確認する。実在の素材や学習は使わない。
public sealed class TrainingLogReaderTests : IDisposable
{
    private readonly string _root = Path.Combine(
        Path.GetTempPath(), "your-singer-log-test", Guid.NewGuid().ToString("N"));

    public TrainingLogReaderTests() => Directory.CreateDirectory(_root);

    public void Dispose()
    {
        if (Directory.Exists(_root))
            Directory.Delete(_root, recursive: true);
    }

    // {
    //   責務: [Singing_job_candidates_cover_acoustic_and_submodels: 歌唱ジョブの候補は音響・Duration・Pitch・Varianceの4つを音響から順に並べる]
    // }
    [Fact]
    public void Singing_job_candidates_cover_acoustic_and_submodels()
    {
        var workspace = new ProjectWorkspace(_root);

        var candidates = TrainingLogLocator.Candidates(workspace, Job("job-1", TrainingTarget.Singing));

        Assert.Equal(
            new[]
            {
                Path.Combine(_root, "training", "diffsinger", "job-1", "trainer", "trainer.log"),
                Path.Combine(_root, "training", "diffsinger", "job-1", "trainer-duration", "trainer.log"),
                Path.Combine(_root, "training", "diffsinger", "job-1", "trainer-pitch", "trainer.log"),
                Path.Combine(_root, "training", "diffsinger", "job-1", "trainer-variance", "trainer.log")
            },
            candidates);
    }

    // {
    //   責務: [Talk_job_candidates_use_style_bert_vits2: トークジョブの候補は style-bert-vits2 の trainer.log になる]
    // }
    [Fact]
    public void Talk_job_candidates_use_style_bert_vits2()
    {
        var workspace = new ProjectWorkspace(_root);

        var candidates = TrainingLogLocator.Candidates(workspace, Job("job-2", TrainingTarget.Talk));

        Assert.Equal(
            [Path.Combine(_root, "training", "style-bert-vits2", "job-2", "trainer", "trainer.log")],
            candidates);
    }

    // {
    //   責務: [Unsafe_job_id_returns_no_candidate: パスに使えない jobId では候補を作らない]
    // }
    [Fact]
    public void Unsafe_job_id_returns_no_candidate()
    {
        var workspace = new ProjectWorkspace(_root);

        Assert.Empty(TrainingLogLocator.Candidates(workspace, Job("../escape", TrainingTarget.Singing)));
        Assert.Empty(TrainingLogLocator.Candidates(workspace, Job("", TrainingTarget.Talk)));
    }

    // {
    //   責務: [Existing_returns_only_real_logs_newest_first: 実在するログだけを、更新時刻の新しい順に返す]
    // }
    [Fact]
    public void Existing_returns_only_real_logs_newest_first()
    {
        var workspace = new ProjectWorkspace(_root);
        var job = Job("job-3", TrainingTarget.Singing);
        var acoustic = Path.Combine(_root, "training", "diffsinger", "job-3", "trainer", "trainer.log");
        var duration = Path.Combine(_root, "training", "diffsinger", "job-3", "trainer-duration", "trainer.log");
        Write(acoustic, "acoustic\n", new DateTime(2026, 1, 1, 0, 0, 0, DateTimeKind.Utc));
        Write(duration, "duration\n", new DateTime(2026, 1, 2, 0, 0, 0, DateTimeKind.Utc));

        var existing = TrainingLogLocator.Existing(workspace, job);

        Assert.Equal([duration, acoustic], existing);
    }

    // {
    //   責務: [Read_returns_last_lines_only: 末尾の maxLines 行だけを返す]
    // }
    [Fact]
    public void Read_returns_last_lines_only()
    {
        var path = Path.Combine(_root, "many.log");
        File.WriteAllText(path, string.Join("\n", Enumerable.Range(1, 500).Select(x => $"line {x}")) + "\n");

        var text = TrainingLogTail.ReadLastLines(path, maxLines: 3);

        Assert.Equal("line 498\nline 499\nline 500", text);
    }

    // {
    //   責務: [Read_limits_bytes_and_drops_partial_first_line: 大きいファイルは末尾だけを読み、途中から読んだ不完全な行を捨てる]
    // }
    [Fact]
    public void Read_limits_bytes_and_drops_partial_first_line()
    {
        var path = Path.Combine(_root, "big.log");
        File.WriteAllText(path, string.Join("\n", Enumerable.Range(1, 2000).Select(x => $"row-{x:00000}")) + "\n");

        var text = TrainingLogTail.ReadLastLines(path, maxLines: 500, maxBytes: 64);

        Assert.NotNull(text);
        Assert.EndsWith("row-02000", text);
        Assert.True(text!.Split('\n').Length <= 8);
        Assert.DoesNotContain("row-00001", text);
    }

    // {
    //   責務: [Read_returns_null_when_file_is_missing_or_unset: ファイルが無い・パスが空の時は null を返す]
    // }
    [Fact]
    public void Read_returns_null_when_file_is_missing_or_unset()
    {
        Assert.Null(TrainingLogTail.ReadLastLines(Path.Combine(_root, "missing.log")));
        Assert.Null(TrainingLogTail.ReadLastLines(null));
        Assert.Null(TrainingLogTail.ReadLastLines(" "));
    }

    // {
    //   責務: [Read_works_while_writer_keeps_file_open: 書き込み中のプロセスがあっても読める]
    // }
    [Fact]
    public void Read_works_while_writer_keeps_file_open()
    {
        var path = Path.Combine(_root, "writing.log");
        using var writer = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.ReadWrite);
        var bytes = System.Text.Encoding.UTF8.GetBytes("step 1\n");
        writer.Write(bytes, 0, bytes.Length);
        writer.Flush();

        var text = TrainingLogTail.ReadLastLines(path);

        Assert.Equal("step 1", text);
    }

    private static TrainingJobRecord Job(string jobId, TrainingTarget target) => new()
    {
        JobId = jobId,
        SpeakerId = "speaker-1",
        Target = target,
        DatasetFingerprint = "fingerprint"
    };

    private static void Write(string path, string text, DateTime writtenAtUtc)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, text);
        File.SetLastWriteTimeUtc(path, writtenAtUtc);
    }
}
