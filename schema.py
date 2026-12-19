"""Formato que a IA deve devolver ao ler a tabela de preços.

A IA apenas TRANSCREVE o que está impresso. Ela não aplica errata, não calcula
nada e não corrige valores. Essas decisões ficam nas regras (regras.py), que são
determinísticas e auditáveis, e na revisão humana.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Preco(BaseModel):
    variacao: str = Field(
        description="Variação de preço como aparece na coluna ou linha: "
        "'Grade 1', 'Couro', 'Freijó', 'Nogueira, tecido Grade 2' etc."
    )
    preco_texto: str = Field(
        description="Valor exatamente como impresso, sem 'R$': '9.870,00', "
        "'2.350', 'sob consulta', '—'. Se houver preço riscado, aqui vai o preço "
        "vigente (não riscado)."
    )
    preco_riscado_texto: Optional[str] = Field(
        default=None, description="Preço riscado (antigo), se houver. Senão null."
    )
    valido_ate: Optional[str] = Field(
        default=None,
        description="Data limite (dd/mm/aaaa) se o preço for promocional ou "
        "tiver prazo indicado por asterisco ou nota. Senão null.",
    )
    nota: Optional[str] = Field(
        default=None, description="Nota de rodapé ou asterisco ligado a este preço."
    )


class Item(BaseModel):
    pagina: int = Field(description="Número da página do PDF (1 = primeira).")
    codigo: str = Field(description="Código do fornecedor, ex.: 'JAT-02', 'BAS-180'.")
    produto: str = Field(
        description="Nome do produto. Se o nome aparece só na primeira linha de "
        "um grupo, repita-o nas linhas seguintes (ex.: JAT-02 é 'Sofá Jatobá')."
    )
    configuracao: Optional[str] = Field(
        default=None,
        description="Só a configuração do item, se houver: '2 lugares', 'Com braços', "
        "'Módulo de canto', 'Assento a 65 cm (balcão)'. NUNCA repete acabamento, "
        "madeira, tecido ou grade: esses vão em 'variacao' de cada preço. Itens de "
        "lista sem configuração têm configuracao null.",
    )
    medidas: Optional[str] = Field(default=None, description="Medidas como impressas.")
    precos: list[Preco]


class Correcao(BaseModel):
    tipo: Literal["CORRECAO_PRECO", "DESCONTINUACAO", "PRECO_A_PARTIR_DE", "OUTRO"] = Field(
        description="CORRECAO_PRECO: errata que substitui um valor impresso. "
        "DESCONTINUACAO: item sai de linha numa data. "
        "PRECO_A_PARTIR_DE: preço que passa a valer depois de uma data. "
        "OUTRO: qualquer outro aviso."
    )
    codigo: str
    variacao: Optional[str] = Field(default=None, description="Ex.: 'Couro', 'Travertino', 'Freijó'.")
    preco_texto: Optional[str] = None
    data: Optional[str] = Field(default=None, description="dd/mm/aaaa")
    texto_original: str


class Cabecalho(BaseModel):
    fornecedor: str
    numero_tabela: Optional[str] = None
    vigencia_inicio: Optional[str] = Field(default=None, description="dd/mm/aaaa")
    condicoes: list[str] = Field(
        default_factory=list,
        description="Condições gerais (IPI, frete, prazo, pagamento, tecido do cliente...).",
    )


class Extracao(BaseModel):
    cabecalho: Cabecalho
    itens: list[Item]
    correcoes: list[Correcao] = Field(
        default_factory=list,
        description="Erratas, avisos de descontinuação e mudanças de preço com data.",
    )
