# Benchmark do Queuebot no Windows

Implementação da proposta [KiwiBot-benchmark.md](KiwiBot-benchmark.md), isolada em `diagnostics`. Não altera estratégia, créditos, banco ou execução do worker em produção. O nome do produto continua Queuebot.

## Mapeamento para o código existente

O gatilho real já é abertura de envio em supergrupo. `cloud/runner.py:RoundRunner.handle` recebe updates Raw, aplica `PermissionState`, valida permissões com `core.text_allowed` e envia `messages.SendMessageRequest` pré-construído. `diagnostics/queue_probe.py` já possuía sessões próprias, T0/ack administrativo e callback do participante.

O novo `diagnostics/benchmark.py` reutiliza `client_for`, os caminhos privados, `core.text_allowed` e o mesmo tipo de request final. Usa um coordenador próprio em `benchmark_engine.py`: o `RoundRunner` não possui polling nem todos os pontos temporais do protocolo e sua persistência não deve entrar nesse experimento. Portanto, o resultado compara as três estratégias do harness e o caminho comum de envio Telethon; não mede integralmente o worker de produção.

| Marco | Local real |
| --- | --- |
| T0/admin_request_ns | callback `before` de `TelegramAdapter.open`, imediatamente antes de invocar Telethon em `rpc.invoke` |
| admin_ack_ns | callback `after`, usando a captura imediatamente após retorno Telethon |
| T1/evento | primeira instrução de `TelegramAdapter.handle`, aproveitada somente para candidato elegível |
| T1/consulta | captura em `rpc.invoke` após `channels.GetChannelsRequest` retornar, antes da validação local |
| T2 | `Coordinator.candidate`, depois de validação e disputa exclusiva sem await |
| T3 | callback `before` de `TelegramAdapter.send`, antes da chamada Telethon final |
| T4 | callback `after` da mesma chamada, somente após retorno bem-sucedido |

T0 não é aplicação no servidor. T4 não mede leitura por terceiros ou posição no grupo. O delta T1−ack administrativo pode ser negativo. Os relógios são compartilhados por dois clientes em um processo CPython 3.12, com versões e resolução registradas no manifesto. A precisão do relógio não é prometida pela unidade nanossegundo.

## Instalação e sessões privadas

PowerShell, na pasta do projeto:

```powershell
Set-Location 'D:\projetos\personal\queuebot'
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

$privateDir = Join-Path $env:LOCALAPPDATA 'Queuebot'
New-Item -ItemType Directory -Force -Path $privateDir | Out-Null
Copy-Item '.\diagnostics\benchmark.example.json' (Join-Path $privateDir 'benchmark.local.json')
notepad (Join-Path $privateDir 'benchmark.local.json')
```

No JSON privado, troque `group_id` pelo ID de um **supergrupo privado exclusivo para testes**. Preencha `network` e `vpn_proxy` com descrições genéricas, sem nomes, IPs ou segredos. A configuração é estrita: campos desconhecidos são rejeitados. O exemplo é público e não contém credenciais.

As credenciais já utilizadas no Queuebot podem continuar em `%LOCALAPPDATA%\Queuebot\cloud.env`. O benchmark lê **somente** `TELEGRAM_API_ID` e `TELEGRAM_API_HASH` desse arquivo (ou do ambiente); não consulta o banco nem utiliza sessões de clientes do produto. Opcionalmente use `--credentials 'C:\pasta-privada\telegram.env'`. Nunca copie `.env` ou sessões para o Git.

Autentique duas contas distintas, digitando telefone, código e eventual senha diretamente no terminal:

```powershell
.\.venv\Scripts\python.exe -m diagnostics.queue_probe login --session controle
.\.venv\Scripts\python.exe -m diagnostics.queue_probe login --session participante-1
```

