# Install dist/MESH_FORGE.zip into YOUR Blender user profile (user_default repository) and enable it.
param([string]$Blender = "C:\Steam\steamapps\common\Blender\blender.exe")
$root = Split-Path -Parent $PSScriptRoot
& $Blender --factory-startup --command extension install-file -r user_default -e (Join-Path $root "dist\MESH_FORGE.zip")
exit $LASTEXITCODE
