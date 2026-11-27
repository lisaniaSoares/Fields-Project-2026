#!/usr/bin/env python
"""
Experimento: 4 modelos (Kimi, Claude, Agnes, Gemini) respondem, cada um sozinho,
as 4 perguntas do projeto, COM e SEM acesso aos grafos.

Tarefas
  backtest      perguntas 1 e 3: para varias semanas de 2026 o agente ve so os dados
                ate a semana de corte e preve a semana seguinte (gabarito = dado real)
  setembro      perguntas 1 e 3: corte em 23/08/2026, preve a semana de 30/08 a 05/09
  qualitativas  perguntas 2 e 4 (fatores; petroleo x gasolina C), periodo jan-ago/2026

Condicoes
  com   recebe evidencias do grafo de precos + trechos recuperados do GraphRAG
        (no backtest, so documentos publicados ate o corte: nada do futuro)
  sem   so a pergunta (conhecimento proprio do modelo)

Uso (na raiz FIELDS, com o Ollama aberto):
    python swarm/swarm_rodar.py testar                 # 1 chamada curta por modelo
    python swarm/swarm_rodar.py rodar                  # mostra o plano e o custo, sem chamar nada
    python swarm/swarm_rodar.py rodar --executar       # roda (retoma de onde parou)
    python swarm/swarm_rodar.py rodar --simular --executar   # testa o fluxo sem API
Respostas: swarm/resultados/respostas.jsonl (uma linha por chamada; nunca e apagado).
"""
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swarm_comum as sc                                                 # noqa: E402
import swarm_agentes as sa                                               # noqa: E402

PERGUNTAS = {
    1: dict(tipo="previsao", estado="SP", municipio="SAO PAULO", produto="DIESEL S10",
            nome="diesel S10", cidade="São Paulo (SP)"),
    3: dict(tipo="previsao", estado="RJ", municipio="RIO DE JANEIRO", produto="GASOLINA",
            nome="gasolina C comum", cidade="Rio de Janeiro (RJ)"),
    2: dict(tipo="qualitativa",
            texto="Quais fatores estão relacionados à variação do preço do diesel em São Paulo no período analisado "
                  "(janeiro a agosto de 2026)?",
            series_mensais=[("DIESEL S10", "SP/SAO PAULO"), ("DIESEL S10", "BRASIL")],
            locais_repasse=["Brasil", "Sudeste", "SP"], produtos_repasse=["DIESEL S10"]),
    4: dict(tipo="qualitativa",
            texto="Qual é a relação entre a variação do preço do petróleo e o preço da gasolina C no Brasil no "
                  "período analisado (janeiro a agosto de 2026)?",
            series_mensais=[("GASOLINA", "BRASIL"), ("DIESEL S10", "BRASIL")],
            locais_repasse=["Brasil", "Norte", "Nordeste", "Centro-Oeste", "Sudeste", "Sul"],
            produtos_repasse=["GASOLINA", "DIESEL S10"]),
}

SISTEMA = {
    "com": "Você é um analista do mercado brasileiro de combustíveis. Responda usando as evidências fornecidas "
           "(dados do grafo de preços e trechos do grafo de conhecimento). Não invente números nem fatos; "
           "se a evidência não for suficiente, diga isso. Você não tem acesso à internet.",
    "sem": "Você é um analista do mercado brasileiro de combustíveis. Responda com base no seu próprio "
           "conhecimento. Você não tem acesso a dados adicionais nem à internet. Se não souber, dê sua melhor "
           "estimativa e diga o grau de incerteza.",
}
CORTE_SETEMBRO = pd.Timestamp("2026-08-23")


# ------------------------------------------------------------------ prompts
def prompt_previsao(p, corte, cond, dados, recup):
    alvo = corte + pd.Timedelta(days=7)
    texto = (f"Data de hoje: {corte + pd.Timedelta(days=6):%d/%m/%Y} (sábado, fim da semana iniciada em {corte:%d/%m/%Y}).\n\n"
             f"Pergunta: Qual será o preço médio semanal de revenda do {p['nome']} na cidade de {p['cidade']}, "
             f"segundo o levantamento semanal da ANP, na semana de {alvo:%d/%m/%Y} (domingo) a "
             f"{alvo + pd.Timedelta(days=6):%d/%m/%Y}?")
    if cond == "com":
        texto += "\n\n# Evidências do grafo de preços\n" + sc.pacote_previsao(dados, p, corte)
        if recup is not None:
            texto += ("\n\n# Evidências do grafo de conhecimento (documentos publicados até hoje)\n" +
                      recup.contexto(f"preço do {p['nome']} reajuste Petrobras subvenção tributos medidas do governo "
                                     f"petróleo {p['cidade']}", corte=corte + pd.Timedelta(days=6), k_tu=6))
    texto += ('\n\nResponda APENAS com um JSON neste formato: {"previsao_r_litro": <número em R$ por litro>, '
              '"intervalo_80": [<mínimo>, <máximo>], "justificativa": "<até 3 frases>"}. '
              'O intervalo deve ter 80% de chance de conter o valor real.')
    return texto, alvo


