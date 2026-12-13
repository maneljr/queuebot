# Como investigar uma posição melhor

[Índice](index.md) · [Linha de base](desempenho.md) · [Protocolo controlado](../BENCHMARK_WINDOWS.md)

**Atualização de 13/12/2026.** As três primeiras medições estão implementadas para novos agendamentos no [painel administrativo](../ADMIN.md). A comparação controlada continua pendente. Primeiro separar atrasos que podemos reduzir de atrasos que só conseguimos observar. A meta de produto é melhorar a posição válida em aberturas comparáveis, sem duplicatas ou aumento de restrições.

## Medir sem interferir no disparo

O [motor](../../cloud/scheduled_engine.py) já mede o início e o fim das tentativas. Ao terminar a rodada, resumir os dados em memória antes de salvar. Preservar valor ausente quando não houve recusa ou confirmação.

| Pergunta | Medida sugerida | Decisão que permite |
| --- | --- | --- |
| A conferência acabou a tempo? | Primeiro início menos início previsto da janela | Se houver atraso recorrente, antecipar apenas a conferência e repetir a comparação |
| A aplicação ficou parada após a recusa? | Início seguinte menos retorno da recusa anterior, incluindo o último par, mediana e p95 | Se o intervalo local crescer com a carga, investigar tarefas bloqueantes no worker |
| A maior parte do ciclo foi aguardar a resposta? | Duração das recusas, mediana, p95 e última recusa separada | Se dominar o ciclo, comparar o ambiente de execução mantendo a mesma conta e o mesmo protocolo |
| A mensagem apareceu cedo para outra conta? | Observação pela conta administradora menos T0 no mesmo relógio monotônico | Comparar modos sem confundir confirmação com posição |
| A posição da loja mudou? | Posição válida relatada, número de participantes efetivos se conhecido e critério de contagem | Comparar o mesmo grupo em várias aberturas, separando testes e simulações |

Salvar apenas os resumos necessários depois da rodada. Não introduzir nova consulta por tentativa. Evitar gravar conteúdo de terceiros ou dados pessoais. Não comparar marcas monotônicas de máquinas diferentes. Uma observação do evento por um cliente também sofre atraso.

## Desenho da comparação

1. Em grupo controlado, usar contas de teste distintas para administração e participação. Rodar os dois modos em aberturas separadas, com ordem alternada ou sorteada por bloco. Evitar que o mesmo envio seja disputado por dois executores.
2. Fixar conta, local de execução e versão ao comparar modos. Variar apenas um fator por estudo. Registrar hora prevista, pedido de abertura, primeira observação, contagens, falhas e pausas. Incluir aberturas tardias e cancelamento nos testes offline.
3. Comparar diferenças dentro do par. Relatar todos os resultados, mediana e dispersão. Cinco pares servem de piloto. Não selecionar só confirmações rápidas nem comparar posições de lojas diferentes como se fossem equivalentes.
4. Parar diante de limitação do Telegram, duplicata ou resultado incerto. Conferir o histórico autorizado antes de nova rodada. Não elevar a frequência nem ativar envios simultâneos como substituto para medir o atraso.
5. Validar qualquer melhoria laboratorial com posições relatadas em participações normais no mesmo grupo. Registrar a data, versão, modo, tamanho da amostra, critério de fila e possíveis mudanças nas regras. Incorporar o resultado em [desempenho](desempenho.md) e [histórico](log.md).

## Consulta de referência

Consulta agregada de leitura para PostgreSQL. Use uma sessão autorizada e ajuste o recorte em Brasília. A data é do agendamento, não da liquidação. As medianas de confirmação excluem rodadas sem resposta confirmada. A contagem mantém cancelamentos e falhas separados.

```sql
SELECT r.status, count(*) AS rodadas,
       sum(s.attempt_count) AS chamadas, sum(s.refusal_count) AS recusas,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY r.send_to_ack_ms)
         FILTER (WHERE r.status = 'confirmed') AS mediana_confirmacao_ms,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY e.created_at - s.scheduled_for)
         FILTER (WHERE r.status = 'confirmed') AS mediana_consumo_apos_horario_s
FROM qb_rounds r
JOIN qb_round_schedules s ON s.round_id = r.id
LEFT JOIN qb_credit_events e ON e.round_id = r.id AND e.kind = 'consumed'
WHERE r.send AND s.scheduled_for >= extract(epoch FROM timestamptz '2026-12-09 00:00:00-03')
  AND s.scheduled_for < extract(epoch FROM timestamptz '2026-12-14 00:00:00-03')
GROUP BY r.status;
```

O consumo do crédito é posterior à confirmação. Pode faltar em contas sem cobrança e não substitui um relógio de abertura.
