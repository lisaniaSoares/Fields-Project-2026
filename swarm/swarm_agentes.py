"""
Condicao "swarm": cada modelo monta a PROPRIA equipe de agentes (todos do mesmo modelo)
e faz a propria pesquisa nos dois grafos do projeto.

  1. Coordenador  divide a pergunta em frentes de pesquisa
  2. Pesquisadores (um por frente) escolhem o que buscar, usando as ferramentas:
       buscar_documentos   grafo de conhecimento (indice do GraphRAG)
       consultar_precos    grafo de precos montado em Python (serie semanal da ANP + Brent + dolar)
       consultar_repasse   repasse do Brent estimado no projeto (so nas perguntas 2 e 4)
  3. Revisor      confere os achados contra o que as ferramentas devolveram
  4. Coordenador  escreve a resposta final

As ferramentas respeitam a data de corte do backtest: nao devolvem nada posterior.
O protocolo e por texto (JSON), entao funciona igual em qualquer provedor.
"""
import json
import unicodedata
from pathlib import Path

import pandas as pd

import swarm_comum as sc

LIMITE_RESULTADO = 3000          # caracteres de cada resultado de ferramenta
LIMITE_EVIDENCIAS = 9000         # caracteres das evidencias brutas entregues ao revisor e ao coordenador

SISTEMA_EQUIPE = ("Você faz parte de uma equipe de analistas do mercado brasileiro de combustíveis. Use somente "
                  "o que as ferramentas da equipe devolveram; não invente números nem fatos. Você não tem acesso "
                  "à internet.")


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(t)) if unicodedata.category(c) != "Mn").upper().strip()


