import re
from collections import Counter
from pathlib import Path

import pandas as pd


PROJECT_DIR = Path(__file__).resolve().parent
TRAINING_DIR = PROJECT_DIR.parent / "Dados_Brutos_Oil_Gas" / "Treinamento"
INPUT_DIR = PROJECT_DIR / "input"
SUMMARY_PATH = INPUT_DIR / "resumo_mensal_2023_2025.txt"
MIN_DATE = pd.Timestamp("2023-01-01")
MAX_DATE = pd.Timestamp("2025-12-31")
MAX_INPUT_FILE_BYTES = 10 * 1024
MAX_PDF_CHARS = 6000


def _read_fuel_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(
        path,
        sep=";",
        encoding="latin-1",
        decimal=",",
        usecols=["Data da Coleta", "Produto", "Valor de Venda"],
    )


def _fuel_series(folder: str, product: pd.Series) -> pd.Series:
    names = product.fillna("").astype(str).str.upper()
    series = pd.Series(pd.NA, index=product.index, dtype="string")

    if folder == "Etanol + Gasolina C":
        series.loc[names.str.contains("GASOLINA")] = "gasolina"
        series.loc[names.str.contains("ETANOL")] = "etanol"
    elif folder == "GLP P13":
        series.loc[names.str.contains("GLP")] = "glp_p13"
    elif folder == "Óleo Diesel + GNV":
        series.loc[names.str.startswith("DIESEL")] = "diesel"
        series.loc[names.str.contains("GNV")] = "gnv"

    return series


def _monthly_stats(data: pd.DataFrame, label: str) -> pd.DataFrame:
    data = data.dropna(subset=["date", "series", "value"]).copy()
    in_range = data["date"].between(MIN_DATE, MAX_DATE)
    dropped = int((~in_range).sum())
    if dropped:
        print(f"AVISO: {label}: {dropped} registros fora de 2023-2025 ou sem data foram excluídos.")

    data = data.loc[in_range]
    data["month"] = data["date"].dt.to_period("M").astype(str)
    return (
        data.groupby(["month", "series"], observed=True)["value"]
        .agg(["sum", "count", "min", "max"])
        .reset_index()
    )


def _load_fuel_stats() -> list[pd.DataFrame]:
    grouped = []
    folders = ("Etanol + Gasolina C", "GLP P13", "Óleo Diesel + GNV")

    for folder in folders:
        source_dir = TRAINING_DIR / folder
        files = sorted(source_dir.glob("*.csv"))
        print(f"CSV {folder}: {len(files)} arquivo(s)")

        for path in files:
            frame = _read_fuel_csv(path)
            dates = pd.to_datetime(
                frame["Data da Coleta"], format="%d/%m/%Y", errors="coerce"
            )
            values = pd.to_numeric(frame["Valor de Venda"], errors="coerce")
            data = pd.DataFrame(
                {
                    "date": dates,
                    "series": _fuel_series(folder, frame["Produto"]),
                    "value": values,
                }
            )
            grouped.append(_monthly_stats(data, path.name))

    return grouped


def _load_dollar_stats() -> pd.DataFrame:
    source_dir = TRAINING_DIR / "Cotação do Dólar - BASEN PTAX"
    files = sorted(source_dir.glob("*.csv"))
    print(f"CSV Cotação do Dólar: {len(files)} arquivo(s)")
    quotes = []

    for path in files:
        frame = pd.read_csv(
            path,
            sep=";",
            encoding="latin-1",
            decimal=",",
            header=None,
            usecols=[0, 5],
        )
        dates = pd.to_datetime(
            frame.iloc[:, 0].astype("string").str.strip().str.zfill(8),
            format="%d%m%Y",
            errors="coerce",
        )
        values = pd.to_numeric(frame.iloc[:, 1], errors="coerce")
        quotes.append(pd.DataFrame({"date": dates, "value": values}))

    if not quotes:
        return pd.DataFrame(columns=["month", "series", "sum", "count", "min", "max"])

    data = pd.concat(quotes, ignore_index=True).dropna(subset=["date", "value"])
    data = data.loc[data["date"].between(MIN_DATE, MAX_DATE)]
    conflicts = data.groupby("date", observed=True)["value"].nunique()
    if (conflicts > 1).any():
        raise ValueError("Arquivos PTAX têm cotações divergentes para a mesma data.")
    duplicates = int(data.duplicated(subset=["date"]).sum())
    if duplicates:
        print(f"INFO: PTAX: {duplicates} cotações repetidas entre arquivos foram removidas.")
    data = data.drop_duplicates(subset=["date"], keep="first")
    data["series"] = "usd_brl_venda"
    return _monthly_stats(data, "PTAX")


