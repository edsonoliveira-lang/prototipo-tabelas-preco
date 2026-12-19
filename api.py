"""API do extrator, para ser chamada pelo n8n (ou Make, Power Automate etc.).

Rodar:
    uvicorn api:app --host 0.0.0.0 --port 8000

Endpoints:
    GET  /saude     verificação simples, com versão e modelo de IA em uso
    POST /extrair   recebe o PDF (campo "arquivo") e devolve o resumo em JSON
                    com a planilha em base64 (campo "planilha_base64")

Variáveis de ambiente:
    GEMINI_API_KEY      chave da IA
    GEMINI_MODEL        modelo da IA (padrão em llm.py)
    GEMINI_MODEL_RESERVA  modelo usado uma vez se o principal seguir sobrecarregado
    MODO_MOCK=1         usa a leitura gravada em fixtures/ (demonstração sem IA)
    API_TOKEN           token exigido no cabeçalho "Authorization: Bearer <token>".
                        Obrigatório quando MODO_MOCK != 1: sem ele, a API não
                        inicia, para ninguém gastar a cota da IA.
"""
import base64
import logging
import os
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

RAIZ = Path(__file__).resolve().parent
# Lê o .env local, se existir, sem sobrescrever variáveis já definidas no ambiente.
load_dotenv(RAIZ / ".env")

from extrair import processar  # noqa: E402
from llm import MODELO_PADRAO, MODELO_RESERVA, ErroIA  # noqa: E402

VERSAO = "1.3.0"
MOCK = RAIZ / "fixtures" / "leitura_manual_exemplo.json"
LIMITE_MB = 20

# Uma extração por vez: cada leitura custa tokens, e o plano gratuito tem pouca
# memória. Quem chegar com outra em andamento recebe 429 e tenta de novo.
TRAVA_EXTRACAO = threading.Lock()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("extrator")


def modo_mock() -> bool:
    return os.getenv("MODO_MOCK") == "1"


@asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    # Falha ao iniciar em vez de subir aberta: no Render, o deploy aparece como
    # falho e o log mostra o motivo.
    if not modo_mock() and not os.getenv("API_TOKEN"):
        raise RuntimeError("API_TOKEN não definido. Ele é obrigatório quando MODO_MOCK != 1.")
    log.info("API iniciada: versao=%s modo=%s modelo=%s reserva=%s", VERSAO,
             "mock" if modo_mock() else "ia", MODELO_PADRAO, MODELO_RESERVA)
    yield


app = FastAPI(title="Extrator de tabelas de preço", version=VERSAO, lifespan=ciclo_de_vida)


def conferir_token(authorization: str | None) -> None:
    token = os.getenv("API_TOKEN")
    if not token:
        if modo_mock():
            return  # demonstração sem IA: não há custo a proteger
        # Segunda barreira: a inicialização já recusa subir nesse estado.
        raise HTTPException(status_code=503, detail="API_TOKEN não configurado no servidor")
    if not secrets.compare_digest(authorization or "", f"Bearer {token}"):
        raise HTTPException(status_code=401, detail="Token inválido")


@app.get("/saude")
def saude():
    return {
        "status": "ok",
        "versao": VERSAO,
        "commit": (os.getenv("RENDER_GIT_COMMIT") or "local")[:7],
        "modo": "mock" if modo_mock() else "ia",
        "modelo": "nenhum (leitura gravada)" if modo_mock() else MODELO_PADRAO,
        "modelo_reserva": "nenhum (leitura gravada)" if modo_mock() else MODELO_RESERVA,
        "extracao_em_andamento": TRAVA_EXTRACAO.locked(),
    }


@app.post("/extrair")
async def extrair(arquivo: UploadFile = File(...), authorization: str | None = Header(default=None)):
    conferir_token(authorization)

    conteudo = await arquivo.read()
    if not conteudo.startswith(b"%PDF"):
        raise HTTPException(status_code=415, detail="O arquivo enviado não é um PDF")
    if len(conteudo) > LIMITE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"PDF maior que {LIMITE_MB} MB")

    if not TRAVA_EXTRACAO.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Já existe uma extração em andamento; tente de novo em instantes",
                            headers={"Retry-After": "30"})
    try:
        nome = Path(arquivo.filename or "tabela.pdf").stem
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / f"{nome}.pdf"
            pdf.write_bytes(conteudo)
            xlsx = Path(tmp) / f"{nome}_precos.xlsx"
            try:
                # Fora do laço de eventos: a leitura leva dezenas de segundos e o
                # /saude precisa continuar respondendo ao health check do Render.
                resumo = await run_in_threadpool(
                    processar, str(pdf), str(xlsx), mock=str(MOCK) if modo_mock() else None)
            except ErroIA as erro:
                # Mensagem já pronta para o revisor (por exemplo, Gemini sobrecarregado).
                # Continua 502: é o código que já atravessa o Render até o n8n.
                log.error("falha da IA arquivo=%s motivo=%s", arquivo.filename, erro)
                raise HTTPException(status_code=502, detail=str(erro)) from erro
            except Exception as erro:  # a falha vira resposta clara para o fluxo tratar
                log.exception("falha ao processar %s", arquivo.filename)
                raise HTTPException(status_code=502, detail=f"Falha na extração: {erro}") from erro
            planilha = base64.b64encode(xlsx.read_bytes()).decode()
    finally:
        TRAVA_EXTRACAO.release()

    # Log estruturado: base para monitoramento de volume, revisão e custo.
    log.info("extracao arquivo=%s modelo_usado=%s tentativas=%s releituras=%s "
             "paginas_sem_itens=%s linhas=%s revisar=%s custo_brl=%s segundos=%s",
             arquivo.filename, resumo["modelo_usado"], resumo["tentativas"],
             resumo["releituras"], resumo["paginas_sem_itens"], resumo["linhas"],
             resumo["revisar"], resumo["custo_brl"], resumo["segundos"])

    return {**resumo, "nome_planilha": f"{nome}_precos.xlsx", "planilha_base64": planilha}
