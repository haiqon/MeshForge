# Run the full in-Blender test suite; JSON report in work/test_report.json
param([string]$Blender = "C:\Steam\steamapps\common\Blender\blender.exe", [string]$Filter = "")
$root = Split-Path -Parent $PSScriptRoot
$report = Join-Path $root "work\test_report.json"
$a = @("-b", "--factory-startup", "--python", (Join-Path $root "tools\run_blender_tests.py"), "--", "--report", $report)
if ($Filter) { $a += @("-k", $Filter) }
& $Blender @a
exit $LASTEXITCODE
