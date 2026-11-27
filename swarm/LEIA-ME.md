# Experimento: acurácia de 4 modelos com e sem os grafos

Qwen 3.8 27B e GPT-OSS 120B (ambos via Groq, gratuito), Agnes e Gemini respondem às 4 perguntas do projeto
em três condições. Depois o erro de cada um é medido.

| Condição | O que o modelo recebe |
|---|---|
| `sem` | só a pergunta |
| `com` | a pergunta + um pacote pronto com trechos dos dois grafos (uma chamada) |
| `swarm` | uma **equipe de agentes do mesmo modelo** que pesquisa sozinha nos dois grafos |

No `swarm`, cada modelo monta a própria equipe (nenhum modelo conversa com outro):
1. um **coordenador** divide a pergunta em 2 frentes de pesquisa;
2. cada **pesquisador** faz até 2 consultas às ferramentas:
   - `buscar_documentos` (GraphRAG),
   - `consultar_precos` (grafo de preços: qualquer UF/cidade, com Brent e dólar),
   - `consultar_repasse` (só nas perguntas 2 e 4);
3. um **revisor** aponta lacunas e contradições;
4. o coordenador escreve a resposta final.

São até 9 chamadas por pergunta. O trajeto inteiro (quem pediu o quê, o que a ferramenta devolveu) fica gravado.
No backtest, as ferramentas só devolvem preços e documentos **até a semana de corte**.
Para caber no limite gratuito, o swarm roda em metade das semanas (7 das 14).

| Pergunta | Como é testada | Gabarito |
|---|---|---|
| 1. Diesel S10 em SP, próxima semana | backtest: 16 semanas de jan–ago/2026, o modelo vê só os dados até a semana de corte | preço real da ANP na semana seguinte |
| 3. Gasolina no RJ, próxima semana | idem | idem |
| 1 e 3, semana de 30/08 a 05/09 | corte em 23/08/2026 | dados de setembro da ANP (acrescentar) |
| 2. Fatores do diesel em SP | 1 resposta por modelo e condição | julgada pelos outros 3 modelos contra `gabarito_qualitativo.json` |
| 4. Petróleo × gasolina C (Brasil) | idem | idem |

No backtest com grafo, o modelo só recebe documentos do GraphRAG **publicados até a data de corte**
(nada do futuro). Entidades e resumos de comunidade, que misturam datas, entram só nas perguntas 2 e 4.

## Antes de rodar

1. Copie a pasta `swarm` para dentro de `FIELDS\` (ficam `FIELDS\swarm\swarm_rodar.py` etc.).
2. No arquivo `FIELDS\.env` (crie se não existir; ele já está no `.gitignore`), acrescente as chaves:
   ```
   GROQ_API_KEY=...          (usada pelo GPT-OSS e pelo Qwen)
   GEMINI_API_KEY=...
   ```
   O plano gratuito do Groq limita ~200 mil tokens por dia: a parte do GPT-OSS pode passar para o dia
   seguinte. Se aparecerem erros 429, rode de novo no outro dia com `--refazer-erros`.
   A chave da Agnes já é lida de `GraphRAG\.env` (`GRAPHRAG_API_KEY`).
3. Confira os nomes dos modelos em `swarm\modelos.json` (campo `modelo`) no painel de cada provedor.
4. Deixe o Ollama aberto (a busca no GraphRAG usa o `nomic-embed-text`).
5. Acrescente ao `.gitignore`: `swarm/resultados/` (os prompts contêm trechos de notícias).
6. Revise `gabarito_qualitativo.json`: itens com `"status": "conferir"` precisam ser checados na fonte.

## Rodar (na raiz FIELDS)

```powershell
python swarm\swarm_rodar.py testar                  # 1 chamada curta por modelo
python swarm\swarm_rodar.py rodar                   # mostra o plano, não chama nada
python swarm\swarm_rodar.py rodar --executar        # roda tudo (~288 chamadas)
python swarm\swarm_rodar.py rodar --condicoes swarm                # plano do swarm
python swarm\swarm_rodar.py rodar --condicoes swarm --executar      # roda o swarm
python swarm\swarm_avaliar.py                        # mede as previsões
python swarm\swarm_avaliar.py --julgar               # + juízes das perguntas 2 e 4 (~48 chamadas)
```

- Se cair no meio, rode o mesmo comando: ele retoma de onde parou. `--refazer-erros` repete só as que deram erro.
- Para começar pequeno: `--modelos agnes qwen --tarefas qualitativas` ou `--passo 4` (menos semanas).
- `--simular` roda tudo com modelos falsos, para testar sem gastar API.
- Na primeira execução "com grafo", ele calcula os embeddings do índice (alguns minutos; fica em cache).
- Swarm: cada pergunta gasta até 9 chamadas e ~8–15 mil tokens. Com 1,5 chamada/min, o Qwen e o GPT-OSS levam
  ~6 min por pergunta e esgotam a cota diária do Groq em ~15 perguntas. É normal o swarm deles se espalhar
  por vários dias: rode o mesmo comando a cada dia (com `--refazer-erros` se houver 429).
  Para rodar um modelo de cada vez: `--modelos agnes`.
- `--frentes` e `--buscas` mudam o tamanho da equipe (padrão 2 e 2); `--passo-swarm` muda quantas semanas (padrão 4).

## Setembro

Baixe os CSVs de setembro/2026 do levantamento de preços da ANP (diesel/GNV e gasolina/etanol),
coloque em `data\raw\pt1`, rode de novo o `build_fuel_graph.py` e depois o `swarm_avaliar.py`.

## Resultados (`swarm\resultados\`)

- `relatorio_acuracia.md`: resumo com as tabelas.
- `metricas_previsao.csv`, `previsoes_detalhe.csv`: erro de cada previsão.
- `metricas_qualitativas.csv`, `julgamentos_por_juiz.csv`: cobertura e afirmações incorretas.
- `revisao_humana.csv`: cada afirmação julgada; preencha `veredito_humano` numa amostra para checar os juízes.
- `comparacao_swarm.csv`: MAE de sem/com/swarm/baseline **nas mesmas semanas** (as do swarm).
- `processo_swarm.csv`: quantas chamadas, consultas a cada ferramenta, tokens e tempo por equipe.
- `ancoragem.csv`: nas perguntas 2 e 4, % dos números da resposta que aparecem no material que o modelo viu.
- `respostas.jsonl`, `julgamentos.jsonl`: tudo o que foi enviado e recebido. No swarm, inclui `trajeto` e `evidencias`.
