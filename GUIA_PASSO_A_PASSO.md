# Guia passo a passo — Fields-Project-2026

Arquitetura: **tabelas e números → grafo estruturado em Python + séries temporais**; **textos narrativos → GraphRAG**; **dólar e petróleo → APIs públicas**. O script `src\graphrag\responder.py` junta tudo e responde às 4 perguntas.

Rode tudo na raiz do repositório, com `conda activate fields_env`. Os scripts ficam organizados em `src\etl\`, `src\modelos\`, `src\analises\` e `src\graphrag\`.

## O que NÃO foi testado na minha máquina (teste você e me mande o erro)
- Comandos PowerShell e o `.ps1` de download (o ambiente onde escrevi não acessa gov.br).
- Gravação em Parquet (o script cai para CSV se não houver `pyarrow`; instale com `pip install pyarrow`).
- Endereços das APIs do BCB e do FRED (use `--testar`, Parte 4).
- O `settings_textos.yaml` contra o esquema real do GraphRAG 3.2.0 (use `--dry-run`, Parte 3).
- Nomes dos arquivos de prompt gerados pelo `prompt-tune`.

## Correções ao que eu disse antes
- Eu disse "35 semanas completas": errado. A primeira e a última semanas são parciais (a de 30/08/2026 só tem o dia 31/08). O código agora guarda a coluna `dias` e descarta semanas de fronteira.
- A série ICE do Brent que você enviou é **mensal**, não semanal. Para Q2/Q4 semanais, o FRED (diário) é melhor; offline, o código usa o mensal com aviso.
- O arquivo PTAX vem fora de ordem (o código ordena).
- O relatório cita preço de compra, mas a coluna está 100% vazia nos dados.
- O Anuário que você enviou tem só tabelas numéricas; GraphRAG precisa do texto corrido (prosa).

---
## Parte 1 — Baixar os arquivos para o GraphRAG
1. `pip install pypdf python-docx beautifulsoup4 requests pyarrow`
2. Baixe as fontes de texto: `powershell -ExecutionPolicy Bypass -File .\baixar_fontes_anp.ps1` (cria `fontes_anp\`). Se algum link falhar, abra no navegador e salve.
3. Notícias e atos oficiais: abra cada link de `fontes_graphrag.csv`, salve a página (Ctrl+S, HTML) em `fontes\` com o **id** da planilha (`N01.html`, `S01.pdf`…). Linhas com `usar_no_graphrag = nao` (tabelas) são ignoradas.
4. Converta para texto: `python src\etl\preparar_textos.py --manifesto fontes_graphrag.csv --saida GraphRAG\input`
   - O script informa convertidos, faltantes, PDFs escaneados e uma estimativa de chunks/chamadas ao LLM. Meta: algumas centenas de chunks, não 508 mil.

## Parte 2 — Reestruturar o projeto (GraphRAG × grafo Python)
1. Simulação: `python reestruturar_projeto.py` — leia a lista (tabelas a mover × textos a manter).
2. **Faça backup do cache antigo** (cópia da pasta) antes de aplicar.
3. Aplicar: `python reestruturar_projeto.py --aplicar`. Nada é apagado: tabelas vão para `data\raw\tabelas_legado_graphrag`, cache/output/logs antigos para `GraphRAG\_legado_tabelas`, e o `.gitignore` é atualizado.
4. Repositório público: se já enviou `GraphRAG/input` ao GitHub, rode `git rm -r --cached GraphRAG/input` e faça commit (o `.gitignore` sozinho não remove).
5. Coloque os CSVs de preço em `data\raw\pt1`, `data\raw\pt2` (e `data\raw\anuario`, `data\external`).
6. Construa o grafo estruturado:
   `python src\graphrag\build_fuel_graph.py data\raw\pt1 data\raw\pt2 --out data\processed\grafo`
   Gera nós (região, estado, município, revenda por CNPJ, bandeira, produto), arestas, `precos`, `preco_municipio_mes`, `preco_municipio_semana` (com `dias`), `grafo.graphml` e `relatorio.md`.

## Parte 3 — Reestruturar os arquivos do GraphRAG
1. Substitua `GraphRAG\settings.yaml` por `settings_textos.yaml` (renomeie). Ajuste `requests_per_period` a ~90% do limite do seu plano Agnes.
2. `GraphRAG\.env` a partir de `.env.example`, com a chave real (nunca no Git).
3. Ollama ligado (`ollama serve`; modelo `nomic-embed-text`).
4. Valide: `graphrag index --root GraphRAG --dry-run`. Se reclamar de uma chave, remova-a e me envie a mensagem.
5. Ajuste de prompts ao domínio: `graphrag prompt-tune --root GraphRAG --domain "preços de combustíveis, tributos e política de preços no Brasil" --language Portuguese --output GraphRAG\prompts_tuned`; confira os nomes dos arquivos gerados e aponte o `settings.yaml` para eles.
6. **Amostra primeiro**: deixe só 2–3 textos em `input\`, rode `graphrag index --root GraphRAG`, teste uma consulta (`graphrag query --root GraphRAG --method global --query "..."`), e só então coloque o resto.

## Parte 4 — Conectar aos dados públicos e responder
1. Teste as APIs: `python src\etl\conectores_apis.py --testar` (PTAX/BCB e Brent/FRED). Se falhar, o código usa seus CSVs locais.
2. Baixe cópia local: `python src\etl\conectores_apis.py --baixar --inicio 2026-01-01 --pasta data\external`
3. Responda:
   - `python src\graphrag\responder.py --pergunta 1 --semanal data\processed\grafo\preco_municipio_semana.parquet`
   - Perguntas 2 e 4: acrescente `--ptax-csv ... --brent-csv ...` se estiver offline; `--com-graphrag` para incluir o contexto narrativo; `--llm` para o Agnes redigir a resposta.
   - Previsão: `--semana-alvo AAAA-MM-DD` (domingo de início). Sem ele, mostra as 2 semanas após a última completa.
4. Ressalvas: o previsor é um baseline (último valor/média/deriva) com intervalo de ~80%; correlação não é causalidade; março/2026 é uma quebra estrutural (petróleo +63%, diesel Petrobras +R$ 0,38/L em 14/03, PIS/Cofins zerados com subvenção, mudanças de ICMS).

## Perguntas em aberto para você
- Onde está o texto corrido do Anuário (PDF/DOC)? E há Brent diário/semanal?
- `Dados\Treinamento\`: qual período?
- Diesel = "DIESEL" ou "DIESEL S10"? "Gasolina C" = `GASOLINA` (comum)?
- Qual é a "próxima semana" de referência (os dados terminam em 31/08/2026)?
