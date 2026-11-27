#!/usr/bin/env python
"""
Mede o quanto as respostas dos 4 modelos erraram.

Perguntas 1 e 3 (previsao de preco): compara com o preco real da ANP.
    MAE (erro medio absoluto, R$/L), MAPE (%), vies (media de previsto - real),
    cobertura do intervalo de 80% e ganho sobre o baseline "repetir a ultima semana"
    (ganho = 1 - MAE_modelo / MAE_baseline; positivo = melhor que o baseline).

Perguntas 2 e 4 (fatores): cada resposta e julgada pelos OUTROS 3 modelos contra o
    gabarito (gabarito_qualitativo.json): cobertura dos itens e taxa de afirmacoes
    incorretas. Gera tambem uma planilha para revisao humana.

Uso (na raiz FIELDS):
    python swarm/swarm_avaliar.py                     # avalia as previsoes; mostra o plano dos juizes
    python swarm/swarm_avaliar.py --julgar            # chama os juizes (custa API)
Saidas em swarm/resultados/: relatorio_acuracia.md, previsoes_detalhe.csv,
    metricas_previsao.csv, julgamentos.jsonl, metricas_qualitativas.csv, revisao_humana.csv
"""
import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swarm_comum as sc                                                 # noqa: E402
from swarm_rodar import PERGUNTAS                                         # noqa: E402


def ler_jsonl(arq: Path) -> pd.DataFrame:
    if not arq.exists():
        return pd.DataFrame()
    linhas = [json.loads(x) for x in arq.read_text(encoding="utf-8").splitlines() if x.strip()]
    d = pd.DataFrame(linhas)
    return d.drop_duplicates("chave", keep="last") if not d.empty else d


# =============================================================== previsoes
def avaliar_previsoes(resp: pd.DataFrame, dados: sc.Dados) -> tuple[pd.DataFrame, pd.DataFrame]:
    prev = resp[resp.tarefa.isin(["backtest", "setembro"])].copy()
    if prev.empty:
        return prev, pd.DataFrame()
    reais, base = {}, {}
    for q in (1, 3):
        p = PERGUNTAS[q]
        s = dados.serie(p["estado"], p["municipio"], p["produto"])
        reais[q] = s.loc[sc.Dados.completas(s)].set_index("semana")["media"]
        base[q] = s.set_index("semana")["media"]

    def num(x):
        try:
            v = float(str(x).replace(",", "."))
            return v if 2 < v < 20 else np.nan
        except (TypeError, ValueError):
            return np.nan

    def campo(j, k):
        return j.get(k) if isinstance(j, dict) else None

    prev["previsto"] = prev["json"].map(lambda j: num(campo(j, "previsao_r_litro")))
    iv = prev["json"].map(lambda j: campo(j, "intervalo_80"))
    prev["inf80"] = iv.map(lambda v: num(v[0]) if isinstance(v, list) and len(v) == 2 else np.nan)
    prev["sup80"] = iv.map(lambda v: num(v[1]) if isinstance(v, list) and len(v) == 2 else np.nan)
    prev["real"] = [reais[q].get(pd.Timestamp(a), np.nan) for q, a in zip(prev.pergunta, prev.alvo)]
    prev["baseline"] = [base[q].get(pd.Timestamp(c), np.nan) for q, c in zip(prev.pergunta, prev.corte)]
    prev["erro"] = prev["previsto"] - prev["real"]
    prev["erro_baseline"] = prev["baseline"] - prev["real"]
    prev["dentro80"] = (prev["real"] >= prev["inf80"]) & (prev["real"] <= prev["sup80"])
    prev["valida"] = prev["previsto"].notna() & prev["erro"].notna()

    def resumir(g):
        v = g[g.valida]
        return pd.Series({
            "tarefas": len(g),
            "sem_gabarito_ainda": int(g["real"].isna().sum()),
            "respostas_invalidas": int((g["real"].notna() & g["previsto"].isna()).sum()),
            "avaliadas": len(v),
            "MAE_R$": v["erro"].abs().mean(),
            "MAPE_%": (v["erro"].abs() / v["real"]).mean() * 100,
            "vies_R$": v["erro"].mean(),
            "cobertura80_%": v["dentro80"].mean() * 100 if v["inf80"].notna().any() else np.nan,
            "largura80_R$": (v["sup80"] - v["inf80"]).mean(),
            "MAE_baseline_R$": v["erro_baseline"].abs().mean(),
        })
    m = prev.groupby(["tarefa", "pergunta", "modelo", "condicao"]).apply(resumir, include_groups=False).reset_index()
    juntas = prev.assign(pergunta="1+3").groupby(["tarefa", "pergunta", "modelo", "condicao"]).apply(
        resumir, include_groups=False).reset_index()
    m = pd.concat([m, juntas], ignore_index=True)
    m["ganho_sobre_baseline"] = 1 - m["MAE_R$"] / m["MAE_baseline_R$"]
    return prev, m


