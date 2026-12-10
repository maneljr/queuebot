# Queuebot local para um amigo no Windows

Versão pessoal de testes, executada no computador de quem participa da fila. Usa o mesmo `cloud.runner.RoundRunner` do worker para detectar a abertura e enviar. Não precisa de painel web, banco Supabase, Python instalado pelo destinatário ou IDs digitados manualmente. Não usa créditos nem cadastro do produto hospedado; não é uma versão comercial com cobrança protegida.

## Fluxo para quem recebe

1. Receber o ZIP pessoal e escolher **Extrair tudo** no Windows.
2. Abrir a pasta extraída e dar dois cliques em **Iniciar Queuebot**.
3. Informar o telefone, o código mais recente recebido no Telegram e, se solicitada, a senha adicional da conta. Telefones brasileiros com DDD ganham `+55` automaticamente. O código e a senha são digitados no terminal; a senha aparece enquanto é digitada. Não são enviados ao responsável pelo produto.
4. Escolher o grupo pelo número da lista, digitar a mensagem, conferir e pressionar Enter para preparar.
5. Manter a janela aberta, computador ligado sem suspender e internet ativa. Ao liberar as mensagens, o administrador do grupo dispara a condição monitorada. O cliente envia uma vez e encerra a preparação.

Na próxima abertura do programa, o login fica salvo no perfil do Windows. Após conectar, o menu oferece **Continuar com esta conta** (Enter), **Desconectar e conectar outra conta** (2), **Desconectar e sair** (3) e **Sair mantendo o login salvo** (0). A opção 2 encerra a sessão deste cliente local, remove seu login salvo e inicia a autenticação de outra conta na mesma janela. Não encerra as outras sessões do Telegram. Se não houver confirmação da desconexão, o programa interrompe a troca e pede verificar Dispositivos no Telegram. Não é necessário informar código sempre. Fechar a janela cancela a espera; o programa não é um serviço em segundo plano. No modo por evento, o tempo máximo de espera padrão é 12 horas. No modo agendado, o horário informado deve estar nas próximas 24 horas. Ctrl+C permite cancelar.

Só aparecem supergrupos em que a conta seja participante comum. A listagem consulta até 500 diálogos. O grupo precisa estar bloqueado; se já estiver aberto, o programa recusa preparar. O script nunca abre ou fecha grupos, altera permissões ou envia mensagens de sondagem.

Uma segunda instância no mesmo perfil Windows é bloqueada para evitar dois programas usando a mesma sessão local. Isso não impede um envio separado pelo aplicativo web ou por outro dispositivo: use apenas uma preparação por conta/grupo durante a comparação.

## Gerar o pacote pessoal

No ambiente de desenvolvimento Windows x64, com CPython 3.12 e as dependências do projeto instaladas:

```powershell
Set-Location 'D:\projetos\personal\queuebot'
.\.venv\Scripts\python.exe -X utf8 scripts/build_local_package.py
```

O ZIP e sua pasta de origem ficam fora do repositório, em `%LOCALAPPDATA%\Queuebot\packages`. A geração usa o runtime do Python que executou o comando e copia somente os módulos necessários e os arquivos explicitamente permitidos. Não copia `.venv` inteira, diretórios de trabalho, sessões, bancos, `.env` original ou o painel completo. Os metadados e licenças do Python e das dependências acompanham o runtime.

O build lê **somente** `TELEGRAM_API_ID` e `TELEGRAM_API_HASH` da configuração privada existente, ou do ambiente. `--credentials` permite escolher outro arquivo privado. O arquivo `aplicativo.json` gerado acompanha o ZIP e contém essas duas credenciais da aplicação: uma aplicação local precisa acessá-las no computador do destinatário. Portanto, esse ZIP é uma distribuição pessoal privada, não um artefato para publicar no GitHub ou no site. Não há garantia de esconder credenciais de aplicação dentro de um script ou executável. Nenhuma credencial de banco, chave de criptografia, conta de administrador ou sessão Telegram existente acompanha o pacote.

O builder não publica nem envia o ZIP. A origem do código pode continuar pública; o pacote pessoal configurado fica fora do Git. `aplicativo.json` também é ignorado pelo Git.

