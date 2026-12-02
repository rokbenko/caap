<#
.SYNOPSIS
  Turn a screen or phone recording into a small web-safe MP4 plus a poster JPG.

.DESCRIPTION
  Writes <OutDir>\<Name>.mp4 and <OutDir>\<Name>.jpg:
    - H.264 (libx264), yuv420p, at most 1280x720 (never upscaled), 24-30 fps,
      CRF 24, +faststart (plays before it has fully downloaded), audio removed,
      metadata stripped (phone clips can carry GPS data and the file goes public).
    - The poster is the frame at 1 s of the result (0 s if the clip is shorter).
  Refuses to overwrite existing outputs unless -Force is given. Prints the output size and
  warns above 25 MB.

  The hosted site looks for exactly these names under /media/:
    policy_run.mp4 + policy_run.jpg    the final frozen policy running on the arm
    agent_clip.mp4 + agent_clip.jpg    the live LLM agent (optional)

.PARAMETER In
  Input video file (anything ffmpeg can read: mp4, mov, mkv, webm ...).

.PARAMETER Name
  Output base name, letters, digits, '_' and '-' only. Use policy_run or agent_clip.

.PARAMETER OutDir
  Output folder (created if missing). Default: <repo root>\media, which git ignores in this
  repo. For the Lovable site pass the synced site repo, for example
  D:\Development\caap-site\public\media

.PARAMETER Force
  Overwrite existing output files.

.PARAMETER Crf
  Quality from 18 (large, sharp) to 35 (small). Default 24. Try 28 for a smaller file.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\make_media.ps1 `
    -In D:\rec\final_run.mp4 -Name policy_run -OutDir D:\Development\caap-site\public\media

.EXAMPLE
  # Re-run with a smaller target and overwrite the previous output
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\make_media.ps1 `
    -In D:\rec\agent.mov -Name agent_clip -Crf 28 -Force
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$In,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9_-]+$')]
    [string]$Name,

    [string]$OutDir,

    [switch]$Force,

    [ValidateRange(18, 35)]
    [int]$Crf = 24
)

$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    Write-Host ("ERROR: " + $Message) -ForegroundColor Red
    exit 1
}

function Find-Tool([string]$Exe) {
    $choco = Join-Path 'C:\ProgramData\chocolatey\bin' $Exe
    if (Test-Path -LiteralPath $choco) { return $choco }
    $cmd = Get-Command $Exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

# --- tools -------------------------------------------------------------------------------
$ffmpeg = Find-Tool 'ffmpeg.exe'
if (-not $ffmpeg) { Fail 'ffmpeg.exe not found (expected C:\ProgramData\chocolatey\bin\ffmpeg.exe or on PATH).' }
$ffprobe = Find-Tool 'ffprobe.exe'   # optional: used to pick the frame rate and to report

# --- input -------------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $In -PathType Leaf)) { Fail "Input file not found: $In" }
$inPath = (Resolve-Path -LiteralPath $In).ProviderPath

# --- outputs -----------------------------------------------------------------------------
if (-not $OutDir) { $OutDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'media' }
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir | Out-Null }
$OutDir = (Resolve-Path -LiteralPath $OutDir).ProviderPath
$mp4 = Join-Path $OutDir ($Name + '.mp4')
$jpg = Join-Path $OutDir ($Name + '.jpg')

$existing = @($mp4, $jpg | Where-Object { Test-Path -LiteralPath $_ })
if ($existing.Count -gt 0 -and -not $Force) {
    Fail ("Refusing to overwrite: " + ($existing -join ', ') + ". Re-run with -Force to replace.")
}

# --- frame rate: keep 24..30 as is, cap faster sources at 30, lift slower ones to 24 ------
$fpsArg = '30'
if ($ffprobe) {
    $rate = & $ffprobe -v error -select_streams v:0 -show_entries stream=avg_frame_rate -of 'default=nw=1:nk=1' $inPath
    $rate = ("$rate").Trim()
    if ($rate -match '^(\d+)/(\d+)$' -and [double]$Matches[2] -gt 0) {
        $fps = [double]$Matches[1] / [double]$Matches[2]
        if ($fps -gt 30.5) { $fpsArg = '30' }
        elseif ($fps -lt 23.5) { $fpsArg = '24' }
        else { $fpsArg = $rate }
    }
}

