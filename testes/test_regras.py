"""Testes das regras com erros simulados da IA. Rodar: python -m pytest testes -q"""
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import regras  # noqa: E402
from extrair import ler_camada_texto  # noqa: E402
from schema import Extracao  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"
FIX = RAIZ / "fixtures" / "leitura_manual_exemplo.json"


def rodar(alterar=None):
    dados = json.loads(FIX.read_text(encoding="utf-8"))
    if alterar:
        alterar(dados)
    ext = Extracao.model_validate(dados)
    texto, origem = ler_camada_texto(str(PDF))
    linhas = regras.montar_linhas(ext, origem)
    sem_par = regras.aplicar_correcoes(ext, linhas)
    regras.validar(linhas, texto)
    return linhas, sem_par, regras.cobertura(linhas, texto, origem)


def achar(linhas, cod, var_fim, inicio=None):
    return [l for l in linhas if l.codigo == cod and l.variacao.endswith(var_fim)
            and (inicio is None or str(l.vigencia_inicio) == inicio)]


def test_leitura_correta():
    linhas, sem_par, cob = rodar()
    assert len(linhas) == 105 and not sem_par and not cob["faltando_na_extracao"]
    assert achar(linhas, "CAM-01", "Couro")[0].preco == 7940.00           # errata aplicada
    assert achar(linhas, "JAT-02", "Grade 2")[0].revisar                   # erro do fornecedor
    promo = achar(linhas, "ALE-65", "Freijó", "2027-01-04")[0]
    cheio = achar(linhas, "ALE-65", "Freijó", "2027-02-01")[0]
    assert (promo.preco, cheio.preco) == (1390.00, 1650.00)
    assert str(achar(linhas, "QUA-45", "Travertino")[0].vigencia_fim) == "2027-03-31"
    assert achar(linhas, "IPE-01", "Couro")[0].situacao == "SOB CONSULTA"
    assert achar(linhas, "CAM-01", "Grade 4")[0].situacao == "INDISPONÍVEL"


def test_ia_pula_um_item():
    def tirar(d):
        d["itens"] = [i for i in d["itens"] if i["codigo"] != "PER-02"]
    _, _, cob = rodar(tirar)
    assert cob["faltando_na_extracao"] == ["PER-02"]


def test_ia_le_valor_errado():
    def trocar(d):
        d["itens"][0]["precos"][0]["preco_texto"] = "9.780,00"   # impresso é 9.870,00
    linhas, _, _ = rodar(trocar)
    l = achar(linhas, "JAT-01", "Grade 1")[0]
    assert l.revisar and "não encontrado no texto" in str(l.alertas)


def test_ia_inventa_item():
    def inventar(d):
        d["itens"].append({"pagina": 3, "codigo": "XYZ-99", "produto": "Inventado",
                           "precos": [{"variacao": "Grade 1", "preco_texto": "1.000,00"}]})
    linhas, _, cob = rodar(inventar)
    assert cob["extraidos_sem_estar_no_texto"] == ["XYZ-99"]
    assert achar(linhas, "XYZ-99", "Grade 1")[0].revisar


def test_valor_ilegivel():
    def borrar(d):
        d["itens"][-1]["precos"][0]["preco_texto"] = "ILEGÍVEL"
    linhas, _, _ = rodar(borrar)
    assert achar(linhas, "CAL-01", "Freijó")[0].situacao == "ILEGÍVEL"


# ------------------------------------------- nota "volta a valer" lida como errata
def _ale65_como_errata(data):
    def alterar(dados):
        for c in dados["correcoes"]:
            if c["codigo"] == "ALE-65":
                c["tipo"], c["data"] = "CORRECAO_PRECO", data
    return alterar


def test_correcao_com_data_vira_preco_a_partir_de():
    # Classificação das execuções 1 e 2 de 19/12: CORRECAO_PRECO com data 31/01/2027.
    linhas, sem_par, _ = rodar(_ale65_como_errata("31/01/2027"))
    promo = achar(linhas, "ALE-65", "Freijó", "2027-01-04")[0]
    cheio = achar(linhas, "ALE-65", "Freijó", "2027-02-01")[0]
    assert (promo.preco, promo.situacao) == (1390.00, "PROMOCAO")
    assert str(promo.vigencia_fim) == "2027-01-31"
    assert cheio.preco == 1650.00 and "Confirmado pela seção de correções" in cheio.observacoes
    assert not any("errata" in m for _, m in promo.alertas + cheio.alertas)
    assert not sem_par and len(linhas) == 105


def test_correcao_sem_data_nao_sobrescreve_promocao():
    linhas, _, _ = rodar(_ale65_como_errata(None))
    promo = achar(linhas, "ALE-65", "Freijó", "2027-01-04")[0]
    assert (promo.preco, promo.situacao) == (1390.00, "PROMOCAO")   # intacta
    assert any(n == "ALTA" and "preço promocional" in m for n, m in promo.alertas)
    assert not any("Errata aplicada" in o for o in promo.observacoes)
