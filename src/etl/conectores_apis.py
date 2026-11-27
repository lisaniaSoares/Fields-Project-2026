#!/usr/bin/env python
"""
Conectores para dados publicos que alimentam as analises:
  - Dolar PTAX (Banco Central do Brasil, API Olinda)         -> diario
  - Petroleo Brent (FRED / Federal Reserve de St. Louis, CSV) -> diario
Cada conector tem alternativa em CSV local (os arquivos que voce ja tem).

ATENCAO: os enderecos abaixo seguem o padrao conhecido dessas APIs, mas NAO foram
testados no ambiente onde este codigo foi escrito (sem acesso a esses sites).
Teste na sua maquina:   python src/etl/conectores_apis.py --testar

Uso:
    python src/etl/conectores_apis.py --testar
    python src/etl/conectores_apis.py --baixar --inicio 2024-09-16 --fim 2026-09-15 --pasta data/external
"""
import argparse
import io
import sys
from pathlib import Path

import pandas as pd

LITROS_POR_BARRIL = 158.987
TIMEOUT = 120
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def project_path(caminho) -> Path:
    path = Path(caminho)
    return path if path.is_absolute() else PROJECT_ROOT / path


# ------------------------------------------------------------------ utilitarios
def inicio_semana_anp(datas) -> pd.Series:
    """Semana ANP: domingo a sabado; rotulo = domingo."""
    return pd.to_datetime(datas).dt.to_period("W-SAT").dt.start_time


def _get(url: str) -> "requests.Response":
    import requests
    r = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    return r


# ---------------------------------------------------------------------- PTAX
def ptax_api(inicio, fim) -> pd.DataFrame:
    """Dolar PTAX de venda por dia (API Olinda do Banco Central)."""
    f = lambda d: pd.Timestamp(d).strftime("%m-%d-%Y")             # a API usa MM-DD-AAAA
    url = ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
           "CotacaoDolarPeriodo(dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)"
           f"?@dataInicial='{f(inicio)}'&@dataFinalCotacao='{f(fim)}'&$format=json&$top=20000")
    v = pd.DataFrame(_get(url).json()["value"])
    if v.empty:
        raise RuntimeError("API do BCB devolveu 0 linhas")
    v["data"] = pd.to_datetime(v["dataHoraCotacao"]).dt.normalize()
    v = v.sort_values("dataHoraCotacao")
    return (v.groupby("data", as_index=False)["cotacaoVenda"].last()
             .rename(columns={"cotacaoVenda": "ptax_venda"}))


def ptax_csv(caminho) -> pd.DataFrame:
    """CSV no formato que voce enviou (Data;...;Compra;Venda), mesmo desordenado."""
    d = pd.read_csv(project_path(caminho), sep=";", decimal=",", parse_dates=["Data"])
    d = d.sort_values("Data").groupby("Data", as_index=False)["Venda"].last()
    return d.rename(columns={"Data": "data", "Venda": "ptax_venda"})


def carregar_ptax(inicio, fim, csv_local=None, offline=False):
    """Devolve (DataFrame[data, ptax_venda], origem)."""
    if not offline:
        try:
            return ptax_api(inicio, fim), "API BCB"
        except Exception as e:                                       # noqa: BLE001
            print(f"[aviso] PTAX via API falhou ({type(e).__name__}: {str(e)[:90]}).", file=sys.stderr)
    if csv_local and project_path(csv_local).exists():
        d = ptax_csv(csv_local)
        return d[(d.data >= pd.Timestamp(inicio)) & (d.data <= pd.Timestamp(fim))], f"CSV local ({csv_local})"
    raise RuntimeError("Sem PTAX: API indisponivel e CSV local nao informado/encontrado.")


# --------------------------------------------------------------------- Brent
def brent_fred(inicio, fim) -> pd.DataFrame:
    """Brent spot diario (US$/barril) pelo CSV publico do FRED (serie DCOILBRENTEU)."""
    url = (f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU"
           f"&cosd={pd.Timestamp(inicio):%Y-%m-%d}&coed={pd.Timestamp(fim):%Y-%m-%d}")
    d = pd.read_csv(io.StringIO(_get(url).text))
    col_data, col_val = d.columns[0], d.columns[1]                    # DATE ou observation_date
    d[col_val] = pd.to_numeric(d[col_val], errors="coerce")           # "." = sem cotacao
    d = d.dropna().rename(columns={col_data: "data", col_val: "brent_usd"})
    d["data"] = pd.to_datetime(d["data"])
    if d.empty:
        raise RuntimeError("FRED devolveu 0 linhas")
    return d[["data", "brent_usd"]]


