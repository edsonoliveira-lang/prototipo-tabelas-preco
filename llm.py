"""Chamada ao modelo de IA (Google Gemini) para transcrever o PDF.

O PDF inteiro é enviado ao modelo, que lê tanto páginas com texto quanto
páginas escaneadas (imagem). A resposta é forçada no formato do schema.py.
Trocar de provedor (Claude, GPT, modelo local) exige mudar só este arquivo.
"""
import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv

from schema import Extracao

# Lê o .env local, se existir. Variáveis já definidas no ambiente (Render, Docker)
# têm prioridade e não são sobrescritas.
load_dotenv(Path(__file__).resolve().parent / ".env")

MODELO_PADRAO = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# Usado uma única vez quando o modelo principal continua sobrecarregado depois
# das novas tentativas.
MODELO_RESERVA = os.getenv("GEMINI_MODEL_RESERVA", "gemini-3.5-flash")

# Preço por 1 milhão de tokens em US$ (tabela do Google AI Studio em dez/2026):
# gemini-3.5-flash-lite 0,30 de entrada e 2,50 de saída; gemini-3.5-flash 1,50 e
# 9,00. Ajuste por variável de ambiente se o modelo ou o preço mudar.
PRECO_ENTRADA_USD = float(os.getenv("PRECO_ENTRADA_USD_1M", "0.30"))
PRECO_SAIDA_USD = float(os.getenv("PRECO_SAIDA_USD_1M", "2.50"))
PRECO_ENTRADA_RESERVA_USD = float(os.getenv("PRECO_ENTRADA_RESERVA_USD_1M", "1.50"))
PRECO_SAIDA_RESERVA_USD = float(os.getenv("PRECO_SAIDA_RESERVA_USD_1M", "9.00"))
COTACAO_USD_BRL = float(os.getenv("COTACAO_USD_BRL", "5.50"))

# Sobrecarga do Google (503 UNAVAILABLE) e limite de requisições (429) passam
# sozinhos: vale tentar de novo. Erros 400, 401, 403 e 404 não mudam com o tempo.
CODIGOS_TRANSITORIOS = {429, 503}
# Espera antes da 2ª e da 3ª tentativa no modelo principal e antes do reserva.
ESPERAS_S = (2, 5, 10)
TENTATIVAS_PRINCIPAL = 3
dormir = time.sleep  # substituído nos testes, para não esperar de verdade

MENSAGEM_SOBRECARGA = (
    "O serviço de IA do Google está sobrecarregado no momento e não conseguiu ler a "
    "tabela, mesmo após novas tentativas e com o modelo reserva. Reenvie a tabela em "
    "alguns minutos."
)

log = logging.getLogger("extrator")


class ErroIA(RuntimeError):
    """Falha de configuração ou de chamada à IA, com mensagem pronta para o usuário."""


class ErroIASobrecarregada(ErroIA):
    """O Gemini continuou sobrecarregado em todas as tentativas e no modelo reserva."""


PROMPT = """Você é um assistente que transcreve tabelas de preço de fornecedores de móveis.

Leia TODAS as páginas do PDF anexo, inclusive páginas escaneadas, e devolva o JSON
no formato pedido.

Regras:
1. Transcreva os valores EXATAMENTE como impressos. Não corrija, não arredonde,
   não calcule, não aplique erratas nos itens. Se um valor parecer errado,
   transcreva assim mesmo.
2. Uma entrada em "precos" para cada célula ou linha de preço: em tabelas em
   matriz, cada coluna de preço (Grade 1, Grade 2, ..., Couro) vira uma variação.
3. Células com "—", "sob consulta" ou vazias também entram, com o texto impresso.
4. Se um preço aparece riscado ao lado de outro, o riscado vai em
   "preco_riscado_texto" e o outro em "preco_texto". Se houver asterisco com data
   de validade, preencha "valido_ate".
5. Quando o nome do produto aparece só na primeira linha de um grupo, repita-o
   nas linhas seguintes.
6. Seções de "correções", "errata" ou avisos vão em "correcoes", uma entrada por
   aviso, com o texto original.
7. Não invente itens. Se algo estiver ilegível, use preco_texto = "ILEGÍVEL".
8. "configuracao" é só a configuração do item (2 lugares, com braços, assento a
   65 cm). Ela NUNCA repete acabamento, madeira, tecido ou grade: esses vão em
   "variacao" de cada preço. Exemplo: banqueta com assento a 65 cm em Freijó tem
   configuracao "Assento a 65 cm (balcão)" e variacao "Freijó" (e não
   "Assento a 65 cm (balcão) - Freijó"). Itens de lista sem configuração têm
   configuracao null.
"""

# Releitura de uma página escaneada que veio sem itens na leitura completa.
PROMPT_PAGINA = PROMPT + """
ATENÇÃO: este PDF contém UMA ÚNICA página, recortada da página {pagina} da tabela
original. Ela é escaneada (imagem). Transcreva todos os itens e preços dela, com
"pagina" = {pagina}. No cabeçalho, preencha o fornecedor se ele aparecer na página;
senão, use "não informado".
"""


def calcular_custo(tokens_entrada: int, tokens_saida: int, reserva: bool = False) -> dict:
    preco_entrada = PRECO_ENTRADA_RESERVA_USD if reserva else PRECO_ENTRADA_USD
    preco_saida = PRECO_SAIDA_RESERVA_USD if reserva else PRECO_SAIDA_USD
    usd = tokens_entrada / 1e6 * preco_entrada + tokens_saida / 1e6 * preco_saida
    return {"custo_usd": round(usd, 5), "custo_brl": round(usd * COTACAO_USD_BRL, 4)}


