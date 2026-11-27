"""
Partes comuns do experimento com 4 modelos (Kimi, Claude, Agnes, Gemini):
  - clientes de API (com repeticao em caso de erro e limite de chamadas por minuto)
  - leitura dos dados do grafo de precos e das series de Brent e dolar
  - pacotes de evidencia para cada pergunta (respeitando a data de corte)
  - recuperacao de contexto no indice do GraphRAG (sem usar LLM)
"""
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parent.parent          # pasta FIELDS
PASTA = Path(__file__).resolve().parent                # pasta swarm
LITROS_POR_BARRIL = 158.987


# ======================================================================== env
def carregar_env():
    for caminho in (RAIZ / ".env", RAIZ / "GraphRAG" / ".env", PASTA / ".env"):
        if caminho.exists():
            for ln in caminho.read_text(encoding="utf-8-sig").splitlines():
                if "=" in ln and not ln.strip().startswith("#"):
                    k, v = ln.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def carregar_modelos(caminho=PASTA / "modelos.json"):
    cfg = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return {m["nome"]: m for m in cfg["modelos"] if m.get("ativo", True)}


# =================================================================== clientes
class ErroModelo(Exception):
    pass


class Cliente:
    """Chama um modelo. tipos: 'openai' (Kimi, Agnes, Gemini), 'anthropic' (Claude), 'simulado'."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.nome = cfg["nome"]
        self.intervalo = 60.0 / max(float(cfg.get("chamadas_por_minuto", 10)), 0.1)
        self._ultimo = 0.0
        self._trava = threading.Lock()

    def _esperar_vez(self):
        with self._trava:
            espera = self._ultimo + self.intervalo - time.time()
            if espera > 0:
                time.sleep(espera)
            self._ultimo = time.time()

    def chamar(self, sistema: str, usuario: str, max_tokens: int = 1500) -> dict:
        tipo = self.cfg["tipo"]
        if tipo == "simulado":
            return {"texto": _resposta_simulada(self.nome, usuario), "tokens_entrada": 0, "tokens_saida": 0}
        chave = os.environ.get(self.cfg.get("chave_env", ""), "")
        if not chave:
            raise ErroModelo(f"sem chave: defina {self.cfg.get('chave_env')} no arquivo .env")
        import requests
        ultimo_erro = None
        for tentativa in range(6):
            self._esperar_vez()
            try:
                if tipo == "anthropic":
                    r = requests.post(
                        self.cfg.get("url", "https://api.anthropic.com/v1/messages"),
                        headers={"x-api-key": chave, "anthropic-version": "2023-06-01",
                                 "content-type": "application/json"},
                        json={"model": self.cfg["modelo"], "max_tokens": max_tokens, "system": sistema,
                              "messages": [{"role": "user", "content": usuario}]},
                        timeout=float(self.cfg.get("timeout", 180)))
                else:
                    corpo = {"model": self.cfg["modelo"], "max_tokens": max_tokens,
                             "messages": [{"role": "system", "content": sistema},
                                          {"role": "user", "content": usuario}]}
                    if self.cfg.get("temperatura") is not None:
                        corpo["temperature"] = self.cfg["temperatura"]
                    corpo.update(self.cfg.get("extra", {}))
                    r = requests.post(self.cfg["url"].rstrip("/") + "/chat/completions",
                                      headers={"Authorization": f"Bearer {chave}"}, json=corpo,
                                      timeout=float(self.cfg.get("timeout", 180)))
                corpo_erro = r.text.lower() if r.status_code >= 400 else ""
                # saldo zerado ou conta suspensa nao se resolve esperando (o 429 de limite por minuto do
                # Gemini cita "billing", por isso essa palavra nao entra aqui)
                if any(p in corpo_erro for p in ("insufficient balance", "insufficient_quota", "suspended")):
                    raise ErroModelo(f"HTTP {r.status_code} (saldo/conta): {r.text[:250]}")
                if r.status_code in (429, 500, 502, 503, 504, 529):
                    ultimo_erro = f"HTTP {r.status_code}: {r.text[:200]}"
                    time.sleep(min(10 * 2 ** tentativa, 300))
                    continue
                if r.status_code >= 400:
                    raise ErroModelo(f"HTTP {r.status_code}: {r.text[:300]}")
                j = r.json()
                if tipo == "anthropic":
                    texto = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
                    u = j.get("usage", {})
                    return {"texto": texto, "tokens_entrada": u.get("input_tokens"), "tokens_saida": u.get("output_tokens")}
                texto = j["choices"][0]["message"].get("content") or ""
                u = j.get("usage", {}) or {}
                return {"texto": texto, "tokens_entrada": u.get("prompt_tokens"), "tokens_saida": u.get("completion_tokens")}
            except ErroModelo:
                raise
            except Exception as e:                                       # noqa: BLE001  (rede, timeout)
                ultimo_erro = f"{type(e).__name__}: {str(e)[:200]}"
                time.sleep(min(10 * 2 ** tentativa, 300))
        raise ErroModelo(f"falhou apos 6 tentativas: {ultimo_erro}")


def _resposta_simulada(nome: str, usuario: str) -> str:
    """Resposta falsa, so para testar o fluxo sem gastar API."""
    h = int(hashlib.md5((nome + usuario).encode()).hexdigest(), 16)
    if "JSON de julgamento" in usuario:
        ids = re.findall(r'"id": "([a-z]\d+)"', usuario)
        cob = [{"id": i, "coberto": (h >> k) % 2 == 0} for k, i in enumerate(ids)]
        return json.dumps({"cobertura": cob, "afirmacoes": [
            {"texto": "afirmacao simulada A", "veredito": "correta", "motivo": "teste"},
            {"texto": "afirmacao simulada B", "veredito": ["incorreta", "nao_verificavel"][h % 2], "motivo": "teste"}]})
    if "[[PLANO]]" in usuario:
        return json.dumps({"frentes": [{"titulo": "Preços e petróleo", "objetivo": "trajetória do preço e do Brent"},
                                       {"titulo": "Medidas", "objetivo": "decisões do governo e da Petrobras"}]})
    if "[[PESQUISADOR]]" in usuario:
        feitas = usuario.count("RESULTADO DA FERRAMENTA")
        if feitas == 0:
            local = "SP/SAO PAULO" if "São Paulo" in usuario else "RJ/RIO DE JANEIRO"
            produto = "DIESEL S10" if "diesel" in usuario.lower() else "GASOLINA"
            return json.dumps({"acao": "consultar_precos", "produto": produto, "local": local, "semanas": 8})
        if feitas == 1:
            return json.dumps({"acao": "buscar_documentos", "consulta": "reajuste Petrobras subvenção diesel"})
        return json.dumps({"acao": "finalizar", "achados": "Achado simulado: preço estável; Petrobras reajustou."})
    if "[[REVISOR]]" in usuario:
        return "Revisão simulada: nenhum número sem fonte encontrado. (teste)"
    if '"previsao_r_litro"' in usuario:
        valores = [float(x.replace(",", ".")) for x in re.findall(r"\|\s*(\d+,\d{3})\s*\|\s*\d+\s*\|", usuario)]
        base = valores[-1] if valores else 6.0 + (h % 100) / 100
        p = round(base * (1 + ((h % 21) - 10) / 1000), 3)
        return "```json\n" + json.dumps({"previsao_r_litro": p, "intervalo_80": [round(p - 0.12, 2), round(p + 0.12, 2)],
                                          "justificativa": "simulado"}) + "\n```"
    return f"Resposta simulada de {nome}: o petróleo e a Petrobras influenciam o preço. (teste)"


def extrair_json(texto: str):
    """Extrai o primeiro objeto JSON da resposta (tolera cercas ``` e texto em volta)."""
    if not texto:
        return None
    t = re.sub(r"<think>.*?</think>", "", texto, flags=re.S)
    m = re.search(r"\{.*\}", t, flags=re.S)
    if not m:
        return None
    bruto = m.group(0)
    try:
        return json.loads(bruto)
    except json.JSONDecodeError:
        try:
            from json_repair import repair_json                          # vem com o graphrag
            return json.loads(repair_json(bruto))
        except Exception:                                                # noqa: BLE001
            return None


# ====================================================================== dados
def ler_tabela(caminho: Path) -> pd.DataFrame:
    caminho = Path(caminho)
    for c in (caminho, caminho.with_suffix(".parquet"), caminho.with_suffix(".csv")):
        if c.exists():
            return pd.read_parquet(c) if c.suffix == ".parquet" else pd.read_csv(c)
    raise FileNotFoundError(caminho)


def semana_anp(datas) -> pd.Series:
    return pd.to_datetime(pd.Series(datas)).dt.to_period("W-SAT").dt.start_time


class Dados:
    """Serie semanal de precos (grafo estruturado) + Brent e PTAX semanais."""

    def __init__(self, semanal, brent_csv, ptax_csv):
        d = ler_tabela(semanal)
        d["semana"] = pd.to_datetime(d["semana"])
        d["estado"] = d["estado"].astype(str).str.strip().str.upper()
        d["municipio"] = d["municipio"].astype(str).str.strip().str.upper()
        if "dias" not in d.columns:
            d["dias"] = np.nan
        d = (d.assign(mn=d["media"] * d["n"])
              .groupby(["estado", "municipio", "produto", "semana"], as_index=False)
              .agg(mn=("mn", "sum"), n=("n", "sum"), dias=("dias", "max")))
        d["media"] = d["mn"] / d["n"]
        self.precos = d.drop(columns="mn")
        b = pd.read_csv(brent_csv, parse_dates=["data"])
        p = pd.read_csv(ptax_csv, parse_dates=["data"])
        b["semana"], p["semana"] = semana_anp(b["data"]).values, semana_anp(p["data"]).values
        s = (b.groupby("semana")["brent_usd"].mean().to_frame()
               .join(p.groupby("semana")["ptax_venda"].mean(), how="inner"))
        s["brent_brl_litro"] = s["brent_usd"] * s["ptax_venda"] / LITROS_POR_BARRIL
        self.macro = s.reset_index()

    def serie(self, estado, municipio, produto) -> pd.DataFrame:
        d = self.precos
        s = d[(d.estado == estado) & (d.municipio == municipio) & (d.produto == produto)]
        return s.sort_values("semana").reset_index(drop=True)

    @staticmethod
    def completas(s: pd.DataFrame) -> pd.Series:
        """Semanas com coleta completa: n >= metade do tipico e, se houver a coluna, dias >= 60% do tipico.
        (A semana de 30/08/2026, com so 1 dia de coleta, nao serve de gabarito.)"""
        ok = s["n"] >= 0.5 * s["n"].median()
        if s["dias"].notna().any():
            ok &= s["dias"].fillna(0) >= 0.6 * s["dias"].median()
        return ok

    def agregado_semanal(self, produto, estado=None, municipio=None) -> pd.DataFrame:
        """Media semanal ponderada pelo numero de coletas: Brasil (sem filtro), uma UF ou uma cidade."""
        d = self.precos[self.precos.produto == produto]
        if estado:
            d = d[d.estado == estado]
        if municipio:
            d = d[d.municipio == municipio]
        g = d.assign(mn=d["media"] * d["n"]).groupby("semana")[["mn", "n"]].sum()
        return pd.DataFrame({"semana": g.index, "media": (g["mn"] / g["n"]).values, "n": g["n"].values})

    def nacional_mensal(self, produto) -> pd.DataFrame:
        d = self.precos[self.precos.produto == produto]
        d = d.assign(mes=(d["semana"] + pd.Timedelta(days=3)).dt.to_period("M"), mn=d["media"] * d["n"])
        m = d.groupby("mes")[["mn", "n"]].sum()
        return (m["mn"] / m["n"]).rename("preco").reset_index()

    def macro_mensal(self) -> pd.DataFrame:
        m = self.macro.assign(mes=(self.macro["semana"] + pd.Timedelta(days=3)).dt.to_period("M"))
        return m.groupby("mes")[["brent_usd", "ptax_venda", "brent_brl_litro"]].mean().reset_index()


def fmt(x, casas=2):
    return "-" if pd.isna(x) else f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pacote_previsao(dados: Dados, alvo: dict, corte: pd.Timestamp, semanas: int = 26) -> str:
    """Evidencias do grafo de precos ate a semana de corte (inclusive). Nada depois do corte."""
    s = dados.serie(alvo["estado"], alvo["municipio"], alvo["produto"])
    s = s[s.semana <= corte].tail(semanas)
    mc = dados.macro[dados.macro.semana <= corte].set_index("semana")
    linhas = ["| semana (início, domingo) | preço médio (R$/L) | nº de coletas | Brent (R$/L) | dólar PTAX |",
              "|---|---|---|---|---|"]
    for _, r in s.iterrows():
        m = mc.loc[r.semana] if r.semana in mc.index else None
        linhas.append(f"| {r.semana:%d/%m/%Y} | {fmt(r.media, 3)} | {int(r.n)} | "
                      f"{fmt(m['brent_brl_litro'] if m is not None else np.nan)} | "
                      f"{fmt(m['ptax_venda'] if m is not None else np.nan, 3)} |")
    return (f"Série semanal de preços de revenda (ANP) — {alvo['produto']} em {alvo['municipio'].title()}/"
            f"{alvo['estado']}, últimas {len(s)} semanas até o corte, com Brent convertido em reais por litro "
            f"(Brent spot × PTAX ÷ 159 L) e dólar PTAX médios da semana:\n\n" + "\n".join(linhas))


def pacote_qualitativo(dados: Dados, pergunta: dict, pasta_geo: Path) -> str:
    """Evidencias numericas para as perguntas 2 e 4 (periodo jan-ago/2026)."""
    partes = []
    mm = dados.macro_mensal()
    mm = mm[(mm.mes >= pd.Period("2025-10", "M")) & (mm.mes <= pd.Period("2026-08", "M"))]
    for produto, local in pergunta["series_mensais"]:
        if local == "BRASIL":
            p = dados.nacional_mensal(produto)
            rotulo = f"{produto}, média nacional"
        else:
            uf, mun = local.split("/")
            s = dados.serie(uf, mun, produto)
            s = s.assign(mes=(s.semana + pd.Timedelta(days=3)).dt.to_period("M"), mn=s.media * s.n)
            g = s.groupby("mes")[["mn", "n"]].sum()
            p = (g["mn"] / g["n"]).rename("preco").reset_index()
            rotulo = f"{produto}, {mun.title()}/{uf}"
        t = mm.merge(p, on="mes", how="left")
        linhas = [f"| mês | {rotulo} (R$/L) | Brent (US$/barril) | dólar PTAX | Brent (R$/L) |", "|---|---|---|---|---|"]
        linhas += [f"| {r.mes} | {fmt(r.preco)} | {fmt(r.brent_usd, 1)} | {fmt(r.ptax_venda, 3)} | {fmt(r.brent_brl_litro)} |"
                   for r in t.itertuples()]
        partes.append("\n".join(linhas))
    rep, cor = pasta_geo / "repasse.csv", pasta_geo / "correlacoes.csv"
    if rep.exists() and cor.exists():
        rep, cor = pd.read_csv(rep), pd.read_csv(cor)
        rep = rep[rep.local.isin(pergunta["locais_repasse"]) & rep.produto.isin(pergunta["produtos_repasse"])]
        best = (cor[cor.local.isin(pergunta["locais_repasse"]) & cor.produto.isin(pergunta["produtos_repasse"])]
                .sort_values("r", ascending=False).groupby(["local", "produto", "periodo"], as_index=False).first())
        t = rep.merge(best[["local", "produto", "periodo", "r", "lag_semanas", "significativo"]],
                      on=["local", "produto", "periodo"])
        linhas = ["| local | produto | período | repasse acumulado em 6 semanas (elasticidade) | maior correlação | defasagem (semanas) |",
                  "|---|---|---|---|---|---|"]
        linhas += [f"| {r.local} | {r.produto} | {r.periodo.replace('_', '-')} | {fmt(r.repasse_6sem, 3)} | "
                   f"{fmt(r.r)}{'*' if r.significativo else ''} | {r.lag_semanas} |" for r in t.itertuples()]
        partes.append("Repasse do Brent em reais para o preço na bomba, estimado com dados semanais "
                      "(completo = jan/2023 a ago/2026; pré-guerra = até 28/02/2026; * = correlação significativa a 5%; "
                      "elasticidade 0,10 = alta de 10% no Brent associada a ~1% de alta no preço):\n\n" + "\n".join(linhas))
    else:
        partes.append("[aviso: data/processed/analise_geo não encontrado; rode analise_geografica.py]")
    return "\n\n".join(partes)


# ================================================================== GraphRAG
_DATA_DOC = re.compile(r"DATA:\s*(\d{4}-\d{2}(?:-\d{2})?)")


def _data_doc(texto: str):
    m = _DATA_DOC.search(texto or "")
    if not m:
        return pd.NaT
    v = m.group(1)
    return (pd.Timestamp(v + "-01") + pd.offsets.MonthEnd(0)) if len(v) == 7 else pd.Timestamp(v)


class Embedder:
    """Embeddings do nomic-embed-text no Ollama (o mesmo modelo usado na indexacao)."""

    def __init__(self, simulado=False, url="http://localhost:11434/v1/embeddings", modelo="nomic-embed-text"):
        self.simulado, self.url, self.modelo = simulado, url, modelo

    def __call__(self, textos: list[str]) -> np.ndarray:
        if self.simulado:                                  # saco de palavras com hash (so para teste)
            out = np.zeros((len(textos), 256))
            for i, t in enumerate(textos):
                for w in re.findall(r"\w+", (t or "").lower()):
                    out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
            return out
        import requests
        vetores = []
        for i in range(0, len(textos), 8):
            r = requests.post(self.url, json={"model": self.modelo, "input": [t[:6000] for t in textos[i:i + 8]]},
                              timeout=300)
            r.raise_for_status()
            vetores += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        return np.array(vetores, dtype=float)


def _normalizar(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(n == 0, 1, n)


class RecuperadorGraphRAG:
    """Busca local simplificada no indice do GraphRAG, sem LLM: entidades, relacoes,
    trechos originais e relatorios de comunidade mais parecidos com a pergunta."""

    def __init__(self, pasta_output: Path, embedder: Embedder, pasta_cache: Path):
        o = Path(pasta_output)
        self.ent = ler_tabela(o / "entities.parquet")
        self.rel = ler_tabela(o / "relationships.parquet")
        self.tu = ler_tabela(o / "text_units.parquet")
        self.docs = ler_tabela(o / "documents.parquet")
        self.rep = ler_tabela(o / "community_reports.parquet")
        self.emb = embedder
        self.cache = Path(pasta_cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        # data de cada trecho = data do documento de origem
        datas = {r.id: _data_doc(r.text) for r in self.docs.itertuples()}
        titulos = {r.id: (getattr(r, "title", "") or "") for r in self.docs.itertuples()}
        col_doc = "document_id" if "document_id" in self.tu.columns else "document_ids"

        def doc_de(v):
            if isinstance(v, (list, tuple, np.ndarray)):
                return v[0] if len(v) else None
            return v
        self.tu["doc"] = self.tu[col_doc].map(doc_de)
        self.tu["data_doc"] = self.tu["doc"].map(datas)
        self.tu["titulo_doc"] = self.tu["doc"].map(titulos)
        self.v_ent = self._vetores("entidades", (self.ent["title"].astype(str) + ": " +
                                                 self.ent["description"].fillna("").astype(str)).tolist())
        self.v_tu = self._vetores("trechos", self.tu["text"].astype(str).tolist())
        col_rep = "full_content" if "full_content" in self.rep.columns else "summary"
        self.v_rep = self._vetores("relatorios", self.rep[col_rep].fillna("").astype(str).tolist())

    def _vetores(self, nome, textos):
        chave = hashlib.md5(("|".join(textos) + str(self.emb.simulado)).encode("utf-8", "ignore")).hexdigest()[:12]
        arq = self.cache / f"emb_{nome}_{chave}.npy"
        if arq.exists():
            return np.load(arq)
        print(f"[graphrag] calculando embeddings de {len(textos)} {nome} (uma vez só; fica em cache)...")
        v = _normalizar(self.emb(textos))
        np.save(arq, v)
        return v

    def contexto(self, pergunta: str, corte=None, k_ent=12, k_rel=15, k_tu=6, k_rep=3, max_chars=14000) -> str:
        q = _normalizar(self.emb([pergunta]))[0]
        partes = []
        if corte is None:                     # entidades/relacoes/relatorios misturam datas -> so sem corte
            top = np.argsort(-self.v_ent @ q)[:k_ent]
            ents = self.ent.iloc[top]
            partes.append("## Entidades do grafo de conhecimento\n" + "\n".join(
                f"- {r.title} ({r.type}): {str(r.description)[:350]}" for r in ents.itertuples()))
            nomes = set(ents["title"])
            rel = self.rel[self.rel["source"].isin(nomes) | self.rel["target"].isin(nomes)]
            rel = rel.assign(_ambos=rel["source"].isin(nomes) & rel["target"].isin(nomes))
            ordem = [c for c in ("_ambos", "weight", "combined_degree") if c in rel.columns]
            rel = rel.sort_values(ordem, ascending=False).head(k_rel)
            partes.append("## Relações\n" + "\n".join(
                f"- {r.source} → {r.target}: {str(r.description)[:300]}" for r in rel.itertuples()))
            toprep = np.argsort(-self.v_rep @ q)[:k_rep]
            col = "summary" if "summary" in self.rep.columns else "full_content"
            partes.append("## Resumos de comunidades do grafo\n" + "\n".join(
                f"- {r.title}: {str(getattr(r, col))[:700]}" for r in self.rep.iloc[toprep].itertuples()))
        tu = self.tu
        sims = self.v_tu @ q
        if corte is not None:                 # so documentos publicados ate o corte (sem vazamento do futuro)
            ok = (tu["data_doc"].notna() & (tu["data_doc"] <= corte)).to_numpy()
            sims = np.where(ok, sims, -np.inf)
        top = [i for i in np.argsort(-sims)[:k_tu] if np.isfinite(sims[i])]
        partes.append("## Trechos dos documentos originais\n" + "\n\n".join(
            f"[{tu.iloc[i]['titulo_doc']} | data do documento: "
            f"{'' if pd.isna(tu.iloc[i]['data_doc']) else tu.iloc[i]['data_doc'].date()}]\n{str(tu.iloc[i]['text'])[:1800]}"
            for i in top))
        return "\n\n".join(partes)[:max_chars]
