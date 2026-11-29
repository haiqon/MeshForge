# Register MESH FORGE in Claude Code (user scope). Reads the token from the extension user data dir.
# The token is passed to the CLI but never printed.
param([int]$Port = 55470, [string]$TokenFile = "")
if (-not $TokenFile) {
  $cands = @("$env:APPDATA\Blender Foundation\Blender\4.5\extensions\.user\user_default\meshforge\mcp_token.secret",
             "$env:LOCALAPPDATA\MeshForge\mcp_token.secret")
  $TokenFile = $cands | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $TokenFile) { throw "Token not found: start the MCP server once in Blender (N-panel > MESH FORGE > Start)" }
$token = (Get-Content $TokenFile -Raw).Trim()
$claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $claude) { $claude = (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\*\claude-code\*\*\claude.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1).FullName }
if (-not $claude) { throw "Claude Code CLI not found" }
& $claude mcp remove --scope user meshforge 2>$null | Out-Null
& $claude mcp add --transport http --scope user meshforge "http://127.0.0.1:$Port/mcp" --header "Authorization: Bearer $token"
exit $LASTEXITCODE
