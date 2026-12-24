<#
.SYNOPSIS
    安全在线备份网关 SQLite 数据库（反馈与审计台账）并清理 14 天前旧备份（F19）。
#>
param(
    [string]$DbPath,
    [string]$BackupDir = "data\backups",
    [ValidateRange(1,3650)][int]$RetainDays = 14
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

if (-not $DbPath) {
    $DbPath = $env:GATEWAY_DB_PATH
    $Config = Join-Path $ProjectRoot ".env"
    if (-not $DbPath -and (Test-Path -LiteralPath $Config)) {
        foreach ($Line in Get-Content -LiteralPath $Config -Encoding UTF8) {
            if ($Line -match '^\s*GATEWAY_DB_PATH\s*=\s*(.+?)\s*$') {
                $DbPath = $Matches[1].Trim('"').Trim("'")
            }
        }
    }
    if (-not $DbPath) { $DbPath = "data\gateway.db" }
}
$FullDb = if ([System.IO.Path]::IsPathRooted($DbPath)) { $DbPath } else { Join-Path $ProjectRoot $DbPath }
$FullBackupDir = if ([System.IO.Path]::IsPathRooted($BackupDir)) { $BackupDir } else { Join-Path $ProjectRoot $BackupDir }

if (-not (Test-Path -LiteralPath $FullDb -PathType Leaf)) {
    throw "BACKUP_FAILED: Database not found at $FullDb"
}

New-Item -ItemType Directory -Force -Path $FullBackupDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss_fff"
$DestFile = Join-Path $FullBackupDir ("gateway_" + $Stamp + ".db")

$Program = @'
import pathlib, sqlite3, sys
from contextlib import closing
source, dest = map(pathlib.Path, sys.argv[1:])
part = dest.with_suffix(".partial")
with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
    with closing(sqlite3.connect(str(part))) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("Integrity check failed")
        for table in ("feedback", "audit_logs"):
            dst.execute("SELECT 1 FROM " + table + " LIMIT 1")
part.replace(dest)
'@
$Program | & $PythonExe - $FullDb $DestFile
if ($LASTEXITCODE -ne 0) {
    throw "SQLite online backup failed"
}

$Cutoff = (Get-Date).AddDays(-$RetainDays)
Get-ChildItem -LiteralPath $FullBackupDir -Filter "gateway_*.db" -File |
    Where-Object { $_.Name -match '^gateway_\d{8}_\d{6}(_\d{3})?\.db$' -and $_.LastWriteTime -lt $Cutoff } |
    Remove-Item -Force

Write-Output "BACKUP_OK: $DestFile"
