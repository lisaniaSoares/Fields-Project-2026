# Pergunta 4: Relação entre a variação do petróleo e o preço da gasolina C

Série: **GASOLINA** em Rio de Janeiro/RJ — 156 semanas (01/01/2023 a 21/12/2025), mediana de 79 coletas por semana.
- Aviso: semana de 28/12/2025 descartada: só 1 dia(s) de coleta (média parcial observada: R$ 6,03)

## Petróleo e câmbio
- PTAX: CSV local (.\Dados_Brutos_Oil_Gas\Processados\cotacao_dolar_ptax_limpa.csv)
- Brent: CSV local mensal (.\Dados_Brutos_Oil_Gas\Processados\ice_petroleo_limpo.csv) (granularidade **mensal**)
- Atenção: o Brent disponível é MENSAL; a análise semanal exigiria Brent diário/semanal.

| mês | preço médio (R$/L) | Brent (US$) | Brent (R$/barril) |
|---|---|---|---|
| 2023-01 | 4.99 |  |  |
| 2023-02 | 5.0 |  |  |
| 2023-03 | 5.34 |  |  |
| 2023-04 | 5.47 |  |  |
| 2023-05 | 5.42 |  |  |
| 2023-06 | 5.28 |  |  |
| 2023-07 | 5.43 |  |  |
| 2023-08 | 5.45 |  |  |
| 2023-09 | 5.6 |  |  |
| 2023-10 | 5.59 |  |  |
| 2023-11 | 5.51 |  |  |
| 2023-12 | 5.5 |  |  |
| 2024-01 | 5.49 |  |  |
| 2024-02 | 5.62 |  |  |
| 2024-03 | 5.62 |  |  |
| 2024-04 | 5.64 |  |  |
| 2024-05 | 5.67 |  |  |
| 2024-06 | 5.7 |  |  |
| 2024-07 | 5.86 |  |  |
| 2024-08 | 5.94 |  |  |
| 2024-09 | 5.94 | 71.8 | 393.39 |
| 2024-10 | 5.94 | 73.16 | 399.22 |
| 2024-11 | 5.98 | 72.94 | 419.64 |
| 2024-12 | 6.0 | 74.38 | 449.35 |
| 2025-01 | 6.02 | 76.75 | 474.88 |
| 2025-02 | 6.16 | 73.18 | 424.48 |
| 2025-03 | 6.17 | 74.76 | 431.34 |
| 2025-04 | 6.16 | 63.11 | 360.03 |
| 2025-05 | 6.12 | 63.91 | 363.62 |
| 2025-06 | 6.02 | 67.66 | 381.44 |
| 2025-07 | 5.99 | 72.55 | 394.52 |
| 2025-08 | 5.97 | 68.15 | 373.36 |
| 2025-09 | 5.98 | 67.04 | 364.83 |
| 2025-10 | 6.01 | 65.05 | 346.81 |
| 2025-11 | 6.01 | 63.23 | 339.12 |
| 2025-12 | 6.03 | 61.96 | 330.13 |

| Brent (R$) adiantado em | correlação das variações mensais | n |
|---|---|---|
| 0 mês(es) | -0.33 | 15 |
| 1 mês(es) | 0.27 | 14 |

- Leitura: correlação entre variações (não entre níveis). Poucos pontos podem dominar o resultado; é associação, não prova de causa.