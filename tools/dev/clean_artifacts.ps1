<#
  artifacts/ の不要物を整理する(2027-01-02 追加)。
  artifacts/ は Git 無視の一時物で、過去の検証・ビルド・キャッシュが積み上がりやすい(2027-01-02 実測で 51.5GB)。
  使い方:
    pwsh tools/dev/clean_artifacts.ps1 -DryRun                  # 対象とサイズだけ表示
    pwsh tools/dev/clean_artifacts.ps1                          # 一時物・旧検証物・キャッシュを削除
    pwsh tools/dev/clean_artifacts.ps1 -IncludeBuildIntermediates  # ビルド中間物も削除(配布物ビルド中は実行しない)
  消さないもの: 配布物ビルドの入力になるバンドル(diffsinger-runtime / style-bert-vits2-bundle / mfa-bundle)と、
  再ダウンロードを避けたい物(style-bert-vits2-downloads)。これらは -IncludeBuildIntermediates でも消しません。
#>
param(
    [string]$Root = "E:/projects/your_singer",
    [switch]$DryRun,
    [switch]$IncludeBuildIntermediates
)

$ErrorActionPreference = "Stop"
$artifacts = Join-Path $Root "artifacts"
if (-not (Test-Path -LiteralPath $artifacts)) { throw "artifacts/ がありません: $artifacts" }

# 常に消してよいもの(一時物・旧検証物・キャッシュ)。
$always = @(
    "private-ml-runtime", "style-bert-vits2-build", "private-music-test-*", "style-bert-vits2-local-check",
    "style-bert-vits2-preprocess-check", "style-bert-vits2-bundle-verification", "diffsinger-check",
    "local-e2e-private-*", "download-probe-cache", "npm-cache", "python-bytecode-cache", "issue*-*",
    "check-temp", "temp", "test-temp*", "source-inspection-temp", "worktree-49", "diffsinger-runtime-temp",
    "build-home", "check-diffsinger-runtime", "dotnet-test-temp", "trainer-download-tests",
    "trainer-python-tests", "python-resolution-check", "upstream-sync-*", "worker-tests-*", "quality",
    "context-maintenance", "dev-handoff", "handoffs", "local-projects"
)
# 配布物ビルドの合間だけ消してよいもの(ビルド中は使用中)。
$buildIntermediates = @(
    "_ml-worker-build", "_windows-worker", "_windows-app", "pip-cache", "nuget-packages", "nuget-http-cache",
    "windows-distribution", "temp"
)

$names = @($always)
if ($IncludeBuildIntermediates) { $names += $buildIntermediates }

$targets = @()
foreach ($pattern in $names) {
    $targets += @(Get-ChildItem -LiteralPath $artifacts -Filter $pattern -Force -ErrorAction SilentlyContinue)
}
$targets = @($targets | Sort-Object FullName -Unique)

$freed = 0.0
foreach ($target in $targets) {
    $size = 0
    if ($target.PSIsContainer) {
        $size = (Get-ChildItem -LiteralPath $target.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
            Measure-Object Length -Sum).Sum
    } else {
        $size = $target.Length
    }
    if ($null -eq $size) { $size = 0 }
    $freed += $size
    $text = "{0,9:N2} GB  {1}" -f ($size / 1GB), $target.Name
    if ($DryRun) {
        Write-Output "would delete $text"
        continue
    }
    try {
        Remove-Item -LiteralPath $target.FullName -Recurse -Force -ErrorAction Stop
        Write-Output "deleted $text"
    } catch {
        Write-Output "FAILED  $($target.Name): $($_.Exception.Message)"
    }
}
Write-Output ("{0}: {1:N2} GB" -f ($(if ($DryRun) { "would free" } else { "freed" })), ($freed / 1GB))
