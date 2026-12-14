# Installation de Clawd sur Windows
#  - installe les modules Python optionnels (psutil, Pillow)
#  - ouvre le port 9090 dans le pare-feu (réseaux privés / domaine)
#  - crée une tâche planifiée qui lance Clawd à l'ouverture de session (sans fenêtre)
param([int]$Port = 0)
$ErrorActionPreference = "Stop"

# --- Élévation administrateur -------------------------------------------------
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host "Demande des droits administrateur..." -ForegroundColor Yellow
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($Port) { $argList += " -Port $Port" }
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit
}

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host ""
Write-Host "  Installation de Clawd depuis $Root" -ForegroundColor Cyan
Write-Host ""

# --- Python -------------------------------------------------------------------
$python = $null
try { $python = & py -3 -c "import sys; print(sys.executable)" 2>$null } catch { }
if (-not $python) { try { $python = & python -c "import sys; print(sys.executable)" 2>$null } catch { } }
if ($python) { $python = "$python".Trim() }
if (-not $python) {
    Write-Host "Python 3 est introuvable." -ForegroundColor Red
    Write-Host "Installe-le avec :  winget install Python.Python.3.12   puis relance ce script."
    Read-Host "Entrée pour quitter"; exit 1
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }
Write-Host "[1/5] Python : $python"

# --- Modules optionnels -------------------------------------------------------
Write-Host "[2/5] Installation de psutil et Pillow (optionnels)..."
& $python -m pip install --disable-pip-version-check -q -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { Write-Host "      (échec, Clawd fonctionnera en mode léger)" -ForegroundColor Yellow }

# --- Configuration ------------------------------------------------------------
if ($Port) { & $python -c "import json,pathlib;p=pathlib.Path('config.json');c=json.loads(p.read_text('utf-8')) if p.exists() else {};c['port']=$Port;p.write_text(json.dumps(c,indent=2),'utf-8')" }
$token = (& $python (Join-Path $Root "run_clawd.py") --show-token).Trim()
$cfg = Get-Content (Join-Path $Root "config.json") -Raw | ConvertFrom-Json
$Port = [int]$cfg.port
Write-Host "[3/5] Configuration : $Root\config.json (port $Port)"

# --- Pare-feu -----------------------------------------------------------------
Get-NetFirewallRule -DisplayName "Clawd*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "Clawd (port $Port)" -Direction Inbound -Protocol TCP -LocalPort $Port `
    -Action Allow -Profile Private,Domain | Out-Null
Write-Host "[4/5] Pare-feu : port $Port ouvert (réseaux privés et domaine uniquement)"

# --- Tâche planifiée ----------------------------------------------------------
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -like "*run_clawd.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$Root\run_clawd.py`"" -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName "Clawd" -Description "Clawd - agent PC pilotable sur le port $Port" `
    -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName "Clawd"
Write-Host "[5/5] Tâche planifiée « Clawd » créée et démarrée (se relance à chaque ouverture de session)"

# --- Résumé -------------------------------------------------------------------
Start-Sleep -Seconds 2
$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -ExpandProperty IPAddress
Write-Host ""
Write-Host "  Clawd est installé !" -ForegroundColor Green
Write-Host ""
Write-Host "  Sur ce PC        : http://localhost:$Port/#token=$token"
foreach ($ip in $ips) { Write-Host "  Depuis le réseau : http://${ip}:$Port/#token=$token" }
Write-Host ""
Write-Host "  Jeton d'accès    : $token" -ForegroundColor Yellow
Write-Host "  (garde-le secret : il donne le contrôle total de ce PC)"
Write-Host ""
Start-Process "http://localhost:$Port/#token=$token"
Read-Host "Entrée pour fermer"
