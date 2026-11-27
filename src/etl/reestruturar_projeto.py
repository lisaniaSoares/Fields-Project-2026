#!/usr/bin/env python
"""
Reorganiza o projeto separando:
  - GraphRAG/            -> so textos narrativos em GraphRAG/input/
  - data/ e grafo estruturado (Python) -> tabelas e series numericas

Por padrao NAO altera nada: so mostra o que faria (simulacao).
Para executar de verdade, acrescente --aplicar.  Nada e apagado: tudo e MOVIDO.

Uso (na raiz do repositorio, no fields_env):
    python src/etl/reestruturar_projeto.py                 # simulacao
    python src/etl/reestruturar_projeto.py --aplicar       # executa

O que faz:
 1. Cria as pastas: data/raw, data/external, data/processed, graph_estruturado,
    fontes, analise.
 2. Em GraphRAG/input/, separa o que parece TABELA (csv/xlsx ou .txt cheio de
    colunas e numeros) e move para data/raw/tabelas_legado_graphrag/.
    Textos corridos ficam onde estao.
 3. Move o cache, a saida e os logs antigos do GraphRAG (e os backups
    cache_backup/output_backup) para GraphRAG/_legado_tabelas/, para o novo
    indice comecar limpo.
 4. Acrescenta ao .gitignore o que nao deve ir para o GitHub (repositorio publico).
 5. Cria GraphRAG/.env.example se ainda nao existir.
"""
import argparse
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXT_TABELA = {".csv", ".tsv", ".xlsx", ".xls", ".parquet"}
PASTAS_NOVAS = ["data/raw", "data/external", "data/processed", "graph_estruturado", "fontes", "analise"]
LEGADO_NOMES = ["cache", "output", "logs", "cache_backup", "output_backup"]

BLOCO_GITIGNORE = """
# --- adicionado por reestruturar_projeto.py ---
data/raw/
data/processed/
fontes/
fontes_anp/
GraphRAG/input/
GraphRAG/cache/
GraphRAG/output/
GraphRAG/logs/
GraphRAG/_legado_tabelas/
GraphRAG/.env
.env
__pycache__/
# GraphRAG/input/ fica fora do Git: contem noticias (direitos autorais) e o repositorio e publico.
# Publique a lista de fontes (fontes_graphrag.csv) com os links.
"""

ENV_EXEMPLO = """# Copie para GraphRAG/.env e preencha com a chave real.
# O .env NAO deve ser enviado ao GitHub. O settings.yaml le ${GRAPHRAG_API_KEY}.
GRAPHRAG_API_KEY=cole_aqui_a_chave_da_api_agnes
"""


PADROES_NOME = ["_csv_processado"]      # arquivos cujo nome indica que vieram de um CSV (tabela)


def parece_tabela(p: Path) -> bool:
    if any(pad.lower() in p.name.lower() for pad in PADROES_NOME):
        return True
    ext = p.suffix.lower()
    if ext in EXT_TABELA:
        return True
    if ext != ".txt":
        return False
    try:
        with open(p, "rb") as f:
            amostra = f.read(300_000).decode("utf-8", errors="replace")
    except OSError:
        return False
    linhas = [ln for ln in amostra.splitlines() if ln.strip()][:300]
    if len(linhas) < 5:
        return False
    tabulares = 0
    for ln in linhas:
        delim = max(ln.count(";"), ln.count("\t"), ln.count("|"))
        digitos = sum(c.isdigit() for c in ln) / max(len(ln), 1)
        if delim >= 3 or (ln.count(",") >= 6 and digitos >= 0.15):
            tabulares += 1
    return tabulares / len(linhas) >= 0.6


