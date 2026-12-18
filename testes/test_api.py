"""Teste da API em modo de demonstração (sem IA)."""
import base64
import io
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"


def cliente(monkeypatch, token=None):
    # Importa antes de ajustar o ambiente: o import carrega o .env local, e o
    # teste não pode depender do que estiver nele.
    import api
    monkeypatch.setenv("MODO_MOCK", "1")
    if token:
        monkeypatch.setenv("API_TOKEN", token)
    else:
        monkeypatch.delenv("API_TOKEN", raising=False)
    return TestClient(api.app)


def test_extrair_pdf(monkeypatch):
    c = cliente(monkeypatch)
    r = c.post("/extrair", files={"arquivo": (PDF.name, PDF.read_bytes(), "application/pdf")})
    assert r.status_code == 200
    j = r.json()
    assert (j["linhas"], j["revisar"]) == (105, 9)
    wb = load_workbook(io.BytesIO(base64.b64decode(j["planilha_base64"])))
    assert wb.sheetnames[:2] == ["Preços", "Revisão"]


def test_recusa_arquivo_que_nao_e_pdf(monkeypatch):
    c = cliente(monkeypatch)
    r = c.post("/extrair", files={"arquivo": ("x.txt", b"ola", "text/plain")})
    assert r.status_code == 415


def test_exige_token_quando_configurado(monkeypatch):
    c = cliente(monkeypatch, token="segredo")
    files = {"arquivo": (PDF.name, PDF.read_bytes(), "application/pdf")}
    assert c.post("/extrair", files=files).status_code == 401
    assert c.post("/extrair", files=files, headers={"Authorization": "Bearer segredo"}).status_code == 200
