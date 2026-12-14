# Désinstallation de Clawd (les fichiers et config.json restent en place)
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}
Unregister-ScheduledTask -TaskName "Clawd" -Confirm:$false -ErrorAction SilentlyContinue
Get-NetFirewallRule -DisplayName "Clawd*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*run_clawd.py*" -or $_.Name -eq "Clawd.exe" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host "Clawd est désinstallé (tâche planifiée, pare-feu et processus supprimés)." -ForegroundColor Green
Read-Host "Entrée pour fermer"