def destino_livre(destino: Path) -> Path:
    if not destino.exists():
        return destino
    i = 1
    while True:
        novo = destino.with_name(f"{destino.stem}_{i}{destino.suffix}")
        if not novo.exists():
            return novo
        i += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raiz", default=str(PROJECT_ROOT), help="raiz do repositorio")
    ap.add_argument("--aplicar", action="store_true", help="executa de verdade (sem isto, so simula)")
    ap.add_argument("--listar", type=int, default=15, help="quantos arquivos listar por grupo")
    ap.add_argument("--padrao-nome", action="append", default=[],
                    help="trecho do nome que marca um arquivo como tabela (pode repetir); ja inclui '_csv_processado'")
    args = ap.parse_args()
    PADROES_NOME.extend(args.padrao_nome)

    raiz_arg = Path(args.raiz)
    raiz = raiz_arg if raiz_arg.is_absolute() else PROJECT_ROOT / raiz_arg
    gr = raiz / "GraphRAG"
    if not gr.is_dir():
        sys.exit(f"Nao achei {gr}. Rode na raiz do repositorio ou use --raiz.")
    modo = "EXECUTANDO" if args.aplicar else "SIMULACAO (nada sera alterado; use --aplicar para executar)"
    print(f"== {modo}\n   raiz: {raiz}\n")

    def mover(origem: Path, destino: Path):
        destino = destino_livre(destino)
        if args.aplicar:
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(origem), str(destino))
        return destino

    # 1) pastas
    print("1) Pastas a criar:")
    for rel in PASTAS_NOVAS:
        p = raiz / rel
        print(f"   {'ok (ja existe)' if p.exists() else 'criar'}: {rel}")
        if args.aplicar:
            p.mkdir(parents=True, exist_ok=True)

    # 2) input do GraphRAG
    entrada = gr / "input"
    tabelas, textos = [], []
    if entrada.is_dir():
        for p in sorted(entrada.rglob("*")):
            if p.is_file():
                (tabelas if parece_tabela(p) else textos).append(p)
    else:
        print("\n2) GraphRAG/input nao existe (nada a separar)")
    if entrada.is_dir():
        print(f"\n2) GraphRAG/input: {len(tabelas)} tabela(s) a mover, {len(textos)} texto(s) a manter")
        for p in tabelas[:args.listar]:
            print(f"   mover   {p.relative_to(raiz)}")
        if len(tabelas) > args.listar:
            print(f"   ... e mais {len(tabelas) - args.listar}")
        for p in textos[:args.listar]:
            print(f"   manter  {p.relative_to(raiz)}")
        if len(textos) > args.listar:
            print(f"   ... e mais {len(textos) - args.listar}")
        alvo = raiz / "data/raw/tabelas_legado_graphrag"
        for p in tabelas:
            mover(p, alvo / p.name)
        print("   REVISE a lista: se algum texto corrido foi classificado como tabela (ou o contrario),")
        print("   mova-o a mao antes de indexar.")

    # 3) cache/saida/logs antigos
    print("\n3) Indice antigo do GraphRAG -> GraphRAG/_legado_tabelas/")
    legado = gr / "_legado_tabelas"
    achou = False
    for nome in LEGADO_NOMES:
        p = gr / nome
        if p.exists():
            achou = True
            print(f"   mover   GraphRAG/{nome}")
            mover(p, legado / nome)
    if not achou:
        print("   (nenhum encontrado)")

    # 4) .gitignore
    gi = raiz / ".gitignore"
    atual = gi.read_text(encoding="utf-8") if gi.exists() else ""
    print("\n4) .gitignore:", "bloco ja presente" if "reestruturar_projeto.py" in atual else "acrescentar bloco de exclusoes")
    if args.aplicar and "reestruturar_projeto.py" not in atual:
        gi.write_text(atual.rstrip("\n") + "\n" + BLOCO_GITIGNORE, encoding="utf-8")

    # 5) .env.example
    env = gr / ".env.example"
    print("\n5) GraphRAG/.env.example:", "ja existe" if env.exists() else "criar")
    if args.aplicar and not env.exists():
        env.write_text(ENV_EXEMPLO, encoding="utf-8")

    print("\nPronto." if args.aplicar else "\nSimulacao concluida. Se estiver de acordo, rode de novo com --aplicar.")
    print("Atencao: GraphRAG/input/ entra no .gitignore. Se voce JA enviou arquivos dessa pasta ao GitHub,")
    print("o .gitignore sozinho nao os remove do repositorio (use 'git rm -r --cached GraphRAG/input').")


if __name__ == "__main__":
    main()
