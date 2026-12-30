<#
.SYNOPSIS
Registers a Windows scheduled task that runs `wr-props run` every day.

.DESCRIPTION
Times are US Eastern: every 3 hours from 08:00 to 20:00, and hourly on Sunday. In the off-season
each run stops at once and logs that it did nothing. The task runs as you, only while you are
signed in and the PC is on. Running this script again replaces the task.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup_schedule.ps1 -WhatIf
.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup_schedule.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup_schedule.ps1 -Remove
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TaskName = 'WR Props Daily',
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'

if ($Remove) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Remove scheduled task')) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed '$TaskName'."
    }
    return
}

$root = Split-Path -Parent $PSScriptRoot
# pythonw opens no console window. Its output goes to the log file instead.
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) { throw "No environment at $python. Run 'uv sync' first." }

if ((Get-TimeZone).Id -notin 'Eastern Standard Time', 'US Eastern Standard Time') {
    Write-Warning "This PC is not on US Eastern time. Task times are local, so edit the hours below."
}

$slots = @(
    @{ Days = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'; Hours = 8, 11, 14, 17, 20 }
    @{ Days = @('Sunday'); Hours = 8..20 }
)
$triggers = foreach ($slot in $slots) {
    foreach ($hour in $slot.Hours) {
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek $slot.Days -At ('{0:00}:00' -f $hour)
    }
}
$action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $root `
    -Argument '-m wr_props.cli run --log-file logs\run.log'
# A run missed while the PC slept starts on wake-up. In the off-season it is a logged no-op.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

if ($PSCmdlet.ShouldProcess($TaskName, "Register scheduled task with $($triggers.Count) weekly triggers")) {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers `
        -Settings $settings -Force `
        -Description 'NFL WR reception estimates. For analysis only, not betting advice.' | Out-Null
    Write-Host "Registered '$TaskName'. Output goes to $(Join-Path $root 'logs\run.log')."
}
