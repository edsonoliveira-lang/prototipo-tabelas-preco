"""Chamada ao modelo de IA (Google Gemini) para transcrever o PDF.

O PDF inteiro é enviado ao modelo, que lê tanto páginas com texto quanto
páginas escaneadas (imagem). A resposta é forçada no formato do schema.py.
Trocar de provedor (Claude, GPT, modelo local) exige mudar só este arquivo.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

from schema import Extracao

# Lê o .env local, se existir. Variáveis já definidas no ambiente (Render, Docker)
# têm prioridade e não são sobrescritas.
load_dotenv(Path(__file__).resolve().parent / ".env")

MODELO_PADRAO = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

# Preço por 1 milhão de tokens em US$ (gemini-3.5-flash-lite: 0,30 de entrada e
# 2,50 de saída, tabela do Google AI Studio em dez/2026). Ajuste por variável de
# ambiente se o modelo ou o preço mudar.
PRECO_ENTRADA_USD = float(os.getenv("PRECO_ENTRADA_USD_1M", "0.30"))
PRECO_SAIDA_USD = float(os.getenv("PRECO_SAIDA_USD_1M", "2.50"))
COTACAO_USD_BRL = float(os.getenv("COTACAO_USD_BRL", "5.50"))


class ErroIA(RuntimeError):
    """Falha de configuração ou de chamada à IA, com mensagem pronta para o usuário."""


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
"""


def calcular_custo(tokens_entrada: int, tokens_saida: int) -> dict:
    usd = tokens_entrada / 1e6 * PRECO_ENTRADA_USD + tokens_saida / 1e6 * PRECO_SAIDA_USD
    return {"custo_usd": round(usd, 5), "custo_brl": round(usd * COTACAO_USD_BRL, 4)}


def extrair_com_ia(caminho_pdf: str, modelo: str = MODELO_PADRAO) -> tuple[Extracao, dict]:
    """Retorna a transcrição e o uso (tokens e custo) da chamada."""
    from google import genai
    from google.genai import errors, types

    if not os.getenv("GEMINI_API_KEY") and not os.getenv("GOOGLE_API_KEY"):
        raise ErroIA("Defina GEMINI_API_KEY no arquivo .env (veja o .env.example).")

    with open(caminho_pdf, "rb") as f:
        pdf_bytes = f.read()

    cliente = genai.Client()
    try:
        resposta = cliente.models.generate_content(
            model=modelo,
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                PROMPT,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=Extracao,
                temperature=0,
            ),
        )
    except errors.ClientError as erro:
        if erro.code == 404:
            raise ErroIA(
                f"O modelo '{modelo}' não está disponível para esta chave da API. "
                "Ajuste GEMINI_MODEL no arquivo .env (por exemplo, gemini-3.5-flash-lite)."
            ) from erro
        raise

    # Validação local do JSON: se o modelo fugir do formato, o erro aparece aqui.
    extracao = Extracao.model_validate_json(resposta.text)

    um = resposta.usage_metadata
    entrada = um.prompt_token_count or 0
    # Tokens de "raciocínio" do modelo são cobrados como saída.
    saida = (um.candidates_token_count or 0) + (getattr(um, "thoughts_token_count", 0) or 0)
    uso = {"modelo": modelo, "tokens_entrada": entrada, "tokens_saida": saida,
           **calcular_custo(entrada, saida)}
    return extracao, uso
