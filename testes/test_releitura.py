"""Página escaneada pulada pela IA: alerta e releitura automática (sem rede)."""
import io
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import extrair  # noqa: E402
import llm  # noqa: E402
import regras  # noqa: E402
from schema import Extracao  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"
LEITURA = (RAIZ / "fixtures" / "leitura_manual_exemplo.json").read_text(encoding="utf-8")
ORIGEM = {1: "texto", 2: "texto", 3: "texto", 4: "texto", 5: "escaneado"}


def leitura_completa() -> Extracao:
    return Extracao.model_validate_json(LEITURA)


def leitura_sem_pagina_5() -> Extracao:
    """O que o gemini-3.5-flash-lite devolveu no webhook: 98 linhas, sem JUC-01 e CAL-01."""
    ext = leitura_completa()
    ext.itens = [i for i in ext.itens if i.pagina != 5]
    return ext


def so_pagina_5() -> Extracao:
    ext = leitura_completa()
    ext.itens = [i.model_copy(update={"pagina": 1}) for i in ext.itens if i.pagina == 5]
    ext.correcoes = []
    return ext


def uso(tokens_saida):
    return {"modelo": "falso", "modelo_usado": "falso", "tentativas": 1,
            "tokens_entrada": 1000, "tokens_saida": tokens_saida,
            "custo_usd": 0.01, "custo_brl": 0.055}


def preparar(monkeypatch, releitura):
    """Leitura principal sem a página 5; a releitura devolve o que o teste pedir."""
    chamadas = []

    def reler(caminho, pagina):
        chamadas.append(pagina)
        if isinstance(releitura, Exception):
            raise releitura
        ext = releitura()
        for item in ext.itens:   # como llm.reler_pagina faz
            item.pagina = pagina
        return ext, uso(500)

    monkeypatch.setattr(llm, "extrair_com_ia", lambda caminho: (leitura_sem_pagina_5(), uso(6000)))
    monkeypatch.setattr(llm, "reler_pagina", reler)
    return chamadas


def processar(tmp_path):
    saida = tmp_path / "saida.xlsx"
    return extrair.processar(str(PDF), str(saida)), saida


def resumo_da_planilha(caminho):
    from openpyxl import load_workbook
    wb = load_workbook(caminho)
    return {linha[0]: linha[1] for linha in wb["Resumo"].iter_rows(values_only=True)}


# ---------------------------------------------------------------- regra
def test_regra_aponta_pagina_escaneada_sem_itens():
    assert regras.paginas_escaneadas_sem_itens(leitura_sem_pagina_5(), ORIGEM) == [5]
    assert regras.paginas_escaneadas_sem_itens(leitura_completa(), ORIGEM) == []
    # página de texto sem itens (a capa, por exemplo) não é alerta desta regra
    assert regras.paginas_escaneadas_sem_itens(leitura_completa(), {**ORIGEM, 1: "texto"}) == []


# ---------------------------------------------------------------- releitura
def test_releitura_recupera_os_itens_e_o_total_volta_a_105(monkeypatch, tmp_path):
    chamadas = preparar(monkeypatch, so_pagina_5)
    r, saida = processar(tmp_path)
    assert chamadas == [5]
    assert r["linhas"] == 105 and r["revisar"] == 9 and r["revisar_alta"] == 1
    assert r["paginas_sem_itens"] == [] and r["alertas_gerais"] == []
    assert r["releituras"] == 1 and r["paginas_relidas"] == [5]
    assert (r["tokens_entrada"], r["tokens_saida"]) == (2000, 6500)   # soma das duas chamadas
    assert r["custo_brl"] == pytest.approx(0.11)
    resumo = resumo_da_planilha(saida)
    assert resumo["Páginas escaneadas sem itens extraídos"] == "nenhuma"
    assert resumo["Releituras de página pela IA"] == "página 5"


@pytest.mark.parametrize("releitura", [
    lambda: Extracao.model_validate({"cabecalho": {"fornecedor": "x"}, "itens": []}),
    llm.ErroIASobrecarregada(llm.MENSAGEM_SOBRECARGA),
], ids=["releitura-vazia", "releitura-falhou"])
def test_sem_itens_apos_releitura_mantem_alerta_alta(monkeypatch, tmp_path, releitura):
    chamadas = preparar(monkeypatch, releitura)
    r, saida = processar(tmp_path)
    assert chamadas == [5]
    assert r["linhas"] == 98
    assert r["paginas_sem_itens"] == [5] and r["releituras"] == 1
    assert r["alertas_gerais"] == ["[ALTA] página 5 escaneada sem itens extraídos"]
    # a página conta como pendência alta mesmo sem linha de preço associada
    linhas_alta = r["revisar_alta"] - 1
    assert linhas_alta >= 0 and r["revisar"] >= 1 and r["revisar"] == r["linhas"] - r["aprovadas"] + 1
    resumo = resumo_da_planilha(saida)
    assert resumo["Páginas escaneadas sem itens extraídos"] == "ALTA: página 5 escaneada sem itens extraídos"


def test_leitura_completa_nao_rele(monkeypatch, tmp_path):
    chamadas = preparar(monkeypatch, so_pagina_5)
    monkeypatch.setattr(llm, "extrair_com_ia", lambda caminho: (leitura_completa(), uso(6000)))
    r, _ = processar(tmp_path)
    assert chamadas == [] and r["releituras"] == 0 and r["linhas"] == 105


# ---------------------------------------------------------------- llm.reler_pagina
def test_reler_pagina_envia_so_a_pagina_e_corrige_o_numero(monkeypatch):
    import pypdfium2 as pdfium
    from google import genai

    enviados = []

    class Resposta:
        text = so_pagina_5().model_dump_json()   # o modelo numera a página como 1

        class usage_metadata:
            prompt_token_count = 300
            candidates_token_count = 900
            thoughts_token_count = 0

    class ClienteFalso:
        class models:
            @staticmethod
            def generate_content(model, contents, **_):
                enviados.append(contents)
                return Resposta()

    monkeypatch.setenv("GEMINI_API_KEY", "chave-falsa")
    monkeypatch.setattr(genai, "Client", lambda: ClienteFalso())
    ext, u = llm.reler_pagina(str(PDF), 5, modelo="principal", reserva="reserva")

    parte_pdf, prompt = enviados[0]
    recorte = pdfium.PdfDocument(io.BytesIO(parte_pdf.inline_data.data))
    assert len(recorte) == 1
    recorte.close()
    assert "recortada da página 5" in prompt and '"pagina" = 5' in prompt
    assert {i.codigo for i in ext.itens} == {"JUC-01", "CAL-01"}
    assert {i.pagina for i in ext.itens} == {5}
    assert u["tentativas"] == 1 and u["modelo_usado"] == "principal"
