using YourSinger.Process.Processing.Project;

namespace YourSinger.Process.Tests;

// 既存プロジェクトを開くときのパス解決と保存先の組み立てを確認する。実在の素材は使わない。
public sealed class ProjectOpenTargetTests
{
    // {
    //   責務: [Manifest_in_project_folder_resolves_to_that_folder: project.json を選ぶと、その親フォルダを作業フォルダとして返す]
    // }
    [Fact]
    public void Manifest_in_project_folder_resolves_to_that_folder()
    {
        var root = Path.Combine(Path.GetTempPath(), "your-singer-test", "20260101_120000_sample");
        var manifest = Path.Combine(root, "project.json");

        Assert.Equal(root, ProjectOpenTarget.Resolve(manifest));
    }

    // {
    //   責務: [Manifest_name_is_case_insensitive: ファイル名の大文字小文字が違っても project.json として扱う]
    // }
    [Fact]
    public void Manifest_name_is_case_insensitive()
    {
        var root = Path.Combine(Path.GetTempPath(), "your-singer-test", "case");
        var manifest = Path.Combine(root, "PROJECT.JSON");

        Assert.Equal(root, ProjectOpenTarget.Resolve(manifest));
    }

    // {
    //   責務: [Other_file_names_are_rejected: project.json 以外を選んだ時は作業フォルダを推測せず失敗する]
    // }
    [Fact]
    public void Other_file_names_are_rejected()
    {
        var path = Path.Combine(Path.GetTempPath(), "your-singer-test", "project-plan.json");

        var error = Assert.Throws<InvalidOperationException>(() => ProjectOpenTarget.Resolve(path));
        Assert.Contains("project.json", error.Message);
    }

    // {
    //   責務: [Empty_path_is_rejected: パスが空の時は失敗する]
    // }
    [Fact]
    public void Empty_path_is_rejected()
    {
        Assert.Throws<InvalidOperationException>(() => ProjectOpenTarget.Resolve(" "));
        Assert.Throws<InvalidOperationException>(() => ProjectOpenTarget.Resolve(null));
    }

    // {
    //   責務: [Projects_root_uses_local_app_data: 保存先は LocalApplicationData 配下の YourSinger/projects になる]
    // }
    [Fact]
    public void Projects_root_uses_local_app_data()
    {
        var root = ProjectStore.ProjectsRoot("/home/user/.local/share");

        Assert.Equal(Path.Combine("/home/user/.local/share", "YourSinger", "projects"), root);
    }

    // {
    //   責務: [Workspace_path_uses_time_and_safe_name: 作業フォルダ名は日時と、ファイル名に使えない文字を置き換えた名前になる]
    // }
    [Fact]
    public void Workspace_path_uses_time_and_safe_name()
    {
        var root = Path.Combine(Path.GetTempPath(), "your-singer-test", "projects");
        var path = ProjectStore.CreateWorkspacePath(root, "maru/take", new DateTime(2026, 1, 2, 3, 4, 5));

        var name = Path.GetFileName(path);
        Assert.StartsWith("20260102_030405_", name);
        Assert.DoesNotContain('/', name);
        Assert.Equal("maru_take", ProjectStore.SafeFileName("maru/take"));
    }
}
