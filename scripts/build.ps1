# Build dist/MESH_FORGE.zip with Blender's official extension builder, then validate it.
param([string]$Blender = "C:\Steam\steamapps\common\Blender\blender.exe")
$ErrorActionPreference = "Continue"  # native stderr must not abort (PS 5.1)
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root "src\meshforge"
$dist = Join-Path $root "dist"
New-Item -ItemType Directory -Force $dist | Out-Null
Get-ChildItem $src -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
Remove-Item (Join-Path $dist "*.zip") -ErrorAction SilentlyContinue
& $Blender --factory-startup --command extension build --source-dir $src --output-dir $dist
if ($LASTEXITCODE -ne 0) { throw "extension build failed" }
$built = Get-ChildItem $dist -Filter "meshforge-*.zip" | Select-Object -First 1
Move-Item $built.FullName (Join-Path $dist "MESH_FORGE.zip") -Force
& $Blender --factory-startup --command extension validate (Join-Path $dist "MESH_FORGE.zip")
if ($LASTEXITCODE -ne 0) { throw "extension validate failed" }
Get-FileHash (Join-Path $dist "MESH_FORGE.zip") -Algorithm SHA256 | Format-List