# ================================================================ ferramentas
class Ferramentas:
    def __init__(self, dados: sc.Dados, recup, pasta_geo: Path, corte, qualitativa: bool):
        self.dados, self.recup, self.pasta_geo = dados, recup, Path(pasta_geo)
        self.corte = corte                       # Timestamp do fim da semana de corte, ou None
        self.qualitativa = qualitativa
        self.produtos = sorted(dados.precos["produto"].unique())

    def descricao(self) -> str:
        linhas = [
            '- {"acao": "buscar_documentos", "consulta": "<palavras-chave>"}: busca no grafo de conhecimento '
            "(notícias, atos oficiais, notas técnicas)" + (" publicados até hoje." if self.corte is not None else "."),
            '- {"acao": "consultar_precos", "produto": "<produto>", "local": "<BRASIL | UF | UF/CIDADE>", "semanas": <n>}: '
            "preço médio de revenda (ANP) com Brent em reais por litro e dólar PTAX. "
            f"Produtos: {', '.join(self.produtos)}. Exemplos de local: BRASIL, SP, RJ/RIO DE JANEIRO."
            + (" Semanal, até hoje (máximo 26 semanas)." if self.corte is not None else " Médias mensais de out/2025 a ago/2026."),
        ]
        if self.qualitativa:
            linhas.append('- {"acao": "consultar_repasse", "produto": "<produto>"}: repasse do Brent em reais para o '
                          "preço na bomba estimado no projeto (Brasil, regiões e UFs; 2023 a ago/2026 e pré-guerra).")
        linhas.append('- {"acao": "finalizar", "achados": "<seus achados, com números, datas e de qual ferramenta vieram>"}')
        return "\n".join(linhas)

    def executar(self, pedido: dict) -> str:
        acao = pedido.get("acao")
        try:
            if acao == "buscar_documentos":
                return self._documentos(str(pedido.get("consulta", "")))
            if acao == "consultar_precos":
                return self._precos(pedido.get("produto"), pedido.get("local", "BRASIL"), pedido.get("semanas", 12))
            if acao == "consultar_repasse" and self.qualitativa:
                return self._repasse(pedido.get("produto"))
        except Exception as e:                                           # noqa: BLE001
            return f"[erro na ferramenta: {type(e).__name__}: {e}]"
        return "[ação desconhecida ou indisponível nesta tarefa]"

    def _documentos(self, consulta: str) -> str:
        if self.recup is None or not consulta.strip():
            return "[busca indisponível]"
        if self.corte is not None:
            txt = self.recup.contexto(consulta, corte=self.corte, k_tu=4, max_chars=LIMITE_RESULTADO)
        else:
            txt = self.recup.contexto(consulta, corte=None, k_ent=8, k_rel=8, k_tu=3, k_rep=2, max_chars=LIMITE_RESULTADO)
        return txt or "[nenhum documento encontrado]"

    def _precos(self, produto, local, semanas) -> str:
        produto = _sem_acento(produto or "")
        if produto not in self.produtos:
            return f"[produto '{produto}' não existe; use um destes: {', '.join(self.produtos)}]"
        local = _sem_acento(local or "BRASIL")
        uf, mun = (local.split("/", 1) + [None])[:2] if local != "BRASIL" else (None, None)
        s = self.dados.agregado_semanal(produto, uf, mun)
        if s.empty:
            return f"[sem dados para {produto} em {local}]"
        mc = self.dados.macro.set_index("semana")
        if self.corte is not None:
            s = s[s.semana <= self.corte - pd.Timedelta(days=6)]           # semana de corte inclusive
            n = max(1, min(int(semanas or 12), 26))
            s = s.tail(n)
            linhas = [f"Preço médio semanal de revenda — {produto}, {local} (últimas {len(s)} semanas até hoje):",
                      "| semana (início, domingo) | preço médio (R$/L) | nº de coletas | Brent (R$/L) | dólar PTAX |",
                      "|---|---|---|---|---|"]
            for r in s.itertuples():
                m = mc.loc[r.semana] if r.semana in mc.index else None
                linhas.append(f"| {r.semana:%d/%m/%Y} | {sc.fmt(r.media, 3)} | {int(r.n)} | "
                              f"{sc.fmt(m['brent_brl_litro']) if m is not None else '-'} | "
                              f"{sc.fmt(m['ptax_venda'], 3) if m is not None else '-'} |")
            return "\n".join(linhas)[:LIMITE_RESULTADO]
        s = s.assign(mes=(s.semana + pd.Timedelta(days=3)).dt.to_period("M"), mn=s.media * s.n)
        g = s.groupby("mes")[["mn", "n"]].sum()
        p = (g["mn"] / g["n"]).rename("preco").reset_index()
        t = self.dados.macro_mensal().merge(p, on="mes", how="inner")
        t = t[(t.mes >= pd.Period("2025-10", "M")) & (t.mes <= pd.Period("2026-08", "M"))]
        linhas = [f"Preço médio mensal de revenda — {produto}, {local}:",
                  "| mês | preço (R$/L) | Brent (US$/barril) | dólar PTAX | Brent (R$/L) |", "|---|---|---|---|---|"]
        linhas += [f"| {r.mes} | {sc.fmt(r.preco)} | {sc.fmt(r.brent_usd, 1)} | {sc.fmt(r.ptax_venda, 3)} | "
                   f"{sc.fmt(r.brent_brl_litro)} |" for r in t.itertuples()]
        return "\n".join(linhas)[:LIMITE_RESULTADO]

    def _repasse(self, produto) -> str:
        produto = _sem_acento(produto or "")
        rep, cor = self.pasta_geo / "repasse.csv", self.pasta_geo / "correlacoes.csv"
        if not (rep.exists() and cor.exists()):
            return "[análise de repasse não encontrada; rode analise_geografica.py]"
        rep, cor = pd.read_csv(rep), pd.read_csv(cor)
        rep, cor = rep[rep.produto == produto], cor[cor.produto == produto]
        if rep.empty:
            return f"[sem repasse para '{produto}'; disponíveis: {', '.join(sorted(pd.read_csv(self.pasta_geo / 'repasse.csv').produto.unique()))}]"
        best = cor.sort_values("r", ascending=False).groupby(["local", "periodo"], as_index=False).first()
        t = rep.merge(best[["local", "periodo", "r", "lag_semanas"]], on=["local", "periodo"])
        ordem = {"Brasil": 0, "Região": 1, "UF": 2}
        t = t.assign(_o=t.nivel.map(ordem)).sort_values(["_o", "local", "periodo"])
        linhas = [f"Repasse do Brent em reais para {produto} (elasticidade acumulada em 6 semanas; completo = 2023 a "
                  "ago/2026; pré-guerra = até 28/02/2026):", "| local | período | repasse | maior correlação | defasagem (sem) |",
                  "|---|---|---|---|---|"]
        linhas += [f"| {r.local} | {r.periodo.replace('_', '-')} | {sc.fmt(r.repasse_6sem, 3)} | {sc.fmt(r.r)} | "
                   f"{r.lag_semanas} |" for r in t.itertuples()]
        return "\n".join(linhas)[:LIMITE_RESULTADO]


