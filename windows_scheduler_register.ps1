# GitHub 趋势 Agent — Windows 任务计划程序注册脚本
# 用法(在 PowerShell 中手动执行):
#   powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1 -DryRun
#   powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1
# 说明:
#   - 两个任务都调用 `python scheduler.py --run-due`,由 scheduler 自己判断 due 并幂等防重:
#       * TrendAgent-Daily : 每天 DailyTime 触发(执行 daily + flywheel)
#       * TrendAgent-Weekly: 每周日 WeeklyTime 触发(执行 weekly + flywheel + calibrate)
#   - --config 传入 LLM 底座配置(默认 llm_providers.json),以便按 api_key_env 读取各 provider key。
#   - 无 GH_TOKEN/LLM key 时调度会优雅降级并如实写日志(不伪造数据)。
param(
    [string]$ProjectDir = "",
    [string]$Python = "python",
    [string]$DbPath = "",
    [string]$Config = "llm_providers.json",
    [string]$DailyTime = "09:00",
    [string]$WeeklyTime = "10:00",
    [string]$WeeklyDay = "Sunday",
    [switch]$DryRun
)

if (-not $ProjectDir) { $ProjectDir = $PSScriptRoot }
$dailyTask = "TrendAgent-Daily"
$weeklyTask = "TrendAgent-Weekly"
$logDir = Join-Path $ProjectDir "logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
$taskLog = Join-Path $logDir "scheduler_task.log"
$configPath = Join-Path $ProjectDir $Config

$dbArg = if ($DbPath) { " --db `"$DbPath`"" } else { "" }
$configArg = if ($Config) { " --config `"$configPath`"" } else { "" }
$runCmd = "cd /d `"$ProjectDir`" && $Python scheduler.py --run-due$configArg$dbArg >> `"$taskLog`" 2>&1"

if ($DryRun) {
    Write-Host "项目目录: $ProjectDir"
    Write-Host "配置: $configPath"
    Write-Host "每日任务: $dailyTask @ $DailyTime"
    Write-Host "每周任务: $weeklyTask @ $WeeklyDay $WeeklyTime"
    Write-Host "执行命令: cmd /c $runCmd"
    Write-Host "DryRun 完成:未创建任何系统任务。"
    exit 0
}

$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c $runCmd" -WorkingDirectory $ProjectDir
$dailyTrigger = New-ScheduledTaskTrigger -Daily -At $DailyTime
$weeklyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $WeeklyDay -At $WeeklyTime

Register-ScheduledTask -TaskName $dailyTask -Action $action -Trigger $dailyTrigger -Force | Out-Null
Register-ScheduledTask -TaskName $weeklyTask -Action $action -Trigger $weeklyTrigger -Force | Out-Null

Write-Host "已注册任务: $dailyTask / $weeklyTask"
Write-Host "删除: schtasks /Delete /TN $dailyTask /F ; schtasks /Delete /TN $weeklyTask /F"
