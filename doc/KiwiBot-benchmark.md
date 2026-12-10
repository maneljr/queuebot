# KiwiBot — especificação do benchmark local no Windows

Data: 8 de dezembro de 2026. Documento de requisitos e plano de implementação; não representa código implementado nem resultados medidos.

## 1. Objetivo e origem

Medir, em ambiente local Windows e em grupo privado controlado, quanto tempo o KiwiBot leva para detectar uma condição que permite agir, iniciar a ação e receber sua confirmação. Comparar três estratégias: reativa, ativa limitada e híbrida. Escolher com base em latência, confiabilidade e custo em requisições, respeitando os limites do Telegram.

O pedido atual define: duas sessões Telethon, papéis de administrador e participante, timestamps com `time.perf_counter_ns()` em RAM, pontos T0–T4, request/ack do administrador, métricas, testes, FloodWait, deduplicação e orientações ao Codex. O histórico recuperável da conversa “Cumprimento cordial” contém apenas trechos curtos sobre rodar localmente, adicionar variáveis de tempo e gerar um MD. Não foi possível recuperar uma definição anterior completa de cada ponto temporal ou do gatilho.

Assim, este documento consolida os requisitos explícitos e propõe um protocolo operacional. As definições abaixo devem ser tratadas como proposta verificável, e não como transcrição de decisões ausentes do histórico.

Não há acesso presumido ao código existente. Nenhum arquivo, função, classe, arquitetura ou comportamento atual do KiwiBot foi inspecionado. Os nomes de módulos e comandos deste documento são sugestões para a implementação futura.

## 2. Cenário de referência e fronteira do experimento

O cenário proposto é a abertura de envio em um grupo: o administrador altera a permissão do grupo e o participante tenta enviar uma única mensagem de teste assim que puder. Antes de implementar, o Codex deve confirmar se essa é realmente a condição monitorada pelo KiwiBot. Se o gatilho real for outro, deve adaptar o cenário preservando as fronteiras de medição e registrar a alteração.

Usar um supergrupo privado exclusivo para testes, com duas contas distintas, ambas autorizadas:

| Papel | Responsabilidade |
| --- | --- |
| Sessão admin | Preparar e restaurar o cenário; solicitar a abertura; registrar request/ack da alteração |
| Sessão participante | Executar uma estratégia por vez; detectar a condição; realizar a ação; registrar o resultado |
| Coordenador local | Criar IDs, preparar barreiras, controlar rodadas, manter registros em RAM e exportar resultados |

O participante não deve ser administrador e não deve ter exceções individuais que lhe permitam escrever durante o bloqueio. O preflight deve verificar permissões efetivas, associação ao grupo e capacidade do administrador de alterar a configuração. Registrar slow mode e outras restrições que possam interferir.

Não usar grupos de produção ou participantes externos. Mensagens de teste devem conter um identificador exclusivo e texto neutro. Sessões, credenciais e números de telefone não entram no relatório.

## 3. Execução local no Windows

Preferência inicial: um processo Python com um coordenador e dois clientes Telethon, cada qual com seu arquivo de sessão e conta. Isso simplifica o compartilhamento da linha temporal e da estrutura em memória. A sessão participante deve usar o mesmo caminho de execução entre as três estratégias.

Se a arquitetura real exigir processos separados, registrar essa decisão, medir o custo da comunicação entre processos e preservar timestamps capturados na origem. Não substituir o timestamp de origem pela hora em que o coletor recebeu o registro. A execução em um único computador continua sendo requisito deste benchmark.

