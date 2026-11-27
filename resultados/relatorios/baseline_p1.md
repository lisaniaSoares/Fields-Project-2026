# Pergunta 1: Preço médio semanal do diesel em São Paulo na próxima semana

Série: **DIESEL S10** em Sao Paulo/SP — 157 semanas (01/01/2023 a 28/12/2025), mediana de 120 coletas por semana.

## Previsão de referência (baseline), método **ultimo**
- Semana de 04/01/2026 (1 passo(s) à frente): **R$ 6,16/litro** (intervalo de ~80%: R$ 6,06 a R$ 6,27)
- Semana de 11/01/2026 (2 passo(s) à frente): **R$ 6,16/litro** (intervalo de ~80%: R$ 6,01 a R$ 6,31)
- Última semana completa observada (28/12/2025): R$ 6,16.
- Erro médio absoluto de 1 passo (todas as semanas | últimas 12): ultimo = 0.046 | 0.034; media4 = 0.070 | 0.029; deriva = 0.052 | 0.036
- Defina com o grupo qual semana é a "próxima" (use --semana-alvo AAAA-MM-DD, domingo de início).
- Limite: este baseline simples não antecipa choques; o intervalo usa os erros de toda a série e deve ser lido como mínimo de incerteza.