# ================================================================== equipe
def executar_swarm(cliente: sc.Cliente, pergunta_txt: str, instrucao_final: str, ferramentas: Ferramentas,
                   hoje: str, n_frentes: int = 2, n_buscas: int = 2) -> dict:
    """Roda a equipe de um modelo para uma pergunta. Devolve texto final, trajeto e evidencias."""
    trajeto, evidencias = [], []
    tokens = {"entrada": 0, "saida": 0}

    def chamar(papel, prompt, max_tokens, frente=None):
        r = cliente.chamar(SISTEMA_EQUIPE, prompt, max_tokens=max_tokens)
        for k, campo in (("entrada", "tokens_entrada"), ("saida", "tokens_saida")):
            tokens[k] += r.get(campo) or 0
        trajeto.append({"papel": papel, "frente": frente, "entrada_chars": len(prompt), "saida": (r["texto"] or "")[:2500]})
        return r["texto"] or ""

    cabecalho = f"Data de hoje: {hoje}.\nPergunta da equipe: {pergunta_txt}"

    # 1. plano
    plano_txt = chamar("coordenador_plano", (
        f"[[PLANO]] Você é o coordenador da equipe.\n{cabecalho}\n\nFerramentas que os pesquisadores terão:\n"
        f"{ferramentas.descricao()}\n\nDivida a pergunta em {n_frentes} frentes de pesquisa complementares, uma para "
        f'cada pesquisador. Responda APENAS com um JSON: {{"frentes": [{{"titulo": "...", "objetivo": "..."}}]}}'), 400)
    plano = sc.extrair_json(plano_txt) or {}
    frentes = [f for f in plano.get("frentes", []) if isinstance(f, dict) and f.get("titulo")][:n_frentes]
    if not frentes:
        frentes = [{"titulo": "Dados de preço e petróleo", "objetivo": "trajetória dos preços, Brent e dólar"},
                   {"titulo": "Decisões e medidas", "objetivo": "reajustes, tributos e medidas do governo"}][:n_frentes]

    # 2. pesquisadores
    achados = []
    for f in frentes:
        historico = []
        for passo in range(n_buscas + 1):
            restam = n_buscas - passo
            ult = ("\nVocê não tem mais consultas: responda agora com a ação finalizar." if restam == 0 else
                   f"\nVocê ainda pode fazer {restam} consulta(s) antes de finalizar.")
            prompt = (f"[[PESQUISADOR]] Você é o pesquisador da frente \"{f['titulo']}\": {f.get('objetivo', '')}.\n"
                      f"{cabecalho}\n\nFerramentas:\n{ferramentas.descricao()}\n\n"
                      + ("Seu histórico nesta pesquisa:\n" + "\n\n".join(historico) if historico else
                         "Você ainda não fez nenhuma consulta.")
                      + ult + "\n\nResponda APENAS com um JSON de uma das ações acima.")
            saida = chamar("pesquisador", prompt, 600, frente=f["titulo"])
            pedido = sc.extrair_json(saida) or {}
            if restam == 0 or pedido.get("acao") in (None, "finalizar"):
                achados.append(f"## Frente: {f['titulo']}\n{pedido.get('achados') or saida}")
                break
            resultado = ferramentas.executar(pedido)
            trajeto[-1].update(acao=pedido.get("acao"), pedido=pedido, resultado=resultado[:1500])
            evidencias.append(f"[{pedido.get('acao')}: {json.dumps({k: v for k, v in pedido.items() if k != 'acao'}, ensure_ascii=False)}]\n{resultado}")
            historico.append(f"Consulta {passo + 1}: {json.dumps(pedido, ensure_ascii=False)}\n"
                             f"RESULTADO DA FERRAMENTA:\n{resultado}")

    brutas = "\n\n".join(evidencias)[:LIMITE_EVIDENCIAS] or "[nenhuma consulta feita]"
    # 3. revisor
    revisao = chamar("revisor", (
        f"[[REVISOR]] Você é o revisor da equipe.\n{cabecalho}\n\n# Achados dos pesquisadores\n" + "\n\n".join(achados)
        + f"\n\n# Resultados brutos das ferramentas\n{brutas}\n\nAponte, em até 200 palavras: (1) números ou fatos dos "
          "achados que não aparecem nos resultados brutos; (2) contradições; (3) lacunas importantes para responder."), 700)
    # 4. resposta final
    final = chamar("coordenador_final", (
        f"Você é o coordenador da equipe e vai escrever a resposta final.\n{cabecalho}\n\n# Achados dos pesquisadores\n"
        + "\n\n".join(achados) + f"\n\n# Revisão\n{revisao}\n\n# Resultados brutos das ferramentas\n{brutas}\n\n"
        + instrucao_final), 1500)
    return {"texto": final, "trajeto": trajeto, "evidencias": "\n\n".join(evidencias)[:30000],
            "n_chamadas": len(trajeto), "tokens_entrada": tokens["entrada"], "tokens_saida": tokens["saida"],
            "frentes": [f["titulo"] for f in frentes]}