O pacote funciona sem download adicional no computador do amigo. A validação offline inicia o Python portátil com `-I`, verifica as importações e confirma que runtime, Telethon e cryptg foram resolvidos dentro da pasta distribuída. `version.json` registra versões e hashes dos arquivos de código. Esse teste não autentica uma conta ou envia mensagens.

## Sessão e resultados

Os dados do destinatário ficam em `%LOCALAPPDATA%\QueuebotLocal`, separado do cliente de diagnóstico e do painel:

- `telegram.session`: sessão criada pelo próprio destinatário; não está dentro do ZIP. Trate essa pasta como privada.
- `results/round-*.json`: identificação da execução, grupo, status, versões e métricas. O texto da mensagem não é gravado; só seu hash. Código e senha não são armazenados pelo aplicativo.
- `queuebot.lock`: bloqueio da instância em execução.

O registro de preparação é gravado antes de armar; no trecho de disparo não há escrita em disco. O resultado é salvo após o envio ou encerramento. Timeout/desconexão após uma tentativa pode produzir resultado incerto: não há reenvio automático. Na próxima execução, uma preparação sem conclusão ou um resultado incerto exige conferir o histórico e digitar `CONFERI` antes de continuar.

O login acompanha a política já validada: duas tentativas adicionais somente na autenticação para seguir migração de datacenter; após autenticar, retries de envio são zero, reconexão automática e espera automática de FloodWait ficam desabilitadas. Isso não garante funcionamento durante queda de rede ou suspensão do Windows.

Para revogar a sessão, use **Telegram → Configurações → Dispositivos** e encerre a sessão identificada como Queuebot Local. O pacote não inclui atualização automática.

## Comparar desempenho

Os resultados mostram **evento recebido → início do envio** e **envio → retorno da API**. O script não observa o instante em que o administrador da loja pediu a abertura, nem o instante exato de inserção no servidor. Portanto, esses números sozinhos não medem a posição na fila nem toda a latência de detecção. Não preparar simultaneamente a mesma conta no servidor e no cliente local para tentar comparar: isso pode produzir duas mensagens. Comparações controladas devem alternar execuções nas mesmas condições.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_local_console tests.test_local_package -q
```

Os testes usam contas e eventos simulados. A integração com uma conta real no computador do amigo ainda precisa ser feita por ele. Não foram enviados testes reais ao Telegram durante a criação deste pacote.

## Tentativas agendadas por horário

Após escolher o grupo e digitar a mensagem, o menu oferece **1. Esperar o evento** e **2. Tentativas agendadas para um horário**. O modo 1 continua sendo o padrão. O modo 2 é o de tentativas diretas limitadas; não é um híbrido de dois senders.

No modo 2, informar `20:00` agenda para hoje em **Brasília (America/Sao_Paulo)**. Também aceita segundos (`20:00:30`), `20h` ou data completa (`10/12/2026 20:00`). Horário passado não é transferido silenciosamente para amanhã: deve ser informado novamente com data explícita. A confirmação mostra data, hora e fuso da abertura, além de início e fim da janela, grupo e mensagem. Um horário por preparação; após concluir, a janela precisa ser reaberta para outra preparação.

O pacote inclui `tzdata` e não depende do fuso configurado no Windows para interpretar a entrada. O relógio do computador ainda precisa estar correto. Alteração de relógio maior que 2 s, intervalo anormal maior que 3 s durante a espera (por exemplo suspensão), desconexão ou expiração encerram a preparação em vez de retomar envios automaticamente. Não corrige o relógio ou as configurações de energia do Windows.

O sender resolve a entidade antes de aguardar e cria um único SendMessageRequest com random_id único para a ação. Faz verificação fresca da participação e permissões pouco antes da janela. Não há chamadas de envio antes de **10 s antes do horário previsto**. A janela de iniciar novas tentativas termina **2 minutos depois**, sem pausa adicional entre uma resposta e a próxima tentativa, e com teto absoluto de **10.000 chamadas**. Uma chamada já em voo pode retornar depois do fim da janela; sua resposta é preservada. Não há busy loop ou chamadas paralelas de envio.

Somente recusas explícitas `ChatWriteForbiddenError` ou `ChatSendPlainForbiddenError` permitem repetir, dentro desses limites. Qualquer confirmação encerra o loop. Timeout, erro de conexão ou outra resposta inconclusiva encerram como `uncertain`, sem novo envio. Não existe garantia distribuída absoluta de exatamente uma mensagem: o controle da aplicação impede repetição cega e usa o mecanismo de idempotência da API.

FloodWait, SlowModeWait, FloodPremiumWait e FloodTestPhoneWait encerram a execução. O prazo acrescido de margem de 2 s é salvo por conta em `%LOCALAPPDATA%\QueuebotLocal\send_holds.json` e bloqueia novas preparações tanto por evento quanto por horário. PeerFlood sem duração exige revisão manual da conta. Trocar de modo não contorna a pausa. Não há troca automática de contas para continuar enviando. Falha de leitura do arquivo de retenção impede preparar, em vez de ignorar o estado.

O envio agendado não acrescenta token visível à mensagem. Depois de confirmação da API, uma leitura limitada do histórico procura mensagens da mesma conta e com o mesmo texto posteriores à linha de base capturada antes da janela. Uma correspondência confirma o histórico; mais de uma sinaliza duplicata e exige revisão antes de outra preparação. Histórico incompleto ou indisponível fica explícito, sem fabricar uma confirmação de ausência de duplicatas. A conferência nunca dispara outro envio. Uma confirmação de API já recebida permanece registrada mesmo se a consulta de histórico falhar.

Os registros privados incluem data prevista em UTC, fuso escolhido, janela, tentativas e suas respostas, contagens e métricas; não guardam a senha, código de login, random_id ou texto da mensagem. A preparação é persistida antes de armar e o resultado depois do encerramento; não há escrita de telemetria entre tentativas na janela de sucesso. Uma pausa obrigatória é persistida assim que ocorre o erro de limite. Se fechar abruptamente ou faltar energia durante envio, o registro preparado continua exigindo conferir o grupo antes de outra preparação.

Ctrl+C solicita cancelamento. Se houver uma chamada em voo, aguarda sua resposta limitada antes de desconectar, evitando cancelar e repetir uma mensagem possivelmente aceita. Uma segunda interrupção ou encerramento forçado pode impedir salvar o resultado; por isso existe o registro prévio de preparação.

### Verificações do modo agendado

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_scheduled_sender tests.test_local_console tests.test_local_accounts tests.test_local_package -q
```