Preparação sugerida no PowerShell, após o Codex definir os arquivos reais:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m kiwibot_benchmark preflight --config benchmark.local.json
.\.venv\Scripts\python.exe -m kiwibot_benchmark run --config benchmark.local.json
.\.venv\Scripts\python.exe -m kiwibot_benchmark report --input results\<run_id>
```

Esses comandos descrevem a interface desejada; não indicam que ela já exista. Não executar um nome de módulo inventado contra o projeto sem antes implementá-lo ou adaptar a documentação.

Fixar versões de Python e Telethon no ambiente reprodutível e registrar as versões efetivamente instaladas. Não misturar exemplos de APIs Telethon v1 e v2. Para comparar timestamps entre processos no Windows, exigir CPython 3.10 ou superior e documentar o relógio utilizado.

Autenticar as contas antes da medição. Guardar os arquivos de sessão separadamente, fora do controle de versão. Não abrir o mesmo arquivo de sessão em instâncias concorrentes. Resolver entidades, aquecer conexões e concluir consultas de preparação antes do trecho medido.

## 4. Estratégias comparadas

### 4.1 Reativa

O participante aguarda o evento/update escolhido como sinal de abertura. O handler registra o recebimento, valida o sinal e encaminha a ação pelo mecanismo comum de deduplicação.

Antes da campanha, verificar se a alteração realmente produz um update utilizável pela sessão participante e se o Telethon o expõe pelo mecanismo selecionado. Não presumir que uma mudança de permissão será entregue como `NewMessage`. Se necessário, analisar updates apropriados e usar um handler compatível, sem depender de texto de mensagens de serviço como único contrato.

Se não houver sinal adequado, classificar a estratégia como não suportada naquele cenário ou documentar outro sinal. Não inserir polling silenciosamente e continuar chamando a estratégia de reativa.

### 4.2 Ativa limitada

O participante faz verificações periódicas da condição por uma operação de leitura definida e validada para o cenário. Cada rodada tem intervalo mínimo, janela máxima e orçamento de chamadas. Não usar busy loop.

A consulta precisa observar uma condição suficientemente atual e relevante para a conta participante. Ler permissões padrão sem considerar restrições individuais pode produzir um falso positivo. Documentar a operação exata, cache envolvido e significado do resultado.

O perfil principal usa consulta de leitura e uma ação final. Se o KiwiBot real tentar enviar diretamente até obter sucesso, tratar isso como variante separada de tentativa ativa: maior custo, tratamento distinto de erros e possibilidade de resultado ambíguo. Não misturar suas amostras com as do perfil de leitura.

### 4.3 Híbrida

O participante escuta o mesmo sinal da estratégia reativa e faz as mesmas verificações limitadas do perfil ativo. A primeira confirmação válida disputa o direito de iniciar a ação. O vencedor registra sua origem; o caminho perdedor é cancelado ou encerrado sem nova ação.

No perfil híbrido principal, a verificação periódica inicia no armamento da rodada. Uma versão com atraso inicial pode existir como variante declarada, com atraso registrado. Não alterar esse atraso entre amostras sem identificá-lo como fator experimental.

### 4.4 Comparação justa

Usar as mesmas contas, grupo, operação final, payload, deadlines, validações e coleta nas três estratégias. Executar as estratégias em rodadas separadas; ativá-las simultaneamente alteraria a carga e causaria competição. A concorrência entre evento e consulta é interna apenas ao modo híbrido.

Manter configuração de updates, retries e conexão consistente. Registrar diferenças inevitáveis. Alternar ou sortear a ordem por blocos com seed registrada para reduzir viés de horário, aquecimento e rede.

## 5. Relógio, RAM e fronteiras T0–T4

Todos os timestamps de duração usam `time.perf_counter_ns()`, como inteiros. Calcular diferenças em nanossegundos e converter para milissegundos somente ao relatar: `delta_ms = delta_ns / 1_000_000`.

O relógio tem referência arbitrária; seus valores não são datas. Nanosegundos são a unidade de representação, não uma promessa de resolução ou precisão de um nanossegundo. Usar UTC apenas como metadado de identificação da execução. A documentação do Python descreve o relógio e seu comportamento entre processos no Windows: [time — Python](https://docs.python.org/3/library/time.html#time.perf_counter_ns).

### 5.1 Definição proposta

| Campo | Ponto exato de captura | Significado |
| --- | --- | --- |
| `admin_request_ns` / T0 | Imediatamente antes de invocar/aguardar a chamada Telethon que solicita a abertura | Início local da solicitação; não é a hora em que o servidor alterou o estado |
| `admin_ack_ns` | Imediatamente após a chamada administrativa retornar com sucesso | Resposta local da API ao administrador; não prova entrega do update ao participante |
| T1 / `participant_observed_ns` | Primeira instrução do handler relevante, ou imediatamente após a consulta retornar uma condição elegível | Primeira observação local elegível no caminho vencedor |
| T2 / `action_decision_ns` | Depois de validar a condição e adquirir o direito exclusivo de agir | Decisão de executar a ação naquela rodada |
| T3 / `action_request_ns` | Imediatamente antes de invocar/aguardar a chamada Telethon da ação | Início local da chamada final; não é captura de pacote na rede |
| T4 / `action_ack_ns` | Imediatamente após a chamada final retornar com sucesso | Confirmação local da API, com ID da mensagem/resultado quando disponível |

T0 equivale a `admin_request_ns`; não manter duas capturas diferentes para esses nomes. `admin_ack_ns` é um marco adicional, separado de T1–T4.

No modo reativo, um evento candidato pode se mostrar irrelevante depois da captura. Manter seu timestamp como evento candidato, mas preencher T1 do resultado apenas com o evento que efetivamente sustentou a decisão. No modo ativo, guardar também os inícios e fins das consultas, incluindo respostas negativas. No híbrido, guardar as observações de ambos os caminhos e associar T1–T4 ao vencedor.

O participante pode observar a abertura antes de o administrador receber seu ack. Portanto, `T1 - admin_ack_ns` pode ser negativo e não deve ser descartado por esse motivo. O instante de aplicação no servidor não é diretamente observado; não atribuir a latência exclusivamente ao Telegram ou à rede.

### 5.2 Onde adicionar as variáveis

O Codex deve localizar as fronteiras reais no projeto e inserir capturas:

1. No coordenador/admin, ao redor da chamada que muda o estado: T0 antes e admin ack depois do retorno bem-sucedido.
2. Na entrada do handler relevante, antes de logs e trabalho adicional; ou logo após o retorno da consulta ativa: candidato a T1.
3. No mecanismo compartilhado de validação/deduplicação, ao conceder o direito de agir: T2.
4. Ao redor da chamada final no participante: T3 antes e T4 depois do retorno bem-sucedido.
5. Nos caminhos de erro e cancelamento, capturar o instante e o resultado, sem fabricar um ack de sucesso.

Pseudocódigo ilustrativo das fronteiras, não implementação completa:

```python
from time import perf_counter_ns

