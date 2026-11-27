#!/usr/bin/env python
"""
Monta um grafo estruturado (sem LLM, sem API) a partir dos CSVs de precos de
combustiveis da ANP (separador ';', 16 colunas, um registro por coleta).

Uso (Windows, dentro do fields_env):
    python src\\graphrag\\build_fuel_graph.py data\\raw\\pt1 data\\raw\\pt2 --out data\\processed\\grafo

Aceita uma ou mais pastas (ou arquivos .csv). Saidas em --out:
    nodes.parquet                  nos: regiao, estado, municipio, revenda, bandeira, produto
    edges.parquet                  arestas tipadas entre os nos
    precos.parquet                 observacoes limpas (revenda, produto, data, valor, unidade)
    preco_municipio_mes.parquet    agregado: media/mediana/min/max por municipio, produto e mes
    preco_municipio_semana.parquet idem por semana (domingo a sabado), com n e dias de coleta: serie para previsao
    grafo.graphml                  o mesmo grafo para abrir em Gephi/Neo4j/networkx
    relatorio.md                   contagens e problemas de qualidade encontrados

Observacao: precos NAO sao somados entre unidades diferentes (R$/litro,
R$/13 kg, R$/m3); toda agregacao inclui a coluna 'unidade'.
"""
import argparse
import glob
import os
import sys

import networkx as nx
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def project_path(caminho):
    return caminho if os.path.isabs(caminho) else os.path.join(PROJECT_ROOT, caminho)


COLS = {
    "Regiao - Sigla": "regiao",
    "Estado - Sigla": "estado",
    "Municipio": "municipio",
    "Revenda": "revenda",
    "CNPJ da Revenda": "cnpj",
    "Nome da Rua": "rua",
    "Numero Rua": "numero",
    "Complemento": "complemento",
    "Bairro": "bairro",
    "Cep": "cep",
    "Produto": "produto",
    "Data da Coleta": "data",
    "Valor de Venda": "valor_venda",
    "Valor de Compra": "valor_compra",
    "Unidade de Medida": "unidade",
    "Bandeira": "bandeira",
}


# colunas que podem faltar (formato "_limpo": sem Complemento e sem Valor de Compra)
OPCIONAIS = {"Complemento", "Valor de Compra", "Nome da Rua", "Numero Rua", "Bairro", "Cep"}


def listar_csvs(entradas):
    arquivos = []
    for e in entradas:
        if os.path.isdir(e):
            arquivos += glob.glob(os.path.join(e, "**", "*.csv"), recursive=True)
        elif os.path.isfile(e):
            arquivos.append(e)
    return sorted(set(arquivos))


def ler_csv(caminho):
    for enc in ("utf-8-sig", "latin-1"):
        try:
            d = pd.read_csv(caminho, sep=";", encoding=enc, dtype=str)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise RuntimeError(f"nao consegui ler {caminho}")
    faltando = [c for c in COLS if c not in d.columns and c not in OPCIONAIS]
    if faltando:
        raise RuntimeError(f"{caminho}: colunas ausentes {faltando}")
    for c in OPCIONAIS:            # arquivos "_limpo" nao trazem estas colunas
        if c not in d.columns:
            d[c] = None
    d = d[list(COLS)].rename(columns=COLS)
    d["arquivo"] = os.path.basename(caminho)
    return d


def salvar(df, pasta, nome):
    """Grava em Parquet; se o pyarrow nao estiver instalado, grava CSV."""
    try:
        df.to_parquet(os.path.join(pasta, nome + ".parquet"), index=False)
    except ImportError:
        df.to_csv(os.path.join(pasta, nome + ".csv"), index=False, encoding="utf-8")