`controle` deve administrar o grupo e poder alterar permissões. `participante-1` precisa ser membro comum, sem exceções ou restrições individuais. Desative slow mode e cobrança por mensagem. As sessões ficam em `%LOCALAPPDATA%\Queuebot\diagnostics\sessions`, fora do repositório. Não execute login, queue_probe, outro cliente ou outro programa simultaneamente com essas mesmas sessões. O novo CLI bloqueia o uso concorrente por outra instância desse benchmark; ferramentas antigas não participam desse bloqueio.

## Conferência sem alterar o grupo

```powershell
.\.venv\Scripts\python.exe -m diagnostics.benchmark preflight --config "$privateDir\benchmark.local.json"
```

Verifica autenticação, contas diferentes, supergrupo privado presente nos diálogos das duas contas, permissões administrativas, associação comum do participante, restrições e slow mode. Resolve entidades via RPCs paginadas, sem presumir access hash em cache. Não abre/fecha grupo nem envia mensagem. O sinal reativo é validado na preparação da execução real, pois essa validação exige mudar permissões.

## Executar o piloto

```powershell
.\.venv\Scripts\python.exe -m diagnostics.benchmark run --config "$privateDir\benchmark.local.json" --controlled-group
```

Esse comando **altera permissões e envia mensagens reais de teste**. Não habilite envios do Queuebot de produção nesse grupo durante a campanha. Impeça a suspensão do Windows pelas configurações de energia e mantenha rede e VPN estáveis. A opção `--controlled-group` autoriza as mudanças, sem perguntas entre rodadas.

O padrão executa 2 blocos de aquecimento + 10 medidos; cada bloco tem uma rodada por estratégia em ordem sorteada com seed. São **36 rodadas e até 36 mensagens**, além das mudanças de permissões e leituras. Para conferir a integração com carga menor primeiro, configure `warmup_blocks: 0`, `measured_blocks: 1` no JSON privado. Isso dá uma rodada por estratégia, sem produzir dados suficientes para escolher uma vencedora.

Antes de cada rodada, faz uma transição aberta→fechada observável, se necessário; espera o update fechado e confirma o bloqueio via leitura fresca. Isso pode incluir uma abertura adicional de preparação, sem mensagem. Na janela medida o participante arma, aguarda atraso sorteado (500–2500 ms), o administrador abre e o vencedor envia uma vez. Restaura o bloqueio depois da conferência, espera cooldown e ao encerrar tenta restaurar **todas** as permissões padrão originais. Não restaura mensagens, que permanecem no grupo de teste.

- **reactive**: somente `UpdateChatDefaultBannedRights` do grupo. Versões positivas usam sequência contígua; no supergrupo validado, abertura e fechamento chegaram com `version=0`, então usamos a transição de estado após a barreira de fechamento observada. Não faz fallback silencioso para polling. Sinal ausente, incompleto ou ambíguo interrompe a campanha e fica registrado.
- **active_limited**: `channels.GetChannelsRequest`, sem cache de entidade para decidir. Usa permissões padrão + `banned_rights` da conta e estado de associação; a ausência de restrição individual é reconferida antes da rodada. Nunca tenta enviar repetidamente para sondar a abertura.
- **hybrid**: mesmo evento e mesma leitura; primeira observação elegível disputa a mesma seção sem suspensão. Um request com `random_id` único é criado antes de T0. O perdedor não inicia outro envio.

Polling começa no armamento. Leituras anteriores a T0 consomem orçamento, mas não autorizam envio. Intervalo mínimo local padrão 2 s, máximo 5 consultas por rodada, uma consulta em voo, deadline 10 s após T0, timeout por API 15 s. O timeout da chamada final é separado do deadline: ack tardio é preservado e não conta como sucesso no prazo. Há orçamento global de 1000 chamadas normais e reserva separada de 8 chamadas de limpeza. São limites locais, **não** limites oficiais ou garantias contra FloodWait.

