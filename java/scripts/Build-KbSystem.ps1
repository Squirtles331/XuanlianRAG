#Requires -Version 7.2
# 在同一工作区先构建管理台，再由 Maven 将同源资源打进应用。
[CmdletBinding()]
param([switch]$Offline, [string]$MavenSettings, [string]$MavenRepository)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$frontend = [IO.Path]::GetFullPath((Join-Path $root '../web/admin'))
$npmOptions = @('ci', '--no-audit', '--no-fund')
$mavenOptions = @('-B', '-ntp', '-C')
if ($Offline) {
    $npmOptions += '--offline'
    $mavenOptions += '-o'
}
if ($MavenSettings) {
    $settings = (Resolve-Path -LiteralPath $MavenSettings).Path
    $mavenOptions += @('-s', $settings, '-gs', $settings)
}
if ($MavenRepository) {
    $mavenOptions += "-Dmaven.repo.local=$((Resolve-Path -LiteralPath $MavenRepository).Path)"
}

Push-Location -LiteralPath $frontend
try {
    npm @npmOptions
    if ($LASTEXITCODE) { throw '管理台依赖安装失败。' }
    foreach ($task in 'lint', 'test', 'build') {
        npm run $task
        if ($LASTEXITCODE) { throw "管理台 npm run $task 失败。" }
    }
    if (!(Test-Path -LiteralPath 'dist/index.html' -PathType Leaf)) { throw '管理台构建缺少入口文件。' }
} finally {
    Pop-Location
}

Push-Location -LiteralPath $root
try {
    mvn @mavenOptions clean verify
    if ($LASTEXITCODE) { throw 'Java 编译、打包或验证失败。' }
} finally {
    Pop-Location
}
