# Install dist/MESH_FORGE.zip into an isolated, empty Blender user profile, enable it, verify
# registration + MCP start/stop, then uninstall. Uses BLENDER_USER_RESOURCES so the real profile is untouched.
param([string]$Blender = "C:\Steam\steamapps\common\Blender\blender.exe",
      [string]$Zip = (Join-Path (Split-Path -Parent $PSScriptRoot) "dist\MESH_FORGE.zip"))
$ErrorActionPreference = "Continue"  # native stderr must not abort (PS 5.1)
$root = Split-Path -Parent $PSScriptRoot
$prof = Join-Path $env:TEMP ("meshforge_clean_" + [guid]::NewGuid().ToString("N").Substring(0,8))
New-Item -ItemType Directory -Force $prof | Out-Null
$env:BLENDER_USER_RESOURCES = $prof
$log = Join-Path $root "work\clean_profile"
New-Item -ItemType Directory -Force $log | Out-Null
& $Blender --factory-startup --command extension install-file -r user_default -e $Zip *>&1 | Tee-Object (Join-Path $log "install.log")
if ($LASTEXITCODE -ne 0) { throw "install failed" }
& $Blender -b --python (Join-Path $root "tools\verify_installed.py") -- (Join-Path $log "verify.json") *>&1 | Tee-Object (Join-Path $log "verify.log")
$code = $LASTEXITCODE
& $Blender --factory-startup --command extension remove meshforge *>&1 | Tee-Object (Join-Path $log "uninstall.log")
$left = Get-ChildItem -Recurse $prof -Filter "blender_manifest.toml" -ErrorAction SilentlyContinue | Where-Object { $_.FullName -match "meshforge" }
Write-Output ("leftover manifest after uninstall: " + [bool]$left)
Remove-Item -Recurse -Force $prof
if ($code -ne 0) { throw "verification failed ($code)" }
if ($left) { throw "uninstall left files" }
Write-Output "CLEAN PROFILE INSTALL/UNINSTALL: PASS"
