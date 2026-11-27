from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROCESSED_DIR = PROJECT_ROOT / "Dados_Brutos_Oil_Gas" / "Processados"
TRAIN_TARGET_PATH = PROCESSED_DIR / "etanol_gasolina_2023_2025_limpo.csv"
BACKTEST_TARGET_PATH = PROCESSED_DIR / "etanol_gasolina_2026_teste_limpo.csv"
BRENT_PATH = PROCESSED_DIR / "ice_petroleo_limpo.csv"
PTAX_PATH = PROCESSED_DIR / "cotacao_dolar_ptax_limpa.csv"
OUTPUT_PATH = (
    PROJECT_ROOT
    / "resultados"
    / "previsoes"
    / "previsoes_xgboost_fev_ago_2026.csv"
)

BACKTEST_START = pd.Timestamp("2026-02-02")
BACKTEST_END = pd.Timestamp("2026-08-31")
TRAIN_START = pd.Timestamp("2023-01-01")
TRAIN_END = pd.Timestamp("2025-12-31")
TRAIN_FRACTION = 0.8
LAG_FEATURES = (
    "preco_lag_1",
    "preco_lag_2",
    "preco_lag_4",
    "media_movel_4_semanas",
)


def load_weekly_prices(path: Path, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    columns = [
        "Produto",
        "Municipio",
        "Estado - Sigla",
        "Data da Coleta",
        "Valor de Venda",
    ]
    data = pd.read_csv(path, sep=";", encoding="utf-8-sig", usecols=columns, dtype=str)
    target = data.loc[
        data["Produto"].str.strip().str.upper().eq("GASOLINA")
        & data["Municipio"].str.strip().str.upper().eq("SAO PAULO")
        & data["Estado - Sigla"].str.strip().str.upper().eq("SP"),
        ["Data da Coleta", "Valor de Venda"],
    ].copy()
    target["Data da Coleta"] = pd.to_datetime(
        target["Data da Coleta"], errors="coerce"
    )
    target["Valor de Venda"] = pd.to_numeric(
        target["Valor de Venda"].str.replace(",", ".", regex=False),
        errors="coerce",
    )
    invalid = target["Data da Coleta"].isna() | target["Valor de Venda"].isna()
    if invalid.any():
        raise ValueError(f"{path.name}: {int(invalid.sum())} registros-alvo inválidos.")

    target = target.loc[target["Data da Coleta"].between(start, end)].copy()
    if target.empty:
        raise ValueError(f"{path.name}: não há preços no período solicitado.")
    if (target["Valor de Venda"] <= 0).any():
        raise ValueError(f"{path.name}: há preços não positivos.")

    target["data_semana"] = target["Data da Coleta"] - pd.to_timedelta(
        target["Data da Coleta"].dt.weekday, unit="D"
    )
    weekly = target.groupby("data_semana")["Valor de Venda"].mean().sort_index()
    weekly.name = "preco_real"
    return weekly


def numeric_series_from_frame(
    data: pd.DataFrame,
    date_column: str,
    value_column: str,
    source_name: str,
) -> pd.Series:
    if date_column not in data.columns or value_column not in data.columns:
        raise ValueError(
            f"{source_name}: colunas {date_column!r} e {value_column!r} são obrigatórias."
        )
    dates = pd.to_datetime(data[date_column], errors="coerce")
    values = pd.to_numeric(
        data[value_column].str.replace(",", ".", regex=False),
        errors="coerce",
    )
    valid = dates.notna() & values.notna()
    series = pd.Series(values.loc[valid].to_numpy(), index=dates.loc[valid])
    if series.empty:
        raise ValueError(f"{source_name}: não há valores válidos.")
    return series.sort_index().groupby(level=0).last()


def load_numeric_series(path: Path, date_column: str, value_column: str) -> pd.Series:
    data = pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype=str)
    return numeric_series_from_frame(data, date_column, value_column, path.name)


def last_value_before(
    source: pd.Series, forecast_dates: pd.DatetimeIndex
) -> np.ndarray:
    query_dates = forecast_dates - pd.Timedelta(days=1)
    positions = source.index.searchsorted(query_dates, side="right") - 1
    result = np.full(len(forecast_dates), np.nan, dtype=float)
    available = positions >= 0
    result[available] = source.to_numpy()[positions[available]]
    return result


def make_features(
    prices: pd.Series,
    brent: pd.Series,
    ptax: pd.Series,
) -> pd.DataFrame:
    features = pd.DataFrame(index=prices.index)
    week_number = features.index.isocalendar().week.to_numpy(dtype=float)
    features["tendencia_semanal"] = np.arange(len(prices), dtype=float)
    features["semana_seno"] = np.sin(2 * np.pi * week_number / 52.0)
    features["semana_cosseno"] = np.cos(2 * np.pi * week_number / 52.0)
    for lag in (1, 2, 4):
        features[f"preco_lag_{lag}"] = prices.shift(lag)
    features["media_movel_4_semanas"] = prices.shift(1).rolling(4).mean()
    features["brent_ultimo_disponivel"] = last_value_before(brent, features.index)
    features["ptax_usd_venda_ultimo_disponivel"] = last_value_before(
        ptax, features.index
    )
    return features


