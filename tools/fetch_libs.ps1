#requires -Version 5.1
<#
    下载并展开本工具需要的 Python 依赖到 libs\（不依赖 pip，纯 HTTP + zip 解包）。

    pypi 的 HTTPS 在部分内网环境会被拦截，这里走 http 镜像；
    如果你的电脑能正常 pip install，也可以直接：
        pip install --target libs pikepdf pyinstaller
#>
param(
    [string]$Mirror = "http://mirrors.aliyun.com/pypi/simple"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$wh = Join-Path $root "wheels"
$libs = Join-Path $root "libs"
New-Item -ItemType Directory -Force -Path $wh, $libs | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-Wheel {
    param([string]$Package, [string]$Pattern)

    $index = Invoke-WebRequest "$Mirror/$Package/" -UseBasicParsing -TimeoutSec 30
    $links = [regex]::Matches($index.Content, 'href="([^"]+\.whl)[^"]*"') |
        ForEach-Object { $_.Groups[1].Value } |
        Where-Object { $_ -match $Pattern }
    if (-not $links) { throw "未找到 $Package 匹配 $Pattern 的 wheel" }

    $href = $links[-1]
    $url = if ($href -match '^http') { $href } else { "$Mirror/$Package/" + $href }
    $name = Split-Path ($href -replace '^.*/', '') -Leaf
    $file = Join-Path $wh $name
    if (-not (Test-Path $file)) {
        Write-Host "  下载 $name"
        Invoke-WebRequest $url -OutFile $file -UseBasicParsing -TimeoutSec 300
    }

    $zip = [IO.Compression.ZipFile]::OpenRead($file)
    foreach ($entry in $zip.Entries) {
        if ($entry.FullName.EndsWith('/')) { continue }
        $target = Join-Path $libs ($entry.FullName -replace '/', '\')
        $dir = Split-Path $target -Parent
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
    }
    $zip.Dispose()
    Write-Host "  展开 $name" -ForegroundColor DarkGray
}

Write-Host "安装运行时依赖 ..." -ForegroundColor Cyan
Get-Wheel "pikepdf" "cp312.*win_amd64"
Get-Wheel "packaging" "py3-none-any"
Get-Wheel "deprecated" "py3-none-any"
Get-Wheel "wrapt" "cp312.*win_amd64"

Write-Host "安装打包工具 PyInstaller ..." -ForegroundColor Cyan
Get-Wheel "pyinstaller" "py3-none-win_amd64"
Get-Wheel "pyinstaller-hooks-contrib" "py3-none-any"
Get-Wheel "altgraph" "py3-none-any"
Get-Wheel "pefile" "py3-none-any"
Get-Wheel "pywin32-ctypes" "py3-none-any"
# PyInstaller 的 pyi_rth_pkgres 与 setuptools 9.x 不兼容，固定用 68.2.2
Get-Wheel "setuptools" "68\.2\.2-py3-none-any"

Write-Host "完成。依赖位于 $libs" -ForegroundColor Green
