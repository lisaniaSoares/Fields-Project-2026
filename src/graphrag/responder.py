#!/usr/bin/env python
"""
Orquestrador das 4 perguntas: junta (1) a serie semanal do grafo estruturado,
(2) dados publicos (PTAX e Brent), (3) o indice do GraphRAG e (4) opcionalmente
um LLM para redigir a resposta.

  Pergunta 1  preco medio semanal do diesel em Sao Paulo na proxima semana
  Pergunta 2  fatores associados a variacao do preco do diesel em Sao Paulo
  Pergunta 3  preco medio semanal da gasolina C no Rio de Janeiro na proxima semana
  Pergunta 4  relacao entre a variacao do petroleo e o preco da gasolina C

IMPORTANTE (limites desta versao):
  * As previsoes (1 e 3) sao BASELINES simples (ultimo valor, media de 4 semanas,
    deriva), escolhidos pelo menor erro de 1 passo. Servem de referencia minima;
    substitua por um modelo treinado com o historico de treino quando o tiver.
  * Correlacao nao e causa: as analises (2 e 4) mostram associacao e defasagem.
  * O GraphRAG e consultado apenas com --com-graphrag e precisa do indice pronto.
  * O LLM so e chamado com --llm (1 chamada por pergunta).

Exemplos (na raiz do projeto):
    python src/graphrag/responder.py --pergunta 1
    python src/graphrag/responder.py --pergunta 4 --com-graphrag
    python src/graphrag/responder.py --pergunta 2 --com-graphrag --llm
    python src/graphrag/responder.py --pergunta 4 --offline     # usa so os CSVs locais
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src" / "etl"))
import conectores_apis as ca                                             # noqa: E402


def project_path(caminho) -> Path:
    path = Path(caminho)
    return path if path.is_absolute() else PROJECT_ROOT / path


PERGUNTAS = {
    1: dict(titulo="Preço médio semanal do diesel em São Paulo na próxima semana",
            estado="SP", municipio="SAO PAULO", produto="DIESEL S10", tipo="previsao",
            q_graphrag="Há medidas temporárias, prazos, subsídios ou reajustes anunciados que possam alterar "
                       "o preço do diesel nas próximas semanas, e quais são as datas?", metodo="local"),
    2: dict(titulo="Fatores associados à variação do preço do diesel em São Paulo",
            estado="SP", municipio="SAO PAULO", produto="DIESEL S10", tipo="fatores",
            q_graphrag="Quais decisões, normas, tributos e eventos de 2023 a 2025 estão associados à variação do "
                       "preço do diesel no Brasil, e quais atores estiveram envolvidos em cada um?", metodo="local"),
    3: dict(titulo="Preço médio semanal da gasolina C no Rio de Janeiro na próxima semana",
            estado="RJ", municipio="RIO DE JANEIRO", produto="GASOLINA", tipo="previsao",
            q_graphrag="Há medidas temporárias, prazos, tributos ou reajustes anunciados que possam alterar "
                       "o preço da gasolina nas próximas semanas, e quais são as datas?", metodo="local"),
    4: dict(titulo="Relação entre a variação do petróleo e o preço da gasolina C",
            estado="RJ", municipio="RIO DE JANEIRO", produto="GASOLINA", tipo="fatores",
            q_graphrag="Como os documentos descrevem a formação do preço da gasolina ao consumidor (refino, "
                       "tributos, etanol anidro, distribuição e revenda) e a influência do petróleo?", metodo="local"),
}


def brl(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def md_tabela(df: pd.DataFrame) -> str:
    cab = "| " + " | ".join(str(c) for c in df.columns) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    linhas = ["| " + " | ".join("" if pd.isna(v) else str(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join([cab, sep] + linhas)


# ------------------------------------------------------------------- dados
def carregar_env(caminho: Path):
    if caminho.exists():
        for ln in caminho.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def carregar_semanal(caminho: Path, estado, municipio, produto, fim):
    """Le a serie semanal e descarta semanas de BORDA incompletas (poucos dias de coleta).
    Devolve (DataFrame, lista de avisos)."""
    d = pd.read_parquet(caminho) if caminho.suffix == ".parquet" else pd.read_csv(caminho)
    d = d[(d.estado == estado) & (d.municipio == municipio) & (d.produto == produto)].copy()
    d["semana"] = pd.to_datetime(d["semana"])
    data_fim = pd.Timestamp(fim)
    d = d[d["semana"] <= data_fim].copy()
    if d.empty:
        sys.exit(f"Sem dados para {produto} em {municipio}/{estado} até {data_fim:%d/%m/%Y} em {caminho}")
    d = d.sort_values("semana").reset_index(drop=True)
    avisos = []
    if "dias" in d.columns:
        limite = 0.6 * d["dias"].median()
        while len(d) > 8 and d["dias"].iloc[-1] < limite:
            avisos.append(f"semana de {d['semana'].iloc[-1]:%d/%m/%Y} descartada: só {int(d['dias'].iloc[-1])} dia(s) de coleta "
                          f"(média parcial observada: R$ {str(round(float(d['media'].iloc[-1]), 2)).replace('.', ',')})")
            d = d.iloc[:-1]
        while len(d) > 8 and d["dias"].iloc[0] < limite:
            avisos.append(f"semana de {d['semana'].iloc[0]:%d/%m/%Y} descartada: só {int(d['dias'].iloc[0])} dia(s) de coleta")
            d = d.iloc[1:]
        d = d.reset_index(drop=True)
    else:
        avisos.append("a tabela não tem a coluna 'dias'; semanas de borda parciais NÃO foram descartadas "
                      "(gere a tabela de novo com a versão atual do build_fuel_graph.py)")
    return d[["semana", "media", "n"]], avisos


# ---------------------------------------------------------------- previsao
def _prever(y: np.ndarray, metodo: str, h: int = 1) -> float:
    if metodo == "ultimo":
        return y[-1]
    if metodo == "media4":
        return y[-4:].mean()
    if metodo == "deriva":                       # ultimo valor + variacao media das ultimas 4 semanas
        return y[-1] + h * np.diff(y[-5:]).mean()
    raise ValueError(metodo)


def previsao_baseline(serie: pd.DataFrame, semana_alvo=None) -> dict:
    y = serie["media"].to_numpy()
    metodos = ["ultimo", "media4", "deriva"]
    erros = {m: [] for m in metodos}
    for t in range(5, len(y) - 1):               # erro de 1 passo, em janela expansiva
        for m in metodos:
            erros[m].append(y[t + 1] - _prever(y[: t + 1], m))
    mae = {m: float(np.mean(np.abs(e))) for m, e in erros.items()}
    mae12 = {m: float(np.mean(np.abs(e[-12:]))) for m, e in erros.items()}
    melhor = min(mae, key=mae.get)
    dp = float(np.std(erros[melhor], ddof=1))
    ultima = serie["semana"].iloc[-1]
    alvos = [pd.Timestamp(semana_alvo)] if semana_alvo else [ultima + pd.Timedelta(days=7 * k) for k in (1, 2)]
    previsoes = []
    for alvo in alvos:
        h = max(1, int((alvo - ultima).days // 7))
        ponto = float(_prever(y, melhor, h))
        previsoes.append(dict(semana=alvo, h=h, ponto=ponto,
                              inf80=ponto - 1.28 * dp * np.sqrt(h), sup80=ponto + 1.28 * dp * np.sqrt(h)))
    return dict(metodo=melhor, previsoes=previsoes, mae=mae, mae12=mae12,
                ultima=float(y[-1]), ultima_semana=ultima, n_semanas=len(y))


# ----------------------------------------------------------------- fatores
def analise_defasagem(serie: pd.DataFrame, feats: pd.DataFrame) -> pd.DataFrame | str:
    d = serie.merge(feats, on="semana", how="inner")
    if d["brent_granularidade"].iloc[0] == "diario":
        d["d_preco"] = d["media"].pct_change()
        d["d_brent"] = d["brent_brl_barril"].pct_change()
        linhas = []
        for lag in range(0, 7):
            c = d["d_preco"].corr(d["d_brent"].shift(lag))
            linhas.append((f"{lag} semana(s)", round(float(c), 2) if pd.notna(c) else np.nan,
                           int(d[["d_preco"]].assign(b=d["d_brent"].shift(lag)).dropna().shape[0])))
        return pd.DataFrame(linhas, columns=["Brent (R$) adiantado em", "correlação das variações semanais", "n"])
    # mensal: media do preco por mes (ponderada pelo n de coletas) vs. Brent do mes
    d["mes"] = (d["semana"] + pd.Timedelta(days=3)).dt.to_period("M")
    d["pn"] = d["media"] * d["n"]
    m = d.groupby("mes").agg(pn=("pn", "sum"), n=("n", "sum"), brent_usd=("brent_usd", "first"),
                             brent_brl_barril=("brent_brl_barril", "first")).reset_index()
    m["preco"] = m["pn"] / m["n"]
    m["d_preco"] = m["preco"].pct_change()
    m["d_brent"] = m["brent_brl_barril"].pct_change()
    linhas = []
    for lag in (0, 1):
        x = m[["d_preco"]].assign(b=m["d_brent"].shift(lag)).dropna()
        c = x["d_preco"].corr(x["b"]) if len(x) > 2 else np.nan
        linhas.append((f"{lag} mês(es)", round(float(c), 2) if pd.notna(c) else np.nan, len(x)))
    tab = pd.DataFrame(linhas, columns=["Brent (R$) adiantado em", "correlação das variações mensais", "n"])
    return tab, m


# ---------------------------------------------------------------- GraphRAG
def consultar_graphrag(pergunta: str, metodo: str, raiz: str) -> str:
    cmd = [sys.executable, "-m", "graphrag", "query", pergunta, "--root", raiz, "--method", metodo,
        "--response-type", "Vários parágrafos, sempre em português do Brasil"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except Exception as e:                                               # noqa: BLE001
        return f"[GraphRAG indisponivel: {type(e).__name__}: {e}]"
    if r.returncode != 0:
        return f"[GraphRAG retornou erro ({r.returncode})]\n{r.stderr[-600:]}"
    return r.stdout.strip()


# --------------------------------------------------------------------- LLM
def redigir_com_llm(pergunta: str, evidencias: str) -> str:
    import requests
    base = os.environ.get("LLM_API_BASE", "https://apihub.agnes-ai.com/v1").rstrip("/")
    modelo = os.environ.get("LLM_MODEL", "agnes-2.5-flash")
    chave = os.environ.get("GRAPHRAG_API_KEY")
    if not chave:
        return "[sem GRAPHRAG_API_KEY no ambiente/.env; resposta por LLM nao gerada]"
    corpo = {"model": modelo, "temperature": 0, "messages": [
        {"role": "system", "content":
            "Você responde em português usando SOMENTE as evidências fornecidas. Não invente números nem fatos. "
            "Diferencie dados medidos, estimativas e hipóteses. Cite as datas e fontes quando constarem. "
            "Se as evidências forem insuficientes, diga o que falta."},
        {"role": "user", "content": f"Pergunta: {pergunta}\n\nEvidências:\n{evidencias}"}]}
    r = requests.post(f"{base}/chat/completions", json=corpo, timeout=120,
                      headers={"Authorization": f"Bearer {chave}"})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pergunta", type=int, choices=[1, 2, 3, 4], required=True)
    ap.add_argument("--semanal", default=str(PROJECT_ROOT / "data" / "processed" / "grafo" / "preco_municipio_semana.parquet"),
                    help="saida do build_fuel_graph.py (.parquet ou .csv)")
    ap.add_argument("--semana-alvo", help="domingo de inicio da semana a prever (AAAA-MM-DD); padrao: as 2 semanas seguintes")
    ap.add_argument("--produto", help="substitui o produto padrao (ex.: DIESEL, DIESEL S10, GASOLINA ADITIVADA)")
    ap.add_argument("--ptax-csv", default=str(PROJECT_ROOT / "Dados_Brutos_Oil_Gas" / "Processados" / "cotacao_dolar_ptax_limpa.csv"))
    ap.add_argument("--brent-csv", default=str(PROJECT_ROOT / "Dados_Brutos_Oil_Gas" / "Processados" / "ice_petroleo_limpo.csv"), help="CSV mensal (alternativa)")
    ap.add_argument("--inicio", default="2024-09-16")
    ap.add_argument("--fim", default="2025-12-31")
    ap.add_argument("--offline", action="store_true", help="nao tenta as APIs; usa so os CSVs")
    ap.add_argument("--com-graphrag", action="store_true")
    ap.add_argument("--graphrag-raiz", default=str(PROJECT_ROOT / "GraphRAG"))
    ap.add_argument("--llm", action="store_true", help="redige a resposta com o LLM (1 chamada)")
    ap.add_argument(
        "--saida",
        help="arquivo .md de saída (padrão: resultados/respostas/resposta_pergunta_N.md)",
    )
    a = ap.parse_args()

    cfg = dict(PERGUNTAS[a.pergunta])
    if a.produto:
        cfg["produto"] = a.produto
    semanal_path = project_path(a.semanal)
    ptax_path = project_path(a.ptax_csv)
    brent_path = project_path(a.brent_csv)
    graphrag_root = project_path(a.graphrag_raiz)
    carregar_env(graphrag_root / ".env")

    serie, avisos = carregar_semanal(
        semanal_path, cfg["estado"], cfg["municipio"], cfg["produto"], a.fim
    )
    partes = [f"# Pergunta {a.pergunta}: {cfg['titulo']}",
              f"\nSérie: **{cfg['produto']}** em {cfg['municipio'].title().replace(' De ', ' de ')}/{cfg['estado']} — "
              f"{len(serie)} semanas ({serie.semana.min():%d/%m/%Y} a {serie.semana.max():%d/%m/%Y}), "
              f"mediana de {int(serie['n'].median())} coletas por semana."]
    partes += [f"- Aviso: {x}" for x in avisos]

    if cfg["tipo"] == "previsao":
        r = previsao_baseline(serie, a.semana_alvo)
        partes.append(f"\n## Previsão de referência (baseline), método **{r['metodo']}**")
        for pv in r["previsoes"]:
            partes.append(f"- Semana de {pv['semana']:%d/%m/%Y} ({pv['h']} passo(s) à frente): **R$ {brl(pv['ponto'])}/litro** "
                          f"(intervalo de ~80%: R$ {brl(pv['inf80'])} a R$ {brl(pv['sup80'])})")
        partes += [
            f"- Última semana completa observada ({r['ultima_semana']:%d/%m/%Y}): R$ {brl(r['ultima'])}.",
            "- Erro médio absoluto de 1 passo (todas as semanas | últimas 12): " + "; ".join(
                f"{m} = {r['mae'][m]:.3f} | {r['mae12'][m]:.3f}" for m in r["mae"]),
            "- Defina com o grupo qual semana é a \"próxima\" (use --semana-alvo AAAA-MM-DD, domingo de início).",
            "- Limite: este baseline simples não antecipa choques; o intervalo usa os erros de toda a série "
            "e deve ser lido como mínimo de incerteza."]
    else:
        ptax, o1 = ca.carregar_ptax(a.inicio, a.fim, ptax_path, a.offline)
        brent, gran, o2 = ca.carregar_brent(a.inicio, a.fim, brent_path, a.offline)
        feats = ca.montar_features_semanais(serie["semana"], ptax, brent, gran)
        res = analise_defasagem(serie, feats)
        partes.append(f"\n## Petróleo e câmbio\n- PTAX: {o1}\n- Brent: {o2} (granularidade **{gran}**)")
        if gran == "mensal":
            tab, m = res
            partes.append("- Atenção: o Brent disponível é MENSAL; a análise semanal exigiria Brent diário/semanal.")
            m_fmt = m.assign(mes=m["mes"].astype(str)).round(2).rename(columns={
                "mes": "mês", "preco": "preço médio (R$/L)", "brent_usd": "Brent (US$)", "brent_brl_barril": "Brent (R$/barril)"})
            partes += ["\n" + md_tabela(m_fmt[["mês", "preço médio (R$/L)", "Brent (US$)", "Brent (R$/barril)"]])]
        else:
            tab = res
        partes += ["\n" + md_tabela(tab),
                   "\n- Leitura: correlação entre variações (não entre níveis). Poucos pontos podem dominar o "
                   "resultado; é associação, não prova de causa."]

    if a.com_graphrag:
        texto = consultar_graphrag(cfg["q_graphrag"], cfg["metodo"], str(graphrag_root))
        partes += [f"\n## GraphRAG ({cfg['metodo']})\n**Consulta:** {cfg['q_graphrag']}\n\n{texto}"]

    pacote = "\n".join(partes)
    if a.llm:
        try:
            pacote += "\n\n## Resposta redigida pelo LLM\n" + redigir_com_llm(cfg["titulo"], pacote)
        except Exception as e:                                           # noqa: BLE001
            pacote += f"\n\n[LLM falhou: {type(e).__name__}: {str(e)[:200]}]"
    print(pacote)
    saida = (
        project_path(a.saida)
        if a.saida
        else PROJECT_ROOT / "resultados" / "respostas" / f"resposta_pergunta_{a.pergunta}.md"
    )
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(pacote, encoding="utf-8")
    print(f"\nResposta salva em: {saida}")


if __name__ == "__main__":
    main()
