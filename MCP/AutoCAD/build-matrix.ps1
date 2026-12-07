param(
    [ValidateRange(2019, 2027)]
    [int[]]$Year = (2019..2027)
)

$ErrorActionPreference = 'Stop'
$project = Join-Path $PSScriptRoot 'plugin\AutoCAD.Agent.csproj'
$output = Join-Path $PSScriptRoot ('outputs\autocad-builds-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $output | Out-Null
$results = foreach ($release in ($Year | Sort-Object -Unique)) {
    $runtimes = switch ($release) {
        2025 { '8'; '10' }
        2026 { '8'; '10' }
        2027 { '10' }
        default { 'framework' }
    }
    foreach ($runtime in $runtimes) {
        $variant = Join-Path (Join-Path $output $release.ToString()) $runtime
        $log = Join-Path $output "$release-$runtime.log"
        $options = @("-p:AutoCADVersion=$release", '-p:UseAutoCADNuGet=true')
        if ($runtime -ne 'framework') { $options += "-p:AutoCADRuntime=$runtime" }
        & dotnet build $project -c Release --nologo -o $variant @options *> $log
        $built = $LASTEXITCODE -eq 0
        $dll = Join-Path $variant 'AutoCAD.Agent.dll'
        $built = $built -and (Test-Path -LiteralPath $dll -PathType Leaf)
        if ($built -and @(Get-ChildItem -LiteralPath $variant -Filter '*.dll' | Where-Object Name -ne 'AutoCAD.Agent.dll').Count) {
            $built = $false
            Add-Content -LiteralPath $log -Value 'Unexpected private assemblies in the AutoCAD plugin output.'
        }
        Write-Host "$release / $runtime / $(if ($built) { 'OK' } else { 'FAILED' })"
        if (!$built) { Get-Content -LiteralPath $log -Tail 14 | Out-Host }
        [pscustomobject]@{ year = $release; runtime = $runtime; built = $built; dll = if ($built) { $dll }; log = $log }
    }
}
ConvertTo-Json -InputObject @($results) | Set-Content -LiteralPath (Join-Path $output 'build-results.json') -Encoding UTF8
Write-Host "Build results in $output"
if ($results.built -contains $false) { throw 'At least one AutoCAD plugin build failed.' }
