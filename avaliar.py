"""Mede a precisão de uma planilha gerada contra um gabarito conferido por humano.

Uso:
    python avaliar.py gabarito/gabarito_conferido.xlsx saida/minha_saida.xlsx

Na operação real, toda planilha aprovada na revisão vira gabarito. Assim dá para
medir a taxa de acerto por fornecedor ao trocar de modelo ou de prompt.
"""
import sys

import pandas as pd

from regras import norm


def carregar(caminho):
    df = pd.read_excel(caminho, sheet_name="Preços")
    df["chave"] = list(zip(df["Código"], df["Variação"].map(norm),
                           pd.to_datetime(df["Vigência início"]).dt.date))
    return df.set_index("chave")


def main(gab_path, out_path):
    gab, out = carregar(gab_path), carregar(out_path)
    comuns = gab.index.intersection(out.index)
    faltando = gab.index.difference(out.index)
    sobrando = out.index.difference(gab.index)

    def igual(a, b):
        return (pd.isna(a) and pd.isna(b)) or (not pd.isna(a) and not pd.isna(b) and abs(a - b) < 0.005)

    errados = [k for k in comuns if not igual(gab.at[k, "Preço (R$)"], out.at[k, "Preço (R$)"])]
    certos = len(comuns) - len(errados)
    erros_pegos = [k for k in errados if out.at[k, "Revisar"] == "SIM"]

    print(f"Linhas no gabarito:            {len(gab)}")
    print(f"Preços corretos:               {certos} ({certos / len(gab):.1%})")
    print(f"Preços errados:                {len(errados)} (destes, {len(erros_pegos)} foram para revisão)")
    print(f"Linhas faltando:               {len(faltando)}")
    print(f"Linhas a mais (não esperadas): {len(sobrando)}")
    print(f"Enviadas para revisão humana:  {(out['Revisar'] == 'SIM').sum()}")
    for k in errados:
        marca = "revisão" if k in erros_pegos else "PASSOU SEM REVISÃO"
        print(f"  ERRO {k[0]} {k[1]}: esperado {gab.at[k, 'Preço (R$)']}, lido {out.at[k, 'Preço (R$)']} [{marca}]")
    for k in faltando:
        print(f"  FALTANDO {k[0]} {k[1]} {k[2]}")
    for k in sobrando:
        print(f"  A MAIS {k[0]} {k[1]} {k[2]}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
