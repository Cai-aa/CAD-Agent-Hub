param(
    [string]$AutoCADDir = 'C:\Program Files\Autodesk\AutoCAD 2024',
    [string]$Template
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$console = Join-Path $AutoCADDir 'accoreconsole.exe'
$testHostProject = Join-Path $PSScriptRoot 'host\AutoCAD.Agent.TestHost.csproj'
$binaries = Join-Path $PSScriptRoot 'host\bin\Release\net48'
$work = Join-Path $project ('outputs\core-test-' + [Guid]::NewGuid().ToString('N'))
if (!$Template) {
    $productData = Join-Path $env:LOCALAPPDATA 'Autodesk\AutoCAD 2024\R24.3'
    $Template = Get-ChildItem -LiteralPath $productData -Filter 'acadiso.dwt' -Recurse |
        Select-Object -First 1 -ExpandProperty FullName
}
if (!(Test-Path -LiteralPath $console -PathType Leaf) -or !$Template -or !(Test-Path -LiteralPath $Template -PathType Leaf)) {
    throw 'AutoCAD 2024 Core Console and an acadiso.dwt metric template are required. Pass -AutoCADDir or -Template as needed.'
}

& dotnet build $testHostProject -c Release --nologo "-p:AutoCADDir=$AutoCADDir"
if ($LASTEXITCODE -ne 0) { throw 'The AutoCAD test host failed to build.' }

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

    & node (Join-Path $PSScriptRoot 'live.mjs') $process.Id 'four-hole-plate.dwg'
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
