# Relatório de execução GraphRAG — L-BIP

## Ambiente

- O terminal não iniciou com um ambiente virtual ativo. O Conda `fields_env` descrito em `environment.yml` não está disponível nesta máquina.
- A execução usou o ambiente do projeto `.venv` (Python 3.11.9, GraphRAG 3.2.0), pelo caminho explícito do executável.
- Para ativá-lo manualmente no PowerShell, a partir da raiz do repositório: `.\.venv\Scripts\Activate.ps1`.

## 1. Arquivos alterados ou criados

- `GraphRAG/preparar_e_orquestrar.py` — substitui a exportação linha a linha por agregações mensais; filtra dados para 2023–2025; seleciona PDFs pelo nome do arquivo (`path.name`), não pelo caminho completo; converte no máximo três PDFs elegíveis e valida conteúdo/limite de tamanho.
- `GraphRAG/input/resumo_mensal_2023_2025.txt` — resumo gerado pela ETL; 8.118 bytes.
- `GraphRAG/input/pdf_1_anp_sintese_precos_2024.txt`, `pdf_2_petrobras_estrategia_comercial_2023.txt` e `pdf_3_sefaz_tributacao_combustiveis_2023.txt` — textos extraídos dos três PDFs elegíveis, todos abaixo de 10 KiB.
- `GraphRAG/logs/indexing-engine.log` — log criado pela tentativa de indexação; registra a falha de autenticação.
- `GraphRAG/RELATORIO_EXECUCAO_GRAPHRAG.md` — este relatório.

## 2. Auditoria de dados (sem vazamento)

- Fontes em `Dados_Brutos_Oil_Gas/Treinamento`: **113 CSVs e 3 PDFs**.
- Arquivo(s) incluído(s) em `GraphRAG/input/`:

  | Arquivo | Tamanho |
  |---|---:|
  | `resumo_mensal_2023_2025.txt` | 8.118 bytes (7,93 KiB) |
  | `pdf_1_anp_sintese_precos_2024.txt` | 6.316 bytes |
  | `pdf_2_petrobras_estrategia_comercial_2023.txt` | 5.412 bytes |
  | `pdf_3_sefaz_tributacao_combustiveis_2023.txt` | 6.353 bytes |

- O resumo contém **208 registros mensais** para gasolina, etanol, diesel, GLP P13, GNV, dólar PTAX e petróleo ICE.
- As datas das linhas do resumo ficam entre 2023 e 2025. A auditoria do arquivo confirmou zero ocorrências de `2026`.
- Dados de 2026 encontrados nas fontes (175 cotações PTAX e 8 registros ICE) foram excluídos pelo filtro de datas. Os três PDFs elegíveis foram convertidos; a validação não encontrou `2026` no texto de entrada.
- A entrada contém somente `.txt`, todos abaixo do limite de 10 KiB.

## 3. Comandos executados e status

| Comando/ação | Status |
|---|---|
| Primeira execução do script antigo, a partir de `GraphRAG/` | **Erro** — faltava `llama_index`; o processamento linha a linha foi substituído. |
| Primeira execução da versão atualizada da ETL | **Erro** — a saída com emoji não era compatível com a codificação do console Windows; as mensagens foram ajustadas. |
| `& .\.venv\Scripts\python.exe .\GraphRAG\preparar_e_orquestrar.py` | **Sucesso** — 208 registros mensais; um `.txt` de 8.118 bytes; nenhum PDF encontrado. |
| `& 'C:\Users\olive\OneDrive\Attachments\Fields-Project-2026\.venv\Scripts\python.exe' '.\GraphRAG\preparar_e_orquestrar.py'` após corrigir o filtro dos PDFs | **Sucesso** — 3 PDFs convertidos; 4 arquivos `.txt` em `input/`; zero ocorrências de 2026. |
| Auditoria de `GraphRAG/input/` (arquivos, tamanhos e busca por `2026`) | **Sucesso** — um `.txt`, nenhum arquivo maior que 10 KiB, nenhuma ocorrência de 2026. |
| `Push-Location .\GraphRAG; & ..\.venv\Scripts\graphrag.exe index --root .; Pop-Location` | **Erro (exit code 1)** após **211,6 segundos**. |
| `git diff --check` e validação de sintaxe Python | **Sucesso**. |

