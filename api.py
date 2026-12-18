"""API do extrator, para ser chamada pelo n8n (ou Make, Power Automate etc.).

Rodar:
    uvicorn api:app --host 0.0.0.0 --port 8000

Endpoints:
    GET  /saude     verificação simples
    POST /extrair   recebe o PDF (campo "arquivo") e devolve o resumo em JSON
                    com a planilha em base64 (campo "planilha_base64")

Variáveis de ambiente:
    GEMINI_API_KEY      chave da IA
    MODO_MOCK=1         usa a leitura gravada em fixtures/ (demonstração sem IA)
    API_TOKEN           se definido, exige o cabeçalho "Authorization: Bearer <token>"
"""
import base64
import logging
import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, UploadFile

RAIZ = Path(__file__).resolve().parent
# Lê o .env local, se existir, sem sobrescrever variáveis já definidas no ambiente.
load_dotenv(RAIZ / ".env")

from extrair import processar  # noqa: E402
MOCK = RAIZ / "fixtures" / "leitura_manual_exemplo.json"
LIMITE_MB = 20

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("extrator")

app = FastAPI(title="Extrator de tabelas de preço", version="1.0")


@app.get("/saude")
def saude():
    return {"status": "ok", "modo": "mock" if os.getenv("MODO_MOCK") == "1" else "ia"}


@app.post("/extrair")
async def extrair(arquivo: UploadFile = File(...), authorization: str | None = Header(default=None)):
    token = os.getenv("API_TOKEN")
    if token and authorization != f"Bearer {token}":
        raise HTTPException(status_code=401, detail="Token inválido")

    conteudo = await arquivo.read()
    if not conteudo.startswith(b"%PDF"):
        raise HTTPException(status_code=415, detail="O arquivo enviado não é um PDF")
    if len(conteudo) > LIMITE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"PDF maior que {LIMITE_MB} MB")

    nome = Path(arquivo.filename or "tabela.pdf").stem
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / f"{nome}.pdf"
        pdf.write_bytes(conteudo)
        xlsx = Path(tmp) / f"{nome}_precos.xlsx"
        try:
            resumo = processar(str(pdf), str(xlsx),
                               mock=str(MOCK) if os.getenv("MODO_MOCK") == "1" else None)
        except Exception as erro:  # a falha vira resposta clara para o fluxo tratar
            log.exception("falha ao processar %s", arquivo.filename)
            raise HTTPException(status_code=502, detail=f"Falha na extração: {erro}") from erro
        planilha = base64.b64encode(xlsx.read_bytes()).decode()

    # Log estruturado: base para monitoramento de volume, revisão e custo.
    log.info("extracao arquivo=%s linhas=%s revisar=%s custo_brl=%s segundos=%s",
             arquivo.filename, resumo["linhas"], resumo["revisar"], resumo["custo_brl"], resumo["segundos"])

    return {**resumo, "nome_planilha": f"{nome}_precos.xlsx", "planilha_base64": planilha}
