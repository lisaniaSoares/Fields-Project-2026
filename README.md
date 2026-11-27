# Fields-Project-2026 · Grafos de conhecimento e IA na previsão de combustíveis

Projeto do FIELDS (FGV × BIP), 2026. Combinamos um **grafo estruturado de preços** (dados da ANP), um **grafo de conhecimento de textos** (GraphRAG) e **modelos de IA** para responder a quatro perguntas sobre preços de combustíveis no Brasil, e medimos o quão certas as respostas vêm.

> **Em uma frase:** com os grafos, o erro das IAs cai de R$ 0,60–0,92 para menos de R$ 0,10 por litro. Mas nenhum modelo, de IA ou estatístico, antecipou o choque de março de 2026, e repetir o preço da semana anterior continua sendo a previsão a bater.

---

## As perguntas

| # | Pergunta | Tipo |
|---|---|---|
| 1 | Qual será o preço médio semanal do **diesel S10 em São Paulo** na próxima semana? | Previsão |
| 2 | Que fatores estão relacionados à variação do preço do diesel em São Paulo? | Explicação |
| 3 | Qual será o preço médio semanal da **gasolina C no Rio de Janeiro** na próxima semana? | Previsão |
| 4 | Como a variação do petróleo se relaciona com a gasolina C, em todo o Brasil? | Explicação |

## Principais resultados

Backtest de fevereiro a agosto de 2026: em cada semana de corte, os modelos só veem preços e documentos publicados até aquela data. O erro é o erro médio absoluto (MAE) contra o preço real da ANP. O **baseline** é repetir o preço da semana anterior.

| Competidor | Erro médio (R$/L) | Em relação ao baseline |
|---|---:|---:|
| IAs **sem** grafo (Qwen, GPT-OSS, Agnes) | 0,60 – 0,92 | 9,5× a 14× |
| IAs **com** grafo (pacote pronto) | 0,049 – 0,095 | 1,3× a 1,5× |
| IAs em **swarm** (equipe de agentes) | 0,051 – 0,054 | 1,1× a 1,2× |
| **XGBoost** (gasolina em SP)¹ | 0,25 | 6,1× |
| Baseline (repetir a semana anterior) | 0,04 | 1× |

¹ Série diferente da usada nas perguntas 1 e 3; compare as razões, não os valores em R$.

- **Os grafos tornam as previsões utilizáveis:** sem eles, as IAs respondem com preços antigos, de antes de 2026.
- **Ninguém previu o choque de março:** o diesel em SP subiu R$ 1,26 em uma semana. Com grafo, as IAs acompanharam o novo patamar na semana seguinte; o XGBoost ficou preso ao patamar de 2023–2025 e passou a errar quase 10 vezes mais que o baseline.
- **O swarm reduz o erro** em 9% a 51% em relação ao pacote pronto, mas custa cerca de 8 chamadas por previsão.
- **Nas perguntas de explicação** (avaliação preliminar), os grafos aumentam a cobertura do gabarito de 4% para 33% e reduzem as afirmações incorretas de 78% para cerca de 50%.

A apresentação completa está em [`resultados/relatorios/`](resultados/relatorios/).

---

## Como funciona

```mermaid
flowchart LR
    A[CSVs da ANP<br>preços por posto] --> B[src/etl/limpeza_dados]
    B --> C[src/graphrag/build_fuel_graph.py<br>grafo estruturado]
    D[PTAX · BCB<br>Brent · FRED] --> E[src/etl/conectores_apis.py]
    F[Notícias, normas e<br>relatórios oficiais] --> G[src/etl/preparar_textos.py]
    G --> H[GraphRAG<br>grafo de conhecimento]
    C --> I[src/graphrag/responder.py<br>as 4 perguntas]
    E --> I
    H --> I
    C --> J[src/analises/analise_geografica.py<br>repasse do Brent por UF]
    E --> J
    C --> K[swarm/<br>experimento de acurácia]
    H --> K
    C -->     L[src/modelos<br>XGBoost]
    E --> L
```

- **Grafo estruturado (Python, sem IA):** regiões, estados, municípios, postos, bandeiras e produtos ligados às observações de preço. Gera a série semanal de cada município.
- **Grafo de conhecimento (GraphRAG 3.2):** entidades e relações extraídas de textos (Petrobras, ANP, tributos, mercado de petróleo), com a data de cada documento repetida em cada trecho para permitir filtro temporal.
- **Experimento de acurácia (`swarm/`):** quatro modelos de IA respondem sozinhos às 4 perguntas em três condições (sem grafo, com grafo e swarm). Previsões são medidas contra a ANP; explicações, julgadas pelos outros modelos contra `swarm/gabarito_qualitativo.json`.
- **Modelo otimizado (XGBoost):** preço de 1, 2 e 4 semanas antes, média de 4 semanas, tendência, sazonalidade, Brent e dólar; treinado em 2023–2025 e testado semana a semana em 2026.

---

## Estrutura do repositório

