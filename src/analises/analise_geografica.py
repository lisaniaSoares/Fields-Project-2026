#!/usr/bin/env python
"""
Relacao entre o petroleo (Brent em R$) e os precos semanais dos combustiveis
em TODO o Brasil: nacional, por regiao e por estado (UF).

Para cada local e produto calcula:
  * correlacao entre a variacao semanal do preco e a variacao do Brent em R$,
    com o Brent adiantado de 0 a 6 semanas (defasagem);
  * repasse acumulado em 6 semanas (elasticidade): soma dos coeficientes de uma
    regressao da variacao do preco sobre as variacoes do Brent nas semanas t..t-6.
    Ex.: 0,10 = uma alta de 10% no Brent em R$ se associa a ~1% de alta no preco.
Em dois periodos: completo (2023 em diante) e pre-guerra (ate 28/02/2026).

Agregacao: a variacao semanal de cada regiao/UF/Brasil e a media das variacoes
de cada municipio (ponderada pelo numero de coletas). Isso evita que a troca de
municipios pesquisados de uma semana para outra pareca variacao de preco.

So usa arquivos locais (nao acessa a internet):
    python src/analises/analise_geografica.py
    python src/analises/analise_geografica.py --produtos "DIESEL S10" GASOLINA "DIESEL"

Entradas padrao:
    data/processed/grafo/preco_municipio_semana.parquet (ou .csv)
    data/external/brent_api.csv   (colunas data, brent_usd)
    data/external/ptax_api.csv    (colunas data, ptax_venda)
Saidas em --out: resumo.md, correlacoes.csv, repasse.csv, variacao_semanal.csv
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REGIAO = {
    "AC": "Norte", "AP": "Norte", "AM": "Norte", "PA": "Norte", "RO": "Norte", "RR": "Norte", "TO": "Norte",
    "AL": "Nordeste", "BA": "Nordeste", "CE": "Nordeste", "MA": "Nordeste", "PB": "Nordeste",
    "PE": "Nordeste", "PI": "Nordeste", "RN": "Nordeste", "SE": "Nordeste",
    "DF": "Centro-Oeste", "GO": "Centro-Oeste", "MT": "Centro-Oeste", "MS": "Centro-Oeste",
    "ES": "Sudeste", "MG": "Sudeste", "RJ": "Sudeste", "SP": "Sudeste",
    "PR": "Sul", "RS": "Sul", "SC": "Sul",
}
LAGS = range(0, 7)
PERIODOS = {"completo": (None, None), "pre_guerra": (None, "2026-02-28")}
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def project_path(caminho: str | Path) -> Path:
    path = Path(caminho)
    return path if path.is_absolute() else PROJECT_ROOT / path


def semana_anp(datas) -> pd.Series:
    """Semana ANP: domingo a sabado; rotulo = domingo."""
    return pd.to_datetime(datas).dt.to_period("W-SAT").dt.start_time


def ler_tabela(caminho: Path) -> pd.DataFrame:
    if not caminho.exists():
        alt = caminho.with_suffix(".csv" if caminho.suffix == ".parquet" else ".parquet")
        if alt.exists():
            caminho = alt
        else:
            sys.exit(f"Nao achei {caminho}")
    return pd.read_parquet(caminho) if caminho.suffix == ".parquet" else pd.read_csv(caminho)


# ------------------------------------------------------------------ entradas
def carregar_precos(caminho: Path, produtos) -> pd.DataFrame:
    d = ler_tabela(caminho)
    falta = {"estado", "municipio", "produto", "semana", "media", "n"} - set(d.columns)
    if falta:
        sys.exit(f"Colunas ausentes em {caminho}: {sorted(falta)}")
    d = d[d["produto"].isin(produtos)].copy()
    if d.empty:
        sys.exit(f"Nenhum dos produtos {produtos} em {caminho}")
    d["semana"] = pd.to_datetime(d["semana"])
    d["estado"] = d["estado"].astype(str).str.strip().str.upper()
    d["municipio"] = d["municipio"].astype(str).str.strip().str.upper()
    # junta linhas repetidas do mesmo municipio/produto/semana (media ponderada pelo n)
    d = (d.assign(mn=d["media"] * d["n"])
          .groupby(["estado", "municipio", "produto", "semana"], as_index=False)[["mn", "n"]].sum())
    d["media"] = d["mn"] / d["n"]
    # so a primeira e a ultima semana da serie sao parciais (a pesquisa da ANP visita cada
    # municipio em poucos dias da semana, entao "dias de coleta" nao indica semana parcial)
    d = d[(d["semana"] > d["semana"].min()) & (d["semana"] < d["semana"].max())]
    d["regiao"] = d["estado"].map(REGIAO)
    return d.drop(columns="mn")


def diagnostico(d: pd.DataFrame, v: pd.DataFrame):
    print("\n[diagnostico] municipios e semanas com variacao calculada, por produto e regiao:", file=sys.stderr)
    t = v.groupby(["produto", "regiao"]).agg(municipios=("municipio", "nunique"), semanas=("semana", "nunique"))
    print(t.to_string(), file=sys.stderr)
    tot = d.groupby("produto")["municipio"].nunique()
    print(f"[diagnostico] municipios na base por produto: {tot.to_dict()}", file=sys.stderr)


def carregar_brent_brl(brent_csv: Path, ptax_csv: Path) -> pd.DataFrame:
    b = pd.read_csv(brent_csv, parse_dates=["data"])
    p = pd.read_csv(ptax_csv, parse_dates=["data"])
    b["semana"], p["semana"] = semana_anp(b["data"]), semana_anp(p["data"])
    s = (b.groupby("semana")["brent_usd"].mean().to_frame()
           .join(p.groupby("semana")["ptax_venda"].mean(), how="inner"))
    s["brent_brl"] = s["brent_usd"] * s["ptax_venda"]
    s["d_brent"] = s["brent_brl"].pct_change()
    return s.reset_index()


# ------------------------------------------------------------- agregacao
def variacoes_municipais(d: pd.DataFrame) -> pd.DataFrame:
    """Variacao % semana a semana de cada municipio/produto (so semanas consecutivas)."""
    d = d.sort_values(["produto", "estado", "municipio", "semana"]).copy()
    g = d.groupby(["produto", "estado", "municipio"])
    d["media_ant"] = g["media"].shift(1)
    d["semana_ant"] = g["semana"].shift(1)
    d["n_ant"] = g["n"].shift(1)
    d = d[(d["semana"] - d["semana_ant"]) == pd.Timedelta(days=7)].copy()
    d["var"] = d["media"] / d["media_ant"] - 1
    d["peso"] = np.minimum(d["n"], d["n_ant"])
    return d


def agregar(v: pd.DataFrame, chave) -> pd.DataFrame:
    """Variacao media ponderada por local (chave) e semana."""
    cols = ["produto", "semana"] + ([chave] if chave else [])
    w = v.assign(vw=v["var"] * v["peso"]).groupby(cols, as_index=False)[["vw", "peso"]].sum()
    w["d_preco"] = w["vw"] / w["peso"]
    w["nivel"] = {None: "Brasil", "regiao": "Região", "estado": "UF"}[chave]
    w["local"] = w[chave] if chave else "Brasil"
    return w[["nivel", "local", "produto", "semana", "d_preco"]]


def precos_medios(d: pd.DataFrame, chave):
    cols = ["produto"] + ([chave] if chave else [])
    ult = d[d["semana"] == d["semana"].max()]
    m = ult.assign(mn=ult["media"] * ult["n"]).groupby(cols)[["mn", "n"]].sum()
    return (m["mn"] / m["n"]).rename("preco_ultima_semana")


# ------------------------------------------------------------- estatistica
def correlacoes(serie: pd.DataFrame) -> list[tuple]:
    out = []
    for lag in LAGS:
        x = pd.DataFrame({"p": serie["d_preco"], "b": serie["d_brent"].shift(lag)}).dropna()
        r = x["p"].corr(x["b"]) if len(x) > 10 else np.nan
        out.append((lag, r, len(x)))
    return out


def repasse(serie: pd.DataFrame):
    """Soma dos coeficientes de d_preco_t ~ d_brent_t ... d_brent_{t-6} (MQO)."""
    X = pd.concat({f"b{k}": serie["d_brent"].shift(k) for k in LAGS}, axis=1)
    m = pd.concat([serie["d_preco"].rename("y"), X], axis=1).dropna()
    if len(m) < 20:
        return np.nan, len(m)
    A = np.column_stack([np.ones(len(m)), m[[f"b{k}" for k in LAGS]].to_numpy()])
    coef, *_ = np.linalg.lstsq(A, m["y"].to_numpy(), rcond=None)
    return float(coef[1:].sum()), len(m)


def recortar(s: pd.DataFrame, ini, fim) -> pd.DataFrame:
    if ini:
        s = s[s["semana"] >= pd.Timestamp(ini)]
    if fim:
        s = s[s["semana"] <= pd.Timestamp(fim)]
    return s.sort_values("semana").reset_index(drop=True)


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--semanal", default=str(PROJECT_ROOT / "data" / "processed" / "grafo" / "preco_municipio_semana.parquet"))
    ap.add_argument("--brent-csv", default=str(PROJECT_ROOT / "data" / "external" / "brent_api.csv"))
    ap.add_argument("--ptax-csv", default=str(PROJECT_ROOT / "data" / "external" / "ptax_api.csv"))
    ap.add_argument("--produtos", nargs="+", default=["DIESEL S10", "GASOLINA"])
    ap.add_argument("--inicio", default="2023-01-01")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "resultados" / "relatorios" / "analise_geografica"))
    a = ap.parse_args()

    semanal_path = project_path(a.semanal)
    brent_path = project_path(a.brent_csv)
    ptax_path = project_path(a.ptax_csv)
    precos = carregar_precos(semanal_path, a.produtos)
    precos = precos[precos["semana"] >= pd.Timestamp(a.inicio)]
    sem_regiao = sorted(precos.loc[precos["regiao"].isna(), "estado"].unique())
    if sem_regiao:
        print(f"[aviso] UF sem regiao conhecida (ignorada nos agregados regionais): {sem_regiao}", file=sys.stderr)
    brent = carregar_brent_brl(brent_path, ptax_path)

    v = variacoes_municipais(precos)
    diagnostico(precos, v)
    var = pd.concat([agregar(v, None), agregar(v, "regiao"), agregar(v, "estado")], ignore_index=True)
    var = var.merge(brent[["semana", "brent_brl", "d_brent"]], on="semana", how="left")

    linhas_c, linhas_r = [], []
    for (nivel, local, produto), s in var.groupby(["nivel", "local", "produto"]):
        for per, (ini, fim) in PERIODOS.items():
            ss = recortar(s, ini, fim)
            for lag, r, n in correlacoes(ss):
                linhas_c.append((nivel, local, produto, per, lag, r, n))
            e, n = repasse(ss)
            linhas_r.append((nivel, local, produto, per, e, n))
    corr = pd.DataFrame(linhas_c, columns=["nivel", "local", "produto", "periodo", "lag_semanas", "r", "n"])
    corr["limiar_5pct"] = 1.96 / np.sqrt(corr["n"].clip(lower=1))
    corr["significativo"] = corr["r"].abs() > corr["limiar_5pct"]
    rep = pd.DataFrame(linhas_r, columns=["nivel", "local", "produto", "periodo", "repasse_6sem", "n"])

    out = project_path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    corr.round(4).to_csv(out / "correlacoes.csv", index=False)
    rep.round(4).to_csv(out / "repasse.csv", index=False)
    var.to_csv(out / "variacao_semanal.csv", index=False)

    # ------------------------------------------------------------ resumo
    melhor = (corr.dropna(subset=["r"]).sort_values("r", ascending=False)
                  .groupby(["nivel", "local", "produto", "periodo"], as_index=False).first())
    tab = melhor.merge(rep, on=["nivel", "local", "produto", "periodo"], suffixes=("", "_rep"))
    tab["celula"] = tab.apply(lambda x: f"{x.r:.2f} ({x.lag_semanas} sem){'*' if x.significativo else ''} / "
                                        f"{x.repasse_6sem:.3f}", axis=1)
    piv = tab.pivot_table(index=["nivel", "local"], columns=["produto", "periodo"], values="celula", aggfunc="first")
    piv.columns = [" ".join(c).strip() for c in piv.columns]
    piv = piv.reset_index()
    piv["_o"] = piv["nivel"].map({"Brasil": 0, "Região": 1, "UF": 2})
    piv = piv.sort_values(["_o", "local"]).drop(columns="_o")

    ult = precos["semana"].max()
    ini_p, fim_p = precos["semana"].min(), ult
    texto = [
        "# Petróleo (Brent em R$) e preços dos combustíveis — Brasil, regiões e estados",
        f"\nDados de preço: {ini_p:%d/%m/%Y} a {fim_p:%d/%m/%Y}; {precos['municipio'].nunique()} municípios, "
        f"{precos['estado'].nunique()} UFs; produtos: {', '.join(a.produtos)}.",
        f"Brent em R$: {brent['semana'].min():%d/%m/%Y} a {brent['semana'].max():%d/%m/%Y}.",
        "\nCada célula: **maior correlação** entre a variação semanal do preço e a do Brent em R$ "
        "(com a defasagem em semanas em que ocorre; * = significativa a 5%) / **repasse acumulado em 6 semanas** "
        "(elasticidade: 0,10 = alta de 10% no Brent associada a ~1% de alta no preço).",
        "Períodos: *completo* (2023 em diante) e *pre_guerra* (até 28/02/2026).",
        "\n" + piv.to_markdown(index=False),
        "\n## Como ler",
        "- Correlação e repasse medem associação, não causa. Preço na bomba também depende de tributos, "
        "subvenções, etanol/biodiesel na mistura, margens e da política de preços da Petrobras.",
        "- Se o efeito aparece no período completo e some no pré-guerra, ele vem do choque de 2026, "
        "não de uma relação estável.",
        "- Estados com poucos municípios pesquisados têm séries mais ruidosas; compare com o n em correlacoes.csv.",
    ]
    (out / "resumo.md").write_text("\n".join(texto), encoding="utf-8")
    print("\n".join(texto))
    print(f"\nArquivos gravados em {out}")


if __name__ == "__main__":
    main()