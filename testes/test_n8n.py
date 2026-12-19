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
GATILHO = "Nova tabela no e-mail"


def nos_gmail():
    f = carregar(PASTA / "fluxo_producao_gmail.json")
    return f, {n["name"]: n for n in f["nodes"]}


def test_gmail_filtro_do_gatilho():
    # Sem has:attachment nem filename:pdf: e-mail com o marcador e sem PDF
    # também dispara o fluxo, para o revisor ser avisado. Exclui o que já foi
    # processado e os avisos do próprio fluxo (revisor e caixa podem ser a mesma).
    _, nos = nos_gmail()
    q = nos[GATILHO]["parameters"]["filters"]["q"]
    assert q == ('label:tabelas-de-preco is:unread -label:tabelas-processadas '
                 '-subject:REVISAR -subject:"SEM PDF" -subject:FALHA')
    assert "-subject:OK" not in q   # bloquearia e-mail legítimo de fornecedor


def test_gmail_marca_email_original_como_processado_e_lido():
    f, nos = nos_gmail()
    c = f["connections"]
    for fim in ("Enviar para revisão", "Avisar sem PDF", "Avisar falha"):
        destinos = [d["node"] for d in c[fim]["main"][0]]
        assert "Marcar como processado" in destinos, fim
    assert c["Marcar como processado"]["main"][0][0]["node"] == "Marcar como lido"
    id_email = f"={{{{ $('{GATILHO}').item.json.id }}}}"
    processado = nos["Marcar como processado"]["parameters"]
    assert processado["operation"] == "addLabels" and processado["messageId"] == id_email
    lido = nos["Marcar como lido"]["parameters"]
    assert lido["operation"] == "markAsRead" and lido["messageId"] == id_email


def test_gmail_anexo_lido_direto_do_gatilho():
    # O nó Set (Configuração) não repassa o binário em todas as versões; por isso
    # o PDF é lido do gatilho e não da entrada do nó.
    _, nos = nos_gmail()
    codigo = nos["Escolher anexo PDF"]["parameters"]["jsCode"]
    assert f"$('{GATILHO}').itemMatching(i)" in codigo
    assert "includeBinary" not in nos["Configuração"]["parameters"]["options"]


def test_gmail_avisos_diferentes_para_sem_pdf_e_falha_da_api():
    f, nos = nos_gmail()
    assert f["connections"]["Configuração"]["main"][0][0]["node"] == "Escolher anexo PDF"
    sim, nao = f["connections"]["Tem PDF?"]["main"]
    assert sim[0]["node"] == "Extrair preços (API)" and nao[0]["node"] == "Avisar sem PDF"
    assert f["connections"]["Extrair preços (API)"]["main"][1][0]["node"] == "Avisar falha"
    corpo = nos["Extrair preços (API)"]["parameters"]["bodyParameters"]["parameters"][0]
    assert corpo["inputDataFieldName"] == "pdf"

    sem_pdf = nos["Avisar sem PDF"]["parameters"]
    assert sem_pdf["subject"].startswith("=[SEM PDF] Tabela de preços não recebida: ")
    assert "Peça ao fornecedor" in sem_pdf["message"]
    falha = nos["Avisar falha"]["parameters"]
    assert falha["subject"].startswith("=[FALHA] ")
    assert "/saude" in falha["message"] and "fornecedor" not in falha["message"]


