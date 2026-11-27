#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Treinamento do Modelo Otimizado (XGBoost) para previsão de variação de preços.

Este script resolve os problemas do baseline inicial:
1. Utiliza Dólar (PTAX) e Petróleo (Brent) como features externas.
2. Treina o modelo prevendo a VARIAÇÃO do preço, em vez do preço absoluto (evita estagnação).
3. Inclui uma feature para a quebra estrutural de março/2026.
4. Utiliza validação cruzada temporal (TimeSeriesSplit) e Walk-Forward para comparação justa.

Uso:
    python src/modelos/modelo_otimizado.py
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.model_selection import TimeSeriesSplit

# -------------------------------------------------------------------
# Configurações Iniciais
# -------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed" / "grafo"
EXTERNAL_DIR = DATA_DIR / "external"

def load_data(produto="GASOLINA", municipio="SAO PAULO", estado="SP", brent_mensal=False):
    """Carrega os dados semanais, PTAX e Brent e faz o merge."""
    
    # 1. Carregar preços semanais
    preco_path = PROCESSED_DIR / "preco_municipio_semana.parquet"
    if not preco_path.exists():
        preco_path = PROCESSED_DIR / "preco_municipio_semana.csv"
        
    try:
        df_precos = pd.read_parquet(preco_path) if preco_path.suffix == '.parquet' else pd.read_csv(preco_path)
    except Exception as e:
        raise RuntimeError(f"Erro ao carregar {preco_path}: {e}")
        
    df_alvo = df_precos[
        (df_precos['produto'] == produto) & 
        (df_precos['municipio'] == municipio) & 
        (df_precos['estado'] == estado)
    ].copy()
    
    if df_alvo.empty:
        raise ValueError(f"Sem dados para {produto} em {municipio}/{estado}.")
        
    df_alvo['semana'] = pd.to_datetime(df_alvo['semana'])
    df_alvo = df_alvo.sort_values('semana').reset_index(drop=True)
    
    # 2. Carregar PTAX
    ptax_path = EXTERNAL_DIR / "ptax_api.csv"
    if not ptax_path.exists():
        ptax_path = EXTERNAL_DIR / "cotacao_dolar_ptax_limpa.csv" # fallback
        
    try:
        df_ptax = pd.read_csv(ptax_path)
        df_ptax['data'] = pd.to_datetime(df_ptax.iloc[:, 0]) # data
        df_ptax['ptax_venda'] = df_ptax.iloc[:, 1]
        df_ptax['semana'] = df_ptax['data'].dt.to_period("W-SAT").dt.start_time
        ptax_semana = df_ptax.groupby('semana', as_index=False)['ptax_venda'].mean()
    except Exception as e:
        print(f"Aviso: Não foi possível carregar PTAX ({e}). Usando série sem Dólar.")
        ptax_semana = pd.DataFrame({'semana': df_alvo['semana'], 'ptax_venda': 5.0}) # mock fallback
        
    # 3. Carregar Brent
    if brent_mensal:
        brent_path = EXTERNAL_DIR / "ice_petroleo_limpo.csv"
        try:
            d_brent = pd.read_csv(brent_path, sep=";", decimal=",", parse_dates=["Data"])
            d_brent["mes"] = (d_brent["Data"] - pd.Timedelta(days=3)).dt.to_period("M")
            brent_semana = d_brent[["mes", "Último"]].rename(columns={"Último": "brent_usd"})
        except Exception as e:
            print(f"Aviso: Falha ao carregar Brent mensal ({e}).")
            brent_semana = pd.DataFrame()
    else:
        brent_path = EXTERNAL_DIR / "brent_api.csv"
        try:
            df_brent = pd.read_csv(brent_path)
            df_brent['data'] = pd.to_datetime(df_brent.iloc[:, 0])
            df_brent['brent_usd'] = df_brent.iloc[:, 1]
            df_brent['semana'] = df_brent['data'].dt.to_period("W-SAT").dt.start_time
            brent_semana = df_brent.groupby('semana', as_index=False)['brent_usd'].mean()
        except Exception as e:
            print(f"Aviso: Não foi possível carregar Brent Diário ({e}).")
            brent_semana = pd.DataFrame({'semana': df_alvo['semana'], 'brent_usd': 80.0}) # mock fallback

    # 4. Merge
    df_merged = df_alvo.merge(ptax_semana, on='semana', how='left')
    
    if brent_mensal and not brent_semana.empty:
         df_merged["mes"] = (df_merged["semana"] + pd.Timedelta(days=3)).dt.to_period("M")
         df_merged = df_merged.merge(brent_semana, on="mes", how="left").drop(columns=["mes"])
    else:
         df_merged = df_merged.merge(brent_semana, on='semana', how='left')
         
    # Interpolar valores ausentes nas pontas das APIs
    df_merged['ptax_venda'] = df_merged['ptax_venda'].ffill().bfill()
    if 'brent_usd' in df_merged.columns:
        df_merged['brent_usd'] = df_merged['brent_usd'].ffill().bfill()
        # Petroleo em Reais
        df_merged['brent_brl'] = df_merged['brent_usd'] * df_merged['ptax_venda']
    
    return df_merged

