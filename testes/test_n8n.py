"""Conferências dos fluxos n8n versionados (estrutura e ausência de segredos)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PASTA = Path(__file__).resolve().parents[1] / "n8n"
FLUXOS = sorted(PASTA.glob("*.json"))
URL_RENDER = "https://extrator-tabelas-preco.onrender.com"


def carregar(caminho):
    return json.loads(caminho.read_text(encoding="utf-8"))


@pytest.mark.parametrize("caminho", FLUXOS, ids=lambda p: p.name)
def test_conexoes_apontam_para_nos_existentes(caminho):
    f = carregar(caminho)
    nomes = [n["name"] for n in f["nodes"]]
    assert len(nomes) == len(set(nomes)), "nomes de nós repetidos"
    for origem, saidas in f["connections"].items():
        assert origem in nomes
        for ramo in saidas["main"]:
            for destino in ramo:
                assert destino["node"] in nomes


@pytest.mark.parametrize("caminho", FLUXOS, ids=lambda p: p.name)
def test_sem_segredos_no_json(caminho):
    texto = caminho.read_text(encoding="utf-8")
    assert not re.search(r"Bearer\s+[A-Za-z0-9_\-]{16,}", texto)
    assert not re.search(r"AIza[0-9A-Za-z_\-]{20,}", texto)
    for n in carregar(caminho)["nodes"]:
        # credenciais são escolhidas na importação, não versionadas
        assert "credentials" not in n, n["name"]
        cabecalhos = n["parameters"].get("headerParameters", {}).get("parameters", [])
        assert not [c for c in cabecalhos if c["name"].lower() in ("authorization", "apikey")], n["name"]


@pytest.mark.parametrize("nome", ["fluxo_producao_gmail.json", "fluxo_demo_webhook.json"])
def test_chamada_a_api_publicada(nome):
    f = carregar(PASTA / nome)
    texto = json.dumps(f, ensure_ascii=False)
    assert URL_RENDER in texto and "localhost" not in texto
    api = next(n for n in f["nodes"] if n["name"] == "Extrair preços (API)")
    p = api["parameters"]
    assert (p["authentication"], p["genericAuthType"]) == ("genericCredentialType", "httpHeaderAuth")
    assert p["options"]["timeout"] >= 180000
    assert api["retryOnFail"] and api["onError"] == "continueErrorOutput"
    assert len(f["connections"]["Extrair preços (API)"]["main"]) == 2   # sucesso e erro


def test_webhook_protegido_e_responde_com_planilha():
    f = carregar(PASTA / "fluxo_demo_webhook.json")
    nos = {n["name"]: n for n in f["nodes"]}
    gancho = nos["Receber PDF"]["parameters"]
    assert gancho["authentication"] == "headerAuth"
    assert gancho["responseMode"] == "responseNode"
    resposta = nos["Responder com a planilha"]["parameters"]
    assert resposta["respondWith"] == "binary" and resposta["inputFieldName"] == "planilha"


def test_erro_do_webhook_nao_usa_502():
    # A Cloudflare do n8n Cloud substitui respostas 502 pela página de erro dela,
    # e o motivo da falha se perde.
    f = carregar(PASTA / "fluxo_demo_webhook.json")
    erro = next(n for n in f["nodes"] if n["name"] == "Responder com erro")
    assert erro["parameters"]["options"]["responseCode"] == 424


# ---------------------------------------------------------------- fluxo do Gmail
def nos_gmail():
    f = carregar(PASTA / "fluxo_producao_gmail.json")
    return f, {n["name"]: n for n in f["nodes"]}


def test_gmail_configuracao_repassa_o_anexo():
    # Sem includeBinary o nó Set descarta o binário do gatilho e a API não
    # recebe o PDF ("expects ... binary file 'attachment_0', but none was found").
    _, nos = nos_gmail()
    assert nos["Configuração"]["parameters"]["options"]["includeBinary"] is True


def test_gmail_desvia_email_sem_pdf_para_aviso_de_falha():
    f, nos = nos_gmail()
    assert f["connections"]["Configuração"]["main"][0][0]["node"] == "Escolher anexo PDF"
    sim, nao = f["connections"]["Tem PDF?"]["main"]
    assert sim[0]["node"] == "Extrair preços (API)" and nao[0]["node"] == "Avisar falha"
    corpo = nos["Extrair preços (API)"]["parameters"]["bodyParameters"]["parameters"][0]
    assert corpo["inputDataFieldName"] == "pdf"
    assert "$json.motivo" in nos["Avisar falha"]["parameters"]["message"]


def rodar_codigo_n8n(codigo, itens):
    """Executa o JavaScript de um nó Code no Node, simulando $input.all()."""
    script = (f"const $input = {{ all: () => {json.dumps(itens)} }};\n"
              f"const saida = (() => {{\n{codigo}\n}})();\n"
              "console.log(JSON.stringify(saida));")
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js não instalado")
def test_gmail_escolhe_o_primeiro_anexo_pdf():
    _, nos = nos_gmail()
    codigo = nos["Escolher anexo PDF"]["parameters"]["jsCode"]
    assinatura = {"fileName": "logo.png", "mimeType": "image/png"}
    tabela = {"fileName": "Tabela_27.PDF", "mimeType": "application/pdf"}
    outro_pdf = {"fileName": "catalogo.pdf", "mimeType": "application/pdf"}
    itens = [
        {"json": {"api_url": "x"}, "binary": {"attachment_0": assinatura, "attachment_1": tabela,
                                              "attachment_2": outro_pdf}},
        {"json": {"api_url": "x"}, "binary": {"attachment_0": assinatura}},
        {"json": {"api_url": "x"}},
    ]
    com_pdf, so_imagem, sem_anexo = rodar_codigo_n8n(codigo, itens)
    assert com_pdf["json"]["tem_pdf"] is True and com_pdf["binary"] == {"pdf": tabela}
    assert com_pdf["pairedItem"] == 0
    for item, i in ((so_imagem, 1), (sem_anexo, 2)):
        assert item["json"]["tem_pdf"] is False and item["json"]["motivo"] == "e-mail sem PDF"
        assert "binary" not in item and item["pairedItem"] == i
