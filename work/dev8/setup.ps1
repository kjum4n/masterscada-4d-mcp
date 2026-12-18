[CmdletBinding()]
param([Parameter(Mandatory)][string]$OfflineSeed, [Parameter(Mandatory)][string]$DemoZip)
$ErrorActionPreference='Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $base=$OfflineSeed
    $b=Join-Path $base 'bin'
    $zip=$DemoZip
    foreach($path in @($base,$zip,$PSScriptRoot)){
        if ($path -notmatch '^[A-Za-z]:[\\/]'){throw 'Only absolute local paths are supported'}
    }
    $hash='15D2F89C756B84ACC32A96883767FFC41886C53085050A01A213A21426D750F9'
    if ((Get-FileHash -LiteralPath $zip).Hash -ne $hash -or (Get-Item "$b\ms4d.exe").VersionInfo.FileVersion -ne '1.3.10.34027'){throw 'Unexpected archive or build'}
    if (Test-Path lab){throw 'Use a fresh directory without lab'}
    if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)){throw '.NET SDK required'}
    if (-not (dotnet --list-runtimes | Select-String '^Microsoft.WindowsDesktop.App 8\.')){throw 'Windows Desktop Runtime 8 x64 required'}
    New-Item -ItemType Directory -Path lab/bin,lab/user,lab/demo,lab/jobs,lab/archives | Out-Null
    foreach($dir in 'fixtures','results'){if(-not (Test-Path $dir)){New-Item -ItemType Directory -Path $dir | Out-Null}}
    Copy-Item -LiteralPath "$base\Configs" -Destination lab -Recurse
    Get-ChildItem -LiteralPath $b -File | Where-Object Name -NotLike 'Probe.*' | Copy-Item -Destination lab/bin
    foreach($n in 'Config','fb_x64','Localization','ru','en','runtimes','MasterPLC'){
        Copy-Item -LiteralPath "$b\$n" -Destination lab/bin -Recurse
    }
    foreach($n in 'Library','Templates'){
        if(-not (Test-Path "lab/bin/MasterPLC/Config/$n")){
            Copy-Item -LiteralPath "lab/Configs/MasterPLC/Config/$n" -Destination lab/bin/MasterPLC/Config -Recurse
        }
    }
    Copy-Item lab/bin/runtimes/win-x64/native/*.dll lab/bin -Force
    Expand-Archive -LiteralPath $zip -DestinationPath lab/demo
    dotnet build host -o lab/bin --nologo -v:q -p:NuGetAudit=false --source "$PSScriptRoot/lab/bin" > build.log
    if($LASTEXITCODE){throw 'Build failed. Check build.log and local .NET 8 targeting packs'}
    Push-Location lab/bin
    try {
        dotnet Probe.dll baseline > ../../baseline.log
        if($LASTEXITCODE){throw 'Probe baseline failed'}
    } finally { Pop-Location }
    Copy-Item lab/demo/Examples lab/baseline -Recurse
    if ((Get-FileHash -LiteralPath $zip).Hash -ne $hash){throw 'Archive changed'}
    $hex = (Get-FileHash lab/baseline/Examples.fdb).Hash + (Get-FileHash lab/baseline/info.xml).Hash
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $digest = $sha.ComputeHash([System.Text.Encoding]::ASCII.GetBytes($hex.ToLowerInvariant()))
        ([BitConverter]::ToString($digest)).Replace('-','').ToLowerInvariant() | Set-Content lab/baseline.sha256 -Encoding ascii
    } finally { $sha.Dispose() }
    'baseline' | Set-Content lab/current.txt -Encoding ascii
    Write-Output 'Examples ready'
} finally { Pop-Location }
