<#
.SYNOPSIS
One-command local startup for all 4 services (Task 1 Python, Task 2 TypeScript, Task 3 Python, Web Console Next.js).
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

if (-not (Test-Path (Join-Path $Root ".env"))) {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
    Write-Host "Created .env from .env.example (set ANTHROPIC_API_KEY in .env for live Claude calls)." -ForegroundColor Yellow
}

# Load .env into current session
Get-Content (Join-Path $Root ".env") | ForEach-Object {
    if ($_ -match "^\s*([^#][^=]+)=(.*)$") {
        [Environment]::SetEnvironmentVariable($Matches[1].Trim(), $Matches[2].Trim(), "Process")
    }
}

Write-Host "Starting Task 1: Knowledge Brain (Python) on :8001..." -ForegroundColor Cyan
$p1 = Start-Process -FilePath "python" -ArgumentList "-m uvicorn app.main:app --host 0.0.0.0 --port 8001" -WorkingDirectory (Join-Path $Root "task1-knowledge-brain") -PassThru

Write-Host "Starting Task 2: Inbox Agent (TypeScript) on :8002..." -ForegroundColor Cyan
$p2 = Start-Process -FilePath "npm.cmd" -ArgumentList "run dev" -WorkingDirectory (Join-Path $Root "task2-inbox-agent") -PassThru

Write-Host "Starting Task 3: Meeting-to-Scope (Python) on :8003..." -ForegroundColor Cyan
$p3 = Start-Process -FilePath "python" -ArgumentList "-m uvicorn app.main:app --host 0.0.0.0 --port 8003" -WorkingDirectory (Join-Path $Root "task3-meeting-to-scope") -PassThru

Write-Host "Starting Unified Web Console (Next.js) on :3000..." -ForegroundColor Cyan
$p4 = Start-Process -FilePath "npm.cmd" -ArgumentList "run dev" -WorkingDirectory (Join-Path $Root "web-console") -PassThru

Write-Host "`nAll services started!" -ForegroundColor Green
Write-Host "  Web Console: http://localhost:3000"
Write-Host "  Task 1 API:  http://localhost:8001/docs"
Write-Host "  Task 2 API:  http://localhost:8002/health"
Write-Host "  Task 3 API:  http://localhost:8003/docs"
Write-Host "Press Ctrl+C or close this window to stop all services."

try {
    Wait-Process -Id $p1.Id, $p2.Id, $p3.Id, $p4.Id
} finally {
    foreach ($p in @($p1, $p2, $p3, $p4)) {
        if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    }
}