trial.admin_request_ns = perf_counter_ns()  # T0
try:
    result = await admin_open_condition()
except Exception as exc:
    trial.admin_error_ns = perf_counter_ns()
    record_admin_failure(exc)
else:
    trial.admin_ack_ns = perf_counter_ns()

# No caminho vencedor, após observar, validar e reservar a rodada:
trial.action_decision_ns = perf_counter_ns()  # T2
trial.action_request_ns = perf_counter_ns()   # T3
try:
    message = await participant_action()
except Exception as exc:
    trial.action_error_ns = perf_counter_ns()
    record_action_failure(exc)
else:
    trial.action_ack_ns = perf_counter_ns()   # T4
    trial.message_id = message.id
```

### 5.3 Coleta em RAM

Criar um registro de rodada e um buffer limitado de eventos antes do trecho medido. Não escrever CSV/JSON, imprimir no console ou formatar relatórios entre T0 e T4. Capturar o timestamp antes de montar mensagens de diagnóstico.

Guardar dados leves em memória e exportar ao encerrar a rodada ou um lote, fora da janela crítica. “Em RAM” aplica-se à telemetria do benchmark: a biblioteca e o sistema operacional ainda podem realizar suas próprias operações de sessão e disco.

Não usar uma lista sem limite para eventos. Definir capacidade e contabilizar overflow; uma perda de telemetria precisa aparecer no relatório. Em encerramento normal ou interrupção controlada, exportar o que houver. Uma queda abrupta pode perder o buffer ainda não persistido; registrar esse compromisso.

## 6. Protocolo de cada rodada

1. Criar `run_id`, `block_id` e `trial_id` exclusivos e escolher a estratégia.
2. Restaurar o estado fechado; esperar a confirmação do administrador e verificar que o participante está efetivamente impedido de agir.
3. Resolver pendências da rodada anterior. Garantir que não exista ação antiga ainda em voo. Verificar a linha de base com leitura, evitando mensagens de sondagem desnecessárias.
4. Armar o participante e confirmar localmente uma barreira de prontidão. Usar coordenação em memória, sem enviar uma mensagem de controle ao grupo como gatilho alternativo.
5. Aguardar um atraso previamente sorteado e registrado para evitar alinhamento artificial com o polling. Registrar observações anteriores a T0 como linha de base; elas não autorizam uma ação.
6. O administrador solicita a abertura e captura T0/admin ack. O instante real de aplicação no servidor permanece desconhecido.
7. O participante detecta a condição conforme a estratégia, valida a rodada e passa pelo mecanismo único de ação, capturando T1–T4.
8. Se ocorrer timeout, erro ou limite, encerrar a rodada com status explícito. Não converter falha em uma latência de sucesso.
9. Parar novas consultas; cancelar e aguardar tarefas controláveis. Resolver qualquer ação em voo antes de iniciar outra rodada. Se seu resultado continuar ambíguo, interromper a campanha para reconciliação.
10. Verificar o resultado e procurar duplicatas fora da janela crítica. Restaurar o grupo, aplicar cooldown e só então iniciar a próxima rodada.

Registrar falha de restauração. Nesse caso, interromper a sequência para não contaminar as próximas amostras. O encerramento deve tentar restaurar a configuração original e exportar os registros, sem esconder falhas de limpeza.

Um update não carrega automaticamente o `trial_id` local. Correlacionar por grupo, tipo e conteúdo da alteração, estado esperado e geração ativa da rodada. Usar barreira, linha de base e validação para reduzir atribuições erradas de updates atrasados. Classificar correlações ambíguas; não aceitar simplesmente “o primeiro update de qualquer tipo”.

## 7. Deduplicação, concorrência e resultados ambíguos

Usar uma máquina de estados por rodada, por exemplo:

```text
PREPARING → ARMED → CLAIMED → ACTION_IN_FLIGHT → SUCCESS
                  ↘ TIMEOUT / ERROR / RATE_LIMITED / CANCELLED
