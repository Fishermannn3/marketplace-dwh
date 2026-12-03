# Резервная копия базы mpdwh: pg_dump в сжатом формате на диск D: (другой физический диск, чем C:)
# Запуск:  powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
# Хранятся последние 14 копий. Восстановление — docs\runbook.md, раздел «Восстановить из копии».
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dest = 'D:\backup\db'
New-Item -ItemType Directory -Force $dest | Out-Null

Get-Content "$root\.env" | Where-Object { $_ -match '^(PG\w+)=(.*)$' } | ForEach-Object {
    Set-Item -Path "env:$($Matches[1])" -Value $Matches[2]
}
$file = Join-Path $dest ("dwh_{0:yyyy-MM-dd_HHmm}.dump" -f (Get-Date))
& 'C:\Program Files\PostgreSQL\17\bin\pg_dump.exe' --format=custom --compress=6 --file=$file $env:PGDATABASE
if ($LASTEXITCODE -ne 0) { throw "pg_dump завершился с кодом $LASTEXITCODE" }

Get-ChildItem $dest -Filter 'dwh_*.dump' | Sort-Object LastWriteTime -Descending | Select-Object -Skip 14 | Remove-Item
"{0}  {1:N1} MB" -f $file, ((Get-Item $file).Length / 1MB)
