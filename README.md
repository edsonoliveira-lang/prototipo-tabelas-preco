# Protótipo: tabela de preços em PDF para planilha

Case prático de automação com IA, desenvolvido para um processo seletivo de Analista de IA e Automação de Processos.

Lê a tabela de preços de um fornecedor em PDF, em qualquer layout, e gera uma
planilha com **produto, variação e preço**, já com erratas e promoções aplicadas e
com as linhas duvidosas separadas para conferência humana.

| | |
|---|---|
| API publicada | https://extrator-tabelas-preco.onrender.com (`GET /saude`, `POST /extrair` com token) |
| Acerto no PDF de exemplo | Rodada final (versão 1.5.0, 5 execuções pelo webhook): **4 de 5 com 105 de 105**, **0 preços errados** nas 5; a outra teve texto corrompido pela IA, com todas as linhas afetadas enviadas para revisão ([rodada final](#rodada-final-versão-150)) |
| Custo medido | **R$ 0,10 a R$ 0,14 por tabela** (`gemini-3.5-flash-lite`, com a releitura da página escaneada) |
| Tempo por tabela | **16 a 21 s** de processamento na API (18,5 a 25,4 s de ponta a ponta pelo webhook) |
| Entregável | [`saida/tabela_27_precos.xlsx`](saida/tabela_27_precos.xlsx), gerada pela API publicada (1.5.0) em 19/12: 105/105, 0 linhas corrompidas |

**Divisão de papéis:** a IA lê (o trabalho repetitivo que hoje é digitado), as
regras decidem (de forma auditável) e a pessoa confere só as exceções.

## Arquitetura

```
                       ┌──────────────────── n8n Cloud ────────────────────┐
 E-mail do fornecedor  │ Gmail (marcador tabelas-de-preco)                 │
 com o PDF ───────────►│   → escolhe o anexo .pdf ─┐                       │
                       │                           ├─► POST /extrair ──────┼──┐
 Demonstração ao vivo  │ Webhook (Header Auth) ────┘   (Bearer token,      │  │
 (curl com o PDF) ────►│                               180 s, 3 tentativas)│  │
                       │   ◄── planilha + resumo ──────────────────────────┼──┤
                       │ → e-mail ao revisor [REVISAR n] / [OK]            │  │
                       │ → avisos [SEM PDF] e [FALHA]                      │  │
                       │ → resposta .xlsx ao webhook                       │  │
                       └───────────────────────────────────────────────────┘  │
                                                                              │
              ┌──────────── API FastAPI (Docker, Render) ◄───────────────────┘
              │ 1. pdfplumber: camada de texto e páginas escaneadas
              │ 2. Gemini: transcreve todas as páginas num JSON com formato fixo
              │ 3. regras.py: erratas, promoções, validações (sem IA)
              │ 4. planilha .xlsx em base64 + resumo em JSON
              └────────────────────────────────────────────────────────────
```

| Componente | Onde roda | Papel |
|---|---|---|
| Fluxo do Gmail (`n8n/fluxo_producao_gmail.json`) | n8n Cloud | Operação: e-mail do fornecedor até a planilha na caixa do revisor |
| Fluxo de webhook (`n8n/fluxo_demo_webhook.json`) | n8n Cloud | Demonstração: POST com o PDF e resposta com o .xlsx |
| API do extrator (`api.py`) | Render, plano gratuito, Docker | Leitura, regras e planilha; protegida por token |
| IA | Google Gemini (`gemini-3.5-flash-lite`; reserva `gemini-3.5-flash` em sobrecarga) | Transcrição do PDF, inclusive páginas escaneadas |
| Testes | GitHub Actions | `pytest` a cada push e pull request |

### Como funciona a extração

```
PDF do fornecedor
   │
   ├─► 1. pdfplumber: lê a camada de texto e detecta páginas escaneadas
   │
   ├─► 2. IA (Gemini): transcreve TODAS as páginas, inclusive as escaneadas,
   │      num JSON com formato fixo (schema.py). Só transcreve: não corrige,
   │      não calcula, não aplica errata. Toda página escaneada é relida
   │      sozinha numa segunda chamada, que confere a primeira leitura.
   │
   ├─► 3. Regras determinísticas (regras.py), sem IA:
   │      • aplica erratas, descontinuações e promoções com data
   │      • confere se cada preço lido existe no texto da página
   │      • confere se todos os códigos do PDF foram extraídos (e nenhum inventado)
   │      • detecta valor fora do padrão do produto e grades fora de ordem
   │      • marca páginas escaneadas para conferência
   │      • alerta ALTA para página escaneada sem itens, item lido em só uma
   │        das duas leituras e página que ficou sem a segunda leitura
   │
   └─► 4. Planilha (.xlsx)
          • Preços: tudo, com vigência, observação e alertas
          • Revisão: só as linhas que precisam de olho humano
          • Resumo: contagens, cobertura, custo e condições gerais do fornecedor
          • Correções lidas: erratas como a IA entendeu
```

## Resultado no PDF de exemplo

Avaliação com `avaliar.py` contra `gabarito/gabarito_conferido.xlsx` (conferido à mão):

| Leitura | Preços corretos | Faltando | A mais | Para revisão |
|---|---|---|---|---|
| Local (`extrair.py`) | 105/105 (100%) | 0 | 0 | 9 |
| API publicada no Render | 105/105 (100%) | 0 | 0 | 9 |
| Webhook do n8n Cloud → API | 105/105 (100%) | 0 | 0 | 9 |

As 9 linhas enviadas para revisão não são erros de leitura: são casos que pedem decisão
humana (errata aplicada, erro de digitação do fornecedor, página escaneada). Os erros
de leitura da IA são cobertos por testes com erros simulados em
`testes/test_regras.py`: valor trocado, item inventado e valor ilegível vão para a aba
Revisão; item pulado não gera linha, e por isso é apontado em "códigos faltando" (aba
Resumo, resposta da API e e-mail ao revisor). Em página escaneada, que não tem texto
para conferir os códigos, quem confere é a segunda leitura (ver
[Página escaneada pulada pela IA](#página-escaneada-pulada-pela-ia)).

### Testes reais de 19/12

Leituras pelo webhook do n8n Cloud, avaliadas com `avaliar.py`. As três tiveram falhas
de leitura da IA, todas com **0 preços errados**:

| Versão da API | Resultado | Tempo | Custo | O que aconteceu | Tratamento |
|---|---|---|---|---|---|
| 1.2.0 | 98/105 | 23,9 s | R$ 0,1205 | IA pulou a página 5 inteira (escaneada: JUC-01 e CAL-01), sem alerta | Alerta ALTA de página sem itens e releitura da página (1.3.0) |
| 1.3.0 | 80/105 | 21,3 s | R$ 0,1467 | 25 nomes com a variação repetida ("Freijó · Freijó"); preços certos | Regra que tira a repetição; `avaliar.py` mostra "divergência de nome" |
| 1.3.0 com a regra de nomes | 103/105 | 17,9 s | R$ 0,0870 | IA leu o JUC-01 da página 5 e pulou só o CAL-01, sem alerta | Releitura de toda página escaneada, com alerta ALTA em item lido em só uma das leituras (1.4.0) |

Num teste pelo Gmail em 19/12 (versão 1.3.0), a IA também pulou a página 5 na primeira
leitura, e a releitura automática recuperou os 7 itens (105 linhas no final).

A lição dos três casos: a mesma entrada produz saídas diferentes do modelo, e cada
falha encontrada virou uma conferência determinística, que não depende da IA acertar.
Uma rodada de 5 execuções com a versão 1.4.0 mostrou mais dois casos (nota "volta a
valer" lida como errata no ALE-65 e texto corrompido), tratados na 1.5.0 (ver
[Problemas conhecidos](#problemas-conhecidos)).

### Rodada final (versão 1.5.0)

5 execuções seguidas pelo webhook do n8n Cloud, em 19/12, com `gemini-3.5-flash-lite`,
avaliadas com `avaliar.py`:

| Execução | Preços certos | Errados | Faltando | Divergência de nome | Linhas com texto corrompido | Para revisão | Tempo na API | Custo |
|---|---|---|---|---|---|---|---|---|
| 1 | 105/105 | 0 | 0 | 0 | 0 | 9 | 19,2 s | R$ 0,1013 |
| 2 | 105/105 | 0 | 0 | 0 | 0 | 9 | 16,6 s | R$ 0,1013 |
| 3 | 85/105 | 0 | 0 | 20 | 103 | 103 | 17,6 s | R$ 0,1103 |
| 4 | 105/105 | 0 | 0 | 0 | 0 | 9 | 21,0 s | R$ 0,1400 |
| 5 | 105/105 | 0 | 0 | 0 | 0 | 9 | 16,0 s | R$ 0,1003 |

- **4 de 5 perfeitas** e **0 preços errados** nas 5.
- Na execução 3, o modelo corrompeu caracteres em 103 linhas (22 nomes e 100
  medidas; os preços estavam certos). As 103 foram para revisão com alerta ALTA
  "texto com caracteres corrompidos pela IA", em vez de passarem sem aviso.
- Dos 22 nomes corrompidos, o `avaliar.py` conta 20 como divergência de nome. Os
  outros 2 ("MÃ¡rmore branco" e "MÃ¡rmore Marquina", do QUA-45) passam como certos
  na comparação, porque ela ignora acentos e, sem eles, o texto corrompido fica igual
  a "marmore". Por isso a contagem de linhas com texto corrompido é mostrada à parte.
- Nenhuma execução pulou a página 5 nem itens dela; em todas, a releitura conferiu os
  mesmos códigos.
- A execução 1 é a planilha de entrega.

O que o protótipo tratou:

| Situação no PDF | Tratamento |
|---|---|
| Dois layouts (matriz por grade e lista pontilhada) | IA normaliza para o mesmo formato |
| Página 5 escaneada | IA lê por visão; linhas marcadas para conferência. A página é sempre relida sozinha: itens que só a releitura trouxe entram na planilha, e item lido em só uma das leituras vira alerta ALTA |
| Errata: Cambará couro impresso 7.490, correto 7.940 | Regra aplica 7.940 e registra o valor original |
| Jatobá 3 lugares Grade 2 = 1.389,00 (erro do fornecedor) | Mantém o valor impresso e marca revisão de prioridade alta |
| Banqueta Alecrim: 1.390 em promoção até 31/01, depois 1.650 | Duas linhas com vigências diferentes |
| Travertino sai de linha em 31/03/2027 | Vigência fim preenchida |
| "sob consulta" e "—" | Situação SOB CONSULTA ou INDISPONÍVEL, sem preço |
| Nome do produto só na primeira linha do grupo | IA repete o nome nas linhas seguintes |

## Custos medidos

Chamadas reais com o PDF de exemplo (5 páginas), com `gemini-3.5-flash-lite`
(US$ 0,30 por milhão de tokens de entrada e US$ 2,50 de saída; cotação de R$ 5,50).

**Versão atual (1.5.0), com a releitura da página escaneada:** rodada final de 5
execuções pelo webhook, em 19/12 (detalhe em
[Rodada final](#rodada-final-versão-150)):

| Execução | Tokens de entrada | Tokens de saída | Tempo na API | Custo |
|---|---|---|---|---|
| 1 | 4.202 | 6.862 | 19,2 s | R$ 0,1013 |
| 2 | 4.202 | 6.862 | 16,6 s | R$ 0,1013 |
| 3 | 4.202 | 7.515 | 17,6 s | R$ 0,1103 |
| 4 | 4.202 | 9.676 | 21,0 s | R$ 0,1400 |
| 5 | 4.202 | 6.793 | 16,0 s | R$ 0,1003 |

- Faixa medida: **16 a 21 s** na API e **R$ 0,10 a R$ 0,14** por tabela, já com as duas
  chamadas (leitura completa e releitura da página 5).
- Projeção: 100 tabelas por mês custam de **R$ 10,03 a R$ 14,00** de IA.

**Versões anteriores, só a leitura completa, sem a releitura:**

| Data | Chamada | Tokens de entrada | Tokens de saída | Tempo | Custo |
|---|---|---|---|---|---|
| 18/12 | API no Render | 2.986 | 8.983 | 23,7 s | R$ 0,1284 |
| 18/12 | API no Render | 2.986 | 6.100 | 13,7 s | R$ 0,0888 |
| 18/12 | Webhook n8n → API | 2.986 | 6.100 | 20,2 s | R$ 0,0888 |
| 19/12 | Webhook n8n → API (1.2.0) | 2.986 | 8.405 | 23,9 s | R$ 0,1205 |
| 19/12 | Webhook n8n → API (1.3.0) | 2.986 | 10.310 | 21,3 s | R$ 0,1467 |
| 19/12 | Webhook n8n → API (1.3.0) | 3.126 | 5.955 | 17,9 s | R$ 0,0870 |

- Faixa medida: **13,7 a 23,9 s** e **R$ 0,087 a R$ 0,147** por leitura completa.
- Quase todo o custo vem dos tokens de saída, que incluem o raciocínio do modelo e
  variam de uma execução para outra: com a releitura, a entrada subiu cerca de 1.200
  tokens, mas o custo ficou na mesma faixa.
- Infraestrutura da demonstração: Render no plano gratuito e n8n Cloud em período de
  teste. Em produção, os dois precisam de planos pagos (ver
  [O que falta para produção](#o-que-falta-para-produção-real-na-empresa)).
- Cada leitura registra o modelo usado, o número de tentativas, os tokens e o custo
  na aba Resumo, na resposta da API e no log. Os preços são ajustáveis por
  `PRECO_ENTRADA_USD_1M`, `PRECO_SAIDA_USD_1M` (modelo principal),
  `PRECO_ENTRADA_RESERVA_USD_1M`, `PRECO_SAIDA_RESERVA_USD_1M` (modelo reserva) e
  `COTACAO_USD_BRL`.
- **Modelo reserva:** quando o Gemini está sobrecarregado, a leitura pode sair pelo
  `gemini-3.5-flash` (US$ 1,50 de entrada e US$ 9,00 de saída por milhão de tokens),
  cerca de 3,6 vezes mais caro: pelos tokens medidos acima, de R$ 0,32 a R$ 0,47 por
  tabela. O custo de cada leitura é calculado com o preço do modelo que de fato
  respondeu (ver [Gemini sobrecarregado](#gemini-sobrecarregado-503-unavailable)).

O modelo é configurável por `GEMINI_MODEL`, e o reserva por `GEMINI_MODEL_RESERVA`.
Para usar outro provedor (Claude, GPT, modelo local), basta reescrever `llm.py`.

## API publicada

Base: `https://extrator-tabelas-preco.onrender.com`

| Endpoint | Autenticação | Resposta |
|---|---|---|
| `GET /saude` | Nenhuma | Status, versão, commit publicado, modo, modelo de IA e modelo reserva |
| `POST /extrair` (multipart, campo `arquivo`) | `Authorization: Bearer <API_TOKEN>` | Resumo em JSON e a planilha em `planilha_base64` |

```bash
curl -s https://extrator-tabelas-preco.onrender.com/saude

curl -s --max-time 180 -H "Authorization: Bearer $TOKEN" \
  -F "arquivo=@exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf" \
  https://extrator-tabelas-preco.onrender.com/extrair
```

Regras de proteção:

- Com IA ligada (`MODO_MOCK` diferente de `1`), a API **não inicia** sem `API_TOKEN`;
  token errado ou ausente recebe 401.
- **Uma extração por vez**, para controlar o custo: uma segunda chamada durante uma
  extração recebe 429 com `Retry-After: 30`.
- PDF de até 20 MB; arquivo que não é PDF recebe 415.
- Gemini sobrecarregado (503 ou 429): até 3 tentativas no modelo principal e uma no
  reserva; se todas falharem, 502 com a mensagem pronta para o revisor no campo
  `detail`.
- A leitura roda fora do laço de eventos, então o `/saude` continua respondendo
  durante extrações longas.
- No plano gratuito do Render, o serviço dorme após 15 minutos sem uso e a primeira
  chamada leva cerca de 1 minuto.

## Como rodar localmente

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env    # preencha GEMINI_API_KEY (https://aistudio.google.com/apikey)

# leitura com IA
python extrair.py exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf \
    --saida saida/tabela_27_precos.xlsx --salvar-json saida/leitura_ia.json

# precisão contra o gabarito conferido
python avaliar.py gabarito/gabarito_conferido.xlsx saida/tabela_27_precos.xlsx

# testes (não chamam a IA)
python -m pytest testes -q
```

Sem chave de API, dá para rodar o fluxo inteiro com uma leitura gravada:

```bash
python extrair.py exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf --mock fixtures/leitura_manual_exemplo.json
MODO_MOCK=1 uvicorn api:app --port 8000      # API em modo demonstração, sem IA
```

Variáveis de ambiente (modelo em `.env.example`; o `.env` nunca vai para o git):

| Variável | Uso |
|---|---|
| `GEMINI_API_KEY` | Chave da IA |
| `GEMINI_MODEL` | Modelo (padrão `gemini-3.5-flash-lite`) |
| `GEMINI_MODEL_RESERVA` | Modelo chamado uma vez se o principal seguir sobrecarregado (padrão `gemini-3.5-flash`) |
| `API_TOKEN` | Token exigido em `/extrair`; obrigatório com IA ligada |
| `MODO_MOCK` | `1` usa a leitura gravada, sem IA |
| `PRECO_ENTRADA_USD_1M`, `PRECO_SAIDA_USD_1M`, `PRECO_ENTRADA_RESERVA_USD_1M`, `PRECO_SAIDA_RESERVA_USD_1M`, `COTACAO_USD_BRL` | Cálculo de custo (modelo principal, reserva e cotação) |

## Publicação

- **Render:** o `render.yaml` descreve o serviço (Docker, plano gratuito, health check
  em `/saude`). No painel: *New › Blueprint*, escolher este repositório e informar
  `GEMINI_API_KEY` e `API_TOKEN`, que ficam fora do arquivo (`sync: false`). Cada push
  no `main` publica uma nova versão; o `/saude` mostra o commit em produção.
- **Docker:** `python:3.12-slim`, usuário sem privilégios, só os arquivos da API e
  dependências de produção (`requirements.txt`). Desenvolvimento usa
  `requirements-dev.txt`.
- **GitHub Actions:** `.github/workflows/testes.yml` roda o `pytest` em Python 3.12.

## Fluxos n8n

Importação: no n8n, criar um workflow, menu **⋯** ao lado do nome, **Import from
File** e escolher o JSON da pasta `n8n/`. Nenhum JSON traz token ou credencial; as
credenciais são escolhidas depois de importar.

Credenciais usadas (tipo **Header Auth**, com Name `Authorization`):

| Credencial | Value | Usada em |
|---|---|---|
| API Extrator | `Bearer <API_TOKEN do Render>` | Nó **Extrair preços (API)** dos dois fluxos |
| Webhook demo | `Bearer <token da demonstração>` | Nó **Receber PDF** do fluxo de webhook |

### Demonstração por webhook (`fluxo_demo_webhook.json`)

**Receber PDF** (Webhook com Header Auth) → **Extrair preços (API)** → **Planilha em
arquivo** → **Responder com a planilha** (.xlsx). O resumo vem nos cabeçalhos
`X-Linhas`, `X-Aprovadas`, `X-Revisar`, `X-Revisar-Alta`, `X-Custo-BRL`,
`X-Segundos`, `X-Modelo-Usado`, `X-Tentativas`, `X-Paginas-Sem-Itens` e
`X-Releituras`. Se a API falhar, a resposta é 424
com o motivo em JSON (campo `detalhe`).

```bash
curl -s https://extrator-tabelas-preco.onrender.com/saude      # acorda a API antes
curl -s --max-time 180 -D - -o saida/demo_webhook.xlsx \
  -H "Authorization: Bearer $TOKEN_DEMO" \
  -F "arquivo=@exemplo/Case_IA_Tabela_de_Precos_Exemplo.pdf" \
  "https://<sua-instancia>.app.n8n.cloud/webhook/tabela-precos"
```

O workflow precisa estar publicado (**Publish**) para a URL de produção responder.

### Operação pelo Gmail (`fluxo_producao_gmail.json`)

**Nova tabela no e-mail** (a cada 10 min) → **Configuração** → **Escolher anexo PDF**
→ **Tem PDF?** → **Extrair preços (API)** → **Planilha em arquivo** → **Enviar para
revisão** → **Marcar como processado** → **Marcar como lido**.

Configuração depois de importar:

1. Credencial do Gmail (OAuth2, botão *Sign in with Google*) nos nós do Gmail;
   credencial API Extrator no nó **Extrair preços (API)**.
2. No nó **Configuração**, o e-mail do revisor em `email_revisor`.
3. No Gmail, criar os marcadores `tabelas-de-preco` e `tabelas-processadas`; no nó
   **Marcar como processado**, selecionar `tabelas-processadas`.
4. Testar: e-mail com o PDF, marcador `tabelas-de-preco`, não lido; no n8n, **Fetch
   Test Event** e **Execute workflow**. Deve chegar `[REVISAR 9] Tabela 27 Oficina
   Modelo Móveis` com a planilha anexa. Depois, **Publish**.

O nó de WhatsApp (Evolution API) vem desativado e também usa credencial Header Auth.

### Demonstração local (`fluxo_demo_local.json`)

Lê o PDF do disco, chama a API e salva a planilha. Serve só para n8n instalado na
própria máquina, porque o n8n Cloud não acessa o disco local. Ajuste os caminhos e a
`api_url` no nó **Configuração** (com n8n em Docker, use `host.docker.internal` no
lugar de `localhost`).

## Problemas conhecidos

### Fluxo do Gmail: "expects the node's input data to contain a binary file 'attachment_0'"

**Sintoma:** o nó **Extrair preços (API)** falha com *This operation expects the node's
input data to contain a binary file 'attachment_0', but none was found*, embora o
gatilho do Gmail tenha baixado o PDF.

**Causa:** o nó **Configuração** (Set / Edit Fields) só repassa os campos que define e
descarta o anexo recebido do gatilho. A opção que mantinha o binário (*Include Binary
File*) não aparece em todas as versões do n8n, então não dá para contar com ela.

**Solução:** o fluxo não depende mais do binário passar pelo **Configuração**. O nó
**Escolher anexo PDF** lê os anexos direto do gatilho, com
`$('Nova tabela no e-mail').itemMatching(i)`, pega o primeiro cujo nome termina em
`.pdf` (ignorando, por exemplo, imagens de assinatura) e o entrega à API no campo `pdf`.
Isso funciona em qualquer versão do nó Set.

### Avisos ao revisor

O gatilho processa todo e-mail não lido com o marcador `tabelas-de-preco`, com ou sem
anexo. Há dois avisos diferentes:

| Situação | Assunto do aviso | Orientação |
|---|---|---|
| E-mail sem anexo em PDF | `[SEM PDF] Tabela de preços não recebida: <assunto>` | Pedir a tabela em PDF ao fornecedor |
| A API falhou após 3 tentativas | `[FALHA] Tabela de preços não processada: <assunto>` | Ler o motivo no aviso. Gemini sobrecarregado: reenviar em alguns minutos. Outros casos: conferir o serviço em `/saude` e processar manualmente |

### Proteção contra reprocessamento

Na demonstração, a caixa monitorada e a do revisor são a mesma conta. Sem proteção, os
avisos que o próprio fluxo envia poderiam receber o marcador e ser lidos de novo pelo
gatilho (um `[REVISAR 9]` com a planilha anexa viraria um `[SEM PDF]` indevido). Por
isso:

1. **Marcar o original como processado:** depois de qualquer desfecho (planilha
   enviada, `[SEM PDF]` ou `[FALHA]`), o fluxo aplica o marcador `tabelas-processadas`
   no e-mail original e o marca como lido.
2. **Filtro do gatilho:**

   ```
   label:tabelas-de-preco is:unread -label:tabelas-processadas -subject:REVISAR -subject:"SEM PDF" -subject:FALHA
   ```

   `-label:tabelas-processadas` e `is:unread` impedem que o mesmo e-mail seja lido duas
   vezes. A exclusão por assunto cobre só os avisos do próprio fluxo (`[REVISAR n]`,
   `[SEM PDF]` e `[FALHA]`). O assunto `[OK]`, usado quando nada precisa de revisão,
   ficou de fora de propósito: excluir `OK` bloquearia e-mails legítimos de
   fornecedores com essa palavra no assunto.

**Configuração única após importar o fluxo:** crie no Gmail o marcador
`tabelas-processadas` e selecione-o no nó **Marcar como processado**. O Gmail aplica
marcadores pelo ID, que é diferente em cada conta, por isso ele não vem preenchido no
JSON.

### Página escaneada pulada pela IA

**Sintoma:** em 19/12/2026, um teste pelo webhook com `gemini-3.5-flash-lite` (1
tentativa) devolveu 98 linhas em vez de 105. A IA pulou a página 5 inteira
(escaneada, com JUC-01 e CAL-01) e nada alertou.

**Causa:**
- A saída do modelo **varia entre chamadas, mesmo com `temperature` 0**. Com o mesmo
  PDF e o mesmo prompt, as leituras anteriores trouxeram a página 5, e esta não. Por
  isso, a verificação não pode depender só da IA.
- A verificação de cobertura compara os códigos extraídos com os códigos achados na
  camada de texto do PDF. Página escaneada não tem camada de texto, então ficava sem
  verificação: era uma falha silenciosa.

**Solução:**
1. **Regra determinística** (`regras.paginas_escaneadas_sem_itens`): toda página
   escaneada sem nenhum item extraído vira alerta ALTA ("página N escaneada sem itens
   extraídos").
   - **Onde aparece:** na aba Resumo, em `paginas_sem_itens` e `alertas_gerais` na
     resposta da API, no e-mail ao revisor e no cabeçalho `X-Paginas-Sem-Itens` do
     webhook.
   - **Contagem:** entra em `revisar` e `revisar_alta` mesmo sem linha de preço
     associada, para o e-mail nunca sair como `[OK]` nesse caso.
2. **Segunda leitura de toda página escaneada (versão 1.4.0):** na leitura seguinte, a
   IA pulou só o CAL-01 da página 5 (103 de 105). Como a página tinha itens, o alerta
   do passo 1 não disparou. Por isso, toda página escaneada passa a ser recortada do
   PDF (`pypdfium2`, mantendo a imagem original) e enviada sozinha numa segunda chamada
   à IA, com as mesmas novas tentativas e o mesmo modelo reserva. A segunda leitura faz
   o papel da conferência de códigos que a camada de texto faz nas outras páginas:
   - itens (códigos) que só a releitura trouxe entram na planilha, com o número certo
     da página;
   - se a primeira leitura não trouxe nenhum item da página e a releitura trouxe, a
     página foi pulada e recuperada: alerta geral MÉDIA ("página N pulada na primeira
     leitura e recuperada pela releitura"), em `paginas_recuperadas` e na aba Resumo.
     Aconteceu em 3 de 5 execuções de 19/12 com `gemini-3.5-flash-lite`;
   - se as duas leituras têm itens e os códigos divergem (o caso CAL-01), o código
     lido em só uma delas recebe alerta ALTA ("item lido em só uma das leituras"),
     também listado em `itens_divergentes` e na aba Resumo; nada é removido;
   - se a releitura falhar, vale a primeira leitura e a página recebe alerta ALTA geral
     ("página N escaneada sem segunda leitura").
   - **Registro:** `releituras`, `paginas_relidas`, `paginas_recuperadas` e
     `itens_divergentes`, na resposta,
     na aba Resumo e no log. Tokens e custo da releitura somam no total.

### Variação repetida no nome ("Freijó · Freijó")

**Sintoma:** em 19/12/2026, o `avaliar.py` na saída do webhook (v1.3.0) deu 80 de 105
com **0 preços errados**: 25 linhas "faltando" e 25 "a mais", todas pares do mesmo
item. Nas páginas 4 e 5, o modelo repetiu a variação no campo `configuracao`, e o nome
saiu como "Freijó · Freijó" ou "Assento a 65 cm (balcão) - Freijó · Freijó" (gabarito:
"Assento a 65 cm (balcão) · Freijó").

**Solução:**
1. **Regra** (`regras.limpar_configuracao`): se a configuração for igual à variação,
   ou terminar com ela depois de um separador (" - ", " · ", ","...), a repetição sai
   da configuração. Conferida nos 25 nomes reais dessa saída: os 25 ficam iguais ao
   gabarito.
2. **Prompt e schema:** deixam explícito que `configuracao` é só a configuração do
   item (2 lugares, com braços, assento a 65 cm) e nunca repete acabamento, madeira,
   tecido ou grade. Como a saída do modelo varia entre chamadas, a regra é a garantia
   e o prompt só reduz a frequência.
3. **Diagnóstico:** o `avaliar.py` agora mostra "divergência de nome" (mesmo código,
   vigência e preço, nome diferente) separada de "faltando" e "a mais".

### Nota "volta a valer" lida como errata (ALE-65)

**Sintoma:** em 2 de 5 execuções de 19/12 (versão 1.4.0), a banqueta ALE-65 Freijó saiu
a 1.650,00 de 04/01 a 31/01/2027, quando o certo é o preço promocional de 1.390,00. A
leitura da tabela estava certa. O modelo classificou a nota "depois de 31/01/2027,
volta a valer R$ 1.650,00" como errata (`CORRECAO_PRECO`), e a regra de errata
sobrescreveu a linha promocional. A linha foi para revisão, mas só com alerta MÉDIA.

**Solução** (`regras.aplicar_correcoes`):
1. Errata com data é tratada como preço a partir da data (`PRECO_A_PARTIR_DE`): a
   errata vale desde o início da tabela, e a data indica mudança de preço.
2. Nenhuma correção sobrescreve uma linha em promoção: se tentar, a linha fica como
   impressa e recebe alerta ALTA.

### Texto corrompido pela IA ("FreijÃ³", "Redondo Ã‱ 50")

**Sintoma:** em 2 de 5 execuções de 19/12 (versão 1.4.0), o modelo devolveu parte do
texto com caracteres corrompidos, no padrão de UTF-8 lido como Latin-1: "Freijó" virou
"FreijÃ³", "Redondo Ø 50" virou "Redondo Ã‱ 50" e as medidas "180 × 95 × 80" viraram
"180 Ã┐ 95 Ã┐ 80". Os preços estavam certos, e na mesma resposta outros acentos
("balcão") saíram corretos: o defeito é do modelo, não da leitura do JSON.

**Solução:** detectar, sem reparar. O segundo caractere vem trocado ("Ã‱", "Ã┐"), então
não há conversão automática confiável.
- `regras.marcar_texto_corrompido`: `Ã` ou `Â` seguido de caractere fora do ASCII (o
  que não ocorre em português; "SÃO PAULO" não é marcado) em produto, variação,
  medidas ou observação gera alerta ALTA "texto com caracteres corrompidos pela IA;
  conferir com o PDF" na linha. No cabeçalho, nas condições gerais e nas correções,
  vira alerta geral.
- O `avaliar.py` conta as linhas com texto corrompido, separando nomes e medidas.

### Teste com `gemini-3.5-flash`: descartado pelo limite de tempo

**Teste:** em 19/12, o mesmo script de 5 execuções pelo webhook foi rodado com
`GEMINI_MODEL=gemini-3.5-flash`, para comparar com o `flash-lite`.

**Resultado:** não houve dados para comparar.
- A execução 1 recebeu **HTTP 524 depois de 126 s**: a leitura completa com o modelo
  maior, somada à releitura da página escaneada, passou do limite de cerca de 100 s
  que a Cloudflare do n8n Cloud impõe a uma resposta síncrona de webhook.
- As execuções 2 a 5 receberam 424 com "Já existe uma extração em andamento": a
  extração 1 ainda rodava na API, que aceita uma por vez.

**Decisão:** manter o `gemini-3.5-flash-lite`. Usar um modelo maior exigiria
processamento assíncrono: o webhook (ou o e-mail) recebe o PDF, responde na hora que a
tabela entrou na fila, e a planilha é enviada por e-mail ou outro aviso quando a
extração terminar. O fluxo do Gmail já não depende da resposta síncrona, mas a API
ainda atende uma extração por vez dentro da mesma requisição.

### Gemini sobrecarregado (503 UNAVAILABLE)

**Sintoma:** em 19/12/2026, duas chamadas seguidas pelo webhook falharam com
`503 UNAVAILABLE` ("This model is currently experiencing high demand"). O token e o
fluxo estavam certos: a falha era só do lado do Google.

**Solução:** o `llm.py` trata a sobrecarga como passageira:

1. Até 3 tentativas no modelo principal (`GEMINI_MODEL`), com espera de 2 s e 5 s
   entre elas, quando o Gemini devolve 503 ou 429.
2. Se continuar sobrecarregado, espera 10 s e chama uma única vez o modelo reserva
   (`GEMINI_MODEL_RESERVA`, padrão `gemini-3.5-flash`), com o custo calculado pelo
   preço do reserva.
3. Erros 400, 401, 403 e 404 não são repetidos: chave errada ou modelo inexistente não
   se resolvem com o tempo.
4. Se tudo falhar, a API responde 502 com a mensagem: *O serviço de IA do Google está
   sobrecarregado no momento e não conseguiu ler a tabela, mesmo após novas
   tentativas e com o modelo reserva. Reenvie a tabela em alguns minutos.* O aviso
   `[FALHA]` do Gmail e o erro 424 do webhook repassam essa mensagem.

O modelo usado e o número de tentativas aparecem na resposta da API
(`modelo_usado`, `tentativas`), na aba Resumo, no log, no e-mail ao revisor e nos
cabeçalhos do webhook. As esperas somam no máximo 17 s, dentro do timeout de 180 s
dos fluxos. No webhook, a Cloudflare do n8n Cloud corta a espera em cerca de 100 s, e
uma sobrecarga longa pode estourar esse limite; nesse caso, basta reenviar.

Para reprocessar uma tabela que recebeu `[FALHA]` no fluxo do Gmail, remova o
marcador `tabelas-processadas` do e-mail original e marque-o como não lido.

### Webhook: erro 502 virava página da Cloudflare

O n8n Cloud fica atrás da Cloudflare, que substitui respostas 502 pela página de erro
dela, e o JSON com o motivo da falha se perdia. O nó **Responder com erro** responde
**424** (*Failed Dependency*), que chega intacto a quem chamou.

### Primeira chamada lenta

No plano gratuito do Render, a API dorme após 15 minutos sem uso. A primeira chamada
acorda o serviço (cerca de 1 minuto). Os fluxos usam timeout de 180 s e novas
tentativas; antes de uma apresentação, chame o `/saude`. No webhook, a Cloudflare do
n8n Cloud encerra a espera em cerca de 100 s, então acordar a API antes evita falha.

## O que falta para produção real na empresa

1. **De-para com o código interno.** O fornecedor usa os próprios códigos (`JAT-01`).
   Falta uma tabela de equivalência com o código do produto no cadastro da empresa,
   mantida na revisão: item sem correspondência vai para a aba Revisão.
2. **Integração com o ERP.** Hoje a saída é uma planilha. Em produção, depois da
   aprovação, os preços entram no ERP por API ou importação, com vigência de início e
   fim, e com registro de quem aprovou.
3. **Comparação com a tabela anterior.** Guardar o histórico por fornecedor e destacar
   variações acima de um limite (por exemplo, 15%), itens novos e itens que sumiram.
   Isso pega erros que as regras atuais não veem, como um preço plausível mas trocado.
4. **Tela de revisão.** Substituir a aba Revisão por uma tela com o PDF ao lado de cada
   linha duvidosa e botões de aprovar ou corrigir. Cada revisão aprovada vira gabarito,
   e o `avaliar.py` passa a medir o acerto por fornecedor ao trocar de modelo ou prompt.
5. **LGPD e segurança da informação.**
   - Tabelas de preço são dados comerciais, mas os e-mails trazem dados pessoais dos
     contatos dos fornecedores (nome, e-mail, assinatura). Definir base legal,
     finalidade e prazo de retenção.
   - O n8n guarda o conteúdo das execuções (inclusive anexos e cabeçalhos): configurar
     a retenção e apagar execuções antigas.
   - Google, Render e n8n processam dados fora do Brasil: avaliar a transferência
     internacional e os contratos de tratamento de dados com cada um.
   - Usar o Gemini em plano pago, conferindo nos termos que o conteúdo enviado não é
     usado para treinar modelos.
   - Guardar tokens e chaves num cofre de segredos, com troca periódica e acesso
     restrito.
6. **Infraestrutura de produção.** Plano pago no Render (sem a pausa por inatividade)
   e no n8n; fila para processar várias tabelas sem esbarrar no limite de uma extração
   por vez, com processamento assíncrono (recebe, enfileira e avisa ao terminar), que
   também permite usar um modelo maior sem o limite de cerca de 100 s do webhook
   síncrono; monitoramento e alertas de falha, custo e volume; caixa de e-mail própria
   para receber as tabelas.
7. **Mais fornecedores.** Montar um gabarito para cada novo layout e acompanhar o
   acerto por fornecedor antes de reduzir a revisão humana.

## Arquivos

| Arquivo | Papel |
|---|---|
| `api.py` | API (FastAPI) chamada pelo n8n |
| `extrair.py` | Linha de comando e geração da planilha |
| `llm.py` | Chamada à IA, prompt e cálculo de custo |
| `schema.py` | Formato de saída exigido da IA |
| `regras.py` | Erratas, promoções, validações e cobertura |
| `avaliar.py` | Precisão contra gabarito |
| `n8n/` | Fluxos n8n para importar (Gmail, webhook e local) |
| `testes/` | Testes da API, das regras (erros simulados da IA) e dos fluxos n8n |
| `fixtures/` | Leitura gravada do PDF de exemplo |
| `gabarito/` | Planilha conferida manualmente |
| `saida/tabela_27_precos.xlsx` | Planilha entregável, gerada pela API publicada |
| `Dockerfile`, `render.yaml` | Imagem e publicação no Render |
| `.github/workflows/testes.yml` | Testes automáticos |
| `docs/ferramentas.md` | Resumo das ferramentas usadas |

## Ferramentas

Resumo em [`docs/ferramentas.md`](docs/ferramentas.md). O código foi escrito com apoio
do Claude (Anthropic).