Em FloodWait/SlowModeWait a campanha para; nenhum retry ou troca de contas contorna a restrição. O cliente afetado permanece bloqueado pelo prazo exigido + margem configurada, inclusive para limpeza. Se isso impedir restaurar o grupo, o manifesto informa `deferred_rate_limit` e o prazo; confira manualmente após a espera. Não há retomada automática.

Timeout/desconexão após início do envio é `UNKNOWN_OUTCOME`, sem reenvio. A conferência procura o token da rodada no histórico fora da janela crítica; ausência não prova recusa. Mesmo quando a mensagem é encontrada, o timestamp T4 continua ausente e a campanha é encerrada para revisão. Janela com 100 mensagens é incompleta e também exige revisão. Duplicatas encontradas interrompem a campanha. Não há garantia distribuída de exatamente uma mensagem; há no máximo uma iniciação pela aplicação e um random_id por rodada.

## Saídas e análise

Pasta privada `%LOCALAPPDATA%\Queuebot\diagnostics\benchmark-results\<run_id>`:

- `manifest.json`: ambiente, parâmetros públicos e hash, seed, sequência planejada, relógio, custo sintético de instrumentação, chamadas, erros de limite e restauração.
- `trials.jsonl` e `events.jsonl`: todos os estados e eventos, incluindo falhas e aquecimento; `*_ns` como strings decimais para preservar inteiros em JavaScript. Ausências são `null`.
- `trials.csv`: registros e deltas com unidade ms, sem converter timestamps em float.
- `summary.md` e `summary.json`: denominadores, sucesso no deadline, estados, chamadas, vitórias, duplicatas, perdas de telemetria e p50/p90/p95 nearest rank. Comparações pareadas por bloco no resumo; sem exclusão automática de outliers e sem p99 instável.

O exportador usa aliases, não exporta números de telefone, identidades, access hashes, random_id, credenciais ou conteúdo do grupo. IDs das mensagens de teste são preservados para conferência. `network`/`vpn_proxy` vêm do seu preenchimento manual. Não há publicação automática. Telemetria fica em RAM com limite por rodada e contador de overflow; a biblioteca pode fazer I/O de sessão. Arquivos/console do harness só são usados fora da janela crítica, logs de bibliotecas são desabilitados no CLI. Uma queda abrupta pode perder a rodada em andamento; rodadas finalizadas são exportadas individualmente. Ctrl+C tenta aguardar envio em voo, parar tarefas, restaurar permissões e exportar. Uma segunda interrupção/queda abrupta pode impedir essa limpeza.

Regerar resumo sem Telegram:

```powershell
.\.venv\Scripts\python.exe -m diagnostics.benchmark report --input "$privateDir\diagnostics\benchmark-results\<run_id>"
.\.venv\Scripts\python.exe -m diagnostics.benchmark instrumentation
```

O último comando mede somente custo sintético local de leitura do relógio + buffer leve. Não é latência do Telegram e não é subtraído das medições reais. O custo também é registrado por execução. Não detectamos diretamente suspensão do Windows ou troca de rede sem desconexão; anote essas ocorrências na avaliação e repita a campanha com identificação própria, sem apagar falhas.

