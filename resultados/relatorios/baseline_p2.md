# Pergunta 2: Fatores associados à variação do preço do diesel em São Paulo

Série: **DIESEL S10** em Sao Paulo/SP — 157 semanas (01/01/2023 a 28/12/2025), mediana de 120 coletas por semana.

## Petróleo e câmbio
- PTAX: CSV local (.\Dados_Brutos_Oil_Gas\Processados\cotacao_dolar_ptax_limpa.csv)
- Brent: CSV local mensal (.\Dados_Brutos_Oil_Gas\Processados\ice_petroleo_limpo.csv) (granularidade **mensal**)
- Atenção: o Brent disponível é MENSAL; a análise semanal exigiria Brent diário/semanal.

| mês | preço médio (R$/L) | Brent (US$) | Brent (R$/barril) |
|---|---|---|---|
| 2023-01 | 6.51 |  |  |
| 2023-02 | 6.29 |  |  |
| 2023-03 | 6.07 |  |  |
| 2023-04 | 5.91 |  |  |
| 2023-05 | 5.54 |  |  |
| 2023-06 | 5.23 |  |  |
| 2023-07 | 5.12 |  |  |
| 2023-08 | 5.48 |  |  |
| 2023-09 | 6.15 |  |  |
| 2023-10 | 6.18 |  |  |
| 2023-11 | 6.26 |  |  |
| 2023-12 | 6.18 |  |  |
| 2024-01 | 6.1 |  |  |
| 2024-02 | 6.08 |  |  |
| 2024-03 | 6.07 |  |  |
| 2024-04 | 6.05 |  |  |
| 2024-05 | 6.04 |  |  |
| 2024-06 | 6.03 |  |  |
| 2024-07 | 6.06 |  |  |
| 2024-08 | 6.1 |  |  |
| 2024-09 | 6.1 | 71.8 | 393.39 |
| 2024-10 | 6.08 | 73.16 | 399.22 |
| 2024-11 | 6.11 | 72.94 | 419.64 |
| 2024-12 | 6.15 | 74.38 | 449.35 |
| 2025-01 | 6.22 | 76.75 | 474.88 |
| 2025-02 | 6.48 | 73.18 | 424.48 |
| 2025-03 | 6.49 | 74.76 | 431.34 |
| 2025-04 | 6.43 | 63.11 | 360.03 |
| 2025-05 | 6.33 | 63.91 | 363.62 |
| 2025-06 | 6.25 | 67.66 | 381.44 |
| 2025-07 | 6.21 | 72.55 | 394.52 |
| 2025-08 | 6.25 | 68.15 | 373.36 |
| 2025-09 | 6.26 | 67.04 | 364.83 |
| 2025-10 | 6.21 | 65.05 | 346.81 |
| 2025-11 | 6.16 | 63.23 | 339.12 |
| 2025-12 | 6.17 | 61.96 | 330.13 |

| Brent (R$) adiantado em | correlação das variações mensais | n |
|---|---|---|
| 0 mês(es) | -0.17 | 15 |
| 1 mês(es) | 0.5 | 14 |

- Leitura: correlação entre variações (não entre níveis). Poucos pontos podem dominar o resultado; é associação, não prova de causa.