```
├── src/
│   ├── etl/                      limpeza, conectores, textos e reestruturação
│   ├── modelos/                  XGBoost e baselines
│   ├── analises/                 análise geográfica
│   └── graphrag/                 grafo estruturado e respostas
├── resultados/
│   ├── previsoes/                CSVs de previsão
│   ├── respostas/                respostas GraphRAG
│   └── relatorios/               relatórios e apresentação
├── fontes_graphrag.csv           lista das fontes de texto (links), sem o conteúdo
├── fontes_graphrag_extra.csv     fontes adicionais
├── baixar_fontes_anp.ps1         baixa documentos oficiais da ANP
├── baixar_fontes_extra.ps1       baixa as fontes adicionais
├── GraphRAG/
│   ├── settings.yaml             configuração do índice (LLM, embeddings via Ollama)
│   ├── prompts_tuned/            prompts ajustados ao domínio de combustíveis
├── swarm/                        experimento de acurácia das IAs (ver swarm/LEIA-ME.md)
└── GraphRAG/                     índice e configuração do GraphRAG
```

---

## Como reproduzir

### 1. Ambiente

```powershell
conda env create -f environment.yml     # cria o fields_env (Python 3.11)
conda activate fields_env
git lfs install                         # os CSVs do repositório são guardados em Git LFS
```

Também é preciso o [Ollama](https://ollama.com) aberto com o modelo de embeddings:

```powershell
ollama pull nomic-embed-text
```

### 2. Chaves de API

Crie um arquivo `.env` na raiz (ele está no `.gitignore`; **nunca suba chaves para o GitHub**):

```
GROQ_API_KEY=...       # Qwen e GPT-OSS
GEMINI_API_KEY=...     # Gemini
```

A chave do LLM do GraphRAG fica em `GraphRAG/.env` (`GRAPHRAG_API_KEY`).

### 3. Dados

Os dados brutos não ficam no repositório. Baixe os CSVs da Série Histórica de Preços de Combustíveis, nos [dados abertos da ANP](https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos), para `data/raw/` e rode:

```powershell
python src\graphrag\build_fuel_graph.py data\raw\pt1 data\raw\pt2 --out data\processed\grafo
python src\etl\conectores_apis.py --testar
```

### 4. GraphRAG

```powershell
.\baixar_fontes_anp.ps1
powershell -ExecutionPolicy Bypass -File .\baixar_fontes_extra.ps1
python src\etl\preparar_textos.py --manifesto fontes_graphrag.csv --saida GraphRAG\input
graphrag index --root GraphRAG
graphrag query "Quais fatores explicam a variação do diesel em São Paulo?" --root GraphRAG --method local
```

### 5. Respostas e análises

```powershell
python src\graphrag\responder.py --pergunta 1 --com-graphrag --saida resultados\respostas\resposta_pergunta_1.md
python src\analises\analise_geografica.py
python src\modelos\previsoes_xgboost_fev_ago_2026.py
```

### 6. Experimento de acurácia

```powershell
python swarm\swarm_rodar.py testar                                   # 1 chamada curta por modelo
python swarm\swarm_rodar.py rodar --condicoes sem com swarm          # mostra o plano
python swarm\swarm_rodar.py rodar --condicoes sem com swarm --executar
python swarm\swarm_avaliar.py --julgar                               # métricas e juízes
```

Detalhes, limites de uso das APIs gratuitas e arquivos de saída em [`swarm/LEIA-ME.md`](swarm/LEIA-ME.md).

---

## O que não está no repositório

| Conteúdo | Por quê |
|---|---|
| `.env`, `GraphRAG/.env` | chaves de API |
| `data/raw/`, `data/processed/`, `data/external/` | dados públicos grandes; baixe da fonte |
| `GraphRAG/input/`, `noticias_limpas/` | textos de notícias (direitos autorais); publicamos só a lista de links |
| `GraphRAG/output/`, `cache/`, `logs/` | gerados pelo índice |
| `swarm/resultados/` | prompts e respostas contêm trechos de notícias |

## Limitações

- O backtest tem 14 semanas por modelo (7 no swarm); diferenças de centavos podem ser acaso.
- Uma única semana de choque pesa muito no erro médio.
- O Gemini ficou indisponível no período (erro 503) e não entrou nos resultados.
- As perguntas 2 e 4 foram julgadas por outros modelos de IA, com 1 a 2 juízes por resposta; a avaliação é preliminar.
- Um modelo treinado com dados de 2026 poderia "lembrar" preços reais; isso favoreceria a condição sem grafo.

## Fontes de dados

- **ANP:** Levantamento de Preços de Combustíveis e Anuário Estatístico.
- **Banco Central do Brasil:** dólar PTAX.
- **FRED (Federal Reserve Bank of St. Louis):** petróleo Brent.
- **Textos do GraphRAG:** Petrobras, ANP, Sefaz e imprensa; lista completa em `fontes_graphrag.csv` e `fontes_graphrag_extra.csv`.

## Equipe

Bernardo Mauricio Mattos Martins · Lucas Gabriel de Oliveira · Lisânia Soares Miranda — FGV, 4º semestre, 2026. Projeto em parceria com a BIP.

## Comandos rápidos

Execute os scripts a partir da raiz do repositório. Exemplo:

```powershell
& .\.venv\Scripts\python.exe src\modelos\previsoes_xgboost_fev_ago_2026.py
& .\.venv\Scripts\python.exe src\graphrag\responder.py --help
```
