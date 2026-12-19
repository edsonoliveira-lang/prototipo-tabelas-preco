"""Testes da API (sem IA: modo de demonstração ou recusas antes da chamada)."""
import base64
import io
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"


def cliente(monkeypatch, token=None, mock=True):
    # Importa antes de ajustar o ambiente: o import carrega o .env local, e o
    # teste não pode depender do que estiver nele.
    import api
    monkeypatch.setenv("MODO_MOCK", "1" if mock else "0")
    if token:
        monkeypatch.setenv("API_TOKEN", token)
    else:
        monkeypatch.delenv("API_TOKEN", raising=False)
    return TestClient(api.app)


def enviar(c, headers=None):
    files = {"arquivo": (PDF.name, PDF.read_bytes(), "application/pdf")}
    return c.post("/extrair", files=files, headers=headers or {})


def test_extrair_pdf(monkeypatch):
    r = enviar(cliente(monkeypatch))
    assert r.status_code == 200
    j = r.json()
    assert (j["linhas"], j["revisar"]) == (105, 9)
    assert j["modelo_usado"] == "nenhum (leitura gravada)" and j["tentativas"] == 0
    assert j["paginas_sem_itens"] == [] and j["releituras"] == 0
    wb = load_workbook(io.BytesIO(base64.b64decode(j["planilha_base64"])))
    assert wb.sheetnames[:2] == ["Preços", "Revisão"]
    resumo = {linha[0]: linha[1] for linha in wb["Resumo"].iter_rows(values_only=True)}
    assert resumo["Modelo usado"] == "nenhum (leitura gravada)"
    assert resumo["Tentativas na IA"] == 0


def test_gemini_sobrecarregado_devolve_mensagem_clara(monkeypatch):
    import api
    import llm

    def falha(*_a, **_k):
        raise llm.ErroIASobrecarregada(llm.MENSAGEM_SOBRECARGA)

    monkeypatch.setattr(api, "processar", falha)
    r = enviar(cliente(monkeypatch, token="segredo", mock=False), {"Authorization": "Bearer segredo"})
    assert r.status_code == 502
    assert r.json()["detail"] == llm.MENSAGEM_SOBRECARGA
    assert "sobrecarregado" in r.json()["detail"]


def test_recusa_arquivo_que_nao_e_pdf(monkeypatch):
    c = cliente(monkeypatch)
    r = c.post("/extrair", files={"arquivo": ("x.txt", b"ola", "text/plain")})
    assert r.status_code == 415


def test_exige_token_quando_configurado(monkeypatch):
    c = cliente(monkeypatch, token="segredo")
    assert enviar(c).status_code == 401
    assert enviar(c, {"Authorization": "Bearer errado"}).status_code == 401
    assert enviar(c, {"Authorization": "Bearer segredo"}).status_code == 200


def test_modo_ia_sem_token_configurado_recusa(monkeypatch):
    # Sem API_TOKEN no servidor, o modo IA não pode ficar aberto ao público.
    assert enviar(cliente(monkeypatch, mock=False)).status_code == 503


def test_modo_ia_exige_token(monkeypatch):
    assert enviar(cliente(monkeypatch, token="segredo", mock=False)).status_code == 401


def test_uma_extracao_por_vez(monkeypatch):
    import api
    c = cliente(monkeypatch)
    assert api.TRAVA_EXTRACAO.acquire(blocking=False)   # simula extração em andamento
    try:
        r = enviar(c)
        assert r.status_code == 429 and r.headers["Retry-After"] == "30"
        assert c.get("/saude").json()["extracao_em_andamento"] is True
    finally:
        api.TRAVA_EXTRACAO.release()
    assert enviar(c).status_code == 200                  # liberada após a anterior


def test_saude_informa_versao_e_modelo(monkeypatch):
    import api
    j = cliente(monkeypatch, mock=False).get("/saude").json()
    assert j["status"] == "ok" and j["versao"] == api.VERSAO
    assert j["modo"] == "ia" and j["modelo"] == api.MODELO_PADRAO
    assert j["modelo_reserva"] == api.MODELO_RESERVA


# "with TestClient(...)" executa a inicialização da API (lifespan).
def test_modo_ia_sem_token_nao_inicia(monkeypatch):
    c = cliente(monkeypatch, mock=False)
    with pytest.raises(RuntimeError, match="API_TOKEN"):
        with c:
            pass


def test_modo_ia_com_token_inicia(monkeypatch):
    with cliente(monkeypatch, token="segredo", mock=False) as c:
        assert c.get("/saude").status_code == 200


def test_modo_mock_sem_token_inicia(monkeypatch):
    with cliente(monkeypatch) as c:
        assert c.get("/saude").json()["modo"] == "mock"
