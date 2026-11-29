# Check a running MESH FORGE MCP server (Blender GUI or headless) using the stdlib client.
param([string]$Config = (Join-Path $env:LOCALAPPDATA "MeshForge\mcp_config.json"))
$root = Split-Path -Parent $PSScriptRoot
& "C:\Steam\steamapps\common\Blender\4.5\python\bin\python.exe" -I (Join-Path $root "tools\mcp_client.py") $Config meshforge_ping "{}" meshforge_status "{}"
exit $LASTEXITCODE
