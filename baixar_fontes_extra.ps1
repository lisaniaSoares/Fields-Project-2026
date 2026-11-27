# Baixa as fontes de fontes_graphrag_extra.csv para a pasta fontes\, com o nome do id (S08.pdf, N13.html...).
# Rode na raiz do projeto:  powershell -ExecutionPolicy Bypass -File .\baixar_fontes_extra.ps1
# Linhas com usar_no_graphrag = nao sao puladas. O que falhar, abra no navegador e salve (Ctrl+S) com o nome do id.

$manifesto = "fontes_graphrag_extra.csv"
$dest = "fontes"
New-Item -ItemType Directory -Force -Path $dest | Out-Null

$linhas = Import-Csv -Path $manifesto -Delimiter ";" -Encoding UTF8
$ok = @(); $falhas = @()

foreach ($l in $linhas) {
  if ($l.usar_no_graphrag -like "n*") { continue }
  $ext = if ($l.url -match "\.pdf") { ".pdf" } else { ".html" }
  $arq = Join-Path $dest ($l.id + $ext)
  if (Test-Path $arq) { "JA EXISTE  $($l.id)"; continue }
  try {
    Invoke-WebRequest -Uri $l.url -OutFile $arq -UseBasicParsing -UserAgent "Mozilla/5.0" -TimeoutSec 60
    $kb = [math]::Round((Get-Item $arq).Length / 1KB, 1)
    if ($kb -lt 5) { $falhas += "$($l.id)  (arquivo pequeno: $kb KB; confira)  $($l.url)" }
    else { $ok += $l.id; "OK      $($l.id)  ($kb KB)" }
  } catch {
    if (Test-Path $arq) { Remove-Item $arq }
    $falhas += "$($l.id)  $($l.url)"
    "FALHOU  $($l.id)  ->  $($_.Exception.Message)"
  }
}

"`nBaixados: $($ok.Count)"
if ($falhas.Count) {
  "`nSalve manualmente (navegador, Ctrl+S, nome = id):"
  $falhas | ForEach-Object { "  $_" }
}