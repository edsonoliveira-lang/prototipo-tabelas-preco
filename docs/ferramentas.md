# Ferramentas utilizadas

## Resumo

A solução foi construída com o n8n Cloud na orquestração do processo, recebendo as
tabelas por e-mail no Gmail ou por webhook e devolvendo a planilha ao revisor. A
leitura do PDF é feita por uma API própria, desenvolvida em Python com FastAPI e
publicada em contêiner Docker no Render. Nessa API, o pdfplumber extrai a camada de
texto do documento, o modelo Google Gemini (gemini-3.5-flash-lite) transcreve todas as
páginas, inclusive as escaneadas, em um formato estruturado validado pelo Pydantic, e
regras determinísticas em Python aplicam erratas e promoções e separam os casos que
exigem conferência humana. A planilha é gerada com o openpyxl. A precisão foi medida
com pandas contra um gabarito conferido manualmente, e os testes automatizados, escritos
com pytest, são executados pelo GitHub Actions a cada alteração. O código foi
desenvolvido com o apoio do Claude, da Anthropic.

## Detalhamento por função

### Orquestração e integração

**n8n Cloud.** Plataforma de automação que conduz o processo de ponta a ponta. O fluxo
de operação monitora o Gmail, seleciona o anexo em PDF, chama a API de extração, envia
a planilha ao revisor com o resumo do que precisa de atenção e registra o e-mail como
processado. O fluxo de demonstração recebe o PDF por webhook e responde com a planilha.
As credenciais ficam armazenadas no próprio n8n, fora dos arquivos versionados.

**Gmail.** Canal de entrada das tabelas enviadas pelos fornecedores e de saída das
planilhas e dos avisos ao revisor, com marcadores para identificar as mensagens a
processar e as já processadas.

### Inteligência artificial

**Google Gemini (gemini-3.5-flash-lite), por meio da biblioteca google-genai.** Modelo
multimodal que lê o PDF completo, incluindo páginas digitalizadas como imagem, e
devolve a transcrição em JSON com formato fixo. O modelo apenas transcreve; as decisões
sobre erratas, promoções e validações ficam nas regras determinísticas, o que torna o
resultado auditável. O custo medido foi de R$ 0,09 a R$ 0,13 por tabela.

### API de extração

**Python 3.12.** Linguagem de todo o processamento.

**FastAPI e Uvicorn.** Framework e servidor da API chamada pelo n8n, com autenticação
por token, limite de uma extração simultânea para controle de custo e verificação de
disponibilidade.

**pdfplumber.** Extração da camada de texto do PDF, usada para identificar páginas
escaneadas e para conferir se cada preço transcrito pela IA existe no documento.

**Pydantic.** Definição e validação do formato de dados exigido da IA.

**openpyxl.** Geração da planilha com as abas Preços, Revisão, Resumo e Correções lidas.

**python-dotenv.** Leitura das variáveis de ambiente no ambiente local, mantendo chaves
e tokens fora do código.

### Qualidade

**pandas.** Comparação da planilha gerada com o gabarito conferido manualmente, para
medir a taxa de acerto. No exemplo do case, o acerto foi de 100% dos preços em três
leituras independentes.

**pytest.** Testes automatizados da API, das regras (com erros simulados da IA, como
item omitido, valor trocado, item inventado e valor ilegível) e da estrutura dos fluxos
do n8n.

**GitHub Actions.** Execução automática dos testes a cada envio de código ao
repositório.

### Infraestrutura e publicação

**Docker.** Empacotamento da API em uma imagem enxuta, executada com usuário sem
privilégios administrativos.

**Render.** Hospedagem da API, configurada pelo arquivo render.yaml e atualizada
automaticamente a cada alteração no repositório.

**GitHub.** Repositório público com o código, os fluxos do n8n, a documentação e o
histórico de alterações.

### Apoio ao desenvolvimento

**Claude (Anthropic), por meio do Claude Code.** Assistente de inteligência artificial
utilizado na escrita do código, dos testes, da configuração de publicação e da
documentação, sob a orientação e a validação do autor em cada etapa.
