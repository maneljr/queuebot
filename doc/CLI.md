# Queuebot — Telegram MVP com Python + Telethon

Programa local para observar um supergrupo controlado e enviar uma mensagem
na primeira transição de texto bloqueado para liberado. Simulação é o padrão.
Requer internet: as mensagens passam pelos servidores do Telegram.

## Preparação no Windows (PowerShell)

Configuração e sessão ficam fora do código em `%LOCALAPPDATA%\Queuebot`.
O arquivo `cli.env` contém credenciais locais; não o copie para o repositório.
Em produção, use os Secrets da Vercel conforme SECRETS.md.

Abra um terminal nesta pasta. Use Python 3.12 ou superior:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Path "$env:LOCALAPPDATA\Queuebot" -Force
Copy-Item .env.example "$env:LOCALAPPDATA\Queuebot\cli.env"
```

Alternativa com uv: `uv venv --python 3.12 .venv` e
`uv pip install --python .venv\Scripts\python.exe -r requirements.txt`.

Cadastre uma aplicação em https://my.telegram.org, opção API development tools.
Preencha TELEGRAM_API_ID e TELEGRAM_API_HASH no arquivo privado cli.env. Não compartilhe
credenciais, código de login, senha de duas etapas nem a pasta data: o arquivo
de sessão dá acesso à conta. Nada disso precisa ser enviado no chat.

Use outra conta para administrar um supergrupo privado de testes. A conta
automatizada deve ser membro comum. Desative slow mode para as primeiras rodadas.
O envio aceita o supergrupo de teste explicitamente configurado por ID, público ou privado.
O programa recusa canais de divulgação e participante administrador. A listagem
do comando groups continua mostrando apenas supergrupos privados.

```powershell
.\.venv\Scripts\python.exe main.py login
.\.venv\Scripts\python.exe main.py groups
```

O login solicita telefone, código e senha de duas etapas no terminal. Copie o ID
numérico do grupo listado para TELEGRAM_TEST_GROUP_ID. Preencha TELEGRAM_MESSAGE.
Grupos privados comuns precisam ser convertidos em supergrupos pelas configurações
do Telegram antes de aparecerem nesta lista. O programa não cria nem altera grupos.

## Testar

1. No Telegram, o administrador bloqueia mensagens de texto para os membros.
2. Inicie a simulação e espere a indicação de rodada armada:

```powershell
.\.venv\Scripts\python.exe main.py run --round sim-001
```

3. O administrador libera texto. O terminal deve mostrar o evento e a simulação.
4. Bloqueie de novo e execute uma rodada com envio explícito:

```powershell
.\.venv\Scripts\python.exe main.py run --round envio-001 --send --timeout 300
```

5. Espere a indicação de rodada armada; libere o grupo e confira UMA mensagem no histórico.
6. Repita com identificadores novos para obter 10 rodadas espaçadas.

## Estratégias e comparação

O padrão agora é `optimized`: a leitura inicial ainda consulta a API. Depois,
UpdateChatDefaultBannedRights atualiza os bloqueios gerais em memória, preservando
as restrições individuais. UpdateChannel usa a entidade completa anexada pelo
Telethon ao evento. Entidades mínimas/incompletas, lacunas de versão e mudanças
na participação da própria conta exigem uma consulta de fallback. Versões antigas
de bloqueios gerais são ignoradas quando há versão positiva conhecida.

O cliente processa os updates em sequência, com reconexão automática desativada.
O acesso a `_entities` foi verificado no Telethon 1.45.0; por ser interno, a versão
da dependência está fixada e o código faz fallback se a informação não existir.

Para comparar, execute UMA estratégia por vez, em rodadas novas:

```powershell
# Simulação otimizada (não envia):
.\.venv\Scripts\python.exe main.py run --round opt-sim-001 --strategy optimized
# Envio otimizado:
.\.venv\Scripts\python.exe main.py run --round opt-001 --strategy optimized --send
# Consulta à API em cada evento, como na linha de base:
.\.venv\Scripts\python.exe main.py run --round base-001 --strategy baseline --send
```

As duas estratégias compartilham a mesma sessão, banco e proteção por ID de rodada.
Não execute as duas simultaneamente com essa sessão. Um snapshot do código anterior
e suas métricas está em `versions/python-baseline-1/`; ele serve para auditoria.
Para executar a linha de base, use a flag `--strategy baseline` no programa atual.
Os exemplos acima são comandos separados: cada envio aguarda sua própria rodada.

A reserva da rodada é gravada ANTES de armar. Depois de detectar a abertura,
nenhuma gravação no SQLite precede a chamada ao Telegram: o resultado e as métricas
são gravados após a resposta ou falha. A otimização também remove a consulta
de permissões quando o evento tem informação suficiente, prepara a requisição
antecipadamente e evita imprimir no terminal antes de disparar. Não há ganho de
latência real comprovado para esta revisão até ela ser medida no Telegram.

Se iniciar aberto, não envia: precisa observar fechado e depois aberto. Uma rodada
termina após o primeiro disparo ou após a janela (300 s por padrão). Ctrl+C encerra.
Mudanças durante a leitura inicial podem exigir fechar e abrir novamente depois
da indicação de rodada armada. Não existe agendamento às 21h nesta versão.

## Duplicação, quedas e reinícios

Cada identificador de rodada é reservado no SQLite ANTES de observar o grupo.
Seu uso novamente é recusado, inclusive após reinício ou simulação. Eventos
concorrentes passam por um lock e só podem disparar uma vez. A sessão não deve
ser utilizada por mais de um processo ao mesmo tempo.

Não há retry automático de aplicação, espera automática por FLOOD_WAIT ou
reconexão automática. Em falha, expiração da operação ou queda durante o envio,
o resultado pode ser incerto: confira o histórico manualmente antes de criar
uma nova rodada. Na versão atual, o estado `reserved` pode significar espera ativa
OU execução interrompida, inclusive após um envio que não pôde ser registrado.
A reserva impede reutilização em todos esses casos. `sending` e `armed` pertencem
às versões anteriores e também exigem conferir o histórico após interrupção.
O programa não faz reconciliação automática pelo histórico e não promete entrega
exatamente uma vez em toda falha distribuída. Não apague o banco para repetir um envio.

## Métricas

```powershell
.\.venv\Scripts\python.exe main.py report
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