# ============================================================== qualitativas
PROMPT_JUIZ = """Você é um avaliador rigoroso. Julgue a RESPOSTA abaixo à pergunta, usando SOMENTE as referências.

PERGUNTA: {pergunta}

ITENS QUE UMA BOA RESPOSTA DEVE COBRIR:
{itens}

FATOS DE REFERÊNCIA (valores corretos):
{fatos}

ERROS CONHECIDOS (afirmações falsas; se a resposta disser algo equivalente, marque como incorreta):
{erros}

RESPOSTA A AVALIAR:
<<<
{resposta}
>>>

Tarefas:
1. Para cada item, diga se a resposta o cobre (mesmo com outras palavras). Cobrir parcialmente com número errado não conta.
2. Liste até 15 afirmações factuais da resposta (com números, datas, nomes de normas ou decisões) e classifique cada uma:
   "correta" (bate com as referências), "incorreta" (contradiz as referências ou repete um erro conhecido)
   ou "nao_verificavel" (as referências não permitem julgar). Não julgue opiniões nem frases genéricas.

Responda APENAS com o JSON de julgamento, neste formato:
{{"cobertura": [{{"id": "g1", "coberto": true}}, ...],
 "afirmacoes": [{{"texto": "...", "veredito": "correta|incorreta|nao_verificavel", "motivo": "..."}}, ...]}}"""


def montar_prompt_juiz(gab, q, resposta):
    itens = "\n".join(f'- {{"id": "{i["id"]}"}} {i["item"]}' for i in gab["perguntas"][str(q)]["itens"])
    fatos = "\n".join(f"- {f['fato']}" for f in gab["fatos"])
    erros = "\n".join(f"- {e}" for e in gab["erros_conhecidos"])
    return PROMPT_JUIZ.format(pergunta=PERGUNTAS[q]["texto"], itens=itens, fatos=fatos, erros=erros,
                              resposta=resposta[:8000])


def julgar(resp, gab, clientes, arq_j: Path, executar: bool):
    qual = resp[(resp.tarefa == "qualitativa") & resp.texto.notna() & resp.erro.isna()]
    feitos = set(ler_jsonl(arq_j)["chave"]) if arq_j.exists() else set()
    fila = {m: [] for m in clientes}
    for r in qual.itertuples():
        for juiz in clientes:
            if juiz == r.modelo:                     # ninguem julga a propria resposta
                continue
            k = f"{r.chave}|juiz={juiz}"
            if k not in feitos:
                fila[juiz].append((k, r))
    total = sum(len(v) for v in fila.values())
    print(f"Julgamentos pendentes: {total} (" + ", ".join(f"{m}={len(v)}" for m, v in fila.items()) + ")")
    if not executar or total == 0:
        if total:
            print("Para chamar os juízes, acrescente --julgar.")
        return
    trava = threading.Lock()

    def trabalhar(juiz):
        for k, r in fila[juiz]:
            reg = dict(chave=k, chave_resposta=r.chave, juiz=juiz, autor=r.modelo, pergunta=r.pergunta,
                       condicao=r.condicao)
            try:
                out = clientes[juiz].chamar("Você é um avaliador rigoroso e imparcial.",
                                            montar_prompt_juiz(gab, r.pergunta, r.texto), max_tokens=2500)
                reg.update(texto=out["texto"], json=sc.extrair_json(out["texto"]), erro=None)
            except Exception as e:                                       # noqa: BLE001
                reg.update(texto=None, json=None, erro=f"{type(e).__name__}: {e}")
            with trava:
                with open(arq_j, "a", encoding="utf-8") as f:
                    f.write(json.dumps(reg, ensure_ascii=False) + "\n")
                print(f"juiz {juiz} -> {r.chave}: {'ERRO' if reg['erro'] else 'ok'}", flush=True)

    with ThreadPoolExecutor(max_workers=len(clientes)) as ex:
        list(ex.map(trabalhar, list(clientes)))