## 4. Resultado da indexação

- A indexação **não concluiu**. O modelo `default_completion_model` retornou `AuthenticationError: Invalid token` (request ID `2026112009422787300185kwrw6pyO`).
- Não houve aviso de rate limit, erro de tokenização ou caminho ausente na saída observada.
- Não foram produzidas entidades nem comunidades: a pasta `output/` não foi criada e não há tabelas Parquet de `entities` ou `communities`.
- A tentativa não deixou o grafo indexado.

## 5. Próximo passo

O grafo **ainda não está pronto** para `graphrag query`. Atualize localmente o valor de `GRAPHRAG_API_KEY` em `GraphRAG/.env` com uma credencial válida para o endpoint configurado; não envie a chave pelo chat. Depois, no PowerShell:

```powershell
Set-Location .\GraphRAG
& ..\.venv\Scripts\graphrag.exe index --root .
```

Após a indexação terminar sem erro e os artefatos do grafo serem gerados, execute uma consulta GraphRAG.

## 6. Blindagem contra vazamento de 2026

- `responder.py` (na raiz do projeto; `analise/responder.py` não existe neste checkout): o padrão de `--fim` agora é `2025-12-31`; `carregar_semanal` recebe esse limite e descarta semanas posteriores; a Pergunta 2 consulta documentos de 2023 a 2025. Também removi menções explícitas a 2026 dos textos padrão de análise, para que o próprio fluxo não divulgue o período de teste.
- `GraphRAG/prompts/local_search_system_prompt.txt`: removida a autorização para usar conhecimento geral e acrescentada, nas duas instruções de objetivo, a regra de usar exclusivamente as tabelas fornecidas, sem fontes ou conhecimento externos.
- `GraphRAG/prompts/extract_graph.txt`: o Example 1 já não continha datas nem referências a 2026; foi mantido sem alteração.
- Validação: o diff e o código Python foram verificados; uma busca em `GraphRAG/prompts/` e no fluxo de `responder.py` não encontrou referências a 2026. O corte temporal também foi testado diretamente no carregamento semanal.

## 7. Baseline offline e verificação do Ollama

- A série semanal foi construída temporariamente a partir de `etanol_gasolina_2023_2025_limpo.csv` e `diesel_gnv_limpo.csv`. O relatório do construtor confirma período de **02/01/2023 a 31/12/2025**; nenhuma linha posterior foi incluída.
- As quatro execuções de `responder.py` com `.venv`, `--offline` e `--fim 2025-12-31` terminaram com código **0**:

  | Saída | Última semana analisada | Tamanho |
  |---|---|---:|
  | [`baseline_p1.md`](../baseline_p1.md) | 28/12/2025 | 913 bytes |
  | [`baseline_p2.md`](../baseline_p2.md) | 28/12/2025 | 2.008 bytes |
  | [`baseline_p3.md`](../baseline_p3.md) | 21/12/2025 | 1.025 bytes |
  | [`baseline_p4.md`](../baseline_p4.md) | 21/12/2025 | 2.111 bytes |

- Em P3/P4, a semana iniciada em 28/12/2025 foi descartada por conter apenas um dia de coleta. As tabelas mensais de P2/P4 terminam em 2025-12.
- **Sem vazamento de observações de 2026:** a série analisada, a PTAX e as tabelas mensais do Brent foram limitadas ao período até 2025-12-31. P1/P3 mostram alvos de previsão em janeiro de 2026; são projeções calculadas com o histórico até 2025, não dados observados de 2026.
- Corrigi [`conectores_apis.py`](../conectores_apis.py) para que o Brent mensal local também respeite `--inicio`/`--fim`. Teste offline confirmou 16 meses, de 2024-09 a 2025-12, sem os 8 meses de 2026 que existem no CSV de origem.
- **Ollama:** `http://localhost:11434/api/tags` não respondeu; o serviço está indisponível e, por isso, não foi possível confirmar se `nomic-embed-text` está instalado. Para iniciar e verificar:

  ```powershell
  ollama serve
  ollama list
  ```

  Se o modelo não aparecer na lista, execute `ollama pull nomic-embed-text`.
