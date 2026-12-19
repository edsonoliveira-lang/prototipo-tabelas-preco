"""Mensagens de erro da chamada à IA (sem acessar a rede)."""
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import llm  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"


def test_modelo_indisponivel_vira_mensagem_clara(monkeypatch):
    from google import genai
    from google.genai import errors

    class ClienteFalso:
        class models:
            @staticmethod
            def generate_content(**_):
                raise errors.ClientError(404, {"error": {
                    "code": 404, "status": "NOT_FOUND",
                    "message": "models/modelo-antigo is not found"}})

    monkeypatch.setenv("GEMINI_API_KEY", "chave-falsa")
    monkeypatch.setattr(genai, "Client", lambda: ClienteFalso())
    with pytest.raises(llm.ErroIA, match="GEMINI_MODEL"):
        llm.extrair_com_ia(str(PDF), modelo="modelo-antigo")


def test_sem_chave_vira_mensagem_clara(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(llm.ErroIA, match="GEMINI_API_KEY"):
        llm.extrair_com_ia(str(PDF))


# --------------------------------------------- sobrecarga do Gemini e modelo reserva
LEITURA = (RAIZ / "fixtures" / "leitura_manual_exemplo.json").read_text(encoding="utf-8")


def erro_gemini(codigo):
    from google.genai import errors
    status = {401: "UNAUTHENTICATED", 429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}[codigo]
    classe = errors.ServerError if codigo >= 500 else errors.ClientError
    return classe(codigo, {"error": {"code": codigo, "status": status,
                                     "message": "This model is currently experiencing high demand"}})


class RespostaFalsa:
    text = LEITURA

    class usage_metadata:
        prompt_token_count = 1_000_000
        candidates_token_count = 1_000_000
        thoughts_token_count = 0


def preparar(monkeypatch, roteiro):
    """Cliente falso que responde, chamada a chamada, conforme o roteiro: um código
    de erro levanta o erro do Gemini; "ok" devolve a leitura gravada."""
    from google import genai

    chamadas, esperas = [], []

    class ClienteFalso:
        class models:
            @staticmethod
            def generate_content(model, **_):
                chamadas.append(model)
                passo = roteiro[len(chamadas) - 1]
                if passo != "ok":
                    raise erro_gemini(passo)
                return RespostaFalsa()

    monkeypatch.setenv("GEMINI_API_KEY", "chave-falsa")
    monkeypatch.setattr(genai, "Client", lambda: ClienteFalso())
    monkeypatch.setattr(llm, "dormir", esperas.append)   # sem espera real
    return chamadas, esperas


def extrair(**kw):
    return llm.extrair_com_ia(str(PDF), modelo="principal", reserva="reserva", **kw)


def test_503_seguido_de_sucesso_repete_no_modelo_principal(monkeypatch):
    chamadas, esperas = preparar(monkeypatch, [503, "ok"])
    ext, uso = extrair()
    assert chamadas == ["principal", "principal"] and esperas == [2]
    assert uso["modelo_usado"] == "principal" and uso["tentativas"] == 2
    # 1M de tokens de entrada e 1M de saída no preço do modelo principal
    assert uso["custo_usd"] == round(llm.PRECO_ENTRADA_USD + llm.PRECO_SAIDA_USD, 5)
    assert ext.cabecalho.fornecedor


def test_429_tambem_e_repetido(monkeypatch):
    chamadas, _ = preparar(monkeypatch, [429, "ok"])
    _, uso = extrair()
    assert chamadas == ["principal", "principal"] and uso["tentativas"] == 2


def test_503_nas_tres_tentativas_usa_o_reserva_com_o_preco_dele(monkeypatch):
    chamadas, esperas = preparar(monkeypatch, [503, 503, 503, "ok"])
    _, uso = extrair()
    assert chamadas == ["principal"] * 3 + ["reserva"] and esperas == [2, 5, 10]
    assert uso["modelo_usado"] == "reserva" and uso["tentativas"] == 4
    assert uso["custo_usd"] == round(llm.PRECO_ENTRADA_RESERVA_USD + llm.PRECO_SAIDA_RESERVA_USD, 5)
    assert (llm.PRECO_ENTRADA_RESERVA_USD, llm.PRECO_SAIDA_RESERVA_USD) == (1.50, 9.00)


def test_503_em_tudo_vira_mensagem_de_sobrecarga(monkeypatch):
    chamadas, _ = preparar(monkeypatch, [503, 503, 503, 503])
    with pytest.raises(llm.ErroIASobrecarregada, match="sobrecarregado") as erro:
        extrair()
    assert "Reenvie a tabela em alguns minutos" in str(erro.value)
    assert chamadas == ["principal"] * 3 + ["reserva"]   # reserva chamado uma única vez


def test_401_nao_repete(monkeypatch):
    chamadas, esperas = preparar(monkeypatch, [401])
    with pytest.raises(llm.ErroIA, match="GEMINI_API_KEY"):
        extrair()
    assert chamadas == ["principal"] and esperas == []


def test_sem_reserva_distinto_nao_repete_o_principal_uma_quarta_vez(monkeypatch):
    chamadas, _ = preparar(monkeypatch, [503, 503, 503])
    with pytest.raises(llm.ErroIASobrecarregada):
        llm.extrair_com_ia(str(PDF), modelo="principal", reserva="principal")
    assert chamadas == ["principal"] * 3