def prompt_qualitativo(p, cond, dados, recup, pasta_geo):
    texto = f"Pergunta: {p['texto']}"
    if cond == "com":
        texto += "\n\n# Evidências do grafo de preços\n" + sc.pacote_qualitativo(dados, p, pasta_geo)
        if recup is not None:
            texto += "\n\n# Evidências do grafo de conhecimento\n" + recup.contexto(p["texto"], corte=None)
    texto += ("\n\nResponda em português do Brasil, em até 300 palavras. Liste os fatores ou mecanismos com "
              "datas e números quando houver. Não use outras fontes além das indicadas.")
    return texto


def tarefa_swarm(p, corte):
    """Pergunta, instrucao final e 'data de hoje' para a equipe de agentes (mesmo enunciado das outras condicoes)."""
    if p["tipo"] == "previsao":
        alvo = corte + pd.Timedelta(days=7)
        pergunta = (f"Qual será o preço médio semanal de revenda do {p['nome']} na cidade de {p['cidade']}, segundo o "
                    f"levantamento semanal da ANP, na semana de {alvo:%d/%m/%Y} (domingo) a "
                    f"{alvo + pd.Timedelta(days=6):%d/%m/%Y}?")
        instrucao = ('Responda APENAS com um JSON neste formato: {"previsao_r_litro": <número em R$ por litro>, '
                     '"intervalo_80": [<mínimo>, <máximo>], "justificativa": "<até 3 frases>"}. '
                     'O intervalo deve ter 80% de chance de conter o valor real.')
        hoje = f"{corte + pd.Timedelta(days=6):%d/%m/%Y} (sábado, fim da semana iniciada em {corte:%d/%m/%Y})"
        return pergunta, instrucao, hoje, alvo
    instrucao = ("Responda em português do Brasil, em até 300 palavras. Liste os fatores ou mecanismos com datas e "
                 "números quando houver. Use somente o que a equipe encontrou nas ferramentas.")
    return p["texto"], instrucao, "30/08/2026 (a análise cobre janeiro a agosto de 2026)", None


# ------------------------------------------------------------------- tarefas
def cortes_backtest(dados, inicio, fim, passo):
    """Semanas de corte cujo alvo (semana seguinte) existe e esta completo nas duas series."""
    cortes = []
    for p in (PERGUNTAS[1], PERGUNTAS[3]):
        s = dados.serie(p["estado"], p["municipio"], p["produto"])
        ok = set(s.loc[sc.Dados.completas(s), "semana"])
        cortes.append({c for c in ok if (c + pd.Timedelta(days=7)) in ok})
    comuns = sorted(c for c in cortes[0] & cortes[1] if pd.Timestamp(inicio) <= c <= pd.Timestamp(fim))
    return comuns[::passo]


def montar_tarefas(a, dados):
    tarefas = []
    for cond in a.condicoes:
        for rep in range(1, a.repeticoes + 1):
            if "backtest" in a.tarefas:
                passo = a.passo_swarm if cond == "swarm" else a.passo     # swarm: subconjunto das semanas
                for c in cortes_backtest(dados, a.inicio_teste, a.fim_teste, passo):
                    for q in (1, 3):
                        tarefas.append(dict(tarefa="backtest", pergunta=q, corte=c, condicao=cond, repeticao=rep))
            if "setembro" in a.tarefas:
                for q in (1, 3):
                    tarefas.append(dict(tarefa="setembro", pergunta=q, corte=CORTE_SETEMBRO, condicao=cond, repeticao=rep))
            if "qualitativas" in a.tarefas:
                for q in (2, 4):
                    tarefas.append(dict(tarefa="qualitativa", pergunta=q, corte=None, condicao=cond, repeticao=rep))
    return tarefas


def chave(t, modelo):
    c = "" if t["corte"] is None else f"{t['corte']:%Y-%m-%d}"
    return f"{t['tarefa']}|P{t['pergunta']}|{c}|{modelo}|{t['condicao']}|r{t['repeticao']}"


def ler_feitas(arq: Path, refazer_erros: bool):
    feitas = set()
    if arq.exists():
        for ln in arq.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                if not (refazer_erros and r.get("erro")):
                    feitas.add(r["chave"])
    return feitas


