#!/usr/bin/env python
"""
Converte as fontes baixadas (PDF, DOCX, DOC, HTML, TXT) em arquivos .txt com
cabecalho (fonte, titulo, data, url) na pasta de entrada do GraphRAG.

Por que o cabecalho: o GraphRAG nao trata tempo por conta propria. A data e a
fonte ficam no texto e, por padrao, sao repetidas a cada ~1800 caracteres para
que cada chunk carregue a data (o chunking corta o texto em pedacos).

Instalar uma vez (no fields_env):
    pip install pypdf python-docx beautifulsoup4

Uso (na raiz do projeto):
    python src/etl/preparar_textos.py --manifesto fontes_graphrag.csv --saida GraphRAG\\input

Como nomear os arquivos baixados: pelo id da planilha (S01.pdf, N01.html, ...)
ou pelo nome do arquivo da URL (guia-de-leitura-2026.pdf). Procura em --fontes
(padrao: fontes e fontes_anp), incluindo subpastas.
"""
import argparse
import csv
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

EXTENSOES = {".pdf", ".docx", ".doc", ".html", ".htm", ".txt", ".md"}
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def project_path(caminho: str | Path) -> Path:
    path = Path(caminho)
    return path if path.is_absolute() else PROJECT_ROOT / path


# ---------------------------------------------------------------- leitores
def ler_texto_simples(p: Path) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return p.read_text(encoding="utf-8", errors="replace")