## Validação e pendências

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_benchmark -v
```

Os testes simulam concorrência, atualização atrasada, orçamento, deadline, FloodWait, conexão com resultado ambíguo, buffer e exportação. Não representam latência real. A integração real exige duas sessões autenticadas no Windows e um grupo privado autorizado. Após a implementação, um piloto real de três rodadas foi concluído no Windows, com uma mensagem conferida por rodada, sem duplicatas e restauração verificada. Os relatórios reais ficam na pasta privada de resultados, fora do Git. Uma amostra por estratégia valida a integração, sem demonstrar uma vencedora.

Antes de recomendar alteração no produto, definir taxa mínima de sucesso no prazo, p95 aceitável e orçamento máximo de consultas. O benchmark não promove estratégias automaticamente nem altera parâmetros de produção. Retorno da API e posição na fila continuam sendo medidas diferentes.

Referências: [Telethon 1.45: configuração de clientes](https://docs.telethon.dev/en/stable/modules/client.html), [Python 3.12: perf_counter_ns](https://docs.python.org/3.12/library/time.html#time.perf_counter_ns). As assinaturas das RPCs também foram conferidas na versão 1.45.0 instalada no projeto.

## Particularidades verificadas na integração

No grupo controlado, `UpdateChatDefaultBannedRights.version` foi zero tanto para abrir quanto para fechar. Zero não fornece uma versão de servidor para deduplicar. O harness registra `zero_version_barrier` no manifesto, exige abertura e fechamento observados antes de armar, confirma permissões por RPC e deduplica estados repetidos. A rodada fica vinculada ao fechamento observado e à geração local. Isso depende do grupo isolado e das alterações sequenciais controladas: um update não contém o trial_id, e alterações externas concorrentes não são um cenário suportado. Não afirmamos eliminar toda ambiguidade de eventos antigos com version=0.

Durante restauração, `ChatNotModifiedError` significa que a alteração pedida já estava aplicada; não é tratado como ack fabricado. A leitura fresca seguinte ainda precisa confirmar todas as permissões originais. Mensagens de validação próprias do benchmark são exibidas no terminal; texto bruto de erros RPC não é exportado.

## Investigação de evento, transporte e espera

`observation_grace_ms` (0 por padrão; máximo 5000) mantém o observador híbrido após o vencedor, sem nova ação, para registrar a consulta perdedora. `first_event_observed_ns` e `first_poll_observed_ns` são independentes de T1 do vencedor; o modo ativo registra evento sem usá-lo para autorizar envio. Consultas adicionais de observação são contadas e identificam a variante. Janela insuficiente conserva null.

A sessão administradora captura `message_seen_admin_ns` quando recebe a mensagem com token exclusivo. Isso é uma observação por outro cliente, não a inserção exata no servidor. O tracing do sender captura entrada, enfileiramento e callback da Future, sem prometer timestamp de socket. O tracing só reconhece a versão Telethon fixada.

`transport` aceita `full` ou `abridged`. Não muda retries, contas ou conteúdo da ação. `strategies` permite uma lista explícita de modos para estudos dedicados; alterar essa lista, intervalos ou tempos exige execução e configuração identificadas. O atraso sorteado pode ir até 120 s, para estudar inatividade; consultas anteriores a T0 continuam consumindo orçamento.

Envio com o grupo já aberto, usando JSON privado e limites próprios:

```powershell
.\.venv\Scripts\python.exe -m diagnostics.benchmark baseline --config "$privateDir\benchmark.local.json" --controlled-group
```

Essa modalidade abre o grupo, faz uma ação por rodada e restaura as permissões. Não inventa T0 de abertura: reação e conclusão desde abertura ficam null; mede T3–T4 e a observação administrativa. O relatório separa `already_open` das estratégias de abertura.

Ping e leituras sem enviar mensagens ou alterar o grupo:

```powershell
.\.venv\Scripts\python.exe -m diagnostics.latency_probe --config "$privateDir\benchmark.local.json" --samples 5
```

São cinco amostras de cada operação: ping do participante, updates.GetState, channels.GetChannels e ping do administrador. Há pausa de 2 s entre conjuntos, orçamento e parada em FloodWait. Saída privada em `rpc-probe-<id>/rpc-probe.json`, sem respostas brutas da API. Os resultados não isolam processamento remoto de todos os custos de transporte/biblioteca.

Foi concluído um estudo local ampliado: comparação aleatória por blocos, baseline de envio aberto, comparação de transportes, espera de 60 s com e sem consultas e ping/RPCs. Os datasets e a análise consolidada permanecem fora do Git. Não houve comparação controlada no Droplet ou teste de posição sob concorrência. As amostras pequenas de transporte/inatividade são exploratórias; não justificam promoção automática de uma estratégia.
