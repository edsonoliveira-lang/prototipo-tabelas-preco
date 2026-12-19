"""Protótipo: tabela de preços em PDF → planilha (produto, variação, preço).

Uso:
    python extrair.py tabela.pdf                       # IA (Gemini) lê o PDF
    python extrair.py tabela.pdf --mock fixtures/x.json  # usa leitura gravada, sem IA
    python extrair.py tabela.pdf --saida minha.xlsx --salvar-json leitura.json

Fluxo:
    1. pdfplumber lê a camada de texto e descobre quais páginas são escaneadas
    2. a IA transcreve todas as páginas no formato de schema.py
    3. regras.py aplica erratas e promoções e valida os valores
    4. a planilha sai com a aba "Revisão" contendo só o que precisa de olho humano
"""
import argparse
import json
import sys
import time
from pathlib import Path

import pdfplumber
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import regras
from llm import ErroIA
from schema import Extracao

AZUL = PatternFill("solid", fgColor="1F3A5F")
AMARELO = PatternFill("solid", fgColor="FFF2CC")
VERMELHO = PatternFill("solid", fgColor="F8CBAD")
BRANCO_NEGRITO = Font(bold=True, color="FFFFFF")


def ler_camada_texto(caminho_pdf: str):
    texto, origem = {}, {}
    with pdfplumber.open(caminho_pdf) as pdf:
        for i, pg in enumerate(pdf.pages, 1):
            t = pg.extract_text() or ""
            texto[i] = t
            origem[i] = "texto" if len(t.strip()) > 30 else "escaneado"
    return texto, origem


COLUNAS = [
    ("Fornecedor", 22), ("Tabela", 8), ("Código", 10), ("Produto", 26), ("Variação", 34),
    ("Medidas (cm)", 16), ("Preço (R$)", 13), ("Situação", 14), ("Vigência início", 14),
    ("Vigência fim", 13), ("Observação", 50), ("Página", 8), ("Origem", 11),
    ("Alertas", 60), ("Revisar", 9),
]


def linha_para_lista(l: regras.Linha):
    return [
        l.fornecedor, l.tabela, l.codigo, l.produto, l.variacao, l.medidas, l.preco,
        l.situacao, l.vigencia_inicio, l.vigencia_fim, "; ".join(l.observacoes),
        l.pagina, l.origem, "; ".join(f"[{n}] {m}" for n, m in l.alertas),
        "SIM" if l.revisar else "",
    ]


def escrever_aba(ws, linhas):
    for c, (nome, larg) in enumerate(COLUNAS, 1):
        cel = ws.cell(row=1, column=c, value=nome)
        cel.fill, cel.font = AZUL, BRANCO_NEGRITO
        cel.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = larg
    for r, l in enumerate(linhas, 2):
        for c, v in enumerate(linha_para_lista(l), 1):
            cel = ws.cell(row=r, column=c, value=v)
            if c == 7:
                cel.number_format = '#,##0.00'
            if c in (9, 10):
                cel.number_format = "DD/MM/YYYY"
        if l.revisar:
            cor = VERMELHO if any(n == "ALTA" for n, _ in l.alertas) else AMARELO
            for c in range(1, len(COLUNAS) + 1):
                ws.cell(row=r, column=c).fill = cor
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUNAS))}{max(len(linhas) + 1, 2)}"


def exportar(caminho, ext: Extracao, linhas, sem_par, cob, meta):
    wb = Workbook()
    ws = wb.active
    ws.title = "Preços"
    escrever_aba(ws, linhas)

    rev = wb.create_sheet("Revisão")
    escrever_aba(rev, [l for l in linhas if l.revisar])

    res = wb.create_sheet("Resumo")
    cab = ext.cabecalho
    n_rev = sum(l.revisar for l in linhas)
    dados = [
        ("Fornecedor", cab.fornecedor),
        ("Tabela nº", cab.numero_tabela),
        ("Vigência a partir de", cab.vigencia_inicio),
        ("Arquivo", meta["arquivo"]),
        ("Modo de leitura", meta["modo"]),
        ("Modelo usado", meta["uso"].get("modelo_usado", "")),
        ("Tentativas na IA", meta["uso"].get("tentativas", 0)),
        ("Tempo de processamento (s)", round(meta["segundos"], 1)),
        ("Tokens de entrada / saída", f'{meta["uso"].get("tokens_entrada", 0)} / {meta["uso"].get("tokens_saida", 0)}'),
        ("Custo estimado da leitura (US$)", meta["uso"].get("custo_usd", 0)),
        ("Custo estimado da leitura (R$)", meta["uso"].get("custo_brl", 0)),
        ("", ""),
        ("Linhas de preço geradas", len(linhas)),
        ("Linhas para revisão humana", n_rev),
        ("  de prioridade alta", sum(any(n == "ALTA" for n, _ in l.alertas) for l in linhas)),
        ("Linhas aprovadas sem revisão", len(linhas) - n_rev),
        ("Itens sem preço (sob consulta ou indisponível)",
         sum(l.situacao in ("SOB CONSULTA", "INDISPONÍVEL") for l in linhas)),
        ("", ""),
        ("Cobertura: códigos no texto do PDF", cob["codigos_no_texto"]),
        ("Cobertura: códigos faltando na extração", ", ".join(cob["faltando_na_extracao"]) or "nenhum"),
        ("Cobertura: códigos extraídos que não estão no texto", ", ".join(cob["extraidos_sem_estar_no_texto"]) or "nenhum"),
        ("Páginas escaneadas (lidas por visão)", ", ".join(map(str, cob["paginas_escaneadas"])) or "nenhuma"),
        ("Correções sem item correspondente", "; ".join(sem_par) or "nenhuma"),
        ("", ""),
        ("Condições gerais do fornecedor", ""),
    ] + [("", c) for c in cab.condicoes]
    for r, (k, v) in enumerate(dados, 1):
        res.cell(row=r, column=1, value=k).font = Font(bold=True)
        res.cell(row=r, column=2, value=v)
    res.column_dimensions["A"].width = 48
    res.column_dimensions["B"].width = 110

    cor = wb.create_sheet("Correções lidas")
    cab_cor = ["Tipo", "Código", "Variação", "Preço", "Data", "Texto original"]
    for c, nome in enumerate(cab_cor, 1):
        cel = cor.cell(row=1, column=c, value=nome)
        cel.fill, cel.font = AZUL, BRANCO_NEGRITO
    for r, c in enumerate(ext.correcoes, 2):
        for col, v in enumerate([c.tipo, c.codigo, c.variacao, c.preco_texto, c.data, c.texto_original], 1):
            cor.cell(row=r, column=col, value=v)
    for col, larg in zip("ABCDEF", (20, 10, 16, 12, 12, 90)):
        cor.column_dimensions[col].width = larg

    wb.save(caminho)


