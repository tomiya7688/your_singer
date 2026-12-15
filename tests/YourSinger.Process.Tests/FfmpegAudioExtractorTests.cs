using System.Diagnostics;
using YourSinger.Process.Processing.Media;

namespace YourSinger.Process.Tests;

public sealed class FfmpegAudioExtractorTests
{
    [Fact]
    public async Task CancellationReapsFfmpegProcess()
    {
        if (!OperatingSystem.IsLinux())
            return;

        var root = Path.Combine(Path.GetTempPath(), "your-singer-ffmpeg-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        var script = Path.Combine(root, "fake-ffmpeg");
        var pidFile = Path.Combine(root, "pid.txt");
        await File.WriteAllTextAsync(
            script,
            "#!/bin/sh\necho $$ > \"$YOURSINGER_FFMPEG_TEST_PID_FILE\"\nsleep 60\n",
            TestProject.Token);
        File.SetUnixFileMode(
            script,
            UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);

        var previousPidFile = Environment.GetEnvironmentVariable("YOURSINGER_FFMPEG_TEST_PID_FILE");
        Environment.SetEnvironmentVariable("YOURSINGER_FFMPEG_TEST_PID_FILE", pidFile);
        int pid = 0;
        try
        {
            using var cancellation = CancellationTokenSource.CreateLinkedTokenSource(TestProject.Token);
            var extractor = new FfmpegAudioExtractor(script);
            var task = extractor.ExtractAsync(
                Path.Combine(root, "input.wav"),
                Path.Combine(root, "output.wav"),
                cancellation.Token);

            // PIDファイルの中身が整数として読めるまで期限内で待つ(作成直後の空ファイルや書きかけを読まない)。
            var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(5);
            var published = "";
            while (DateTime.UtcNow < deadline)
            {
                try
                {
                    if (File.Exists(pidFile))
                    {
                        published = (await File.ReadAllTextAsync(pidFile, TestProject.Token)).Trim();
                        if (int.TryParse(
                                published,
                                System.Globalization.NumberStyles.None,
                                System.Globalization.CultureInfo.InvariantCulture,
                                out var parsed) && parsed > 0)
                        {
                            pid = parsed;
                            break;
                        }
                    }
                }
                catch (IOException)
                {
                    // Windowsではファイルへの書込み中に共有違反となるため、読めない間は次の試行へ回す。
                }
                await Task.Delay(20, TestProject.Token);
            }
            Assert.True(pid > 0, $"fake FFmpeg did not publish a valid PID (content: '{published}')");

            cancellation.Cancel();
            await Assert.ThrowsAnyAsync<OperationCanceledException>(
                () => task.WaitAsync(TimeSpan.FromSeconds(10), TestProject.Token));

            deadline = DateTime.UtcNow + TimeSpan.FromSeconds(5);
            while (Directory.Exists($"/proc/{pid}") && DateTime.UtcNow < deadline)
                await Task.Delay(20, TestProject.Token);
            Assert.False(Directory.Exists($"/proc/{pid}"), "cancelled FFmpeg process was not reaped");
        }
        finally
        {
            Environment.SetEnvironmentVariable("YOURSINGER_FFMPEG_TEST_PID_FILE", previousPidFile);
            if (pid > 0)
            {
                try
                {
                    using var leaked = System.Diagnostics.Process.GetProcessById(pid);
                    leaked.Kill(entireProcessTree: true);
                    await leaked.WaitForExitAsync(TestProject.Token);
                }
                catch (ArgumentException) { }
            }
            Directory.Delete(root, recursive: true);
        }
    }
}
