<#
.SYNOPSIS
    Zero-token real-time background sync from E:\behavioral-playwright-main to Google Drive.
    Uses built-in Windows robocopy /MIR /MON:1 /MOT:1 (reliable across moves, deletes, and edits).
#>
param(
    [string]$Source = "E:\behavioral-playwright-main",
    [string]$Dest = "G:\My Drive\Behave\behavioral-playwright-main",
    [string]$LogFile = "$env:TEMP\behave_gdrive_sync.log"
)

$ErrorActionPreference = "Continue"
$ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $LogFile -Value "[$ts] Starting robocopy /MIR /MON:1 /MOT:1: $Source -> $Dest"

& robocopy $Source $Dest /MIR /MON:1 /MOT:1 /XD .git .venv __pycache__ .pytest_cache node_modules /XF GEMINI_FIX_PROMPT.md.gdoc /R:2 /W:2 /NP /NFL /NDL /NJH /NJS /LOG+:$LogFile