# ---------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("acao", choices=["testar", "rodar"])
    ap.add_argument("--modelos", nargs="+", help="padrao: todos os ativos em modelos.json")
    ap.add_argument("--tarefas", nargs="+", default=["backtest", "setembro", "qualitativas"],
                    choices=["backtest", "setembro", "qualitativas"])
    ap.add_argument("--condicoes", nargs="+", default=["com", "sem"], choices=["com", "sem", "swarm"],
                    help="swarm = cada modelo com a propria equipe de agentes pesquisando nos grafos")
    ap.add_argument("--passo-swarm", type=int, default=4,
                    help="no swarm, usa 1 a cada N semanas (4 = metade das semanas do passo 2)")
    ap.add_argument("--frentes", type=int, default=2, help="pesquisadores por equipe no swarm")
    ap.add_argument("--buscas", type=int, default=2, help="consultas a ferramentas por pesquisador no swarm")
    ap.add_argument("--inicio-teste", default="2026-01-04")
    ap.add_argument("--fim-teste", default="2026-08-16")
    ap.add_argument("--passo", type=int, default=2, help="usa 1 a cada N semanas de corte no backtest")
    ap.add_argument("--repeticoes", type=int, default=1)
    ap.add_argument("--semanal", default=str(sc.RAIZ / "data/processed/grafo/preco_municipio_semana.parquet"))
    ap.add_argument("--brent-csv", default=str(sc.RAIZ / "data/external/brent_api.csv"))
    ap.add_argument("--ptax-csv", default=str(sc.RAIZ / "data/external/ptax_api.csv"))
    ap.add_argument("--graphrag-output", default=str(sc.RAIZ / "GraphRAG/output"))
    ap.add_argument("--analise-geo", default=str(sc.RAIZ / "data/processed/analise_geo"))
    ap.add_argument("--saida", default=str(sc.PASTA / "resultados"))
    ap.add_argument("--executar", action="store_true", help="sem isto, so mostra o plano")
    ap.add_argument("--simular", action="store_true", help="modelos e embeddings falsos (teste do fluxo)")
    ap.add_argument("--refazer-erros", action="store_true")
    a = ap.parse_args()

    sc.carregar_env()
    modelos = sc.carregar_modelos()
    if a.modelos:
        modelos = {k: v for k, v in modelos.items() if k in a.modelos}
    if a.simular:
        modelos = {k: dict(v, tipo="simulado", chamadas_por_minuto=6000) for k, v in modelos.items()}
    clientes = {k: sc.Cliente(v) for k, v in modelos.items()}

    if a.acao == "testar":
        for nome, cl in clientes.items():
            t0 = time.time()
            try:
                r = cl.chamar("Responda só com a palavra pedida.", "Responda apenas: ok", max_tokens=20)
                print(f"OK      {nome} ({modelos[nome]['modelo']}): {r['texto'].strip()[:40]!r}  [{time.time() - t0:.1f}s]")
            except Exception as e:                                       # noqa: BLE001
                print(f"FALHOU  {nome} ({modelos[nome]['modelo']}): {e}")
        return

    dados = sc.Dados(a.semanal, a.brent_csv, a.ptax_csv)
    tarefas = montar_tarefas(a, dados)
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    arq = saida / "respostas.jsonl"
    feitas = ler_feitas(arq, a.refazer_erros)
    fila = {m: [t for t in tarefas if chave(t, m) not in feitas] for m in clientes}

    cortes = sorted({t["corte"] for t in tarefas if t["tarefa"] == "backtest"})
    lista_modelos = ", ".join(f"{k} ({v['modelo']})" for k, v in modelos.items())
    print(f"Modelos: {lista_modelos}")
    for cond in a.condicoes:
        cc = sorted({t["corte"] for t in tarefas if t["tarefa"] == "backtest" and t["condicao"] == cond})
        if cc:
            print(f"Backtest [{cond}]: {len(cc)} semanas de corte ({cc[0]:%d/%m} a {cc[-1]:%d/%m/%Y})")
    print(f"Tarefas por modelo: {len(tarefas)}  |  pendentes: " + ", ".join(f"{m}={len(f)}" for m, f in fila.items()))
    total = sum(len(f) for f in fila.values())
    por_swarm = 1 + a.frentes * (a.buscas + 1) + 2
    n_swarm = sum(1 for f in fila.values() for t in f if t["condicao"] == "swarm")
    chamadas = total - n_swarm + n_swarm * por_swarm
    print(f"Tarefas a fazer: {total}" + (f" ({n_swarm} de swarm, até {por_swarm} chamadas cada)" if n_swarm else "")
          + f". Chamadas estimadas: até {chamadas}.")
    if not a.executar:
        print("\nNada foi chamado. Para rodar, acrescente --executar.")
        return
    if total == 0:
        print("Nada pendente.")
        return

    recup = None
    if "com" in a.condicoes or "swarm" in a.condicoes:
        try:
            recup = sc.RecuperadorGraphRAG(a.graphrag_output, sc.Embedder(simulado=a.simular), saida / "cache")
        except Exception as e:                                           # noqa: BLE001
            sys.exit(f"Não consegui ler o índice do GraphRAG ({type(e).__name__}: {e}). O Ollama está aberto?")
    pasta_geo = Path(a.analise_geo)
    trava, feitos = threading.Lock(), [0]

    def preparar(t):
        p = PERGUNTAS[t["pergunta"]]
        if p["tipo"] == "previsao":
            texto, alvo = prompt_previsao(p, t["corte"], t["condicao"], dados, recup)
            return texto, alvo
        return prompt_qualitativo(p, t["condicao"], dados, recup, pasta_geo), None

    cache_prompt = {}

    def rodar_swarm(nome, t):
        p = PERGUNTAS[t["pergunta"]]
        pergunta, instrucao, hoje, alvo = tarefa_swarm(p, t["corte"])
        corte_fim = None if t["corte"] is None else t["corte"] + pd.Timedelta(days=6)
        ferr = sa.Ferramentas(dados, recup, pasta_geo, corte_fim, qualitativa=p["tipo"] == "qualitativa")
        reg = dict(chave=chave(t, nome), tarefa=t["tarefa"], pergunta=t["pergunta"],
                   corte=None if t["corte"] is None else f"{t['corte']:%Y-%m-%d}",
                   alvo=None if alvo is None else f"{alvo:%Y-%m-%d}", modelo=nome,
                   modelo_id=modelos[nome]["modelo"], condicao="swarm", repeticao=t["repeticao"],
                   sistema=sa.SISTEMA_EQUIPE, prompt=f"Pergunta: {pergunta}\n\n{instrucao}")
        t0 = time.time()
        try:
            r = sa.executar_swarm(clientes[nome], pergunta, instrucao, ferr, hoje, a.frentes, a.buscas)
            reg.update(texto=r["texto"], tokens_entrada=r["tokens_entrada"], tokens_saida=r["tokens_saida"],
                       n_chamadas=r["n_chamadas"], frentes=r["frentes"], trajeto=r["trajeto"],
                       evidencias=r["evidencias"], erro=None)
            if alvo is not None:
                reg["json"] = sc.extrair_json(r["texto"])
        except Exception as e:                                           # noqa: BLE001
            reg.update(texto=None, erro=f"{type(e).__name__}: {e}")
        reg["segundos"] = round(time.time() - t0, 1)
        return reg

    def gravar(reg):
        reg["quando"] = pd.Timestamp.now().isoformat(timespec="seconds")
        with trava:
            with open(arq, "a", encoding="utf-8") as f:
                f.write(json.dumps(reg, ensure_ascii=False) + "\n")
            feitos[0] += 1
            status = "ERRO " + reg["erro"][:80] if reg["erro"] else "ok"
            extra = f" ({reg.get('n_chamadas')} chamadas)" if reg.get("n_chamadas") else ""
            print(f"[{feitos[0]}/{total}] {reg['chave']}: {status}{extra}", flush=True)

    def trabalhar(nome):
        cl = clientes[nome]
        for t in fila[nome]:
            if t["condicao"] == "swarm":
                gravar(rodar_swarm(nome, t))
                continue
            k_prompt = (t["tarefa"], t["pergunta"], t["corte"], t["condicao"])
            with trava:
                if k_prompt not in cache_prompt:
                    cache_prompt[k_prompt] = preparar(t)
            texto, alvo = cache_prompt[k_prompt]
            reg = dict(chave=chave(t, nome), tarefa=t["tarefa"], pergunta=t["pergunta"],
                       corte=None if t["corte"] is None else f"{t['corte']:%Y-%m-%d}",
                       alvo=None if alvo is None else f"{alvo:%Y-%m-%d}", modelo=nome,
                       modelo_id=modelos[nome]["modelo"], condicao=t["condicao"], repeticao=t["repeticao"],
                       sistema=SISTEMA[t["condicao"]], prompt=texto)
            t0 = time.time()
            try:
                r = cl.chamar(SISTEMA[t["condicao"]], texto, max_tokens=900 if alvo is not None else 1500)
                reg.update(texto=r["texto"], tokens_entrada=r["tokens_entrada"], tokens_saida=r["tokens_saida"], erro=None)
                if alvo is not None:
                    reg["json"] = sc.extrair_json(r["texto"])
            except Exception as e:                                       # noqa: BLE001
                reg.update(texto=None, erro=f"{type(e).__name__}: {e}")
            reg["segundos"] = round(time.time() - t0, 1)
            gravar(reg)

    with ThreadPoolExecutor(max_workers=len(clientes)) as ex:
        list(ex.map(trabalhar, list(clientes)))
    print(f"\nPronto. Respostas em {arq}. Próximo passo: python swarm/swarm_avaliar.py")


if __name__ == "__main__":
    main()
