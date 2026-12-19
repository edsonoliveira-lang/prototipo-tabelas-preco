# Protótipo: tabela de preços em PDF para planilha

Case prático, vaga de Analista de IA e Automação de Processos (Novo Ambiente).

Lê a tabela de preços de um fornecedor em PDF, em qualquer layout, e gera uma
planilha com **produto, variação e preço**, já com erratas e promoções aplicadas e
com as linhas duvidosas separadas para conferência humana.

## Como funciona

```
PDF do fornecedor
   │
   ├─► 1. pdfplumber: lê a camada de texto e detecta páginas escaneadas
   │
   ├─► 2. IA (Gemini): transcreve TODAS as páginas, inclusive as escaneadas,
   │      num JSON com formato fixo (schema.py). Só transcreve: não corrige,
   │      não calcula, não aplica errata.
   │
   ├─► 3. Regras determinísticas (regras.py), sem IA:
   │      • aplica erratas, descontinuações e promoções com data
   │      • confere se cada preço lido existe no texto da página
   │      • confere se todos os códigos do PDF foram extraídos (e nenhum inventado)
   │      • detecta valor fora do padrão do produto e grades fora de ordem
   │      • marca páginas escaneadas para conferência
   │
   └─► 4. Planilha (.xlsx)
          • Preços: tudo, com vigência, observação e alertas
          • Revisão: só as linhas que precisam de olho humano
          • Resumo: contagens, cobertura e condições gerais do fornecedor
          • Correções lidas: erratas como a IA entendeu
```

Em volta disso, um **fluxo n8n** automatiza a operação: o e-mail do fornecedor chega
com o PDF, o n8n chama a API do extrator e envia a planilha para quem revisa, com o
resumo do que precisa de atenção (e, opcionalmente, um aviso por WhatsApp).

```
Gmail (PDF anexo) ─► n8n ─► POST /extrair (FastAPI) ─► planilha ─► e-mail ao revisor
                                                                  └► WhatsApp (opcional)
```

**Divisão de papéis:** a IA lê (o trabalho repetitivo que hoje é digitado), as
regras decidem (de forma auditável) e a pessoa confere só as exceções.

## Resultado no PDF de exemplo

| | |
|---|---|
| Linhas de preço geradas | 105 |
| Aprovadas sem revisão | 96 |
| Enviadas para revisão | 9 |

O que o protótipo tratou:

| Situação no PDF | Tratamento |
|---|---|
| Dois layouts (matriz por grade e lista pontilhada) | IA normaliza para o mesmo formato |
| Página 5 escaneada | IA lê por visão; linhas marcadas para conferência |
| Errata: Cambará couro impresso 7.490, correto 7.940 | Regra aplica 7.940 e registra o valor original |
| Jatobá 3 lugares Grade 2 = 1.389,00 (erro do fornecedor) | Mantém o valor impresso e marca revisão de prioridade alta |
| Banqueta Alecrim: 1.390 em promoção até 31/01, depois 1.650 | Duas linhas com vigências diferentes |
| Travertino sai de linha em 31/03/2027 | Vigência fim preenchida |
| "sob consulta" e "—" | Situação SOB CONSULTA ou INDISPONÍVEL, sem preço |
| Nome do produto só na primeira linha do grupo | IA repete o nome nas linhas seguintes |

## Como rodar

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# chave gratuita em https://aistudio.google.com/apikey
export GEMINI_API_KEY="sua-chave"

python extrair.py exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf \
    --saida saida/tabela_27_precos.xlsx --salvar-json saida/leitura_ia.json

# mede a precisão da IA contra o gabarito conferido
python avaliar.py gabarito/gabarito_conferido.xlsx saida/tabela_27_precos.xlsx

# testes das regras com erros simulados da IA (item pulado, valor trocado,
# item inventado, valor ilegível)
python -m pytest testes -q
```

Sem chave de API, dá para rodar o fluxo inteiro com uma leitura gravada:

```bash
python extrair.py exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf --mock fixtures/leitura_manual_exemplo.json
```

### API e fluxo n8n

```bash
uvicorn api:app --host 0.0.0.0 --port 8000      # com GEMINI_API_KEY definida
MODO_MOCK=1 uvicorn api:app --port 8000          # demonstração sem IA