def processar(caminho_pdf: str, saida: str, mock: str | None = None,
              salvar_json: str | None = None) -> dict:
    """Executa o fluxo completo e devolve um resumo (usado pela CLI e pela API)."""
    t0 = time.time()
    texto, origem = ler_camada_texto(caminho_pdf)

    if mock:
        ext = Extracao.model_validate_json(Path(mock).read_text(encoding="utf-8"))
        uso = {"modelo": "nenhum (leitura gravada)", "modelo_usado": "nenhum (leitura gravada)",
               "tentativas": 0, "tokens_entrada": 0, "tokens_saida": 0,
               "custo_usd": 0.0, "custo_brl": 0.0}
        modo = f"leitura gravada ({Path(mock).name})"
    else:
        from llm import extrair_com_ia
        ext, uso = extrair_com_ia(caminho_pdf)
        modo = f"IA: {uso['modelo_usado']}"

    if salvar_json:
        Path(salvar_json).write_text(ext.model_dump_json(indent=2), encoding="utf-8")

    linhas = regras.montar_linhas(ext, origem)
    sem_par = regras.aplicar_correcoes(ext, linhas)
    regras.validar(linhas, texto)
    cob = regras.cobertura(linhas, texto, origem)

    meta = {"arquivo": Path(caminho_pdf).name, "modo": modo,
            "segundos": time.time() - t0, "uso": uso}
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    exportar(saida, ext, linhas, sem_par, cob, meta)

    n_rev = sum(l.revisar for l in linhas)
    return {
        "fornecedor": ext.cabecalho.fornecedor,
        "tabela": ext.cabecalho.numero_tabela,
        "vigencia_inicio": ext.cabecalho.vigencia_inicio,
        "linhas": len(linhas),
        "revisar": n_rev,
        "revisar_alta": sum(any(n == "ALTA" for n, _ in l.alertas) for l in linhas),
        "aprovadas": len(linhas) - n_rev,
        "codigos_faltando": cob["faltando_na_extracao"],
        "codigos_nao_encontrados_no_pdf": cob["extraidos_sem_estar_no_texto"],
        "correcoes_sem_item": sem_par,
        "segundos": round(meta["segundos"], 1),
        "modo": modo,
        **{k: uso[k] for k in ("modelo_usado", "tentativas", "tokens_entrada", "tokens_saida",
                               "custo_usd", "custo_brl")},
        "itens_revisao": [
            {"codigo": l.codigo, "produto": l.produto, "variacao": l.variacao, "preco": l.preco,
             "alertas": [f"[{n}] {m}" for n, m in l.alertas if n != "INFO"]}
            for l in linhas if l.revisar
        ],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("--saida", default=None, help="Caminho do .xlsx (padrão: <pdf>_precos.xlsx)")
    ap.add_argument("--mock", default=None, help="JSON de uma leitura gravada (não chama a IA)")
    ap.add_argument("--salvar-json", default=None, help="Grava a leitura da IA para auditoria/reuso")
    args = ap.parse_args()

    saida = args.saida or str(Path(args.pdf).with_suffix("")) + "_precos.xlsx"
    try:
        r = processar(args.pdf, saida, args.mock, args.salvar_json)
    except ErroIA as erro:
        sys.exit(f"Erro: {erro}")

    print(f"{r['linhas']} linhas de preço | {r['revisar']} para revisão | {r['aprovadas']} aprovadas automaticamente")
    print(f"Modelo: {r['modelo_usado']} | tentativas: {r['tentativas']}")
    print(f"Tempo: {r['segundos']} s | tokens {r['tokens_entrada']}/{r['tokens_saida']} | custo R$ {r['custo_brl']:.4f}")
    if r["codigos_faltando"]:
        print("ATENÇÃO: códigos faltando:", ", ".join(r["codigos_faltando"]), file=sys.stderr)
    print("Planilha:", saida)


if __name__ == "__main__":
    main()