O relatório fica em %LOCALAPPDATA%/Queuebot/cli/metrics.csv, com uma linha por rodada:

| Coluna | Significado |
|---|---|
| mode / status | Simulação ou envio e resultado |
| strategy | baseline ou optimized; registros antigos recebem baseline |
| persistence_policy | pre_send nas versões anteriores; post_send na atual, para ambas as estratégias |
| event_utc | Instante em que o handler recebeu a atualização relevante |
| check_ms | Verificação das permissões: local ou via rede, conforme permission_source |
| permission_source | event_default_rights / event_channel / fallback_rpc / baseline_rpc |
| permission_rpc_count | Consultas de permissão para avaliar o evento que disparou (0 ou 1); não inclui leitura inicial |
| pre_send_commit_ms | Custo da gravação anterior ao envio nas versões antigas; 0 na atual |
| event_to_send_ms | Evento até a chamada de envio; versões antigas também incluem commit no gatilho |
| send_to_ack_ms | Chamada até a resposta da API; não mede entrega a todos os membros |
| message_id | ID retornado, quando disponível |
| error_type | Classe da falha, sem registrar credenciais |

Intervalos usam relógio monotônico de alta resolução. Horários UTC servem para
correlacionar os registros. Não medimos diretamente o instante da abertura nos
servidores do Telegram nem a chegada do pacote ao socket. As métricas da simulação
não incluem envio. O programa não cria um servidor HTTP nem expõe credenciais.

## Arquitetura e limites desta versão

Telethon 1.45.0, asyncio, SQLite e python-dotenv. Eventos Raw filtrados pelo ID
configurado: UpdateChannel, UpdateChatDefaultBannedRights e UpdateChannelParticipant
da própria conta. Verifica restrições gerais e individuais (incluindo send_plain).
Não há polling contínuo da API. Consulta explícita somente no início, na estratégia
baseline ou quando não é possível avaliar o evento localmente com segurança.

As revisões anteriores faziam um commit no caminho do envio; a atual grava somente
depois da resposta ou falha, além da reserva inicial. Para uma comparação justa,
separe por strategy E persistence_policy. Comparações com
TDLib/outras linguagens devem separar esses custos da linguagem e usar a mesma
região/rede, condições de conexão, política de persistência e definição de métricas.
Compare mediana, p95 e taxa de sucesso em rodadas espaçadas. O histórico anterior
tem apenas dois envios confirmados, insuficientes para uma estimativa estável de p95.
Novos registros distinguem o caminho otimizado do fallback; compare-os separadamente.
Um teste contra envio
manual mostra o resultado daquela rodada; não garante primeiro lugar em outro grupo.

Os testes automatizados são locais, com cliente falso. Login, eventos reais e
envio no Telegram precisam ser validados no seu grupo após configuração.

Fontes: https://docs.telethon.dev/en/stable/ ;
https://core.telegram.org/constructor/updateChannel ;
https://core.telegram.org/method/messages.sendMessage
