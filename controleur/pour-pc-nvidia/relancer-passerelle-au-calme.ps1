# Attend un moment calme (carte graphique au repos pendant 90 s), puis relance
# la passerelle Hermes pour qu'elle relise sa config (adresse du relais du cluster). Abandonne après 3 h.
$log = 'C:\Users\AI\kit-cluster\journaux\bascule-hermes.log'
function Noter($m) { Add-Content $log -Encoding UTF8 -Value "$(Get-Date -Format 'dd/MM HH:mm:ss') $m" }
Noter "attente d'un moment calme"
$calme = 0; $fin = (Get-Date).AddHours(3)
while ((Get-Date) -lt $fin) {
  # Les connexions de Hermes vers Ollama restent ouvertes même au repos : on regarde plutôt
  # si la carte graphique calcule (Ollama qui répond = carte à plus de 15 %).
  $charge = [int](nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits)
  $occupe = $charge -gt 15
  if ($occupe) { $calme = 0 } else { $calme += 10 }
  if ($calme -ge 90) { break }
  Start-Sleep 10
}
if ($calme -lt 90) { Noter "pas de moment calme en 3 h : rien fait"; exit }
Noter "calme : arret de la passerelle"
& "$env:LOCALAPPDATA\hermes\bin\hermes.exe" gateway stop 2>&1 | ForEach-Object { Noter "  $_" }
Start-Sleep 5
schtasks /Run /TN Hermes_Gateway | Out-Null
Start-Sleep 20
$g = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'hermes_cli.main gateway run' }
Noter ("passerelle relancee : " + ($(if ($g) { "en marche (pid $($g.ProcessId -join ','))" } else { "PAS EN MARCHE" })))
