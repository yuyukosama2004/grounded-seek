$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = $env:GROUNDED_SEEK_PYTHON
if (-not $python) {
    $python = Join-Path $root "backend\.venv\Scripts\python.exe"
}
if (-not (Get-Command $python -ErrorAction SilentlyContinue)) {
    throw "Missing GroundedSeek Python interpreter: $python"
}

$requests = @(
    '{"jsonrpc":"2.0","id":1,"method":"initialize"}',
    '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
)
$responses = $requests | & $python -m app.mcp_server | ForEach-Object { $_ | ConvertFrom-Json }
if ($responses.Count -ne 2 -or $responses[0].result.serverInfo.name -ne "grounded-seek") {
    throw "GroundedSeek MCP initialization failed."
}
if ($responses[1].result.tools.name -notcontains "research_start") {
    throw "GroundedSeek MCP tool discovery failed."
}
Write-Output "GroundedSeek MCP stdio smoke test passed."