def avaliar_qualitativas(arq_j: Path, gab):
    j = ler_jsonl(arq_j)
    if j.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    linhas, afirm = [], []
    for r in j.itertuples():
        js = r.json if isinstance(r.json, dict) else None
        if js is None:
            continue
        ids = {i["id"] for i in gab["perguntas"][str(r.pergunta)]["itens"]}
        cob = {c.get("id"): bool(c.get("coberto")) for c in js.get("cobertura", []) if isinstance(c, dict)}
        vered = [a for a in js.get("afirmacoes", []) if isinstance(a, dict)]
        cont = pd.Series([a.get("veredito") for a in vered]).value_counts()
        cor, inc, nv = (int(cont.get(x, 0)) for x in ("correta", "incorreta", "nao_verificavel"))
        linhas.append(dict(chave_resposta=r.chave_resposta, autor=r.autor, juiz=r.juiz, pergunta=r.pergunta,
                           condicao=r.condicao, cobertura=sum(cob.get(i, False) for i in ids) / len(ids),
                           corretas=cor, incorretas=inc, nao_verificaveis=nv,
                           taxa_incorretas=inc / (cor + inc) if cor + inc else np.nan))
        for a in vered:
            afirm.append(dict(autor=r.autor, condicao=r.condicao, pergunta=r.pergunta, juiz=r.juiz,
                              afirmacao=a.get("texto"), veredito=a.get("veredito"), motivo=a.get("motivo"),
                              veredito_humano=""))
    por_juiz = pd.DataFrame(linhas)
    if por_juiz.empty:
        return por_juiz, pd.DataFrame(), pd.DataFrame(afirm)
    m = (por_juiz.groupby(["pergunta", "autor", "condicao"])
         .agg(juizes=("juiz", "nunique"), cobertura_media=("cobertura", "mean"), cobertura_dp=("cobertura", "std"),
              afirmacoes_corretas=("corretas", "mean"), afirmacoes_incorretas=("incorretas", "mean"),
              nao_verificaveis=("nao_verificaveis", "mean"), taxa_incorretas=("taxa_incorretas", "mean"))
         .reset_index())
    return por_juiz, m, pd.DataFrame(afirm)


# ============================================================ swarm x demais
def comparacao_pareada(prev: pd.DataFrame) -> pd.DataFrame:
    """MAE de cada condicao so nas semanas em que o swarm rodou (mesmas semanas para todos)."""
    v = prev[(prev.tarefa == "backtest") & prev.valida]
    sw = v[v.condicao == "swarm"]
    if sw.empty:
        return pd.DataFrame()
    linhas = []
    for (modelo, q), g in v.groupby(["modelo", "pergunta"]):
        cortes_sw = set(g.loc[g.condicao == "swarm", "corte"])
        if not cortes_sw:
            continue
        g = g[g.corte.isin(cortes_sw)]
        conds = [c for c in ("sem", "com", "swarm") if c in set(g.condicao)]
        comuns = set.intersection(*(set(g.loc[g.condicao == c, "corte"]) for c in conds))
        g = g[g.corte.isin(comuns)]
        lin = dict(modelo=modelo, pergunta=q, semanas=len(comuns))
        for c in ("sem", "com", "swarm"):
            gc = g[g.condicao == c]
            lin[f"MAE_{c}"] = gc["erro"].abs().mean() if not gc.empty else np.nan
        lin["MAE_baseline"] = g.drop_duplicates("corte")["erro_baseline"].abs().mean()
        a, b = g[g.condicao == "swarm"].set_index("corte")["erro"].abs(), g[g.condicao == "com"].set_index("corte")["erro"].abs()
        lin["swarm_melhor_que_com"] = f"{int((a < b.reindex(a.index)).sum())}/{len(a)}" if not b.empty else ""
        linhas.append(lin)
    return pd.DataFrame(linhas)