ACTION_IN_FLIGHT → UNKNOWN_OUTCOME (se não houver confirmação conclusiva)
```

A transição que concede o direito de agir deve ser exclusiva e ocorrer antes de qualquer `await` que possa permitir a entrada de outro caminho. Em um único event loop, uma seção sem suspensão pode bastar; se houver múltiplos contextos, usar sincronização apropriada. No híbrido, evento e consulta chamam a mesma função de disputa.

Chave mínima local: `(run_id, trial_id, group_id, action_type)`. Ignorar candidatos de rodadas encerradas. Registrar candidatos repetidos e qual caminho venceu. Uma flag de sucesso colocada só depois do envio não impede dois envios concorrentes.

O objetivo é no máximo uma iniciação de ação pela lógica da aplicação por rodada. Isso não oferece, sozinho, garantia distribuída de exatamente uma mensagem. Se houver timeout ou desconexão após o envio, a ação pode ter sido aceita sem que o ack tenha chegado.

Incluir token único de rodada no payload e usar os mecanismos de idempotência da API quando aplicáveis à operação e versão utilizadas. Registrar a política de retries da biblioteca. Não iniciar um novo envio cego por ter faltado T4. Reconciliar o resultado fora da janela crítica e reportar `UNKNOWN_OUTCOME` enquanto a situação estiver inconclusiva.

Separar candidato duplicado, tentativa adicional de API e mensagem efetivamente duplicada. São contagens diferentes.

## 8. FloodWait, limites e orçamento

Não existe aqui uma taxa universal presumida de chamadas permitidas pelo Telegram. Os limites dependem da operação e do contexto. Intervalos e orçamentos configurados são limites locais de prudência, sem garantia de evitar restrições.

Configurar explicitamente a política de espera automática e retries da versão do Telethon escolhida. O Telethon oferece `flood_sleep_threshold`; sua configuração influencia se uma espera ocorre dentro da chamada ou aparece como erro. O comportamento concorrente dos handlers também depende de `sequential_updates`. Registrar ambos: [TelegramClient — Telethon](https://docs.telethon.dev/en/stable/modules/client.html).

No perfil de observação explícita, preferir desabilitar a espera automática de FloodWait conforme a API da versão instalada, para registrar o evento imediatamente. Em Telethon v1, conferir `FloodWaitError` e o atributo de duração correspondente; não copiar esses nomes para outra versão sem validação.

Ao receber FloodWait ou restrição equivalente:

- Registrar operação, sessão, instante, duração solicitada e orçamento já consumido.
- Parar os caminhos que fariam chamadas afetadas; não alternar contas para contornar a restrição.
- Encerrar a rodada como `RATE_LIMITED` e suspender a campanha por pelo menos o prazo exigido, com pequena margem configurada, ou finalizar a execução.
- Não fazer retry dentro da mesma rodada como se fosse uma amostra normal de baixa latência.
- Preservar o evento nos totais e no relatório. Esperas automáticas inevitáveis devem ser identificadas, com seu tempo incluído na duração observada e apresentadas separadamente.

Toda modalidade ativa deve ter: intervalo mínimo, no máximo uma consulta de condição em voo por participante, máximo de consultas por rodada, janela máxima, orçamento global e cooldown. Contabilizar separadamente consultas de preparação, consultas ativas, mudanças administrativas, ações, verificação e limpeza. Registrar retries conhecidos; uma contagem de chamadas da aplicação pode não revelar todas as transmissões internas da biblioteca.

Não intensificar a carga automaticamente após um resultado bom. A campanha deve parar de forma previsível ao atingir os limites.

## 9. Configuração inicial proposta

Os valores abaixo são um ponto de partida conservador e ajustável para um piloto, não decisões recuperadas do histórico nem limites oficiais do Telegram.

| Parâmetro | Valor inicial proposto | Observação |
| --- | --- | --- |
| Estratégias | reactive, active_limited, hybrid | Uma por rodada |
| Intervalo ativo | 2.000 ms | Configurável; não garante ausência de FloodWait |
| Máximo de consultas ativas | 5 por rodada | Conta tentativas, inclusive falhas |
| Deadline do participante | 10.000 ms após T0 | Prazo absoluto; verificar também antes de cada chamada |
| Máximo de ações da aplicação | 1 por rodada | Sem novo envio automático após resultado ambíguo |
| Atraso entre armamento e T0 | Sorteado entre 500 e 2.500 ms | Usa seed; também consome orçamento ativo |
| Cooldown entre rodadas | 15 s, além de qualquer espera obrigatória | Ajustável conforme o piloto |
| Aquecimento | 2 rodadas por estratégia | Identificadas e separadas da análise principal |
| Piloto medido | 10 rodadas por estratégia | Valida o protocolo; insuficiente para p99 estável |
| Campanha ampliada | Definida após piloto | Orçamento e tamanho registrados antes de começar |
| Concorrência de sondagem | 1 | Sem acumular tarefas de polling |

Esses limites podem encerrar o polling antes do deadline, pois as consultas anteriores a T0 também contam. Registrar o motivo exato de término. Reduzir intervalo ou aumentar amostragem exige nova configuração e nova identificação de execução.

O timeout de uma chamada já em voo não implica que o servidor cancelou sua operação. Separar deadline da rodada, timeout da API e etapa de reconciliação. Não seguir para outra rodada enquanto uma ação anterior puder interferir.

## 10. Métricas e interpretação

### 10.1 Durações por rodada

| Métrica | Fórmula | Interpretação |
| --- | --- | --- |
| RTT administrativo observado | `admin_ack - T0` | Tempo local da chamada administrativa, incluindo efeitos internos da biblioteca |
| Detecção desde a solicitação | `T1 - T0` | Comparação operacional; inclui aplicação remota e entrega/consulta |
| Detecção relativa ao ack admin | `T1 - admin_ack` | Pode ser negativa; não é uma medida pura de propagação |
| Validação e disputa | `T2 - T1` | Custo local até autorizar a ação |
| Preparação da chamada | `T3 - T2` | Custo local após a decisão |
| Chamada final observada | `T4 - T3` | Tempo até o retorno da API da ação |
| Reação até iniciar a ação | `T3 - T0` | Métrica principal sugerida para velocidade de reação |
| Conclusão ponta a ponta | `T4 - T0` | Métrica principal sugerida para ação confirmada |
| Tempo local após observação | `T3 - T1` | Parte mais diretamente ligada ao caminho local |

T4 confirma o retorno da API, não leitura humana nem entrega a todos os membros. Se for necessário observar a mensagem em outra sessão, adicionar um marco separado, como `message_seen_admin_ns`; não redefinir T4 silenciosamente.

### 10.2 Resumo por estratégia e execução

- Total planejado, iniciado, válido, bem-sucedido, timeout, erro, limitado, cancelado e inconclusivo.
- Taxa de sucesso no deadline e proporção de resultado ambíguo, sempre com denominadores.
- p50, p90, p95, mínimo, máximo e média das latências válidas; desvio padrão quando útil.
- p99 somente quando o volume e a incerteza permitirem interpretação; marcar como descritivo/instável em amostra pequena.
- Consultas por rodada, chamadas totais por sucesso e frequência de FloodWait.
- Candidatos duplicados, ações iniciadas, mensagens duplicadas e resultados reconciliados.
- No híbrido, percentual de vitórias por evento e por consulta; custo adicional de polling.
- Tamanho do buffer, eventos perdidos e perturbação local relevante.

Calcular percentis com método declarado e consistente. Não preencher timestamps ausentes com zero. Não excluir silenciosamente outliers, FloodWait ou timeouts. Apresentar latência condicional ao sucesso junto da taxa de sucesso; uma estratégia que só conclui as rodadas fáceis pode parecer artificialmente rápida.

Não tratar timeouts como latências exatas iguais ao deadline. Eles são rodadas sem conclusão observada dentro da janela. Comparar diferenças por blocos e, se o volume justificar, intervalos de confiança com método declarado. Não declarar vantagem quando a diferença é pequena diante da variabilidade.

Registrar versão do Windows, CPU, Python, Telethon, tipo de rede, VPN/proxy se houver, seed, parâmetros e ocorrências como suspensão do computador, reconexão e mudança de rede. Evitar que o Windows suspenda durante a campanha.

## 11. Registros e arquivos de saída

Esquema mínimo de rodada:

```text
schema_version, run_id, block_id, trial_id, strategy, variant, warmup
config_hash, seed, group_alias, status, stop_reason, detection_source
admin_request_ns, admin_ack_ns, admin_error_ns
participant_observed_ns, action_decision_ns, action_request_ns
action_ack_ns, action_error_ns, deadline_ns
poll_count, app_action_count, known_retry_count, duplicate_candidate_count
message_id, duplicate_message_count, reconciliation_status
flood_wait_seconds, error_type, sanitized_error, telemetry_overflow_count
```

Campos sem ocorrência usam `null`, não zero. Guardar nanossegundos como inteiros sem perda; consumidores JavaScript devem receber esses valores como strings decimais ou usar uma estratégia explícita de precisão.

Exportar após as janelas críticas:

- `manifest.json`: ambiente, configuração, versões, relógio e definições dos pontos.
- `trials.jsonl`: registros completos das rodadas, incluindo falhas.
- `events.jsonl`: candidatos, consultas, mudanças de estado, restrições e reconciliações.
- `trials.csv`: visão tabular com deltas em milissegundos e unidades nos nomes.
- `summary.md`: comparação, limitações e recomendação baseada em evidências.

Manter aliases para contas e grupo nos arquivos compartilháveis. Não exportar credenciais, arquivos de sessão, tokens, telefones ou conteúdo alheio ao teste. Não publicar automaticamente resultados.

## 12. Testes necessários

### 12.1 Sem Telegram real

Usar adaptadores simulados e relógio controlável para testar comportamentos, não apenas repetir o código da implementação:

1. Evento primeiro, consulta primeiro e chegada simultânea: o híbrido inicia uma única ação e atribui T1 ao vencedor.
2. Update repetido e update atrasado de rodada anterior: sem novo envio e sem associação silenciosa à rodada atual.
3. Resposta negativa seguida de positiva: polling respeita intervalo, orçamento e deadline, sem consultas concorrentes.
4. Timeout antes da ação: nenhum envio posterior à expiração; tarefas terminam sem contaminar a próxima rodada.
5. Ack administrativo posterior a T1: delta relativo ao ack negativo é preservado.
6. Erro administrativo: rodada falha e o participante não continua agindo como se a abertura estivesse confirmada.
7. FloodWait em admin, consulta e ação: registro completo, suspensão correta e nenhum retry agressivo.
8. Timeout após envio potencialmente aceito: status inconclusivo, sem reenvio cego e com reconciliação separada.
9. Exportação: `null`, precisão dos nanossegundos, falhas, percentis e denominadores preservados.
10. Interrupção e overflow: limpeza controlada, telemetria parcial identificada e nenhuma falsa amostra de sucesso.

### 12.2 Integração no grupo privado

1. Validar identidades e permissões efetivas; confirmar que o participante bloqueado realmente não tem exceção.
2. Confirmar qual sinal chega ao participante quando a condição muda e como filtrá-lo.
3. Executar uma rodada de cada estratégia com limites amplos de tempo e carga baixa.
4. Confirmar uma única mensagem por rodada e correspondência do token/ID.
5. Executar o piloto alternando estratégias, revisar registros e só então planejar a campanha maior.

Não provocar FloodWait deliberadamente para validar o tratamento; simular esse erro nos testes e registrar ocorrências naturais. Nenhum resultado do ambiente simulado deve ser apresentado como latência real do Telegram.

### 12.3 Efeito da instrumentação

Medir localmente o custo de capturar o relógio e anexar um registro leve ao buffer. Documentar o resultado e manter a mesma instrumentação entre estratégias. Não subtrair automaticamente esse custo das amostras de rede.

## 13. Critérios de aceitação e escolha

### 13.1 Implementação pronta

- Executa localmente no Windows com duas contas/sessões distintas e grupo privado configurável.
- Faz preflight e não presume código, credenciais, grupo ou permissões disponíveis.
- Implementa os três modos com operação final comum e identifica variantes.
- Captura T0–T4 e admin request/ack nas fronteiras definidas, com erros e ausências explícitos.
- Mantém a coleta do trecho crítico em RAM, com capacidade limitada e exportação posterior.
- Aplica deduplicação antes do envio e trata resultado ambíguo sem ação duplicada cega.
- Respeita intervalos, orçamento, deadline e FloodWait; encerra e restaura de forma controlada.
- Passa pelos testes relevantes e produz arquivos reproduzíveis com versões e parâmetros.
- Documenta o que foi implementado, simulado e efetivamente medido.

### 13.2 Estratégia recomendada

Definir antes da campanha as metas numéricas do produto: sucesso mínimo no deadline, p95 máximo de reação/conclusão, orçamento de requisições e tolerância a duplicatas. Esses valores não estão disponíveis no histórico recuperado e não devem ser inventados como requisitos já aprovados.

Primeiro exigir correção: nenhuma duplicação produzida pela aplicação nos testes, estados consistentes e ausência de violações dos limites configurados. Depois comparar taxa de sucesso, p95 de T3−T0 e T4−T0, custo por sucesso e restrições observadas.

Escolher a reativa se cumprir as metas com menor custo. Recomendar híbrida se a melhora de confiabilidade ou latência justificar seu custo adicional. Recomendar ativa limitada apenas se o sinal reativo não estiver disponível ou os dados sustentarem sua vantagem dentro do orçamento. Essas são regras de decisão propostas, não resultados prévios.

Se nenhuma estratégia satisfizer as metas, registrar isso. Não reduzir restrições nem aumentar carga automaticamente para declarar uma vencedora.

## 14. Instruções para entregar ao Codex

> Implemente um benchmark local Windows para o KiwiBot seguindo este documento. Não presuma acesso ao código existente. Primeiro verifique o workspace e suas instruções locais. Se o projeto estiver disponível, identifique os pontos reais de integração e descreva o mapeamento antes de editar. Se não estiver, produza um harness independente com adaptadores explícitos e documente como conectá-lo; não afirme ter alterado ou testado o KiwiBot real.
>
> Confirme o gatilho funcional: a proposta deste documento é o administrador liberar envio em grupo privado e o participante enviar uma mensagem única de teste. Se o comportamento real for diferente, solicite apenas a informação indispensável e continue com os componentes independentes. Não adivinhe o gatilho nem declare um update específico sem verificá-lo.
>
> Use duas contas distintas e dois clientes Telethon com sessões separadas. Implemente os modos reativo, ativo limitado e híbrido, um modo por rodada. Centralize a validação, a disputa pelo direito de agir e o envio final. Configure intervalo, janela, orçamento, cooldown e limites globais.
>
> Capture todos os tempos com perf_counter_ns em RAM: T0/admin request antes da chamada de abertura; admin ack depois do retorno bem-sucedido; T1 na observação elegível do caminho vencedor; T2 na decisão exclusiva; T3 antes da chamada final; T4 após seu retorno bem-sucedido. Registre erros e chamadas inconclusivas separadamente. Não confunda retorno da biblioteca com timestamp do servidor ou entrega a todos os membros.
>
> Evite console e gravação de telemetria no trecho crítico. Use buffers limitados, mantenha falhas e timeouts no dataset e exporte manifest, rodadas, eventos, CSV e resumo após as janelas medidas. Garanta precisão dos inteiros e ausência de segredos nos arquivos compartilháveis.
>
> Trate FloodWait conforme a versão instalada do Telethon, registre esperas e retries, respeite o prazo e suspenda a campanha quando necessário. Não contorne restrições nem use reenvio cego em resultado ambíguo. Reconcilie antes da próxima rodada e restaure o estado original do grupo quando possível.
>
> Entregue os testes de concorrência, timeout, deduplicação, FloodWait simulado e exportação; instruções reais de instalação e execução no PowerShell; configuração de exemplo sem segredos; e mapeamento dos pontos instrumentados. Valide no Telegram somente com credenciais e grupo autorizados disponíveis. Se não puder executar integração, deixe essa limitação explícita.
>
> Na entrega, separe fatos observados de propostas e simulações. Informe arquivos alterados, verificações executadas e pendências. Não fabrique resultados, percentis ou melhorias de desempenho. Solicite as metas numéricas antes de declarar uma estratégia apta para o produto.

## 15. Pendências que não impedem preparar o harness

- Confirmar o gatilho real e a ação final do KiwiBot.
- Disponibilizar o código, caso se deseje integração no projeto existente.
- Informar versões/arquitetura atuais, se houver restrições de compatibilidade.
- Configurar localmente credenciais, sessões e grupo privado; não colar segredos em documentação.
- Definir metas numéricas e orçamento da campanha ampliada após o piloto.

Até essas pendências serem resolvidas, é possível construir e testar a coordenação, os registros em RAM, os cálculos, os adaptadores simulados, a deduplicação e a exportação. A validação do sinal real e os resultados de latência permanecem pendentes de execução autorizada no ambiente real.
