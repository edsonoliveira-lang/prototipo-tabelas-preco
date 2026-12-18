"""Conferências dos fluxos n8n versionados (estrutura e ausência de segredos)."""
import json
import re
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
