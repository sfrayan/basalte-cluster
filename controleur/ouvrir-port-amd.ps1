# Réserve l'IA de PC-AMD (Ollama, port 11434) à PC-NVIDIA, et à lui seul.
# A lancer sur PC-AMD : clic droit > « Exécuter avec PowerShell », puis accepter la demande de Windows.
#
# Aujourd'hui, deux règles « ollama.exe » créées par Windows laissent N'IMPORTE QUEL appareil du réseau
# joindre Ollama quand il tourne. Ce script les DÉSACTIVE (sans les supprimer) et en crée une seule,
# limitée à PC-NVIDIA.
# Pour revenir en arrière :
#   Remove-NetFirewallRule -DisplayName 'Basalte - IA de PC-AMD pour PC-NVIDIA'
#   Get-NetFirewallRule -DisplayName 'ollama.exe' | Enable-NetFirewallRule

param([string]$Ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")

$nom = 'Basalte - IA de PC-AMD pour PC-NVIDIA'
$pcNvidia = '192.168.1.10'

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Ollama `"$Ollama`""
    exit
}

# 1. Les règles ouvertes à tout le réseau : désactivées.
Get-NetFirewallApplicationFilter | Where-Object Program -like '*\ollama\ollama.exe' |
    Get-NetFirewallRule | Where-Object DisplayName -ne $nom | ForEach-Object {
        Disable-NetFirewallRule -Name $_.Name
        Write-Host "Désactivée : $($_.DisplayName) ($($_.Profile))"
    }

# 2. La seule règle qui reste : PC-NVIDIA, TCP 11434.
Get-NetFirewallRule -DisplayName $nom -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $nom -Direction Inbound -Action Allow -Protocol TCP -LocalPort 11434 `
    -RemoteAddress $pcNvidia -Program $Ollama -Profile Any `
    -Description "Seul PC-NVIDIA ($pcNvidia) peut joindre Ollama sur PC-AMD. Créée pour le cluster Basalte." | Out-Null

Write-Host ""
Write-Host "Fait : seul PC-NVIDIA ($pcNvidia) peut joindre l'IA de PC-AMD." -ForegroundColor Green
Start-Sleep 8
