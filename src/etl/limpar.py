import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]

print("A ler o ficheiro de 100MB... aguarde uns segundos.")
# Ajuste o nome do ficheiro se for diferente
df = pd.read_csv(
    PROJECT_ROOT / 'Dados_Brutos_Oil_Gas' / 'Processados' / 'etanol_gasolina_2023_2025_limpo.csv',
    sep=';',
    decimal=',',
    encoding='utf-8-sig',
)

# Limpar espaços para garantir que o filtro funciona
df['Produto'] = df['Produto'].astype(str).str.strip().str.upper()
df['Municipio'] = df['Municipio'].astype(str).str.strip().str.upper()
df['Estado - Sigla'] = df['Estado - Sigla'].astype(str).str.strip().str.upper()

# Filtrar apenas o que precisamos
df_filtro = df[(df['Produto'] == 'GASOLINA') & 
               (df['Municipio'] == 'SAO PAULO') & 
               (df['Estado - Sigla'] == 'SP')]

# Guardar o ficheiro pequeno
df_filtro.to_csv(
    PROJECT_ROOT / 'gasolina_sp_2023_2025_reduzido.csv',
    sep=';',
    decimal=',',
    index=False,
    encoding='utf-8-sig',
)

print(f"Pronto! O ficheiro reduzido tem {len(df_filtro)} linhas e já pode ser anexado.")