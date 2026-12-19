"""Regras determinísticas: transformam a transcrição da IA em linhas de preço,
aplicam erratas e promoções e marcam o que precisa de conferência humana.

Nada aqui usa IA. Cada decisão fica registrada nas colunas Observação e Alertas.
"""
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from schema import Extracao

ORDEM_GRADES = ["grade 1", "grade 2", "grade 3", "grade 4", "couro"]
RE_CODIGO = re.compile(r"\b[A-Z]{3}-\d{2,3}\b")
RE_VALOR = re.compile(r"^(?:R\$\s*)?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?$")


@dataclass
class Linha:
    fornecedor: str
    tabela: str
    codigo: str
    produto: str
    variacao: str
    medidas: Optional[str]
    preco: Optional[float]
    preco_impresso: str
    situacao: str  # ATIVO | PROMOCAO | SOB CONSULTA | INDISPONÍVEL | ILEGÍVEL
    vigencia_inicio: Optional[date]
    vigencia_fim: Optional[date] = None
    pagina: int = 0
    origem: str = "texto"  # texto | escaneado
    observacoes: list[str] = field(default_factory=list)
    alertas: list[tuple[str, str]] = field(default_factory=list)  # (nível, mensagem)

    def alertar(self, nivel: str, msg: str):
        if (nivel, msg) not in self.alertas:
            self.alertas.append((nivel, msg))

    @property
    def revisar(self) -> bool:
        return any(n in ("ALTA", "MÉDIA") for n, _ in self.alertas)


# ---------------------------------------------------------------- utilitários
def norm(txt: Optional[str]) -> str:
    txt = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", txt.lower()).strip()


