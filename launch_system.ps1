param(
    [switch]$NoOpen
)

$ErrorActionPreference = 'Stop'
$projectRoot = Join-Path $PSScriptRoot 'latest-interface\sim_gen'
$appPath = Join-Path $projectRoot 'gui\app.py'
$logRoot = Join-Path $projectRoot 'output\gui_service'
$systemUrl = 'http://127.0.0.1:8001/portal'

function Test-SystemReady {
    try {
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8001/api/me' `
            -UseBasicParsing -TimeoutSec 2
        return $response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

if (-not (Test-Path -LiteralPath $appPath)) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        "System entry was not found:`n$appPath",
        'Low-altitude detection system'
    ) | Out-Null
    exit 1
}

if (-not (Test-SystemReady)) {
    $pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($pythonCommand) {
            $pythonPath = $pythonCommand.Source
        }
        elseif (Test-Path -LiteralPath 'C:\miniconda3\python.exe') {
            $pythonPath = 'C:\miniconda3\python.exe'
        }
        else {
            Add-Type -AssemblyName PresentationFramework
            [System.Windows.MessageBox]::Show(
                'Python was not found. Please install Python 3.10 or later.',
                'Low-altitude detection system'
            ) | Out-Null
            exit 1
        }
    }

    New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
    $env:SIMGEN_GUI_NOBROWSER = '1'
    Start-Process -FilePath $pythonPath `
        -ArgumentList 'gui/app.py' `
        -WorkingDirectory $projectRoot `
        -RedirectStandardOutput (Join-Path $logRoot 'stdout.log') `
        -RedirectStandardError (Join-Path $logRoot 'stderr.log') `
        -WindowStyle Hidden | Out-Null

    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline -and -not (Test-SystemReady)) {
        Start-Sleep -Milliseconds 500
    }

    if (-not (Test-SystemReady)) {
        Add-Type -AssemblyName PresentationFramework
        [System.Windows.MessageBox]::Show(
            "The system failed to start. Check the log directory:`n$logRoot",
            'Low-altitude detection system'
        ) | Out-Null
        exit 1
    }
}

if (-not $NoOpen) {
    Start-Process $systemUrl
}

Write-Output "READY $systemUrl"