def rodar_codigo_n8n(codigo, entrada, gatilho):
    """Executa o JavaScript de um nó Code no Node, simulando $input.all() e
    $('<nó>').itemMatching(i) (que devolve o item do gatilho ligado ao item i)."""
    script = (f"const $input = {{ all: () => {json.dumps(entrada)} }};\n"
              f"const gatilho = {json.dumps(gatilho)};\n"
              f"const $ = (nome) => {{ if (nome !== {json.dumps(GATILHO)}) throw new Error(nome);\n"
              "  return { itemMatching: (i) => gatilho[i] }; };\n"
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
    # A entrada vem do Configuração, sem binário; os anexos estão no gatilho.
    entrada = [{"json": {"api_url": "x"}} for _ in range(3)]
    gatilho = [
        {"json": {"subject": "Tabela 27"},
         "binary": {"attachment_0": assinatura, "attachment_1": tabela, "attachment_2": outro_pdf}},
        {"json": {"subject": "Só assinatura"}, "binary": {"attachment_0": assinatura}},
        {"json": {"subject": "Sem anexo"}},
    ]
    com_pdf, so_imagem, sem_anexo = rodar_codigo_n8n(codigo, entrada, gatilho)
    assert com_pdf["json"]["tem_pdf"] is True and com_pdf["binary"] == {"pdf": tabela}
    assert com_pdf["json"]["api_url"] == "x" and com_pdf["pairedItem"] == 0
    for item, i in ((so_imagem, 1), (sem_anexo, 2)):
        assert item["json"]["tem_pdf"] is False and item["json"]["motivo"] == "e-mail sem PDF"
        assert "binary" not in item and item["pairedItem"] == i


# ------------------------------------------- motivo da falha repassado pelos fluxos
MENSAGEM = ("O serviço de IA do Google está sobrecarregado no momento e não conseguiu ler a "
            "tabela. Reenvie a tabela em alguns minutos.")


def expressao_motivo(texto):
    """Extrai a expressão do motivo (a IIFE que procura o campo "detail" da API)."""
    inicio = texto.index("(() => { const achar")
    fim = texto.index("})()", inicio) + len("})()")
    return texto[inicio:fim]


def avaliar_motivo(expressao, item_json):
    script = f"const $json = {json.dumps(item_json)};\nconsole.log(JSON.stringify({expressao}));"
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_motivo_igual_nos_dois_fluxos_e_sem_fechar_a_expressao_antes_da_hora():
    _, nos = nos_gmail()
    gmail = expressao_motivo(nos["Avisar falha"]["parameters"]["message"])
    webhook = carregar(PASTA / "fluxo_demo_webhook.json")
    erro = next(n for n in webhook["nodes"] if n["name"] == "Responder com erro")
    assert expressao_motivo(erro["parameters"]["responseBody"]) == gmail
    assert "}}" not in gmail   # fecharia o {{ }} do n8n no meio da expressão


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js não instalado")
@pytest.mark.parametrize("item", [
    # formatos em que o n8n entrega o erro do HTTP Request
    {"error": {"message": "502 - " + json.dumps(json.dumps({"detail": MENSAGEM}, ensure_ascii=False),
                                                 ensure_ascii=False)}},
    {"error": {"message": "Bad gateway", "description": json.dumps({"detail": MENSAGEM}, ensure_ascii=False)}},
    {"error": {"message": "502 - {\"detail\":\"" + MENSAGEM + "\"}"}},
    {"error": {"cause": {"body": {"detail": MENSAGEM}}}},
], ids=["mensagem-com-json-escapado", "descricao-json", "mensagem-json", "objeto"])
def test_motivo_extrai_o_detail_da_api(item):
    _, nos = nos_gmail()
    expressao = expressao_motivo(nos["Avisar falha"]["parameters"]["message"])
    assert avaliar_motivo(expressao, item) == MENSAGEM


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js não instalado")
def test_motivo_sem_detail_usa_a_mensagem_do_erro():
    _, nos = nos_gmail()
    expressao = expressao_motivo(nos["Avisar falha"]["parameters"]["message"])
    assert avaliar_motivo(expressao, {"error": {"message": "timeout of 180000ms exceeded"}}) \
        == "timeout of 180000ms exceeded"


def test_paginas_sem_itens_aparecem_no_webhook_e_no_email():
    webhook = carregar(PASTA / "fluxo_demo_webhook.json")
    resposta = next(n for n in webhook["nodes"] if n["name"] == "Responder com a planilha")
    cabecalhos = {e["name"]: e["value"] for e in
                  resposta["parameters"]["options"]["responseHeaders"]["entries"]}
    assert "paginas_sem_itens" in cabecalhos["X-Paginas-Sem-Itens"]
    assert "releituras" in cabecalhos["X-Releituras"]
    _, nos = nos_gmail()
    mensagem = nos["Enviar para revisão"]["parameters"]["message"]
    assert "Páginas escaneadas sem itens extraídos" in mensagem and "paginas_sem_itens" in mensagem