curl -F "arquivo=@exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf" http://localhost:8000/extrair
```

No n8n, importe os arquivos da pasta `n8n/` (menu *Import from File*):

- `fluxo_demo_local.json`: lê o PDF do disco, chama a API e salva a planilha. Ajuste
  os caminhos no nó **Configuração** e clique em *Execute workflow*.
- `fluxo_producao_gmail.json`: monitora a etiqueta `tabelas-de-preco` do Gmail, chama
  a API e envia a planilha ao revisor com o resumo no corpo do e-mail. Exige
  credencial do Gmail no n8n. O nó de WhatsApp (Evolution API) vem desativado.

Se o n8n roda em Docker, troque `localhost` por `host.docker.internal` no nó
**Configuração**. Para exigir autenticação na API, defina `API_TOKEN` e envie o
cabeçalho `Authorization: Bearer <token>` no nó HTTP.

### Custo

Cada leitura registra tokens e custo estimado (aba Resumo, resposta da API e log).
Preços padrão do `gemini-3.5-flash-lite`: US$ 0,30 por milhão de tokens de entrada e
US$ 2,50 de saída; ajustáveis por `PRECO_ENTRADA_USD_1M`, `PRECO_SAIDA_USD_1M` e
`COTACAO_USD_BRL`.

O modelo pode ser trocado com `GEMINI_MODEL` (padrão `gemini-3.5-flash-lite`). Para
comparar o acerto, dá para usar o `gemini-3.5-flash` (US$ 1,50 de entrada e US$ 9,00 de
saída por milhão de tokens), ajustando também `PRECO_ENTRADA_USD_1M` e
`PRECO_SAIDA_USD_1M`. Para usar outro provedor (Claude, GPT, modelo local), basta
reescrever `llm.py`.

## Arquivos

| Arquivo | Papel |
|---|---|
| `extrair.py` | Linha de comando e geração da planilha |
| `api.py` | API (FastAPI) chamada pelo n8n |
| `n8n/` | Fluxos n8n para importar (demonstração e produção) |
| `llm.py` | Chamada à IA e prompt |
| `schema.py` | Formato de saída exigido da IA |
| `regras.py` | Erratas, promoções, validações e cobertura |
| `avaliar.py` | Precisão contra gabarito |
| `testes/` | Testes com erros simulados da IA |
| `fixtures/` | Leitura gravada do PDF de exemplo |
| `gabarito/` | Planilha conferida manualmente |

## Ferramentas

n8n (orquestração: e-mail, chamada à API, envio para revisão), FastAPI (API do
extrator), Python 3, pdfplumber (camada de texto), Google Gemini via `google-genai` (leitura
multimodal com saída estruturada), Pydantic (contrato do JSON), openpyxl e pandas
(planilha e avaliação), pytest (testes).
O código foi escrito com apoio do Claude (Anthropic).

## Problemas conhecidos

### Fluxo do Gmail: "expects the node's input data to contain a binary file 'attachment_0'"

**Sintoma:** o nó **Extrair preços (API)** falha com *This operation expects the node's
input data to contain a binary file 'attachment_0', but none was found*, embora o
gatilho do Gmail tenha baixado o PDF.

**Causa:** o nó **Configuração** (Set / Edit Fields, versão 3.4) só repassa os campos
que define. Sem a opção *Include Binary File*, ele descarta o anexo recebido do
gatilho, e o nó seguinte não encontra o arquivo.

**Solução:** a opção *Include Binary File* (`includeBinary`) fica ligada no nó
**Configuração**. Além disso, o fluxo não depende mais da posição do anexo: o nó
**Escolher anexo PDF** pega o primeiro anexo cujo nome termina em `.pdf` (ignorando,
por exemplo, imagens de assinatura) e o entrega à API no campo `pdf`. Se o e-mail não
tiver PDF, o nó **Tem PDF?** desvia para **Avisar falha**, que informa ao revisor o
motivo "e-mail sem PDF".

## Próximos passos para produção

1. Comparar com a tabela anterior do mesmo fornecedor e destacar variações acima de X%.
2. Cruzar o código do fornecedor com o código interno do produto (de-para).
3. Tela de revisão com o PDF ao lado e botão de aprovar; cada aprovação vira gabarito.
4. Entrada automática (caixa de e-mail ou pasta) e saída direto no ERP após aprovação.
5. Painel de indicadores: tempo por tabela, % aprovado sem revisão, erros pegos na revisão.
