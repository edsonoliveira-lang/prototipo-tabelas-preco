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
