"""Variação repetida no campo configuracao (visto na saída do webhook v1.3.0)."""
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import avaliar  # noqa: E402
import extrair  # noqa: E402
import regras  # noqa: E402

PDF = RAIZ / "exemplo" / "Case_IA_Tabela_de_Precos_Exemplo.pdf"
FIX = RAIZ / "fixtures" / "leitura_manual_exemplo.json"
GABARITO = RAIZ / "gabarito" / "gabarito_conferido.xlsx"


@pytest.mark.parametrize("configuracao, variacao, esperado", [
    ("Freijó", "Freijó", "Freijó"),
    ("Assento a 65 cm (balcão) - Freijó", "Freijó", "Assento a 65 cm (balcão) · Freijó"),
    ("Assento a 65 cm (balcão)", "Freijó", "Assento a 65 cm (balcão) · Freijó"),
    ("Assento a 65 cm (balcão) · Freijó", "Freijó", "Assento a 65 cm (balcão) · Freijó"),
    ("Assento a 65 cm (balcão), freijo", "Freijó", "Assento a 65 cm (balcão) · Freijó"),
    (None, "Freijó", "Freijó"),
    ("Grade 1", "Grade 1", "Grade 1"),
    # configuração legítima que não repete a variação fica como está
    ("2 lugares", "Grade 1", "2 lugares · Grade 1"),
    ("Laca off-white", "white", "Laca off-white · white"),
])
def test_compor_variacao_tira_repeticao(configuracao, variacao, esperado):
    assert regras.compor_variacao(configuracao, variacao) == esperado


def leitura_com_variacao_repetida():
    """Como o modelo devolveu as páginas 4 e 5: um item por preço, com a variação
    repetida em configuracao ("Freijó"/"Freijó" ou "Assento ... - Freijó"/"Freijó")."""
    dados = json.loads(FIX.read_text(encoding="utf-8"))
    itens = []
    for item in dados["itens"]:
        if item["pagina"] not in (4, 5):
            itens.append(item)
            continue
        for preco in item["precos"]:
            config = item.get("configuracao")
            repetida = f"{config} - {preco['variacao']}" if config else preco["variacao"]
            itens.append({**item, "configuracao": repetida, "precos": [preco]})
    dados["itens"] = itens
    return dados


def gerar_planilha(tmp_path):
    leitura = tmp_path / "leitura.json"
    leitura.write_text(json.dumps(leitura_com_variacao_repetida(), ensure_ascii=False), encoding="utf-8")
    saida = tmp_path / "saida.xlsx"
    r = extrair.processar(str(PDF), str(saida), mock=str(leitura))
    return r, saida


def test_pipeline_com_variacao_repetida_confere_105_de_105(tmp_path):
    r, saida = gerar_planilha(tmp_path)
    assert r["linhas"] == 105 and r["revisar"] == 9
    c = avaliar.comparar(GABARITO, saida)
    assert c["certos"] == 105 and not c["errados"]
    assert not c["faltando"] and not c["sobrando"] and not c["divergencias_de_nome"]


def test_avaliar_mostra_divergencia_de_nome_separada_de_faltando(tmp_path, monkeypatch, capsys):
    # Sem a correção, reproduz o erro do webhook: preços certos com nome duplicado.
    monkeypatch.setattr(regras, "limpar_configuracao", lambda config, variacao: (config or "").strip())
    _, saida = gerar_planilha(tmp_path)
    c = avaliar.comparar(GABARITO, saida)
    assert not c["errados"] and not c["faltando"] and not c["sobrando"]
    assert len(c["divergencias_de_nome"]) == 105 - c["certos"] > 0
    nomes = {(c["gab"].at[k, "Variação"], c["out"].at[s, "Variação"]) for k, s in c["divergencias_de_nome"]}
    assert ("Freijó", "Freijó · Freijó") in nomes
    assert ("Assento a 65 cm (balcão) · Freijó", "Assento a 65 cm (balcão) - Freijó · Freijó") in nomes

    avaliar.main(GABARITO, saida)
    texto = capsys.readouterr().out
    assert "DIVERGÊNCIA DE NOME ALE-65" in texto and "FALTANDO" not in texto and "A MAIS" not in texto
    assert "Linhas faltando:               0" in texto