# --- encode (to a temp file first, so a failed run never leaves a half-written output) ---
$tmpMp4 = Join-Path $OutDir ($Name + '.tmp.mp4')
$tmpJpg = Join-Path $OutDir ($Name + '.tmp.jpg')
Remove-Item -LiteralPath $tmpMp4, $tmpJpg -ErrorAction SilentlyContinue

# Single quotes inside the filter are ffmpeg's own quoting (they protect the commas).
$vf = "scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=$fpsArg"

$fpsShow = $fpsArg
if ($fpsArg -match '^(\d+)/(\d+)$') { $fpsShow = '{0:N2}' -f ([double]$Matches[1] / [double]$Matches[2]) }
Write-Host ("Encoding {0} -> {1}  (CRF {2}, {3} fps) ..." -f (Split-Path -Leaf $inPath), $mp4, $Crf, $fpsShow)
& $ffmpeg -hide_banner -loglevel error -nostdin -y `
    -i $inPath -map '0:v:0' -an `
    -vf $vf `
    -c:v libx264 -preset slow -crf $Crf -profile:v high -pix_fmt yuv420p `
    -movflags '+faststart' -map_metadata -1 -map_chapters -1 `
    $tmpMp4
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $tmpMp4)) {
    Remove-Item -LiteralPath $tmpMp4 -ErrorAction SilentlyContinue
    Fail 'ffmpeg failed to encode the video (see its message above).'
}

# --- poster at 1 s (fall back to the first frame for clips shorter than 1 s) -------------
foreach ($t in '1', '0') {
    & $ffmpeg -hide_banner -loglevel error -nostdin -y -ss $t -i $tmpMp4 -frames:v 1 -q:v 3 $tmpJpg
    if ((Test-Path -LiteralPath $tmpJpg) -and ((Get-Item -LiteralPath $tmpJpg).Length -gt 0)) { break }
}
if (-not (Test-Path -LiteralPath $tmpJpg)) {
    Remove-Item -LiteralPath $tmpMp4 -ErrorAction SilentlyContinue
    Fail 'ffmpeg could not write the poster frame.'
}

Move-Item -LiteralPath $tmpMp4 -Destination $mp4 -Force
Move-Item -LiteralPath $tmpJpg -Destination $jpg -Force

# --- report ------------------------------------------------------------------------------
$mb = (Get-Item -LiteralPath $mp4).Length / 1MB
$jpgKb = (Get-Item -LiteralPath $jpg).Length / 1KB
Write-Host ''
Write-Host ("  video : {0}  ({1:N1} MB)" -f $mp4, $mb)
Write-Host ("  poster: {0}  ({1:N0} KB)" -f $jpg, $jpgKb)
if ($ffprobe) {
    $info = & $ffprobe -v error -select_streams v:0 `
        -show_entries 'stream=codec_name,pix_fmt,width,height,avg_frame_rate:format=duration' `
        -of 'default=nw=1' $mp4
    Write-Host ('  probe : ' + (($info | Where-Object { $_ }) -join '  '))
}

if ($mb -gt 25) {
    Write-Warning ("{0:N1} MB is above 25 MB. Venue Wi-Fi may stall on it. Re-run with -Crf 28 -Force, or trim the clip." -f $mb)
}
elseif ($mb -gt 10) {
    Write-Host '  note  : above 10 MB. It still works (it syncs from GitHub), but Lovable cannot edit files that large; a smaller file loads faster on venue Wi-Fi.' -ForegroundColor Yellow
}

Write-Host ''
Write-Host 'Done. For the hosted site the files must end up in <site repo>\public\media (then commit and push).'
exit 0
