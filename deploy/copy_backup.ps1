<#
.SYNOPSIS
Copies the newest daily backup from the Jetson to this PC, and keeps the newest 8 copies.

.DESCRIPTION
Lines, predictions and grades cannot be downloaded again, so one copy must be on another
computer. With -Register, a scheduled task does this every Monday at noon, or when the PC is next
on. It runs as you, only while you are signed in, and needs SSH access without a password.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File deploy\copy_backup.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File deploy\copy_backup.ps1 -Register
.EXAMPLE
powershell -ExecutionPolicy Bypass -File deploy\copy_backup.ps1 -Unregister
#>
[CmdletBinding()]
param(
    [string]$Jetson = 'jetson',
    [string]$RemoteFolder = 'wr-props/data/backups',
    [string]$Destination = (Join-Path (Split-Path -Parent $PSScriptRoot) 'data\backups\jetson'),
    [int]$Keep = 8,
    [switch]$Register,
    [switch]$Unregister
)
$ErrorActionPreference = 'Stop'
$taskName = 'WR Props Backup Copy'

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "Removed '$taskName'."
    return
}
if ($Register) {
    $arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`"" +
        " -Jetson `"$Jetson`" -RemoteFolder `"$RemoteFolder`" -Destination `"$Destination`" -Keep $Keep"
    Register-ScheduledTask -TaskName $taskName -Force `
        -Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments) `
        -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At '12:00') `
        -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)) `
        -Description 'Copies a WR Props backup from the Jetson to this PC.' | Out-Null
    Write-Host "Registered '$taskName', every Monday at 12:00. Copies go to $Destination."
    return
}

# Only daily backups, which are complete once they have this name. The newest comes last.
$pattern = 'wr_props-????-??-??.duckdb'
$found = ssh -o BatchMode=yes -o ConnectTimeout=20 $Jetson "cd $RemoteFolder && sha256sum $pattern | tail -n 1"
if ($LASTEXITCODE -ne 0 -or "$found" -notmatch '^([0-9a-f]{64})\s+(wr_props-\d{4}-\d{2}-\d{2}\.duckdb)$') {
    throw "Found no daily backup in $RemoteFolder on $Jetson."
}
$hash, $name = $Matches[1], $Matches[2]

New-Item -ItemType Directory -Force $Destination | Out-Null
$target = Join-Path $Destination $name
if ((Test-Path $target) -and (Get-FileHash $target).Hash -eq $hash) {
    Write-Host "$name is already here."
}
else {
    $partial = "$target.partial"
    scp -q -o BatchMode=yes -o ConnectTimeout=20 "${Jetson}:$RemoteFolder/$name" $partial
    if ($LASTEXITCODE -ne 0) { throw "Could not copy $name." }
    if ((Get-FileHash $partial).Hash -ne $hash) { throw "$name was damaged on the way; try again." }
    Move-Item -Force $partial $target
    Write-Host "Copied $name to $Destination."
}
Get-ChildItem $Destination -File | Where-Object Name -Like $pattern |
    Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item
