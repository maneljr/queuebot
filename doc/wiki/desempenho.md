# O que sabemos sobre a posição na fila

[Índice](index.md) · [Decisões](decisoes.md) · [Próximo experimento](experimento.md)

## Relato recebido em 13/12/2026

Uma participante informou **47º lugar em um grupo com cerca de 400 membros**, usando o agendamento no servidor. O número de pessoas que efetivamente entraram na fila é desconhecido. Não se pode calcular um percentil competitivo com o total de membros. A posição é um relato do usuário. O banco não registra a classificação da loja.

## Produção desde a atualização de 09/12 até a consulta de 13/12

Fonte privada consultada em modo somente leitura. Recorte de agendamentos reais, sem simulações. Três preparos, dois cancelados antes da primeira chamada e um confirmado. Este último é o único candidato ao relato, sem vínculo independente que confirme a posição.

| Indicador do confirmado | Valor | Interpretação |
| --- | ---: | --- |
| Antecedência do preparo | 14,759 s | Diferença entre horário previsto e criação da rodada |
| Tentativas e recusas | 243 e 242 | Uma chamada confirmada, 242 recusas da lista permitida |
| Duração da chamada aceita | 513,99 ms | Do início da chamada até a resposta recebida pelo cliente |
| Registro do consumo do crédito | +2,035 s | Após o horário combinado, já inclui trabalho local e de persistência |

**Inferência com relógio estável.** O envio aceito começou até aproximadamente 1,521 s depois da hora combinada, possivelmente antes. Subtraímos 513,99 ms dos 2,035 s até o registro do consumo. A primeira tentativa não começa antes de −10 s. Logo, a duração média dos 242 ciclos anteriores tem teto aproximado de (10.000 + 2.035 − 513,99) / 242 = **47,61 ms**. É um limite para a média daquela rodada, sem informação sobre o ciclo mais lento ou o último. O saldo não fornece o instante da abertura.

Na versão original de 09/12, o [motor](../../cloud/scheduled_engine.py) mede cada tentativa em memória. O [executor](../../cloud/scheduled_runner.py) e o [banco](../../cloud/database.py) conservam contagens, duração da chamada aceita e tipo de erro. Não há marca durável da última recusa, da liberação efetiva ou da primeira visualização. A posição 47 não identifica quanto da espera ocorreu no Telegram, no transporte ou no processo local.

## Experimento controlado anterior

Fonte privada reanalisada em 13/12. Cinco blocos pareados em Windows, duas contas, ordem sorteada e aberturas separadas por estratégia. Nesse ensaio havia intervalo mínimo de 500 ms e limite de 32 tentativas. A referência T0 é o início da solicitação de abertura pela administradora. O [observador](../../diagnostics/benchmark.py) registra a chegada da mensagem ao cliente da administradora.

| Par | Vantagem do direto até a administradora observar a mensagem | Vantagem até o remetente receber a confirmação |
| --- | ---: | ---: |
| 1 | 138,253 ms | 155,403 ms |
| 2 | 165,197 ms | 159,592 ms |
| 3 | 82,953 ms | 86,129 ms |
| 4 | 24,764 ms | 24,115 ms |
| 5 | 67,428 ms | 54,048 ms |

Cálculo por par em `trials.jsonl` do ensaio com `paired-comparison.md`. Subtrair `admin_request_ns` de `message_seen_admin_ns` em cada rodada, calcular evento menos direto no mesmo `block_id` e dividir por 1.000.000. Para confirmação usar `action_ack_ns` no lugar da observação. A vantagem mediana até a observação foi **82,953 ms**. Houve 105 chamadas diretas contra 5 reativas, dez mensagens verificadas e nenhuma duplicata observada.

No reativo, a mediana entre o primeiro evento observado e o início do envio foi 0,118 ms. Isso reduz a prioridade de trocar linguagem com base nesse teste. O ensaio não mediu concorrência real, a configuração atual do Droplet ou o instante interno em que o Telegram ordenou a mensagem. Consulte os [limites das métricas](../ANALISE_LATENCIA.md).