def _load_oil_stats() -> list[pd.DataFrame]:
    source_dir = TRAINING_DIR / "ICE - Cotação Internacional do Petróleo"
    files = sorted(source_dir.glob("*.csv"))
    print(f"CSV Petróleo ICE: {len(files)} arquivo(s)")
    grouped = []

    for path in files:
        frame = pd.read_csv(
            path,
            sep=",",
            encoding="latin-1",
            decimal=",",
            usecols=[0, 1],
        )
        dates = pd.to_datetime(
            frame.iloc[:, 0].astype("string").str.strip(),
            format="%d.%m.%Y",
            errors="coerce",
        )
        values = pd.to_numeric(frame.iloc[:, 1], errors="coerce")
        data = pd.DataFrame(
            {"date": dates, "series": "petroleo_ice", "value": values}
        )
        grouped.append(_monthly_stats(data, path.name))

    return grouped


def _write_summary(stats: pd.DataFrame) -> int:
    combined = (
        stats.groupby(["month", "series"], observed=True)
        .agg({"sum": "sum", "count": "sum", "min": "min", "max": "max"})
        .reset_index()
    )
    combined["mean"] = combined["sum"] / combined["count"]
    months = [str(month) for month in pd.period_range("2023-01", "2025-12", freq="M")]
    lines = [
        "Resumo mensal L-BIP | dados de 2023-01 a 2025-12",
        "media|min|max|variacao_pct = media do mes contra o mes calendario anterior",
        "serie|mes|media|min|max|variacao_pct",
    ]

    for series, rows in combined.groupby("series", sort=True):
        rows = rows.set_index("month").reindex(months)
        rows["variation"] = rows["mean"].pct_change(fill_method=None) * 100
        for month, row in rows.loc[rows["count"].notna()].iterrows():
            variation = "" if pd.isna(row["variation"]) else f"{row['variation']:.2f}"
            lines.append(
                f"{series}|{month}|{row['mean']:.2f}|{row['min']:.2f}|"
                f"{row['max']:.2f}|{variation}"
            )

    SUMMARY_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines) - 3


def _convert_pdfs(pdf_paths: list[Path]) -> list[Path]:
    candidates = [
        path
        for path in pdf_paths
        if "2026" not in path.name
        and re.search(r"202[3-5]", path.name)
    ]
    converted = []

    if not candidates:
        print("Nenhum PDF de 2023-2025 encontrado para conversão.")
        return converted

    import pdfplumber

    for path in candidates:
        if len(converted) == 3:
            break
        with pdfplumber.open(path) as pdf:
            text = "\n\n".join(page.extract_text() or "" for page in pdf.pages)
        years = set(re.findall(r"(?<!\d)20\d{2}(?!\d)", text))
        if "2026" in years or not years.intersection({"2023", "2024", "2025"}):
            print(f"PDF ignorado por período não elegível: {path.name}")
            continue

        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem)
        output = INPUT_DIR / f"pdf_{len(converted) + 1}_{safe_stem}.txt"
        output.write_text(text[:MAX_PDF_CHARS], encoding="utf-8")
        converted.append(output)
        print(f"PDF convertido: {output.name}")

    return converted


def main() -> None:
    if not TRAINING_DIR.is_dir():
        raise FileNotFoundError(f"Pasta de treino não encontrada: {TRAINING_DIR}")

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    for old_text in INPUT_DIR.rglob("*.txt"):
        old_text.unlink()

    source_files = [
        path
        for path in TRAINING_DIR.rglob("*")
        if path.is_file() and path.suffix.lower() in {".csv", ".pdf"}
    ]
    file_types = Counter(path.suffix.lower() for path in source_files)
    print(f"Fontes de treino: {dict(sorted(file_types.items()))}")

    grouped = _load_fuel_stats()
    grouped.append(_load_dollar_stats())
    grouped.extend(_load_oil_stats())
    grouped = [frame for frame in grouped if not frame.empty]
    if not grouped:
        raise ValueError("Nenhum dado válido de 2023-2025 foi encontrado nos CSVs.")

    rows_written = _write_summary(pd.concat(grouped, ignore_index=True))
    pdf_outputs = _convert_pdfs([path for path in source_files if path.suffix.lower() == ".pdf"])

    input_files = sorted(path for path in INPUT_DIR.rglob("*") if path.is_file())
    unexpected = [path for path in input_files if path.suffix.lower() != ".txt"]
    if unexpected:
        raise ValueError(f"Arquivos não-TXT encontrados em input/: {unexpected}")

    for path in input_files:
        content = path.read_text(encoding="utf-8")
        if re.search(r"(?<!\d)2026(?!\d)", content):
            raise ValueError(f"Conteúdo de 2026 detectado em {path.name}; indexação cancelada.")
        if path.stat().st_size > MAX_INPUT_FILE_BYTES:
            raise ValueError(
                f"{path.name} excede {MAX_INPUT_FILE_BYTES} bytes; indexação cancelada."
            )
        print(f"input/{path.name}: {path.stat().st_size} bytes")

    if not input_files or SUMMARY_PATH not in input_files:
        raise ValueError("O resumo mensal não foi gerado em input/.")

    print(
        f"ETL concluída: {rows_written} linhas mensais e "
        f"{len(pdf_outputs)} PDF(s) convertido(s), sem dados de 2026."
    )


if __name__ == "__main__":
    main()