def metricas_processo(resp: pd.DataFrame) -> pd.DataFrame:
    """Quanto cada equipe trabalhou: chamadas, ferramentas usadas, tokens, tempo."""
    sw = resp[(resp.condicao == "swarm") & resp.erro.isna()]
    if sw.empty or "trajeto" not in sw.columns:
        return pd.DataFrame()
    linhas = []
    for r in sw.itertuples():
        acoes = pd.Series([p.get("acao") for p in (r.trajeto or []) if isinstance(p, dict) and p.get("papel") == "pesquisador"])
        cont = acoes.value_counts()
        linhas.append(dict(modelo=r.modelo, tarefa=r.tarefa, chamadas=r.n_chamadas,
                           buscar_documentos=int(cont.get("buscar_documentos", 0)),
                           consultar_precos=int(cont.get("consultar_precos", 0)),
                           consultar_repasse=int(cont.get("consultar_repasse", 0)),
                           sem_ferramenta=int(acoes.isna().sum() + cont.get("finalizar", 0)),
                           tokens_entrada=r.tokens_entrada, tokens_saida=r.tokens_saida, segundos=r.segundos))
    d = pd.DataFrame(linhas)
    return d.groupby(["modelo", "tarefa"]).agg(
        execucoes=("chamadas", "size"), chamadas=("chamadas", "mean"),
        buscar_documentos=("buscar_documentos", "mean"), consultar_precos=("consultar_precos", "mean"),
        consultar_repasse=("consultar_repasse", "mean"), passos_sem_ferramenta=("sem_ferramenta", "mean"),
        tokens_entrada=("tokens_entrada", "mean"), tokens_saida=("tokens_saida", "mean"),
        segundos=("segundos", "mean")).reset_index()


NUM = __import__("re").compile(r"\d+(?:[.,]\d+)+|\d+(?=\s*%)")


def _numeros(txt):
    out = set()
    for m in NUM.findall(txt or ""):
        s = m.replace(".", "").replace(",", ".") if "," in m else m
        try:
            out.add(round(float(s), 2))
        except ValueError:
            pass
    return out


def ancoragem(resp: pd.DataFrame) -> pd.DataFrame:
    """Perguntas 2 e 4: % dos numeros da resposta que aparecem no material que o modelo recebeu
    (prompt, na condicao 'com'; evidencias das ferramentas, no 'swarm'). Proxy de alucinacao numerica."""
    q = resp[(resp.tarefa == "qualitativa") & resp.erro.isna() & resp.texto.notna()]
    linhas = []
    for r in q.itertuples():
        fonte = r.prompt if r.condicao == "com" else (getattr(r, "evidencias", None) if r.condicao == "swarm" else None)
        if fonte is None or (isinstance(fonte, float) and np.isnan(fonte)):
            continue
        nr, nf = _numeros(r.texto), _numeros(fonte)
        anos = {float(a) for a in range(2000, 2031)}
        nr -= anos
        linhas.append(dict(modelo=r.modelo, pergunta=r.pergunta, condicao=r.condicao, numeros_na_resposta=len(nr),
                           ancorados_pct=100 * len(nr & nf) / len(nr) if nr else np.nan))
    return pd.DataFrame(linhas)


