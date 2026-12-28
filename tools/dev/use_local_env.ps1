<#
  {
    責務: [use_local_env: Eドライブの一時領域・キャッシュ環境変数と開発用venvパスを一括設定する]
    副作用: [現シェルの TEMP/TMP/DOTNET_CLI_HOME/NUGET_PACKAGES/YOURSINGER_TEST_PYTHON 等を artifacts/ 配下へ設定する]
  }
#>
$repositoryRoot = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$tempDir = Join-Path $repositoryRoot 'artifacts/temp'
$env:TEMP = $tempDir
$env:TMP = $tempDir
$env:TMPDIR = $tempDir
$env:PYTHONUTF8 = '1'
$env:PYTHONPYCACHEPREFIX = Join-Path $repositoryRoot 'artifacts/python-bytecode-cache'
$env:PIP_CACHE_DIR = Join-Path $repositoryRoot 'artifacts/pip-cache'
$env:DOTNET_CLI_HOME = Join-Path $repositoryRoot 'artifacts/dotnet-cli-home'
$env:NUGET_PACKAGES = Join-Path $repositoryRoot 'artifacts/nuget-packages'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $repositoryRoot 'artifacts/nuget-http-cache'
New-Item -ItemType Directory -Force -Path $tempDir | Out-Null

$devPython = Join-Path $repositoryRoot 'artifacts/dev-venv/Scripts/python.exe'
if (Test-Path $devPython) {
    $env:YOURSINGER_TEST_PYTHON = $devPython
}
$formatPython = Join-Path $repositoryRoot 'artifacts/format-venv/Scripts/python.exe'
if (Test-Path $formatPython) {
    $env:YOURSINGER_FORMAT_PYTHON = $formatPython
}
