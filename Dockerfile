FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app

# Usuário sem privilégios para rodar a API
RUN useradd --create-home --uid 10001 app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Só o necessário para a API. Os arquivos ficam com dono root (somente leitura
# para o usuário app); a API grava apenas em diretórios temporários.
COPY api.py extrair.py llm.py regras.py schema.py ./
COPY fixtures/ fixtures/

USER app
EXPOSE 8000

# O Render define $PORT; localmente o padrão é 8000.
CMD ["sh", "-c", "exec uvicorn api:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