def train_model(features: pd.DataFrame, target: pd.Series) -> tuple[xgb.Booster, float]:
    supervised = features.join(target.rename("preco_real")).dropna(
        subset=[*LAG_FEATURES, "preco_real"]
    )
    split_index = int(len(supervised) * TRAIN_FRACTION)
    training = supervised.iloc[:split_index]
    validation = supervised.iloc[split_index:]
    if training.empty or len(validation) < 2:
        raise ValueError("Não há observações suficientes para treino e validação.")

    params = {
        "objective": "reg:squarederror",
        "eval_metric": "rmse",
        "max_depth": 2,
        "eta": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 1.0,
        "lambda": 1.0,
        "seed": 42,
        "nthread": 1,
        "tree_method": "hist",
    }
    validation_model = xgb.train(
        params,
        xgb.DMatrix(
            training.drop(columns="preco_real"),
            label=training["preco_real"],
        ),
        num_boost_round=100,
    )
    validation_predictions = validation_model.predict(
        xgb.DMatrix(validation.drop(columns="preco_real"))
    )
    residual_std = float(
        np.std(validation["preco_real"].to_numpy() - validation_predictions, ddof=1)
    )

    final_model = xgb.train(
        params,
        xgb.DMatrix(
            supervised.drop(columns="preco_real"),
            label=supervised["preco_real"],
        ),
        num_boost_round=100,
    )
    return final_model, residual_std


def calculate_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    errors = predicted - actual
    return {
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(np.square(errors)))),
        "bias": float(np.mean(errors)),
    }


def main() -> None:
    historical = load_weekly_prices(TRAIN_TARGET_PATH, TRAIN_START, TRAIN_END)
    backtest_source = load_weekly_prices(
        BACKTEST_TARGET_PATH,
        pd.Timestamp("2026-01-01"),
        BACKTEST_END,
    )
    expected_dates = pd.date_range(
        BACKTEST_START, BACKTEST_END, freq="W-MON", name="data_semana"
    )
    actual = backtest_source.reindex(expected_dates)
    if actual.isna().any():
        missing = actual.index[actual.isna()].strftime("%Y-%m-%d").tolist()
        raise ValueError(f"Sem preço real para semanas do backtest: {missing}")

    # Skip the partial week from 2025-12-29 present at the start of the test file.
    backtest_history = backtest_source.loc[
        backtest_source.index >= pd.Timestamp("2026-01-05")
    ]
    all_prices = pd.concat([historical, backtest_history]).sort_index()
    full_calendar = pd.date_range(
        historical.index.min(), BACKTEST_END, freq="W-MON"
    )
    all_prices = all_prices.reindex(full_calendar)
    if all_prices.isna().any():
        missing = all_prices.index[all_prices.isna()].strftime("%Y-%m-%d").tolist()
        raise ValueError(f"Há semanas sem histórico de preço para os lags: {missing}")

    brent_data = pd.read_csv(
        BRENT_PATH,
        sep=";",
        encoding="utf-8-sig",
        usecols=[0, 1],
        dtype=str,
    )
    brent_data.columns = ["Data", "Valor"]
    brent_path_series = numeric_series_from_frame(
        brent_data, "Data", "Valor", BRENT_PATH.name
    )
    ptax = load_numeric_series(PTAX_PATH, "Data", "Venda")
    features = make_features(all_prices, brent_path_series, ptax)

    historical_features = features.loc[historical.index]
    model, residual_std = train_model(historical_features, historical)
    backtest_features = features.loc[expected_dates]
    predictions = model.predict(xgb.DMatrix(backtest_features))
    margin = 1.96 * residual_std
    forecast = pd.DataFrame(
        {
            "data_semana": expected_dates.strftime("%Y-%m-%d"),
            "preco_previsto": predictions,
            "intervalo_inferior": predictions - margin,
            "intervalo_superior": predictions + margin,
        }
    )
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    forecast.to_csv(OUTPUT_PATH, index=False, float_format="%.6f")

    actual_values = actual.to_numpy()
    xgb_metrics = calculate_metrics(actual_values, predictions)
    prior_week_prices = all_prices.reindex(expected_dates - pd.Timedelta(days=7))
    if prior_week_prices.isna().any():
        raise ValueError("Não há preços da semana anterior para o baseline ingênuo.")
    naive_metrics = calculate_metrics(actual_values, prior_week_prices.to_numpy())

    feature_names = list(backtest_features.columns)
    print("Previsão XGBoost - GASOLINA em São Paulo/SP")
    print(
        f"Período coberto: {expected_dates.min():%Y-%m-%d} a "
        f"{expected_dates.max():%Y-%m-%d} ({len(expected_dates)} semanas)"
    )
    print("Treino: preços semanais de 2023 a 2025; validação temporal interna.")
    print(f"Features usadas ({len(feature_names)}): {', '.join(feature_names)}")
    print(f"Desvio padrão dos resíduos de validação: R$ {residual_std:.6f}/litro")
    print(
        "XGBoost contra preço real: "
        f"MAE R$ {xgb_metrics['mae']:.6f}, "
        f"RMSE R$ {xgb_metrics['rmse']:.6f}, "
        f"viés R$ {xgb_metrics['bias']:.6f}/litro"
    )
    print(
        "Baseline ingênuo (preço real da semana anterior): "
        f"MAE R$ {naive_metrics['mae']:.6f}, "
        f"RMSE R$ {naive_metrics['rmse']:.6f}, "
        f"viés R$ {naive_metrics['bias']:.6f}/litro"
    )
    winner = "XGBoost" if xgb_metrics["mae"] < naive_metrics["mae"] else "ingênuo"
    print(f"Menor MAE: {winner}")
    print(f"Previsões e intervalos salvos em: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