def ice_mensal_csv(caminho) -> pd.DataFrame:
    """CSV 'ice_petroleo_limpo' (1 valor por mes, datas = domingo da ultima semana do mes)."""
    d = pd.read_csv(caminho, sep=";", decimal=",", parse_dates=["Data"]).sort_values("Data")
    d["mes"] = (d["Data"] - pd.Timedelta(days=3)).dt.to_period("M")
    return d[["mes", "Último"]].rename(columns={"Último": "brent_usd"})


def carregar_brent(inicio, fim, csv_mensal=None, offline=False):
    """Devolve (DataFrame, granularidade, origem). granularidade: 'diario' ou 'mensal'."""
    local = PROJECT_ROOT / "data" / "external" / "brent_api.csv"
    if local.exists():
        d = pd.read_csv(local, parse_dates=["data"])
        return d[(d["data"] >= pd.Timestamp(inicio)) & (d["data"] <= pd.Timestamp(fim))], "diario", f"CSV local diario ({local})"
    if not offline:
        try:
            return brent_fred(inicio, fim), "diario", "FRED (DCOILBRENTEU)"
        except Exception as e:                                       # noqa: BLE001
            print(f"[aviso] Brent via FRED falhou ({type(e).__name__}: {str(e)[:90]}).", file=sys.stderr)
    if csv_mensal and project_path(csv_mensal).exists():
        d = ice_mensal_csv(csv_mensal)
        inicio_mes = pd.Timestamp(inicio).to_period("M")
        fim_mes = pd.Timestamp(fim).to_period("M")
        d = d[d["mes"].between(inicio_mes, fim_mes)]
        return d, "mensal", f"CSV local mensal ({csv_mensal})"
    raise RuntimeError("Sem Brent: API indisponivel e CSV local nao informado/encontrado.")


# ------------------------------------------------------------------ features
def montar_features_semanais(semanas: pd.Series, ptax: pd.DataFrame, brent: pd.DataFrame, granularidade: str):
    """Tabela por semana ANP com PTAX, Brent em US$ e em R$ (por barril e por litro)."""
    base = pd.DataFrame({"semana": pd.to_datetime(sorted(set(pd.to_datetime(semanas))))})
    p = ptax.copy()
    p["semana"] = inicio_semana_anp(p["data"])
    base = base.merge(p.groupby("semana", as_index=False)["ptax_venda"].mean(), on="semana", how="left")
    if granularidade == "diario":
        b = brent.copy()
        b["semana"] = inicio_semana_anp(b["data"])
        base = base.merge(b.groupby("semana", as_index=False)["brent_usd"].mean(), on="semana", how="left")
    else:                                   # mensal: cada semana recebe o valor do seu mes (pela quarta-feira)
        base["mes"] = (base["semana"] + pd.Timedelta(days=3)).dt.to_period("M")
        base = base.merge(brent, on="mes", how="left")
    base["brent_granularidade"] = granularidade
    base["brent_brl_barril"] = base["brent_usd"] * base["ptax_venda"]
    base["brent_brl_litro"] = base["brent_brl_barril"] / LITROS_POR_BARRIL
    return base


# ------------------------------------------------------------------------ CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--testar", action="store_true", help="testa as duas APIs e mostra o resultado")
    ap.add_argument("--baixar", action="store_true", help="grava ptax_api.csv e brent_api.csv")
    ap.add_argument("--inicio", default="2024-09-16")
    ap.add_argument("--fim", default=str(pd.Timestamp.today().date()))
    ap.add_argument("--pasta", default=str(PROJECT_ROOT / "data" / "external"))
    a = ap.parse_args()
    if not (a.testar or a.baixar):
        ap.print_help()
        return

    teste = a.testar and not a.baixar
    ini, fim = (str((pd.Timestamp.today() - pd.Timedelta(days=30)).date()), a.fim) if teste else (a.inicio, a.fim)
    resultados = {}
    for nome, func in (("PTAX (BCB)", ptax_api), ("Brent (FRED)", brent_fred)):
        try:
            d = func(ini, fim)
            resultados[nome] = d
            print(f"OK      {nome}: {len(d)} linhas, {d['data'].min():%Y-%m-%d} a {d['data'].max():%Y-%m-%d}")
        except Exception as e:                                       # noqa: BLE001
            print(f"FALHOU  {nome}: {type(e).__name__}: {str(e)[:150]}")
    if a.baixar:
        pasta = project_path(a.pasta)
        pasta.mkdir(parents=True, exist_ok=True)
        if "PTAX (BCB)" in resultados:
            resultados["PTAX (BCB)"].to_csv(pasta / "ptax_api.csv", index=False)
        if "Brent (FRED)" in resultados:
            resultados["Brent (FRED)"].to_csv(pasta / "brent_api.csv", index=False)
        print(f"Gravado em {pasta}")


if __name__ == "__main__":
    main()
