param(
    [Parameter(Mandatory)][string]$SdkRoot,
    [Parameter(Mandatory)][string]$CreoCommonFiles
)

$ErrorActionPreference = 'Stop'
$sdk = (Resolve-Path -LiteralPath $SdkRoot).Path
$common = (Resolve-Path -LiteralPath $CreoCommonFiles).Path
$proComm = Get-Item -LiteralPath (Join-Path $common 'x86e_win64/obj/pro_comm_msg.exe')
$includes = Join-Path $sdk 'includes'
$libraries = Join-Path $sdk 'x86e_win64/obj'
$project = Split-Path -Parent $PSScriptRoot
$output = Join-Path $project 'build/native'
New-Item -ItemType Directory -Path $output -Force | Out-Null
$compiler = Get-Command cl.exe -ErrorAction Stop
$runner = Join-Path $output 'creo_skeleton.exe'

$toolkitLibs = @('ptasyncmd.lib', 'protkmd_NU.lib', 'ucore.lib', 'udata.lib') | ForEach-Object {
    (Get-Item -LiteralPath (Join-Path $libraries $_)).FullName
}
$windowsLibs = @('ws2_32.lib', 'mpr.lib', 'netapi32.lib', 'psapi.lib', 'advapi32.lib',
    'user32.lib', 'shell32.lib', 'gdi32.lib', 'ole32.lib', 'oleaut32.lib', 'winspool.lib')
$objects = foreach ($unit in @('skeleton', 'geometry', 'json_mini', 'modeling')) {
    $object = Join-Path $output "$unit.obj"
    & $compiler.Source /nologo /TC /c /std:c11 /O2 /MD "/I$includes" "/Fo$object" (Join-Path $PSScriptRoot "$unit.c") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Creo Toolkit compilation failed for $unit with exit code $LASTEXITCODE." }
    $object
}
& $compiler.Source /nologo /MD "/Fe$runner" $objects /link $toolkitLibs $windowsLibs
if ($LASTEXITCODE -ne 0) { throw "Creo Toolkit linking failed with exit code $LASTEXITCODE." }

$importTable = & (Get-Command dumpbin.exe -ErrorAction Stop).Source /nologo /dependents $runner
$runtimeMatch = [regex]::Match(($importTable -join [Environment]::NewLine), '(?im)^\s*ucore(\d*)\.dll\s*$')
if ($runtimeMatch.Success) {
    $generation = $runtimeMatch.Groups[1].Value
    foreach ($name in @("ucore$generation.dll", "udata$generation.dll")) {
        $library = Join-Path $common "x86e_win64/lib/$name"
        if (-not (Test-Path -LiteralPath $library -PathType Leaf)) {
            $library = Join-Path $common "x86e_win64/obj/$name"
        }
        Copy-Item -LiteralPath $library -Destination $output -Force
    }
}

$protocol = & $runner protocol
if ($LASTEXITCODE -ne 0) { throw 'The compiled Creo Toolkit helper could not run.' }
$protocol = ($protocol | ConvertFrom-Json).protocol
@{ pro_comm_msg_exe = $proComm.FullName; protocol = $protocol } | ConvertTo-Json -Compress |
    Set-Content -LiteralPath (Join-Path $output 'creo_skeleton.json') -Encoding UTF8
Write-Output $runner