def moda(s):
    s = s.dropna()
    return s.mode().iat[0] if len(s) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("entradas", nargs="+", help="pastas ou arquivos .csv")
    ap.add_argument("--out", default=os.path.join("data", "processed", "grafo"))
    args = ap.parse_args()

    entradas = [project_path(caminho) for caminho in args.entradas]
    out = project_path(args.out)
    arquivos = listar_csvs(entradas)
    if not arquivos:
        sys.exit("Nenhum CSV encontrado.")
    os.makedirs(out, exist_ok=True)

    df = pd.concat([ler_csv(f) for f in arquivos], ignore_index=True)
    rel = {"arquivos": len(arquivos), "linhas_lidas": len(df)}

    # ---- limpeza ----
    for c in df.columns:
        if c != "arquivo":
            df[c] = df[c].str.strip()
    df = df.replace({"": None})
    df["numero"] = df["numero"].str.replace("S?N", "S/N", regex=False)
    df["cnpj"] = df["cnpj"].str.replace(r"\D", "", regex=True)
    # aceita dd/mm/aaaa (bruto) e aaaa-mm-dd (arquivos "_limpo")
    data_br = pd.to_datetime(df["data"], format="%d/%m/%Y", errors="coerce")
    data_iso = pd.to_datetime(df["data"], format="%Y-%m-%d", errors="coerce")
    df["data"] = data_br.fillna(data_iso)
    for c in ("valor_venda", "valor_compra"):
        df[c] = pd.to_numeric(df[c].str.replace(",", ".", regex=False), errors="coerce")
    if df["valor_compra"].notna().sum() == 0:
        df = df.drop(columns="valor_compra")
        rel["valor_compra"] = "vazio em 100% das linhas (coluna descartada)"

    obrig = ["cnpj", "produto", "data", "valor_venda", "municipio", "estado"]
    ruins = df[obrig].isna().any(axis=1)
    rel["linhas_descartadas_campos_obrigatorios"] = int(ruins.sum())
    df = df[~ruins]
    cnpj_curto = df["cnpj"].str.len() != 14
    rel["cnpj_com_tamanho_diferente_de_14"] = int(cnpj_curto.sum())
    df = df[~cnpj_curto]
    antes = len(df)
    df = df.drop_duplicates(subset=["cnpj", "produto", "data", "valor_venda", "unidade"])
    rel["linhas_duplicadas_removidas"] = antes - len(df)
    rel["linhas_finais"] = len(df)
    rel["periodo"] = f"{df['data'].min():%d/%m/%Y} a {df['data'].max():%d/%m/%Y}"

    # ---- tabela de observacoes ----
    precos = df[["cnpj", "produto", "data", "valor_venda", "unidade"]].copy()
    salvar(precos, out, "precos")

    df["mes"] = df["data"].dt.to_period("M").astype(str)
    agg = (
        df.groupby(["estado", "municipio", "produto", "unidade", "mes"])["valor_venda"]
        .agg(n="count", media="mean", mediana="median", minimo="min", maximo="max")
        .round(3)
        .reset_index()
    )
    salvar(agg, out, "preco_municipio_mes")

    # semana ANP: domingo a sabado (rotulo = domingo de inicio)
    df["semana"] = df["data"].dt.to_period("W-SAT").dt.start_time.dt.strftime("%Y-%m-%d")
    semanal = (
        df.groupby(["estado", "municipio", "produto", "unidade", "semana"])
        .agg(n=("valor_venda", "count"), dias=("data", "nunique"), media=("valor_venda", "mean"),
             mediana=("valor_venda", "median"), minimo=("valor_venda", "min"), maximo=("valor_venda", "max"))
        .round(3)
        .reset_index()
    )  # 'dias' = dias distintos com coleta na semana: semanas de borda incompletas tem poucos dias
    salvar(semanal, out, "preco_municipio_semana")

    # ---- revendas: um no por CNPJ (atributos = valor mais frequente) ----
    g = df.groupby("cnpj")
    revendas = g.agg(
        nome=("revenda", moda), rua=("rua", moda), numero=("numero", moda),
        bairro=("bairro", moda), cep=("cep", moda),
        estado=("estado", moda), municipio=("municipio", moda),
    ).reset_index()
    conflitos = {
        "revendas_com_mais_de_um_nome": int((g["revenda"].nunique() > 1).sum()),
        "revendas_em_mais_de_um_municipio": int((g[["estado", "municipio"]].nunique().max(axis=1) > 1).sum()),
        "revendas_com_mais_de_uma_bandeira": int((g["bandeira"].nunique() > 1).sum()),
    }
    rel.update(conflitos)

    # ---- nos ----
    nos = []
    for r in sorted(df["regiao"].dropna().unique()):
        nos.append((f"regiao:{r}", "regiao", r))
    est_reg = df.dropna(subset=["regiao"]).groupby("estado")["regiao"].agg(moda)
    for e in sorted(df["estado"].unique()):
        nos.append((f"estado:{e}", "estado", e))
    mun = revendas[["estado", "municipio"]].drop_duplicates()
    for e, m in mun.itertuples(index=False):
        nos.append((f"municipio:{e}|{m}", "municipio", f"{m} ({e})"))
    for r in revendas.itertuples(index=False):
        nos.append((f"revenda:{r.cnpj}", "revenda", r.nome))
    for b in sorted(df["bandeira"].dropna().unique()):
        nos.append((f"bandeira:{b}", "bandeira", b))
    for p, u in df[["produto", "unidade"]].drop_duplicates().itertuples(index=False):
        nos.append((f"produto:{p}", "produto", f"{p} ({u})" if u else p))
    nodes = pd.DataFrame(nos, columns=["id", "tipo", "nome"]).drop_duplicates("id")

    # atributos extras nas revendas
    extra = revendas.set_index("cnpj")
    nodes = nodes.merge(
        extra.add_prefix("end_").reset_index().assign(id=lambda x: "revenda:" + x["cnpj"]).drop(columns="cnpj"),
        on="id", how="left",
    )

    # ---- arestas ----
    arestas = []
    for e, r in est_reg.items():
        arestas.append((f"estado:{e}", f"regiao:{r}", "em_regiao", None, None, None, None, None))
    for e, m in mun.itertuples(index=False):
        arestas.append((f"municipio:{e}|{m}", f"estado:{e}", "em_estado", None, None, None, None, None))
    for r in revendas.itertuples(index=False):
        arestas.append((f"revenda:{r.cnpj}", f"municipio:{r.estado}|{r.municipio}", "em_municipio",
                        None, None, None, None, None))

    ban = (df.dropna(subset=["bandeira"]).groupby(["cnpj", "bandeira"])["data"]
           .agg(n_obs="count", primeira="min", ultima="max").reset_index())
    for r in ban.itertuples(index=False):
        arestas.append((f"revenda:{r.cnpj}", f"bandeira:{r.bandeira}", "tem_bandeira",
                        int(r.n_obs), None, r.primeira.strftime("%Y-%m-%d"), r.ultima.strftime("%Y-%m-%d"), None))

    ven = (df.groupby(["cnpj", "produto"])
           .agg(n_obs=("valor_venda", "count"), media=("valor_venda", "mean"),
                primeira=("data", "min"), ultima=("data", "max")).reset_index())
    for r in ven.itertuples(index=False):
        arestas.append((f"revenda:{r.cnpj}", f"produto:{r.produto}", "vende",
                        int(r.n_obs), round(float(r.media), 3),
                        r.primeira.strftime("%Y-%m-%d"), r.ultima.strftime("%Y-%m-%d"), None))
    edges = pd.DataFrame(arestas, columns=["origem", "destino", "relacao", "n_obs", "preco_medio",
                                           "primeira_coleta", "ultima_coleta", "obs"]).drop(columns="obs")

    salvar(nodes, out, "nodes")
    salvar(edges, out, "edges")

    # ---- GraphML ----
    G = nx.MultiDiGraph()
    for r in nodes.itertuples(index=False):
        attrs = {k: v for k, v in r._asdict().items() if k != "id" and pd.notna(v)}
        G.add_node(r.id, **attrs)
    for r in edges.itertuples(index=False):
        attrs = {k: v for k, v in r._asdict().items() if k not in ("origem", "destino") and pd.notna(v)}
        G.add_edge(r.origem, r.destino, **attrs)
    nx.write_graphml(G, os.path.join(out, "grafo.graphml"))

    # ---- relatorio ----
    L = ["# Relatorio do grafo estruturado de combustiveis", ""]
    for k, v in rel.items():
        L.append(f"- {k.replace('_', ' ')}: {v}")
    L += ["", "## Nos", nodes["tipo"].value_counts().to_string(),
          "", "## Arestas", edges["relacao"].value_counts().to_string(),
          "", "## Observacoes de preco por produto",
          precos["produto"].value_counts().to_string(),
          "", f"Total: {G.number_of_nodes()} nos, {G.number_of_edges()} arestas."]
    open(os.path.join(out, "relatorio.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