def _chamar(cliente, modelo: str, pdf_bytes: bytes, prompt: str):
    from google.genai import types

    return cliente.models.generate_content(
        model=modelo,
        contents=[
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Extracao,
            temperature=0,
        ),
    )


def _erro_definitivo(erro, modelo: str, variavel: str) -> Exception:
    """Converte um erro não transitório da API do Gemini em mensagem clara."""
    if erro.code == 404:
        return ErroIA(
            f"O modelo '{modelo}' não está disponível para esta chave da API. "
            f"Ajuste {variavel} no arquivo .env (por exemplo, gemini-3.5-flash-lite)."
        )
    if erro.code in (401, 403):
        return ErroIA(f"O Gemini recusou a chave da API (erro {erro.code}). Confira GEMINI_API_KEY.")
    return erro


def _gerar_com_novas_tentativas(cliente, pdf_bytes: bytes, prompt: str, modelo: str, reserva: str):
    """Chama o modelo principal até TENTATIVAS_PRINCIPAL vezes e, se ele seguir
    sobrecarregado, o reserva uma vez. Devolve (resposta, modelo_usado, tentativas)."""
    from google.genai import errors

    plano = [(modelo, "GEMINI_MODEL")] * TENTATIVAS_PRINCIPAL
    if reserva and reserva != modelo:
        plano.append((reserva, "GEMINI_MODEL_RESERVA"))

    for tentativa, (modelo_atual, variavel) in enumerate(plano, 1):
        if tentativa > 1:
            dormir(ESPERAS_S[min(tentativa - 2, len(ESPERAS_S) - 1)])
        try:
            resposta = _chamar(cliente, modelo_atual, pdf_bytes, prompt)
        except errors.APIError as erro:
            if erro.code not in CODIGOS_TRANSITORIOS:
                definitivo = _erro_definitivo(erro, modelo_atual, variavel)
                if definitivo is erro:
                    raise
                raise definitivo from erro
            log.warning("gemini indisponivel modelo=%s tentativa=%s/%s codigo=%s",
                        modelo_atual, tentativa, len(plano), erro.code)
            ultimo = erro
            continue
        if tentativa > 1:
            log.info("gemini respondeu modelo=%s tentativa=%s", modelo_atual, tentativa)
        return resposta, modelo_atual, tentativa

    raise ErroIASobrecarregada(MENSAGEM_SOBRECARGA) from ultimo


def _ler(pdf_bytes: bytes, prompt: str, modelo: str, reserva: str) -> tuple[Extracao, dict]:
    from google import genai

    if not os.getenv("GEMINI_API_KEY") and not os.getenv("GOOGLE_API_KEY"):
        raise ErroIA("Defina GEMINI_API_KEY no arquivo .env (veja o .env.example).")

    cliente = genai.Client()
    resposta, modelo_usado, tentativas = _gerar_com_novas_tentativas(
        cliente, pdf_bytes, prompt, modelo, reserva)

    # Validação local do JSON: se o modelo fugir do formato, o erro aparece aqui.
    extracao = Extracao.model_validate_json(resposta.text)

    um = resposta.usage_metadata
    entrada = um.prompt_token_count or 0
    # Tokens de "raciocínio" do modelo são cobrados como saída.
    saida = (um.candidates_token_count or 0) + (getattr(um, "thoughts_token_count", 0) or 0)
    uso = {"modelo": modelo_usado, "modelo_usado": modelo_usado, "tentativas": tentativas,
           "tokens_entrada": entrada, "tokens_saida": saida,
           **calcular_custo(entrada, saida, reserva=modelo_usado != modelo)}
    return extracao, uso


def extrair_com_ia(caminho_pdf: str, modelo: str = MODELO_PADRAO,
                   reserva: str = MODELO_RESERVA) -> tuple[Extracao, dict]:
    """Retorna a transcrição e o uso (modelo, tentativas, tokens e custo) da chamada."""
    return _ler(Path(caminho_pdf).read_bytes(), PROMPT, modelo, reserva)


def recortar_pagina(caminho_pdf: str, pagina: int) -> bytes:
    """Devolve um PDF com só a página pedida (1 = primeira), sem perder a imagem
    original da página escaneada. Usa o pypdfium2, que o pdfplumber já instala."""
    import io

    import pypdfium2 as pdfium

    origem = pdfium.PdfDocument(caminho_pdf)
    novo = pdfium.PdfDocument.new()
    try:
        novo.import_pages(origem, [pagina - 1])
        saida = io.BytesIO()
        novo.save(saida)
        return saida.getvalue()
    finally:
        novo.close()
        origem.close()


def reler_pagina(caminho_pdf: str, pagina: int, modelo: str = MODELO_PADRAO,
                 reserva: str = MODELO_RESERVA) -> tuple[Extracao, dict]:
    """Segunda chamada à IA só com uma página. Os itens voltam com o número da
    página no PDF original, qualquer que seja o número que o modelo informar."""
    extracao, uso = _ler(recortar_pagina(caminho_pdf, pagina),
                         PROMPT_PAGINA.format(pagina=pagina), modelo, reserva)
    for item in extracao.itens:
        item.pagina = pagina
    return extracao, uso
