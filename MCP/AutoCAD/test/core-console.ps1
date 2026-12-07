param(
    [ValidateRange(2019, 2027)]
    [int]$Year = 2024,
    [ValidateSet('8', '10')]
    [string]$Runtime,
    [string]$AutoCADDir,
    [string]$Template,
    [string]$PluginDll
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
if (!$AutoCADDir) { $AutoCADDir = Join-Path $env:ProgramW6432 "Autodesk\AutoCAD $Year" }
$console = Join-Path $AutoCADDir 'accoreconsole.exe'
$testHostProject = Join-Path $PSScriptRoot 'host\AutoCAD.Agent.TestHost.csproj'
$work = Join-Path $project ('outputs\core-test-' + [Guid]::NewGuid().ToString('N'))
$binaries = Join-Path $work 'bin'
if ($Year -in 2025, 2026 -and !$Runtime) {
    throw 'Specify -Runtime 8 or -Runtime 10 for AutoCAD 2025 and 2026 according to its update level.'
}
$options = @("-p:AutoCADVersion=$Year", "-p:AutoCADDir=$AutoCADDir")
if ($Runtime) { $options += "-p:AutoCADRuntime=$Runtime" }
$series = (& dotnet msbuild $testHostProject -nologo -getProperty:AutoCADSeries @options)
if ($LASTEXITCODE -ne 0 -or $series -notmatch '^\d+\.\d+$') { throw "Unable to resolve the build settings for AutoCAD $Year." }
if (!$Template) {
    $productData = Join-Path $env:LOCALAPPDATA "Autodesk\AutoCAD $Year\R$series"
    $Template = Get-ChildItem -LiteralPath $productData -Filter 'acadiso.dwt' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
}
if (!(Test-Path -LiteralPath $console -PathType Leaf) -or !$Template -or !(Test-Path -LiteralPath $Template -PathType Leaf)) {
    throw "AutoCAD $Year Core Console and an acadiso.dwt metric template are required. Pass -AutoCADDir or -Template as needed."
}

& dotnet build $testHostProject -c Release --nologo -o $binaries @options
if ($LASTEXITCODE -ne 0) { throw 'The AutoCAD test host failed to build.' }
if ($PluginDll) {
    $testPlugin = Join-Path $binaries 'AutoCAD.Agent.dll'
    Copy-Item -LiteralPath $PluginDll -Destination $testPlugin
    if ((Get-FileHash -LiteralPath $PluginDll).Hash -ne (Get-FileHash -LiteralPath $testPlugin).Hash) {
        throw 'The Core Console test plugin differs from the supplied build.'
    }
}

$isolate = Join-Path $work 'profile'
New-Item -ItemType Directory -Path $isolate -Force | Out-Null
$drawing = Join-Path $work 'input.dwg'
Copy-Item -LiteralPath $Template -Destination $drawing
$scriptFile = Join-Path $work 'test.scr'
$pluginFolder = $binaries.Replace('\', '/')
# Script trust applies only to the isolated Core Console profile.
@(
    ('(setvar "TRUSTEDPATHS" "{0}")' -f $pluginFolder)
    '_.NETLOAD'
    ('"{0}/AutoCAD.Agent.dll"' -f $pluginFolder)
    '_.NETLOAD'
    ('"{0}/AutoCAD.Agent.TestHost.dll"' -f $pluginFolder)
    'CADAGENTSTATUS'
    'CADAGENTTESTSERVE'
    '_.QUIT'
    '_N'
    ''
) | Set-Content -LiteralPath $scriptFile -Encoding Ascii

$savedOutput = $env:AUTOCAD_MCP_OUTPUT_DIR
$savedTestDir = $env:AUTOCAD_MCP_TEST_DIR
$process = $null
$stdout = Join-Path $work 'console.log'
$stderr = Join-Path $work 'error.log'
try {
    $env:AUTOCAD_MCP_OUTPUT_DIR = $work
    $env:AUTOCAD_MCP_TEST_DIR = $work
    $profileName = 'cadagent-' + [Guid]::NewGuid().ToString('N')
    $arguments = '/i "{0}" /s "{1}" /l en-US /isolate {2} "{3}"' -f $drawing, $scriptFile, $profileName, $isolate
    $launch = @{
        FilePath = $console
        ArgumentList = $arguments
        WorkingDirectory = $work
        WindowStyle = 'Hidden'
        RedirectStandardOutput = $stdout
        RedirectStandardError = $stderr
        PassThru = $true
    }
    $process = Start-Process @launch

    $ready = Join-Path $work 'ready'
    $deadline = [DateTime]::UtcNow.AddSeconds(55)
    while (!(Test-Path -LiteralPath $ready) -and !$process.HasExited -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 150
        $process.Refresh()
    }
    if (!(Test-Path -LiteralPath $ready)) { throw 'Core Console did not start the test bridge.' }

    & node (Join-Path $PSScriptRoot 'live.mjs') $process.Id 'four-hole-plate.dwg' $series
    if ($LASTEXITCODE -ne 0) { throw 'The MCP end-to-end test failed.' }
    Set-Content -LiteralPath (Join-Path $work 'done') -Value 'done'
    if (!$process.WaitForExit(12000)) { throw 'Core Console did not exit after verifying the DWG.' }
    $verified = Join-Path $work 'verified'
    if (!(Test-Path -LiteralPath $verified)) { throw 'Core Console could not reopen or verify the saved DWG.' }
    Get-Content -LiteralPath $verified
    Write-Output "Test artifacts are in $work"
} catch {
    if (Test-Path -LiteralPath $stdout) { Get-Content -LiteralPath $stdout -Encoding Unicode -Tail 55 }
    if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr -Tail 15 }
    throw
} finally {
    if ($process -and !$process.HasExited) {
        Set-Content -LiteralPath (Join-Path $work 'done') -Value 'done'
        if (!$process.WaitForExit(5000)) { $process.Kill() }
    }
    $env:AUTOCAD_MCP_OUTPUT_DIR = $savedOutput
    $env:AUTOCAD_MCP_TEST_DIR = $savedTestDir
}