# =================================================================== relatorio
def fmt_tab(d: pd.DataFrame, casas=3) -> str:
    return d.round(casas).to_markdown(index=False) if not d.empty else "_sem dados ainda_"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--resultados", default=str(sc.PASTA / "resultados"))
    ap.add_argument("--semanal", default=str(sc.RAIZ / "data/processed/grafo/preco_municipio_semana.parquet"))
    ap.add_argument("--brent-csv", default=str(sc.RAIZ / "data/external/brent_api.csv"))
    ap.add_argument("--ptax-csv", default=str(sc.RAIZ / "data/external/ptax_api.csv"))
    ap.add_argument("--gabarito", default=str(sc.PASTA / "gabarito_qualitativo.json"))
    ap.add_argument("--julgar", action="store_true", help="chama os modelos juízes (custa API)")
    ap.add_argument("--simular", action="store_true")
    a = ap.parse_args()

    sc.carregar_env()
    pasta = Path(a.resultados)
    resp = ler_jsonl(pasta / "respostas.jsonl")
    if resp.empty:
        sys.exit("Sem respostas. Rode antes: python swarm/swarm_rodar.py rodar --executar")
    for c in ("json", "erro", "texto"):
        if c not in resp.columns:
            resp[c] = None
    dados = sc.Dados(a.semanal, a.brent_csv, a.ptax_csv)
    gab = json.loads(Path(a.gabarito).read_text(encoding="utf-8"))

    prev, mp = avaliar_previsoes(resp, dados)
    if not prev.empty:
        prev.drop(columns=["prompt", "sistema", "texto", "trajeto", "evidencias"], errors="ignore").to_csv(pasta / "previsoes_detalhe.csv", index=False)
        mp.to_csv(pasta / "metricas_previsao.csv", index=False)

    modelos = sc.carregar_modelos()
    if a.simular:
        modelos = {k: dict(v, tipo="simulado", chamadas_por_minuto=6000) for k, v in modelos.items()}
    clientes = {k: sc.Cliente(v) for k, v in modelos.items()}
    julgar(resp, gab, clientes, pasta / "julgamentos.jsonl", a.julgar)
    por_juiz, mq, afirm = avaliar_qualitativas(pasta / "julgamentos.jsonl", gab)
    if not mq.empty:
        mq.to_csv(pasta / "metricas_qualitativas.csv", index=False)
        por_juiz.to_csv(pasta / "julgamentos_por_juiz.csv", index=False)
        afirm.to_csv(pasta / "revisao_humana.csv", index=False, encoding="utf-8-sig")

    cp = comparacao_pareada(prev) if not prev.empty else pd.DataFrame()
    mproc = metricas_processo(resp)
    anc = ancoragem(resp)
    for nome, d in (("comparacao_swarm.csv", cp), ("processo_swarm.csv", mproc), ("ancoragem.csv", anc)):
        if not d.empty:
            d.to_csv(pasta / nome, index=False)

    erros_api = resp[resp.erro.notna()].groupby(["modelo"]).size()
    cols = ["tarefa", "pergunta", "modelo", "condicao", "avaliadas", "respostas_invalidas", "MAE_R$", "MAPE_%",
            "vies_R$", "cobertura80_%", "largura80_R$", "MAE_baseline_R$", "ganho_sobre_baseline"]
    texto = [
        "# Acurácia dos 4 modelos nas perguntas do projeto",
        f"\nRespostas: {len(resp)} chamadas ({int(resp.erro.notna().sum())} com erro de API"
        + (": " + ", ".join(f"{k}={v}" for k, v in erros_api.items()) if len(erros_api) else "") + ").",
        "\n## Perguntas 1 e 3: previsão do preço da semana seguinte",
        "Erro = previsto − real (R$/L). Ganho sobre o baseline: 1 − MAE do modelo ÷ MAE de \"repetir a última semana\" "
        "nas mesmas semanas (acima de 0 = melhor que o baseline).",
        "\n### Backtest (semanas de 2026)",
        fmt_tab(mp[mp.tarefa == "backtest"][cols] if not mp.empty else mp),
        "\n### Semana de 30/08 a 05/09/2026",
        fmt_tab(mp[mp.tarefa == "setembro"][cols] if not mp.empty else mp),
    ]
    if not mp.empty and mp[mp.tarefa == "setembro"]["avaliadas"].sum() == 0:
        texto.append("\n_Sem gabarito para setembro ainda: acrescente os CSVs de setembro/2026 da ANP aos dados e "
                     "rode o build_fuel_graph.py de novo._")
    texto += [
        "\n## Perguntas 2 e 4: fatores (julgados pelos outros 3 modelos)",
        "Cobertura = fração dos itens do gabarito presentes na resposta. Taxa de incorretas = incorretas ÷ "
        "(corretas + incorretas) entre as afirmações factuais. Média entre juízes (dp = desvio entre juízes).",
        fmt_tab(mq),
    ]
    if "swarm" in set(resp.condicao):
        texto += [
            "\n## Swarm (equipe de agentes do mesmo modelo) × sem grafo × com grafo",
            "\n### Mesmas semanas para as três condições (só as semanas em que o swarm rodou)",
            "`swarm_melhor_que_com` = em quantas dessas semanas o erro absoluto do swarm foi menor que o do 'com grafo'.",
            fmt_tab(cp),
            "\n### Como as equipes trabalharam (médias por execução)",
            fmt_tab(mproc, 1),
        ]
    texto += [
        "\n### Ancoragem dos números nas perguntas 2 e 4",
        "% dos números citados na resposta que aparecem no material que o modelo teve à frente (prompt no 'com'; "
        "resultados das ferramentas no 'swarm'). Número fora do material não é necessariamente errado, mas não veio dos grafos.",
        fmt_tab(anc.groupby(["pergunta", "modelo", "condicao"]).mean(numeric_only=True).reset_index() if not anc.empty else anc, 1),
        "\n## Cuidados de leitura",
        "- O backtest tem poucas semanas por modelo; diferenças pequenas de MAE podem ser acaso.",
        "- Juízes são modelos de IA: confira uma amostra em revisao_humana.csv (coluna veredito_humano).",
        "- O gabarito qualitativo tem itens marcados como 'conferir'; revise-os antes de usar os números.",
        "- Na condição 'sem grafo', um modelo treinado com dados de 2026 pode 'lembrar' os preços reais; "
        "isso favorece essa condição e deve ser citado como limitação.",
    ]
    (pasta / "relatorio_acuracia.md").write_text("\n".join(texto), encoding="utf-8")
    print("\n".join(texto))
    print(f"\nArquivos em {pasta}")


if __name__ == "__main__":
    main()
