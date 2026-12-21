# GitHub 趋势 Agent — Windows 任务计划程序注册脚本(示例)
# 重要:本脚本不会自动运行;是否注册系统级定时任务完全由用户决定。
# 用法(在 PowerShell 中手动执行):
#   powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1 -DryRun
#   powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1
# 说明:
#   - 两个任务都调用 `python scheduler.py --run-due`,由 scheduler 自己判断 due 并幂等防重:
#       * TrendAgent-Daily : 每天 DailyTime 触发(执行 daily + flywheel)
#       * TrendAgent-Weekly: 每周日 WeeklyTime 触发(执行 weekly + flywheel + calibrate)
#   - 可通过 -DbPath 指定 DB;不配置 GH_TOKEN/LLM_API_KEY 时会优雅降级并如实写日志(不伪造数据)。
#   - 日志:logs\scheduler.log(由 scheduler 写入)与 logs\scheduler_task.log(任务计划重定向)。
param(
    [string]$ProjectDir = "",
    [string]$Python = "python",
    [string]$DbPath = "",
    [string]$DailyTime = "09:00",
    [string]$WeeklyTime = "10:00",
    [string]$WeeklyDay = "SUN",
    [switch]$DryRun
)

if (-not $ProjectDir) { $ProjectDir = $PSScriptRoot }
$dailyTask = "TrendAgent-Daily"
$weeklyTask = "TrendAgent-Weekly"
$logDir = Join-Path $ProjectDir "logs"
$taskLog = Join-Path $logDir "scheduler_task.log"
$dbArg = if ($DbPath) { " --db `"$DbPath`"" } else { "" }

$dailyCmd = "cmd /c cd /d `"$ProjectDir`" && $Python scheduler.py --run-due$dbArg >> `"$taskLog`" 2>&1"
$weeklyCmd = $dailyCmd

$dailyArgs = @(
    "/Create", "/F", "/SC", "DAILY", "/ST", $DailyTime,
    "/TN", $dailyTask, "/TR", $dailyCmd
)
$weeklyArgs = @(
    "/Create", "/F", "/SC", "WEEKLY", "/D", $WeeklyDay, "/ST", $WeeklyTime,
    "/TN", $weeklyTask, "/TR", $weeklyCmd
)

Write-Host "项目目录: $ProjectDir"
Write-Host "每日任务: $dailyTask @ $DailyTime"
Write-Host "每周任务: $weeklyTask @ $WeeklyDay $WeeklyTime"
Write-Host "scheduler 日志: $(Join-Path $logDir 'scheduler.log')"
Write-Host ""

if ($DryRun) {
    Write-Host "[DryRun] schtasks $($dailyArgs -join ' ')"
    Write-Host "[DryRun] schtasks $($weeklyArgs -join ' ')"
    Write-Host "DryRun 完成:未创建任何系统任务。"
    exit 0
}

if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
& schtasks @dailyArgs
if ($LASTEXITCODE -ne 0) { Write-Error "创建每日任务失败"; exit $LASTEXITCODE }
& schtasks @weeklyArgs
if ($LASTEXITCODE -ne 0) { Write-Error "创建每周任务失败"; exit $LASTEXITCODE }

Write-Host "已注册任务计划(如需删除: schtasks /Delete /TN $dailyTask /F 与 schtasks /Delete /TN $weeklyTask /F)"
