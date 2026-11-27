# Build the Windows one-folder distribution and ZIP.
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -SkipTests
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -CertThumbprint <sha1>
#
# -CertThumbprint 会用一个已安装的代码签名证书给 EXE 签名（并时间戳）。没有证书时会明确
# 提示"未签名"，此时 SmartScreen 仍可能拦截，见包内 首次运行必读.txt。

param(
    [switch]$SkipTests,
    [string]$CertThumbprint = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$env:PYTHONIOENCODING = "utf-8"

if (-not $SkipTests) {
    Write-Host "== 运行离线测试 =="
    python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "测试失败，停止构建" }
}

Write-Host "== 安装/确认 PyInstaller =="
python -m pip install --disable-pip-version-check --no-input pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败" }

Write-Host "== 构建目录模式 =="
if (Test-Path build) { Remove-Item -Recurse -Force build }
if (Test-Path dist) { Remove-Item -Recurse -Force dist }
python -m PyInstaller --noconfirm --clean scripts\pkuhpc_g16.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }

$dist = Join-Path $root "dist\PKUHPC-Gaussian16-SuperAgent"
if (-not (Test-Path (Join-Path $dist "PKUHPC-Gaussian16-SuperAgent.exe"))) {
    throw "没有找到生成的可执行文件"
}

Write-Host "== 代码签名 =="
$exePath = Join-Path $dist "PKUHPC-Gaussian16-SuperAgent.exe"
if ($CertThumbprint) {
    $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if (-not $signtool) {
        $candidate = Get-ChildItem "$env:ProgramFiles(x86)\Windows Kits\10\bin" -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\' } | Sort-Object FullName -Descending | Select-Object -First 1
        if ($candidate) { $signtool = $candidate }
    }
    if (-not $signtool) { throw "找不到 signtool.exe，请安装 Windows SDK 或改用无签名构建" }
    $signtoolPath = if ($signtool.Source) { $signtool.Source } else { $signtool.FullName }
    & $signtoolPath sign /sha1 $CertThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $exePath
    if ($LASTEXITCODE -ne 0) { throw "签名失败" }
    Write-Host "已签名：$exePath"
} else {
    Write-Host "未提供 -CertThumbprint，跳过签名（EXE 无数字签名，SmartScreen 可能提示未知发布者）"
}

Write-Host "== 复制用户文档 =="
Copy-Item (Join-Path $root "README.md") $dist -Force
$distDocs = Join-Path $dist "docs"
if (Test-Path $distDocs) { Remove-Item -Recurse -Force $distDocs }
Copy-Item (Join-Path $root "docs") $distDocs -Recurse

$zip = Join-Path $root "dist\PKUHPC-Gaussian16-SuperAgent-windows-x64.zip"
Write-Host "== 写入首次运行说明 =="
$readmePath = Join-Path $dist "首次运行必读.txt"
$readmeText = @"
PKUHPC-Gaussian16-SuperAgent 首次运行说明
=========================================

1. 为什么会看到"Windows 已保护你的电脑"
   本程序没有购买代码签名证书。对于"没有数字签名 + 从网络下载"的 exe，Windows SmartScreen
   默认会给出这个提示。处理方式（任选一种，只需做一次）：
   · 点"更多信息" → "仍要运行"；
   · 解压前：右键 ZIP → 属性 → 勾选"解除锁定" → 确定，再解压（解出来的文件不带网络来源标记，
     通常不会再弹窗）；
   · 已解压的目录：在该目录按住 Shift 右键 → 在此处打开 PowerShell，运行
       Get-ChildItem -Path . -Recurse | Unblock-File
   · 如果需要彻底解决：购买代码签名证书后运行
       powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -CertThumbprint <证书指纹>
     重新签名打包。

2. 管理员权限
   本程序在可执行文件清单里声明了 requireAdministrator，双击后会立即弹出 UAC 提示，请选择"是"。
   程序不会修改系统目录；提权用于凭据管理、读取受保护目录以及与超算的 SSH/SFTP 连接。

3. 启动与自检
   双击 PKUHPC-Gaussian16-SuperAgent.exe 即可。
   如果启动异常，运行下面的命令生成自检报告（同样会先弹 UAC）：
       PKUHPC-Gaussian16-SuperAgent.exe --selfcheck selfcheck.txt

4. 数据位置
   设置与日志：%APPDATA%\PKUHPC-Gaussian16-SuperAgent
   项目默认目录：文档\PKUHPC-Gaussian16-SuperAgent Projects
   程序不会上传任何数据；网络只用于超算 SSH 连接和你配置的大模型/搜索 API。

5. 特别说明
   本程序不是北京大学的官方发布物，属于个人/课题组自建工具，请勿以学校名义分发。
"@
$utf8Bom = New-Object System.Text.UTF8Encoding($true)
[System.IO.File]::WriteAllText($readmePath, $readmeText, $utf8Bom)

Write-Host "== 打包 ZIP =="
if (Test-Path $zip) { Remove-Item -Force $zip }
$zipped = $false
for ($attempt = 1; $attempt -le 3; $attempt++) {
    try {
        Compress-Archive -Path (Join-Path $dist "*") -DestinationPath $zip -CompressionLevel Optimal -ErrorAction Stop
        $zipped = $true
        break
    } catch {
        Write-Host "压缩被占用，3 秒后重试（$attempt/3）：$($_.Exception.Message)"
        Start-Sleep -Seconds 3
    }
}
if (-not $zipped) { throw "ZIP 打包失败，请关闭占用 dist 文件的程序后重试" }

Write-Host "== Inno Setup（如已安装） =="
$iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if ($iscc) {
    & $iscc.Source "scripts\installer.iss"
} else {
    Write-Host "未找到 Inno Setup（iscc.exe），跳过安装包。可安装后重新运行："
    Write-Host "  https://jrsoftware.org/isdl.php"
}

Write-Host "完成："
Write-Host "  目录：$dist"
Write-Host "  ZIP ：$zip"
if (-not $CertThumbprint) {
    Write-Host "  提示：本次未签名，首次运行可能被 SmartScreen 拦截，见包内 首次运行必读.txt"
}
exit 0
