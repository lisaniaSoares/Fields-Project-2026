# Baixa documentos oficiais da ANP para a pasta fontes_anp\
# Rode no PowerShell, na pasta onde quer guardar os arquivos:  .\baixar_fontes_anp.ps1
# Links verificados (apareceram em buscas): guia de leitura, secao 6 e relatorios de jan, abr, jun, ago e set/2026.
# Links por padrao (nao verificados): demais meses e secoes 1 a 5 do Anuario; se falharem, o script avisa.
$dest = "fontes_anp"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$base = "https://www.gov.br/anp/pt-br/centrais-de-conteudo"
$anuario = "$base/publicacoes/anuario-estatistico/arquivos-anuario-estatistico-2026"

$urls = @("$anuario/outras-pecas-documentais/guia-de-leitura-2026.pdf")
1..6 | ForEach-Object { $urls += "$anuario/secao-$_/secao-$_.doc" }
"janeiro","fevereiro","marco","abril","maio","junho","julho","agosto","setembro" |
  ForEach-Object { $urls += "$base/dados-estatisticos/de/re/2026/$_-2026.pdf" }

foreach ($u in $urls) {
  $f = Join-Path $dest ([IO.Path]::GetFileName($u))
  try {
    Invoke-WebRequest -Uri $u -OutFile $f -UseBasicParsing -UserAgent "Mozilla/5.0"
    "OK      $u"
  } catch {
    if (Test-Path $f) { Remove-Item $f }
    "FALHOU  $u  ->  $($_.Exception.Message)"
  }
}
"`nArquivos baixados:"
Get-ChildItem $dest | Select-Object Name, @{n='MB';e={[math]::Round($_.Length/1MB,2)}}
