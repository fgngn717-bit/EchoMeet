# 串口监视器（替代 idf.py monitor，Windows 上更省心）
#
# 为什么不用 idf.py monitor：
#   ESP32-S3 的 USB-Serial/JTAG 在 monitor 打开端口时会拉 DTR/RTS 触发复位，
#   USB-CDC 重新枚举后旧句柄失效，之后就会一直刷
#   "WARNING: Writing to serial is timing out."，也读不到任何日志。
#
# 用法：
#   .\tools\monitor.ps1                    # COM6, 115200, 打开时复位一次
#   .\tools\monitor.ps1 -Port COM5         # 换端口
#   .\tools\monitor.ps1 -NoReset           # 不复位，直接看正在跑的输出
#   .\tools\monitor.ps1 -LogFile out.txt   # 同时存一份日志
#   .\tools\monitor.ps1 -Seconds 10        # 只抓 10 秒（默认 0 = 一直跑）
#   Ctrl+C 停止

param(
    [string]$Port    = "COM6",
    [int]$Baud       = 115200,
    [switch]$NoReset,
    [string]$LogFile = "",
    [int]$Seconds    = 0
)

$ErrorActionPreference = "Stop"

$sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, "None", 8, "One"
$sp.ReadTimeout = 100
$sp.Encoding = [System.Text.Encoding]::UTF8      # 不设这句中文会全变成 ?
$sp.DtrEnable = $false                           # 别让 DTR/RTS 组合把芯片顶进下载模式
$sp.RtsEnable = $false
$sp.Open()

if ($LogFile) {
    $writer = New-Object System.IO.StreamWriter($LogFile, $false, [System.Text.UTF8Encoding]::new($false))
}

if (-not $NoReset) {
    $sp.DiscardInBuffer()
    $sp.RtsEnable = $true
    Start-Sleep -Milliseconds 150
    $sp.RtsEnable = $false
}

Write-Host "--- 监听 $Port @ $Baud (Ctrl+C 退出) ---" -ForegroundColor DarkGray

$pending = New-Object System.Text.StringBuilder
if (-not $NoReset) {
    # 复位前串口里可能还留着半行旧数据，丢掉，免得和 ROM 横幅粘在一起
    Start-Sleep -Milliseconds 60
    try { [void]$sp.ReadExisting() } catch {}
}

$stopwatch = [Diagnostics.Stopwatch]::StartNew()

try {
    while ($true) {
        if ($Seconds -gt 0 -and $stopwatch.Elapsed.TotalSeconds -ge $Seconds) { break }
        try {
            $chunk = $sp.ReadExisting()
        } catch {
            $chunk = ""
        }
        if ($chunk) {
            [void]$pending.Append($chunk)
            while ($true) {
                $s = $pending.ToString()
                $i = $s.IndexOf("`n")
                if ($i -lt 0) { break }
                $line = $s.Substring(0, $i).TrimEnd("`r")
                [void]$pending.Remove(0, $i + 1)
                if ($line -notmatch '^\s*$') {
                    if ($line -match '\[SOUND\]|\| az ') {
                        Write-Host $line -ForegroundColor Cyan
                    } elseif ($line -match 'error|E \(|失败|abort') {
                        Write-Host $line -ForegroundColor Red
                    } elseif ($line -match '启动自检|\[OK\]|\[!\]') {
                        Write-Host $line -ForegroundColor Yellow
                    } else {
                        Write-Host $line
                    }
                    if ($LogFile) { $writer.WriteLine($line); $writer.Flush() }
                }
            }
            if ($pending.Length -gt 65536) { [void]$pending.Clear() }
        } else {
            Start-Sleep -Milliseconds 15
        }
    }
}
finally {
    if ($LogFile) { $writer.Close() }
    if ($sp.IsOpen) { $sp.Close() }
    Write-Host "--- 已断开 $Port ---" -ForegroundColor DarkGray
}