def create_features(df):
    """Cria features de lag, diff e dummy de quebra estrutural."""
    df = df.copy()
    
    # 1. Alvo Estacionário: Variação de preço em relação à semana anterior (diff)
    df['preco_absoluto'] = df['media']
    df['diff_alvo'] = df['preco_absoluto'].diff()
    
    # 2. Lags do Alvo e do Alvo em diff
    for lag in [1, 2, 3, 4]:
        df[f'preco_lag_{lag}'] = df['preco_absoluto'].shift(lag)
        df[f'diff_lag_{lag}'] = df['diff_alvo'].shift(lag)
        
    # 3. Lags das Variaveis Externas
    for lag in [1, 2]:
        df[f'ptax_lag_{lag}'] = df['ptax_venda'].shift(lag)
        if 'brent_usd' in df.columns:
            df[f'brent_brl_lag_{lag}'] = df['brent_brl'].shift(lag)
            
    # 4. Médias Móveis
    df['mm4_preco'] = df['preco_lag_1'].rolling(4).mean()
    
    # 5. Dummy Quebra Estrutural (Março 2026)
    # Março começa na semana do dia 2026-03-02
    data_quebra = pd.Timestamp('2026-03-01')
    df['pos_quebra_2026'] = (df['semana'] >= data_quebra).astype(int)
    
    # Remove NaNs gerados pelos Lags
    df_clean = df.dropna().copy()
    return df_clean

def walk_forward_validation(df):
    """Validação Time Series Split (Walk-Forward)."""
    # Separar Features e Alvo
    cols_drop = ['semana', 'estado', 'municipio', 'produto', 'media', 'n', 'preco_absoluto', 'diff_alvo', 'ptax_venda', 'brent_usd', 'brent_brl']
    # Mantém apenas as colunas que existem no df para não dar erro
    cols_drop = [c for c in cols_drop if c in df.columns] 
    
    X = df.drop(columns=cols_drop)
    y = df['diff_alvo']  # O modelo preverá a diferença, não o valor absoluto
    y_absoluto = df['preco_absoluto']
    
    tscv = TimeSeriesSplit(n_splits=5)
    
    erros_xgboost_mae = []
    erros_naive_mae = []
    
    print("\n--- Avaliação Walk-Forward (TimeSeriesSplit) ---")
    
    for fold, (train_index, test_index) in enumerate(tscv.split(X)):
        X_train, X_test = X.iloc[train_index], X.iloc[test_index]
        y_train_diff, y_test_diff = y.iloc[train_index], y.iloc[test_index]
        
        # XGBoost Treino
        model = xgb.XGBRegressor(
            objective='reg:squarederror', 
            n_estimators=100, 
            learning_rate=0.05,
            max_depth=3,
            subsample=0.8,
            random_state=42
        )
        model.fit(X_train, y_train_diff)
        
        # Previsão da diferença
        preds_diff = model.predict(X_test)
        
        # Reconstruir Preço Absoluto: Preço(t-1) + Diff_Previsto
        # Para cada passo do test, pegamos o preço absoluto do passo anterior real
        precos_lag1_real = df['preco_lag_1'].iloc[test_index].values
        preds_absolutas = precos_lag1_real + preds_diff
        
        # Real Absoluto
        real_absoluto = y_absoluto.iloc[test_index].values
        
        # Naive Baseline (Previsão = Preço da semana passada, ou seja, Diff previsto = 0)
        preds_naive = precos_lag1_real
        
        # Métricas
        mae_xgb = np.mean(np.abs(real_absoluto - preds_absolutas))
        mae_naive = np.mean(np.abs(real_absoluto - preds_naive))
        
        erros_xgboost_mae.append(mae_xgb)
        erros_naive_mae.append(mae_naive)
        
        print(f"Fold {fold+1} | Teste Semanas: {len(test_index):2d} | MAE Naive: R$ {mae_naive:.4f} | MAE XGBoost: R$ {mae_xgb:.4f}")
        
    print(f"\nMédia MAE Naive:   R$ {np.mean(erros_naive_mae):.4f}")
    print(f"Média MAE XGBoost: R$ {np.mean(erros_xgboost_mae):.4f}")
    
    if np.mean(erros_xgboost_mae) < np.mean(erros_naive_mae):
        print("=> SUCESSO: O XGBoost superou o baseline Naive!")
    else:
        print("=> ATENÇÃO: O modelo Naive (repetir preço anterior) ainda é melhor. Mais tunagem necessária (ex: incluir dados 2023-2025).")

def main():
    parser = argparse.ArgumentParser(description="Treina modelo otimizado.")
    parser.add_argument("--produto", default="GASOLINA", help="Produto alvo.")
    parser.add_argument("--mensal", action="store_true", help="Usa Brent mensal em vez de diário (API).")
    args = parser.parse_args()
    
    print(f"Carregando dados para {args.produto}...")
    try:
        df = load_data(produto=args.produto, brent_mensal=args.mensal)
    except Exception as e:
        print(f"Erro fatal: {e}")
        return
        
    print("Criando features de lag, diff e quebra estrutural...")
    df_features = create_features(df)
    
    print(f"Total de semanas prontas para treino: {len(df_features)}")
    
    walk_forward_validation(df_features)

if __name__ == "__main__":
    main()