"""Mede a precisão de uma planilha gerada contra um gabarito conferido por humano.

Uso:
    python avaliar.py gabarito/gabarito_conferido.xlsx saida/minha_saida.xlsx

Na operação real, toda planilha aprovada na revisão vira gabarito. Assim dá para
medir a taxa de acerto por fornecedor ao trocar de modelo ou de prompt.

Uma linha do gabarito que não aparece na saída, quando existe na saída uma linha
"a mais" com o mesmo código, a mesma vigência e o mesmo preço, é mostrada como
DIVERGÊNCIA DE NOME (o preço foi lido certo, só o nome da variação mudou), e não
como linha faltando.

Também conta as linhas com texto corrompido pela IA (Ã ou Â seguido de caractere
fora do ASCII, como "FreijÃ³"), separando nomes (produto e variação) e medidas.
"""
import sys

import pandas as pd

from regras import norm, texto_corrompido

# Colunas de texto vindas da leitura (Alertas fica de fora: é texto das regras).
COLUNAS_NOME = ("Produto", "Variação")
COLUNAS_TEXTO = ("Fornecedor", "Produto", "Variação", "Medidas (cm)", "Observação")


def carregar(caminho):
    df = pd.read_excel(caminho, sheet_name="Preços")
    df["chave"] = list(zip(df["Código"], df["Variação"].map(norm),
                           pd.to_datetime(df["Vigência início"]).dt.date))
    return df.set_index("chave")


def igual(a, b):
    return (pd.isna(a) and pd.isna(b)) or (not pd.isna(a) and not pd.isna(b) and abs(a - b) < 0.005)


def comparar(gab_path, out_path) -> dict:
    gab, out = carregar(gab_path), carregar(out_path)
    comuns = gab.index.intersection(out.index)
    faltando = list(gab.index.difference(out.index))
    sobrando = list(out.index.difference(gab.index))

    errados = [k for k in comuns if not igual(gab.at[k, "Preço (R$)"], out.at[k, "Preço (R$)"])]
    erros_pegos = [k for k in errados if out.at[k, "Revisar"] == "SIM"]

    # Pares faltando / a mais do mesmo item: mesmo código, vigência e preço.
    divergencias = []
    for k in list(faltando):
        par = next((s for s in sobrando if s[0] == k[0] and s[2] == k[2]
                    and igual(gab.at[k, "Preço (R$)"], out.at[s, "Preço (R$)"])), None)
        if par is not None:
            divergencias.append((k, par))
            faltando.remove(k)
            sobrando.remove(par)

    def corrompidas(colunas):
        presentes = [c for c in colunas if c in out.columns]
        return int(out[presentes].map(lambda v: texto_corrompido(v) if isinstance(v, str) else False)
                   .any(axis=1).sum())

    return {
        "gab": gab, "out": out, "linhas_gabarito": len(gab),
        "linhas_texto_corrompido": corrompidas(COLUNAS_TEXTO),
        "nomes_corrompidos": corrompidas(COLUNAS_NOME),
        "medidas_corrompidas": corrompidas(("Medidas (cm)",)),
        "certos": len(comuns) - len(errados), "errados": errados, "erros_pegos": erros_pegos,
        "faltando": faltando, "sobrando": sobrando, "divergencias_de_nome": divergencias,
        "revisao": int((out["Revisar"] == "SIM").sum()),
    }


def main(gab_path, out_path):
    r = comparar(gab_path, out_path)
    gab, out, total = r["gab"], r["out"], r["linhas_gabarito"]

    print(f"Linhas no gabarito:            {total}")
    print(f"Preços corretos:               {r['certos']} ({r['certos'] / total:.1%})")
    print(f"Preços errados:                {len(r['errados'])} (destes, {len(r['erros_pegos'])} foram para revisão)")
    print(f"Divergências de nome:          {len(r['divergencias_de_nome'])} (preço certo, nome da variação diferente)")
    print(f"Linhas faltando:               {len(r['faltando'])}")
    print(f"Linhas a mais (não esperadas): {len(r['sobrando'])}")
    print(f"Enviadas para revisão humana:  {r['revisao']}")
    print(f"Linhas com texto corrompido:   {r['linhas_texto_corrompido']} "
          f"(nomes: {r['nomes_corrompidos']}, medidas: {r['medidas_corrompidas']})")
    for k in r["errados"]:
        marca = "revisão" if k in r["erros_pegos"] else "PASSOU SEM REVISÃO"
        print(f"  ERRO {k[0]} {k[1]}: esperado {gab.at[k, 'Preço (R$)']}, lido {out.at[k, 'Preço (R$)']} [{marca}]")
    for k, s in r["divergencias_de_nome"]:
        print(f"  DIVERGÊNCIA DE NOME {k[0]} {k[2]}: esperado '{gab.at[k, 'Variação']}', "
              f"lido '{out.at[s, 'Variação']}'")
    for k in r["faltando"]:
        print(f"  FALTANDO {k[0]} {k[1]} {k[2]}")
    for k in r["sobrando"]:
        print(f"  A MAIS {k[0]} {k[1]} {k[2]}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