def para_data(txt: Optional[str]) -> Optional[date]:
    if not txt:
        return None
    try:
        return datetime.strptime(txt.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def ler_preco(texto: str):
    """Retorna (valor, situação, alerta_formato)."""
    t = (texto or "").strip()
    nt = norm(t)
    if "consulta" in nt:
        return None, "SOB CONSULTA", None
    if nt in ("", "-", "—", "–", "n/d", "nd") or t in ("—", "–"):
        return None, "INDISPONÍVEL", None
    m = RE_VALOR.match(t.replace(" ", "") if t.startswith("R$") else t)
    if not m:
        return None, "ILEGÍVEL", None
    inteiro = int(m.group(1).replace(".", ""))
    centavos = m.group(2)
    valor = inteiro + (int(centavos) / 100 if centavos else 0)
    alerta = None if centavos else "valor impresso sem centavos"
    return valor, "ATIVO", alerta


def brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# Separadores com que o modelo às vezes cola a variação no fim da configuração.
SEPARADORES_VARIACAO = (" · ", " - ", " – ", " — ", ",", ";", "/", ":")


def limpar_configuracao(configuracao: Optional[str], variacao: str) -> str:
    """Tira da configuração a variação repetida pelo modelo.

    O modelo às vezes devolve configuracao = "Freijó" ou "Assento a 65 cm (balcão)
    - Freijó" com variacao = "Freijó", o que geraria "Freijó · Freijó". A saída do
    modelo varia entre chamadas, então a regra corrige sem depender do prompt.
    """
    config = (configuracao or "").strip()
    alvo = norm(variacao)
    if not config or not alvo:
        return config
    if norm(config) == alvo:
        return ""
    for sep in SEPARADORES_VARIACAO:
        if sep.strip() and sep in config:
            inicio, fim = config.rsplit(sep, 1)
            if norm(fim) == alvo:
                return inicio.strip()
    return config


def compor_variacao(configuracao: Optional[str], variacao: str) -> str:
    configuracao = limpar_configuracao(configuracao, variacao)
    partes = [p for p in (configuracao, variacao) if p and norm(p) not in ("unica", "única")]
    return " · ".join(partes)


def casa_variacao(alvo: Optional[str], linha: Linha) -> bool:
    if not alvo:
        return True
    a = norm(alvo)
    ultima = norm(linha.variacao.split(" · ")[-1])
    return a == norm(linha.variacao) or a == ultima or ultima.startswith(a)


# ---------------------------------------------------------------- montagem
def montar_linhas(ext: Extracao, origem_por_pagina: dict[int, str]) -> list[Linha]:
    cab = ext.cabecalho
    inicio = para_data(cab.vigencia_inicio)
    tabela = cab.numero_tabela or ""
    linhas: list[Linha] = []

    for item in ext.itens:
        for p in item.precos:
            valor, situacao, alerta_fmt = ler_preco(p.preco_texto)
            base = dict(
                fornecedor=cab.fornecedor, tabela=tabela, codigo=item.codigo.strip(),
                produto=item.produto.strip(),
                variacao=compor_variacao(item.configuracao, p.variacao),
                medidas=item.medidas, pagina=item.pagina,
                origem=origem_por_pagina.get(item.pagina, "texto"),
            )
            fim_promo = para_data(p.valido_ate)

            if p.preco_riscado_texto and fim_promo:
                # Promoção: preço promocional até a data, depois volta o riscado.
                promo = Linha(**base, preco=valor, preco_impresso=p.preco_texto,
                              situacao="PROMOCAO", vigencia_inicio=inicio, vigencia_fim=fim_promo)
                promo.observacoes.append(f"Promoção até {fim_promo:%d/%m/%Y}; preço cheio impresso riscado: {p.preco_riscado_texto}")
                v2, s2, _ = ler_preco(p.preco_riscado_texto)
                cheio = Linha(**base, preco=v2, preco_impresso=p.preco_riscado_texto,
                              situacao=s2, vigencia_inicio=fim_promo + timedelta(days=1))
                cheio.observacoes.append("Preço cheio após o fim da promoção")
                linhas += [promo, cheio]
                continue

            ln = Linha(**base, preco=valor, preco_impresso=p.preco_texto,
                       situacao=situacao, vigencia_inicio=inicio, vigencia_fim=fim_promo)
            if p.preco_riscado_texto:
                ln.alertar("MÉDIA", f"preço riscado ({p.preco_riscado_texto}) sem data de validade")
            if alerta_fmt:
                ln.alertar("INFO", alerta_fmt)
            if p.nota:
                ln.observacoes.append(p.nota)
            linhas.append(ln)
    return linhas


def aplicar_correcoes(ext: Extracao, linhas: list[Linha]) -> list[str]:
    """Aplica erratas. Retorna avisos que não casaram com nenhum item."""
    sem_par = []
    for c in ext.correcoes:
        alvos = [l for l in linhas if l.codigo == c.codigo.strip() and casa_variacao(c.variacao, l)]
        data_c = para_data(c.data)
        if not alvos:
            sem_par.append(f"{c.tipo} {c.codigo} {c.variacao or ''}: nenhum item correspondente ({c.texto_original})")
            continue

        tipo = c.tipo
        if tipo == "CORRECAO_PRECO" and data_c:
            # Errata vale desde o início da tabela; com data, é preço que muda a
            # partir dela. O modelo às vezes classifica "depois de 31/01, volta a
            # valer 1.650" como errata, o que apagava o preço promocional.
            tipo = "PRECO_A_PARTIR_DE"

        if tipo == "CORRECAO_PRECO":
            novo, _, _ = ler_preco(c.preco_texto or "")
            for l in alvos:
                if l.situacao == "PROMOCAO":
                    # Correção nunca sobrescreve preço promocional: a linha fica
                    # como impressa e a pessoa decide.
                    l.alertar("ALTA", f"correção do fornecedor tentou substituir o preço promocional; "
                                      f"linha mantida, conferir com o PDF: {c.texto_original}")
                    continue
                if novo is None:
                    l.alertar("ALTA", f"errata ilegível: {c.texto_original}")
                    continue
                l.observacoes.append(f"Errata aplicada: impresso {l.preco_impresso} → {c.preco_texto}")
                l.alertar("MÉDIA", "valor substituído pela errata da tabela; confirmar")
                l.preco, l.situacao = novo, "ATIVO"

        elif tipo == "DESCONTINUACAO":
            for l in alvos:
                l.vigencia_fim = min(filter(None, [l.vigencia_fim, data_c]), default=None)
                l.observacoes.append(f"Sai de linha em {c.data}")

        elif tipo == "PRECO_A_PARTIR_DE":
            novo, _, _ = ler_preco(c.preco_texto or "")
            seguinte = data_c + timedelta(days=1) if data_c else None
            ja_existe = [l for l in alvos if l.vigencia_inicio == seguinte and l.preco == novo]
            if ja_existe:
                for l in ja_existe:
                    l.observacoes.append("Confirmado pela seção de correções")
            else:
                for l in alvos:
                    l.alertar("ALTA", f"aviso de preço a partir de {c.data} não confere com a tabela: {c.texto_original}")
        else:
            for l in alvos:
                l.alertar("MÉDIA", f"aviso do fornecedor: {c.texto_original}")
    return sem_par


# ---------------------------------------------------------------- validações
def validar(linhas: list[Linha], texto_por_pagina: dict[int, str]) -> None:
    # 1. Situação e valores básicos
    for l in linhas:
        if l.situacao == "ILEGÍVEL":
            l.alertar("ALTA", f"preço não reconhecido: '{l.preco_impresso}'")
        if l.preco is not None and l.preco <= 0:
            l.alertar("ALTA", "preço menor ou igual a zero")
        if l.origem == "escaneado":
            l.alertar("MÉDIA", "lido de página escaneada; conferir com o PDF")

    # 2. O valor impresso existe no texto da página? (protege contra invenção da IA)
    for l in linhas:
        txt = texto_por_pagina.get(l.pagina, "")
        if l.origem == "texto" and l.situacao in ("ATIVO", "PROMOCAO") and txt:
            if l.preco_impresso.replace("R$", "").strip() not in txt:
                l.alertar("ALTA", "valor não encontrado no texto da página (possível erro de leitura)")

    # 3. Coerência dentro do produto: preço muito fora da mediana do mesmo código
    #    e ordem das grades de tecido (Grade 1 ≤ Grade 2 ≤ ... ≤ Couro).
    por_codigo: dict[str, list[Linha]] = {}
    for l in linhas:
        if l.preco is not None and l.situacao != "PROMOCAO":
            por_codigo.setdefault(l.codigo, []).append(l)
    for cod, grupo in por_codigo.items():
        if len(grupo) >= 3:
            med = statistics.median(g.preco for g in grupo)
            for g in grupo:
                if g.preco < 0.5 * med or g.preco > 2.0 * med:
                    g.alertar("ALTA", f"valor fora do padrão do produto (mediana {brl(med)}); possível erro de digitação do fornecedor")
        grades = {}
        for g in grupo:
            ultima = norm(g.variacao.split(" · ")[-1])
            if ultima in ORDEM_GRADES:
                grades[ORDEM_GRADES.index(ultima)] = g
        ordem = [grades[i] for i in sorted(grades)]
        for ant, atual in zip(ordem, ordem[1:]):
            if atual.preco < ant.preco:
                atual.alertar("ALTA", f"mais barato que {ant.variacao.split(' · ')[-1]} ({brl(ant.preco)}); ordem das grades invertida")

    # 4. Duplicidade
    vistos = {}
    for l in linhas:
        chave = (l.codigo, norm(l.variacao), l.vigencia_inicio)
        if chave in vistos:
            l.alertar("ALTA", "linha duplicada (mesmo código, variação e vigência)")
        vistos[chave] = l


def cobertura(linhas: list[Linha], texto_por_pagina: dict[int, str], origem_por_pagina: dict[int, str]) -> dict:
    """Compara os códigos lidos pela IA com os códigos achados no texto do PDF."""
    no_texto = set()
    for pg, txt in texto_por_pagina.items():
        if origem_por_pagina.get(pg) == "texto":
            no_texto |= set(RE_CODIGO.findall(txt))
    lidos_texto = {l.codigo for l in linhas if l.origem == "texto"}
    return {
        "codigos_no_texto": len(no_texto),
        "faltando_na_extracao": sorted(no_texto - lidos_texto),
        "extraidos_sem_estar_no_texto": sorted(lidos_texto - no_texto),
        "paginas_escaneadas": sorted(p for p, o in origem_por_pagina.items() if o == "escaneado"),
    }


def paginas_escaneadas_sem_itens(ext: Extracao, origem_por_pagina: dict[int, str]) -> list[int]:
    """Páginas escaneadas (sem camada de texto) que não geraram nenhum item.

    A cobertura acima só confere códigos achados no texto do PDF, então uma página
    escaneada pulada pela IA passaria sem aviso. Cada página devolvida aqui vira
    alerta ALTA, mesmo sem linha de preço associada.
    """
    com_itens = {item.pagina for item in ext.itens}
    return sorted(p for p, o in origem_por_pagina.items() if o == "escaneado" and p not in com_itens)


def alerta_pagina_sem_itens(pagina: int) -> str:
    return f"página {pagina} escaneada sem itens extraídos"


def alerta_pagina_recuperada(pagina: int) -> str:
    return f"página {pagina} pulada na primeira leitura e recuperada pela releitura"


def alerta_pagina_nao_conferida(pagina: int) -> str:
    return f"página {pagina} escaneada sem segunda leitura (a releitura falhou); conferir com o PDF"


ALERTA_DIVERGENCIA = "item lido em só uma das leituras da página escaneada; conferir com o PDF"


def marcar_divergencias(linhas: list[Linha], divergentes: set[tuple[int, str]]) -> None:
    """Alerta ALTA nas linhas de códigos que só uma das duas leituras da página
    escaneada trouxe, quando as duas trouxeram itens (página pulada inteira e
    recuperada tem alerta próprio, MÉDIA)."""
    for l in linhas:
        if (l.pagina, l.codigo) in divergentes:
            l.alertar("ALTA", ALERTA_DIVERGENCIA)


# ---------------------------------------------------------------- texto corrompido
# Em 2 de 5 execuções de 19/12, o modelo devolveu texto UTF-8 lido como Latin-1
# ("FreijÃ³", "Redondo Ã‱ 50", "180 Ã┐ 95"). Não há reparo automático confiável (o
# segundo caractere vem trocado), então a linha vai para revisão. Ã ou Â seguido de
# caractere fora do ASCII não ocorre em português; "SÃO PAULO" (Ã seguido de letra
# ASCII) não é marcado.
RE_CORROMPIDO = re.compile(r"[ÃÂ][^\x00-\x7F]")
ALERTA_CORROMPIDO = "texto com caracteres corrompidos pela IA; conferir com o PDF"


def texto_corrompido(texto: Optional[str]) -> bool:
    return bool(texto and RE_CORROMPIDO.search(texto))


def marcar_texto_corrompido(linhas: list[Linha], ext: Extracao) -> list[str]:
    """Alerta ALTA nas linhas com produto, variação, medidas ou observação
    corrompidos. Devolve alertas gerais para os textos sem linha (fornecedor,
    condições gerais, correções)."""
    for l in linhas:
        campos = [l.produto, l.variacao, l.medidas, *l.observacoes]
        if any(texto_corrompido(t) for t in campos):
            l.alertar("ALTA", ALERTA_CORROMPIDO)

    gerais = []
    cab = ext.cabecalho
    if any(texto_corrompido(t) for t in (cab.fornecedor, cab.numero_tabela)):
        gerais.append(f"{ALERTA_CORROMPIDO} (cabeçalho)")
    for n, cond in enumerate(cab.condicoes, 1):
        if texto_corrompido(cond):
            gerais.append(f"{ALERTA_CORROMPIDO} (condição geral {n})")
    for c in ext.correcoes:
        if any(texto_corrompido(t) for t in (c.texto_original, c.variacao)):
            gerais.append(f"{ALERTA_CORROMPIDO} (correção {c.codigo})")
    return gerais
