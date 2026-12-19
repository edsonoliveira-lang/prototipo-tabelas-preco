"""Texto corrompido pela IA ("FreijÃ³", "Redondo Ã‱ 50"): detectado, nunca reparado."""
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import avaliar  # noqa: E402
import extrair  # noqa: E402
import regras  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"
FIX = RAIZ / "fixtures" / "leitura_manual_exemplo.json"
GABARITO = RAIZ / "gabarito" / "gabarito_conferido.xlsx"
ALERTA = "[ALTA] " + regras.ALERTA_CORROMPIDO


# Formatos vistos nas execuções 1 e 3 de 19/12
@pytest.mark.parametrize("texto", ["FreijÃ³", "Redondo Ã\x98 50", "Redondo Ã‱ 50", "180 Ã┐ 95 Ã┐ 80",
                                   "Ã═ 45 Ã‱ 55 cm", "Â\xa0nota"])
def test_detecta_texto_corrompido(texto):
    assert regras.texto_corrompido(texto)


@pytest.mark.parametrize("texto", ["Freijó", "Redondo Ø 50", "180 × 95 × 80", "Assento a 65 cm (balcão)",
                                   "SÃO PAULO", "CONDIÇÕES DE PAGAMENTO", "ÂNGULO", "", None])
def test_texto_correto_nao_e_marcado(texto):
    assert not regras.texto_corrompido(texto)


def leitura_corrompida():
    dados = json.loads(FIX.read_text(encoding="utf-8"))
    for item in dados["itens"]:
        if item["codigo"] == "BAS-180":
            item["precos"][0]["variacao"] = "FreijÃ³"           # nome
        if item["codigo"] == "SEI-01":
            item["medidas"] = "50 Ã‱ 50 Ã‱ 42"                   # medidas
    dados["cabecalho"]["condicoes"][0] += " (largura Ã┐ profundidade)"
    return dados


def test_linhas_e_condicoes_corrompidas_vao_para_revisao_sem_reparo(tmp_path):
    leitura = tmp_path / "leitura.json"
    leitura.write_text(json.dumps(leitura_corrompida(), ensure_ascii=False), encoding="utf-8")
    saida = tmp_path / "saida.xlsx"
    r = extrair.processar(str(PDF), str(saida), mock=str(leitura))

    marcadas = {(i["codigo"], i["variacao"]) for i in r["itens_revisao"] if ALERTA in i["alertas"]}
    assert ("BAS-180", "FreijÃ³") in marcadas                      # texto mantido como veio
    assert {cod for cod, _ in marcadas} == {"BAS-180", "SEI-01"}
    assert sum(cod == "SEI-01" for cod, _ in marcadas) == 5        # as 5 grades do SEI-01
    assert r["alertas_gerais"] == [f"{ALERTA} (condição geral 1)"]
    assert r["revisar_alta"] >= 1 + 6 + 1                          # linhas + alerta geral

    c = avaliar.comparar(GABARITO, saida)
    assert (c["linhas_texto_corrompido"], c["nomes_corrompidos"], c["medidas_corrompidas"]) == (6, 1, 5)
    assert len(c["divergencias_de_nome"]) == 1 and not c["errados"]


def test_leitura_correta_sem_texto_corrompido(tmp_path):
    saida = tmp_path / "saida.xlsx"
    r = extrair.processar(str(PDF), str(saida), mock=str(FIX))
    assert r["alertas_gerais"] == [] and r["revisar"] == 9
    c = avaliar.comparar(GABARITO, saida)
    assert c["linhas_texto_corrompido"] == 0