Os testes simulam calendário de Brasília, virada de dia, horário passado, janela, envio serial, recusas, idempotência, orçamento, limites, erro de rede, suspensão, mudança de relógio, promoção a administrador e conferência por conta/texto. O build faz smoke test offline com o runtime isolado e os dados de fuso dentro da pasta distribuída. Não foram enviados testes reais ao Telegram durante a criação deste build; os testes reais anteriores foram do harness controlado e não são apresentados como validação deste menu/artefato específico.

### Perfil estendido: sem pausa extra e até 2 minutos após o horário

O perfil atual mantém a janela de tempo como limite principal. Para abertura prevista às 21:00:00 (Brasília), tenta a partir de 20:59:50 e pode iniciar novas chamadas até 21:02:00. Cada chamada aguarda a resposta anterior; sem pausa extra não significa envios paralelos. O teto de 10.000 é apenas uma proteção adicional, não uma meta de chamadas nem garantia de que nunca será atingido em outra rede. A janela não é prorrogada automaticamente.

Só recusa explícita por bloqueio autoriza outra chamada. Confirmação, incerteza, desconexão, expiração ou limitação encerram a preparação. Uma chamada já em voo pode retornar depois de 21:02:00; sua resposta é preservada e não há novo envio para compensar. O mesmo random_id é mantido durante toda a preparação, e o histórico é conferido depois de um sucesso.

Os testes reais anteriores de frequência eram janelas curtas de aproximadamente 10 s. Não foram apresentados como evidência de que uma exposição de até 130 s ficará sem FloodWait. O perfil estendido foi validado com relógio e Telegram simulados, incluindo abertura 90 s atrasada e ausência de abertura até o prazo final. Não foram iniciados envios reais ao criar este build.
