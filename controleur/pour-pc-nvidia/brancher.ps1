param([ValidateSet('relais','direct')][string]$Vers = 'relais')
# Branche Hermes (9 config.yaml) et la Salle sur le relais du cluster (11500), ou les remet en direct sur Ollama (11434).
$de, $a = if ($Vers -eq 'relais') { '127.0.0.1:11434', '127.0.0.1:11500' } else { '127.0.0.1:11500', '127.0.0.1:11434' }
$h = "$env:LOCALAPPDATA\hermes"
$fichiers = @("$h\config.yaml") + (Get-ChildItem "$h\profiles" -Directory | % { "$($_.FullName)\config.yaml" } | ? { Test-Path $_ }) + @("$HOME\salle\salle.py")
$jour = Get-Date -Format 'yyyyMMdd-HHmm'
foreach ($f in $fichiers) {
  $t = [IO.File]::ReadAllText($f)
  $n = ([regex]::Matches($t, [regex]::Escape($de))).Count
  if ($n -eq 0) { "$f : rien a changer"; continue }
  Copy-Item $f "$f.avant-cluster-$jour"
  [IO.File]::WriteAllText($f, $t.Replace($de, $a), (New-Object Text.UTF8Encoding($false)))
  "$f : $n adresse(s) -> $a"
}
