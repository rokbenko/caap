<#
.SYNOPSIS
  List stray Python processes that may hold the arm's COM port, and ask before killing each one.

.DESCRIPTION
  Only one program may open the arm's serial port. A crashed or forgotten caap, quackd or LeRobot
  session keeps it, and the next command then fails with "could not connect" (exit 5).
  This script never kills anything without asking. Run it from PowerShell:  .\scripts\killpy.ps1
  -All also lists Python processes that do not look related.
#>
[CmdletBinding()]
param([switch]$All)

$me = $PID
$parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$me").ParentProcessId
$names = @('python.exe', 'pythonw.exe', 'py.exe', 'caap.exe', 'quackd.exe')
$related = 'caap|quackd|lerobot|feetech|serial'

Write-Host ("Serial ports present: " + (([System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object) -join ', '))
if ($env:CAAP_ROBOT_PORT) { Write-Host ("CAAP_ROBOT_PORT = " + $env:CAAP_ROBOT_PORT) }

$procs = Get-CimInstance Win32_Process |
    Where-Object { $names -contains $_.Name -and $_.ProcessId -ne $me -and $_.ProcessId -ne $parent }
if (-not $All) { $procs = $procs | Where-Object { $_.CommandLine -match $related } }

if (-not $procs) {
    Write-Host 'No stray Python processes found. If the port is still busy, close the program that opened it (Device Manager shows the port).'
    exit 0
}

foreach ($p in $procs) {
    $started = if ($p.CreationDate) { $p.CreationDate.ToString('HH:mm:ss') } else { '?' }
    $cmd = if ($p.CommandLine) { $p.CommandLine } else { '(command line not readable)' }
    if ($cmd.Length -gt 140) { $cmd = $cmd.Substring(0, 140) + '...' }
    Write-Host ''
    Write-Host ("PID {0}  {1}  started {2}" -f $p.ProcessId, $p.Name, $started)
    Write-Host ("    {0}" -f $cmd)
    $answer = Read-Host '    Kill it? [y]es / [N]o / [q]uit'
    if ($answer -match '^(q|quit)$') { break }
    if ($answer -match '^(y|yes)$') {
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            Write-Host '    killed.'
        } catch {
            Write-Host ("    could not kill it: " + $_.Exception.Message)
        }
    }
}
Write-Host ''
Write-Host 'Done. Run: caap robot status'
