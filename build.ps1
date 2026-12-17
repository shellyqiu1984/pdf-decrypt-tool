#requires -Version 5.1
<#
    PDF 解密工具 · 构建脚本
    步骤：1) 核心自检  2) PyInstaller 目录版打包  3) 补齐 VC++ 运行库  4) EXE 自检  5) 打 zip

    用法：
        powershell -ExecutionPolicy Bypass -File .\build.ps1
#>
param(
    [string]$Python = "",
    [switch]$SkipSelfTest
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $root "src"
$libs = Join-Path $root "libs"
$dist = Join-Path $root "dist"
$build = Join-Path $root ".build"
$tmp = Join-Path $root ".tmp"
$appName = "PDF解密工具"
$appVersion = "v1.0"

if (-not $Python) {
    $candidates = @(
        "C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe",
        (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
    ) | Where-Object { $_ -and (Test-Path $_) }
    if (-not $candidates) { throw "找不到 Python，请用 -Python 指定解释器路径。" }
    $Python = $candidates[0]
}

if (-not (Test-Path (Join-Path $libs "pikepdf"))) {
    throw "缺少 libs\pikepdf，请先运行 tools\fetch_libs.ps1 安装依赖。"
}

New-Item -ItemType Directory -Force -Path $dist, $build, $tmp | Out-Null
$env:PYTHONPATH = $libs
$env:PYTHONIOENCODING = "utf-8"
$env:TMP = Join-Path $tmp "pyi"
$env:TEMP = $env:TMP
New-Item -ItemType Directory -Force -Path $env:TMP | Out-Null

if (-not $SkipSelfTest) {
    Write-Host "[1/5] 运行核心自检 ..." -ForegroundColor Cyan
    & $Python (Join-Path $src "selftest.py") (Join-Path $tmp "selftest-build")
    if ($LASTEXITCODE -ne 0) { throw "核心自检未通过，停止打包。" }
} else {
    Write-Host "[1/5] 已跳过自检。" -ForegroundColor Yellow
}

Write-Host "[2/5] PyInstaller 打包（目录版，免运行时解压）..." -ForegroundColor Cyan
$iconPath = Join-Path $src "app.ico"
$iconArgs = @()
if (-not (Test-Path -LiteralPath $iconPath)) {
    Write-Host "  未找到图标，尝试自动生成 ..." -ForegroundColor Yellow
    & $Python (Join-Path $root "tools\make_icon.py") 2>$null
}
if (Test-Path -LiteralPath $iconPath) {
    $iconArgs = @("--icon", $iconPath, "--add-data", "$iconPath;.")
}
& $Python -m PyInstaller `
    --noconfirm --clean --onedir --windowed `
    --name $appName `
    @iconArgs `
    --collect-all pikepdf `
    --distpath $dist `
    --workpath (Join-Path $build "work") `
    --specpath $build `
    (Join-Path $src "pdf_unlocker.pyw")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败。" }

$appDir = Join-Path $dist $appName
$exe = Join-Path $appDir "$appName.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "未生成 EXE：$exe" }

Write-Host "[3/5] 补齐 VC++ 运行库 ..." -ForegroundColor Cyan
$vcDlls = @("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll")
$copied = 0
foreach ($dll in $vcDlls) {
    $source = Join-Path $env:WINDIR "System32\$dll"
    if (Test-Path $source) {
        Copy-Item $source (Join-Path $appDir $dll) -Force
        Copy-Item $source (Join-Path $appDir "_internal\$dll") -Force -ErrorAction SilentlyContinue
        $copied++
    }
}
Write-Host "  已随包附带 $copied 个运行库文件（放在 exe 同级与 _internal 内，缺库电脑可自动修复）"

Write-Host "[4/5] 验证打包后的 EXE ..." -ForegroundColor Cyan
$report = Join-Path $tmp "exe-selftest.txt"
if (Test-Path $report) { Remove-Item $report -Force }
# 窗口版 EXE 在 PowerShell 里拿不到 $LASTEXITCODE，用 Start-Process 取真实退出码
$proc = Start-Process -FilePath $exe -ArgumentList @("--selftest", "--report", $report, "--quiet") `
    -Wait -PassThru -WindowStyle Hidden
$exeCode = $proc.ExitCode
$summary = ""
if (Test-Path $report) { $summary = (Get-Content $report -Encoding UTF8 | Select-Object -Last 2) -join " / " }
if ($exeCode -ne 0 -or $summary -notmatch "项通过") {
    if (Test-Path $report) { Get-Content $report -Encoding UTF8 | Select-Object -Last 12 }
    throw "EXE 自检未通过（退出码 $exeCode）。"
}
Write-Host "  $summary"

Write-Host "[5/5] 生成发布压缩包 ..." -ForegroundColor Cyan
Copy-Item (Join-Path $root "使用说明.md") (Join-Path $appDir "使用说明.md") -Force
$zip = Join-Path $dist "${appName}_${appVersion}.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path $appDir -DestinationPath $zip -CompressionLevel Optimal

$file = Get-Item -LiteralPath $exe
$zipFile = Get-Item -LiteralPath $zip
$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
Write-Host ""
Write-Host "构建成功" -ForegroundColor Green
Write-Host "  程序目录：$appDir"
Write-Host "  启动文件：$exe  ($([math]::Round($file.Length / 1MB, 1)) MB)"
Write-Host "  发布包  ：$zip  ($([math]::Round($zipFile.Length / 1MB, 1)) MB)"
Write-Host "  SHA256  ：$hash"
