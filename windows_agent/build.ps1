param(
    [string]$Version = "",
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $Version) {
    $Version = (Get-Content (Join-Path $PSScriptRoot "version.py") | Where-Object { $_ -match '^VERSION\s*=' } | Select-Object -First 1) -replace '^VERSION\s*=\s*["'']([^"'']+)["''].*$', '$1'
}
if ($Version -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
    throw "Version must use stable MAJOR.MINOR.PATCH form"
}
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = (Get-Command python).Source }
$dist = Join-Path $repo "dist"
if (([IO.Path]::GetFullPath($dist)).TrimEnd('\') -ne ([IO.Path]::GetFullPath((Join-Path $repo "dist"))).TrimEnd('\')) {
    throw "Refusing to clean an unexpected build path"
}
if (Test-Path -LiteralPath $dist) {
    $resolvedDist = (Resolve-Path -LiteralPath $dist).Path
    if (-not $resolvedDist.StartsWith($repo + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove build output outside the repository"
    }
    Remove-Item -LiteralPath $resolvedDist -Recurse -Force
}
New-Item -ItemType Directory -Path $dist | Out-Null
Push-Location $repo
try {
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed --name Gaze --add-data "windows_agent/icons:windows_agent/icons" --paths $repo windows_agent\run.pyw
    if ($LASTEXITCODE -ne 0) { throw "Building Gaze.exe failed" }
    $archive = & $python -m PyInstaller.utils.cliutils.archive_viewer -l (Join-Path $dist "Gaze.exe")
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect Gaze.exe" }
    $listing = ($archive -join "`n").Replace('\\', '\')
    foreach ($icon in Get-ChildItem windows_agent/icons -File) {
        if (-not $listing.Contains("windows_agent\icons\$($icon.Name)'")) {
            throw "Missing agent icon in Gaze.exe: $($icon.Name)"
        }
    }
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed --name GazeLauncher --paths $repo windows_agent\bootstrap.py
    if ($LASTEXITCODE -ne 0) { throw "Building GazeLauncher.exe failed" }
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed --name GazeUpdate --paths $repo windows_agent\update_helper.py
    if ($LASTEXITCODE -ne 0) { throw "Building GazeUpdate.exe failed" }

    $packageName = "gaze-agent-$Version-windows-x64.zip"
    Compress-Archive -LiteralPath (Join-Path $dist "Gaze.exe") -DestinationPath (Join-Path $dist $packageName)
    $manifest = [ordered]@{
        version = $Version
        tag = "agent-v$Version"
        asset = $packageName
        compatibility = [ordered]@{
            api = [ordered]@{ min = 1; max = 1 }
            local_data_format = 1
        }
    }
    $manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $dist "gaze-agent-release.json") -Encoding utf8NoBOM

    if (-not $SkipInstaller) {
        $isccCommand = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        $iscc = if ($isccCommand) { $isccCommand.Source } else { $null }
        if (-not $iscc) {
            $candidate = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
            if (Test-Path $candidate) { $iscc = $candidate }
        }
        if (-not $iscc) {
            $candidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
            if (Test-Path $candidate) { $iscc = $candidate }
        }
        if (-not $iscc) { throw "Inno Setup ISCC.exe is required; install JRSoftware.InnoSetup or use -SkipInstaller" }
        & $iscc "/DAppVersion=$Version" "/DAgentExe=$($dist)\Gaze.exe" "/DLauncherExe=$($dist)\GazeLauncher.exe" "/DUpdateExe=$($dist)\GazeUpdate.exe" "/DOutputDir=$dist" windows_agent\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "Compiling the per-user installer failed" }
    }
    Write-Host "Built Windows agent $Version in $dist"
} finally {
    Pop-Location
}