def ler_pdf(p: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        sys.exit("Falta o pypdf:  pip install pypdf")
    leitor = PdfReader(str(p))
    return "\n\n".join((pg.extract_text() or "") for pg in leitor.pages)


def ler_docx(p: Path) -> str:
    try:
        import docx
    except ImportError:
        sys.exit("Falta o python-docx:  pip install python-docx")
    d = docx.Document(str(p))
    partes = [par.text for par in d.paragraphs]
    for tab in d.tables:
        for linha in tab.rows:
            partes.append(" | ".join(c.text.strip() for c in linha.cells))
    return "\n".join(partes)


def ler_doc(p: Path) -> str:
    """.doc (Word antigo): converte com o LibreOffice, se existir; senao avisa."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise RuntimeError(
            "arquivo .doc: abra no Word e salve como .docx (ou instale o LibreOffice)"
        )
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [exe, "--headless", "--convert-to", "docx", "--outdir", tmp, str(p)],
            check=True, capture_output=True, timeout=180,
        )
        return ler_docx(Path(tmp) / (p.stem + ".docx"))


def ler_html(p: Path) -> str:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        sys.exit("Falta o beautifulsoup4:  pip install beautifulsoup4")
    soup = BeautifulSoup(ler_texto_simples(p), "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header",
                     "aside", "form", "svg", "iframe", "button"]):
        tag.decompose()
    raiz = soup.find("article") or soup.find("main") or soup.body or soup
    return raiz.get_text("\n")


LEITORES = {".pdf": ler_pdf, ".docx": ler_docx, ".doc": ler_doc,
            ".html": ler_html, ".htm": ler_html, ".txt": ler_texto_simples,
            ".md": ler_texto_simples}


# ------------------------------------------------------------ formatacao
def limpar(texto: str) -> str:
    texto = texto.replace("\r", "").replace(" ", " ")
    linhas = [re.sub(r"[ \t]+", " ", ln).strip() for ln in texto.split("\n")]
    texto = "\n".join(linhas)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def repetir_etiqueta(texto: str, etiqueta: str, intervalo: int = 1800) -> str:
    """Insere a etiqueta antes de uma linha a cada ~intervalo caracteres."""
    saida, acumulado = [], 0
    for linha in texto.split("\n"):
        if acumulado >= intervalo and linha.strip():
            saida.append(etiqueta)
            acumulado = 0
        saida.append(linha)
        acumulado += len(linha) + 1
    return "\n".join(saida)


def montar(meta: dict, corpo: str, repetir: bool) -> str:
    cab = (f"FONTE: {meta['fonte']}\nTÍTULO: {meta['titulo']}\nDATA: {meta['data']}\n"
           f"URL: {meta['url']}\nID: {meta['id']}\n---\n")
    if repetir:
        corpo = repetir_etiqueta(corpo, f"[Fonte: {meta['fonte']} | Data: {meta['data']}]")
    return cab + corpo + "\n"


# ------------------------------------------------------------ localizar
def indexar(pastas):
    achados = []
    for pasta in pastas:
        base = Path(pasta)
        if base.is_dir():
            achados += [p for p in base.rglob("*") if p.suffix.lower() in EXTENSOES]
    return achados


def candidatos(meta):
    stems = {meta["id"].lower()}
    nome_url = Path(urlparse(meta["url"]).path).stem.lower()
    if nome_url:
        stems.add(nome_url)
    return stems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifesto", default="fontes_graphrag.csv")
    ap.add_argument("--fontes", nargs="+", default=["fontes", "fontes_anp"])
    ap.add_argument("--saida", default="GraphRAG/input")
    ap.add_argument("--sem-repetir-cabecalho", action="store_true")
    ap.add_argument("--chunk-tokens", type=int, default=600, help="so para a estimativa de custo")
    args = ap.parse_args()

    with open(project_path(args.manifesto), encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f, delimiter=";"))
    arquivos = indexar([project_path(pasta) for pasta in args.fontes])
    saida = project_path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)

    convertidos, pulados, faltando, problemas = [], [], [], []
    for meta in linhas:
        if meta.get("usar_no_graphrag", "sim").strip().lower().startswith("n"):
            pulados.append(meta["id"])
            continue
        achados = [a for a in arquivos if a.stem.lower() in candidatos(meta)]
        if not achados:
            faltando.append(meta["id"])
            continue
        corpo, achado, locais = "", None, []
        for a in achados:
            try:
                texto = limpar(LEITORES[a.suffix.lower()](a))
            except Exception as e:                  # noqa: BLE001
                locais.append((meta["id"], f"{a.name}: {e}"))
                continue
            if len(texto) >= 300:
                corpo, achado = texto, a
                break
            locais.append((meta["id"], f"{a.name}: texto quase vazio ({len(texto)} caracteres); "
                                       "PDF escaneado? salve como texto ou use OCR"))
        if not achado:
            problemas += locais
            continue
        destino = saida / f"{meta['id']}.txt"
        destino.write_text(montar(meta, corpo, not args.sem_repetir_cabecalho), encoding="utf-8")
        convertidos.append((meta["id"], achado.name, len(corpo)))

    print(f"\nConvertidos ({len(convertidos)}):")
    for i, nome, n in convertidos:
        print(f"  {i:5s} <- {nome}  ({n:,} caracteres)".replace(",", "."))
    if pulados:
        print(f"\nIgnorados (usar_no_graphrag = nao): {', '.join(pulados)}")
    if faltando:
        print(f"\nSem arquivo em {args.fontes}: {', '.join(faltando)}  (salve com o nome <id>.html/.pdf/.txt)")
    for i, msg in problemas:
        print(f"\nProblema em {i}: {msg}")

    total = sum(n for _, _, n in convertidos)
    if total:
        def milhar(x):
            return f"{x:,.0f}".replace(",", ".")
        tokens = total / 4                      # ~4 caracteres por token (estimativa grosseira)
        chunks = tokens / args.chunk_tokens
        print(f"\nTotal: {milhar(total)} caracteres ~ {milhar(tokens)} tokens ~ {milhar(chunks)} chunks de {args.chunk_tokens} tokens")
        print(f"Estimativa grosseira de chamadas ao LLM na indexacao: {milhar(chunks*3)} a {milhar(chunks*5)} "
              "(extracao, gleaning, resumos e relatorios)")


if __name__ == "__main__":
    main()
