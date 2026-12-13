# Queuebot | instruções para agentes

Comece pelo [índice da wiki](doc/wiki/index.md) e pelas entradas recentes do [histórico](doc/wiki/log.md). Abra as páginas ligadas à tarefa e confira a implementação e os testes correspondentes antes de alterar o produto. Responda em português brasileiro. Use o horário de Brasília ao falar de aberturas.

## Como manter o contexto

Este projeto adapta o padrão [LLM Wiki de Andrej Karpathy](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) ao Git.

- **Fontes.** Use revisões do código, testes, documentação técnica e relatos datados. Preserve as evidências originais. Relatórios brutos, dados de clientes e sessões ficam fora do Git. Na wiki, registre apenas os números necessários, a proveniência, o ambiente e as limitações.
- **Consulta.** Comece no índice. Para comportamento atual, confronte a página com o código da revisão em análise. Confira o ambiente antes de afirmar o que está publicado. Marque separadamente observação, relato, inferência e proposta.
- **Incorporação.** Quando uma tarefa mudar comportamento, decisão ou evidência relevante, atualize as páginas afetadas no mesmo trabalho. Registre motivo, alternativa considerada, consequência, fonte e condição de revisão. Mantenha os links relativos e o índice em dia. Acrescente ao fim de `doc/wiki/log.md` uma entrada datada com a mudança e a validação. Não reescreva o histórico para apagar decisões superadas.
- **Revisão.** Procure links quebrados, páginas órfãs, afirmações incompatíveis, resultados sem amostra e instruções de infraestrutura antigas. Corrija o guia de origem quando cabível. Sinalize dúvidas sem inventar resposta. Mantenha a documentação em `doc/`, com este arquivo de entrada na raiz.

## Restrições que afetam o desenho

- Um worker de produção por banco, uma rodada ativa por cliente e uma chamada de envio por vez. Não rearmar depois de perda de conexão ou reinício. Respeitar pausas do Telegram e não repetir resultado incerto. Consulte [decisões](doc/wiki/decisoes.md).
- Preserve o identificador lógico da mensagem e a liquidação única do crédito. Simulações não enviam nem cobram. Mantenha banco e logs fora do trecho entre recusas.
- O motor agendado é compartilhado pelo servidor e pelo pacote Windows. Confira ambos ao alterar o motor. Métricas de laboratório e de produção têm referências temporais diferentes.
- O repositório é público. Não inclua senhas, telefones, IDs de clientes ou grupos reais, mensagens, sessões, URLs de banco, relatórios privados ou pacotes com chaves. Mantenha o consentimento de contato separado do login.
- Prefira testes offline. Envios reais e mudanças de permissão exigem escopo autorizado e grupo controlado. Antes de atualizar o worker, confira as rodadas e os comandos ativos. Um reinício interrompe preparos.

## Verificação na raiz

Use Python 3.12 com as dependências de `requirements.txt`. Ative o ambiente virtual ou use o executável de `.venv`. Escolha as verificações que cobrem a mudança.

```sh
python -X utf8 -m unittest discover -s tests -t . -q
node --test tests/test_frontend.js tests/test_admin_frontend.js
python -X utf8 scripts/check_secrets.py
git diff --check
```

Em mudanças só de documentação, confira também os links e arquivos novos. Informe o que foi medido, o que ficou local e o que foi publicado. Nunca trate o resultado de um teste simulado como envio real.
