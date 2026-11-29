# Remove the MESH FORGE extension from your Blender user profile (user data in %LOCALAPPDATA%\MeshForge is kept).
param([string]$Blender = "C:\Steam\steamapps\common\Blender\blender.exe")
& $Blender --factory-startup --command extension remove meshforge
exit $LASTEXITCODE
