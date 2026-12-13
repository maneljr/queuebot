# Teste controlado de tentativas diretas antes da abertura

O cliente pessoal e o worker de produção continuam reativos. O experimento é independente, em `diagnostics.direct_send`, usando duas sessões de diagnóstico já autenticadas, a mesma validação de permissões e o mesmo tipo de request final. Não usa créditos, banco, sessões do painel ou configuração do pacote pessoal.

## Protocolo

O administrador controla o supergrupo privado; o participante é uma conta comum sem restrição individual. O preflight existente verifica associação, privacidade, permissões e slow mode. Se o grupo estiver aberto, a preparação fecha o grupo antes da calibração. Ao terminar, restaura as permissões originais e verifica por leitura fresca; portanto, um grupo encontrado aberto termina aberto.

Primeiro executa 3 chamadas de calibração com o grupo fechado, separadas por 1 s. Apenas `ChatWriteForbiddenError` e `ChatSendPlainForbiddenError` autorizam continuar o protocolo. Outros erros encerram a execução. Essa allowlist só é usada após validar o cenário isolado; os códigos não provam isoladamente que a única causa seja o bloqueio padrão em qualquer grupo.

Depois sorteia a ordem de duas estratégias em cada bloco:

- **reactive**: espera o evento e faz uma chamada final.
- **direct_send**: inicia tentativas cerca de 5 s antes da abertura esperada, com no mínimo 500 ms entre os inícios, no máximo 22 tentativas e uma em voo. Só repete após recusa explícita da allowlist. O evento é observado, mas nunca inicia um sender adicional.

O administrador abre após atraso nominal de 5 s com jitter sorteado de ±250 ms. A variação evita que o experimento beneficie artificialmente tentativas alinhadas ao mesmo milissegundo. Estratégias do mesmo bloco usam o mesmo atraso definido; são rodadas separadas, sem competição simultânea. Janela de novas tentativas termina aproximadamente 5 s após a abertura programada; o orçamento pode encerrar antes.

As tentativas usam um request pré-construído e o mesmo random_id por ação lógica. O payload contém token único, sem mensagens de outras pessoas no relatório. Há no máximo uma tentativa em voo. Confirmação encerra o sender. Timeout, desconexão ou resposta não autorizada pela allowlist encerram sem retry cego. FloodWait/SlowModeWait e PeerFlood encerram a campanha; não há troca de contas para continuar enviando. A limpeza usa apenas a conta controladora para restaurar seu grupo e respeita eventual espera da própria conta.

Intervalos e orçamentos são limites locais do experimento, não taxas oficiais ou garantias contra restrições. A lista de erros e a identidade do request são verificadas na versão Telethon 1.45.0 do projeto.

## Executar no Windows

```powershell
Set-Location 'D:\projetos\personal\queuebot'
$privateDir = Join-Path $env:LOCALAPPDATA 'Queuebot'
.\.venv\Scripts\python.exe -X utf8 -u -m diagnostics.direct_send --config "$privateDir\benchmark.local.json" --controlled-group --blocks 2 --interval-ms 500 --lead-ms 5000 --jitter-ms 250 --max-attempts 22 --calibration-count 3 --cooldown 15
```

O JSON privado e as duas sessões são os mesmos de [BENCHMARK_WINDOWS.md](BENCHMARK_WINDOWS.md). As sessões devem estar desconectadas de outras instâncias de diagnóstico. Não são necessários novos códigos se continuarem autorizadas. O comando faz chamadas reais e, em condições normais, produz uma mensagem aceita por rodada. Não usar em grupos de loja ou de produção.

O número de blocos, intervalo e janelas são explícitos e entram no hash da configuração experimental. O CLI limita blocos a 1–10, intervalos a 0–2000 ms (0 somente no diagnóstico serial, sem pausa extra após resposta), chamadas por rodada a 2–120 e orçamento global de chamadas a no máximo 500, além da reserva limitada de limpeza. Não ajustar a frequência automaticamente após uma amostra boa.

## Medição e interpretação

- T0/ack administrativo continuam ao redor da chamada de abertura.
- Em `reactive`, T1–T4 mantêm a definição anterior.
- Em `direct_send`, não há uma observação elegível que autorize a tentativa. `participant_observed_ns` fica null; `first_event_observed_ns` registra separadamente a entrada do evento relevante.
- T2/T3/T4 do registro principal correspondem à tentativa aceita ou inconclusiva. Todas as recusas têm registros próprios com início e erro; erro não vira T4.
- T3 pode ser anterior a T0 se uma chamada já estiver em voo quando o administrador iniciar a abertura. Isso não prova aceitação com o grupo fechado.
- `app_action_count` conta todas as chamadas da aplicação e `known_retry_count` conta as adicionais; SDK continua com retries zero.
- O resultado principal é T4−T0. A diferença entre o início da tentativa aceita e a chegada do evento também é registrada. Nenhum deles é o instante exato de inserção no servidor.

Exporta `manifest.json`, `calibration.json`, `trials.jsonl` e `summary.md` em `%LOCALAPPDATA%\Queuebot\diagnostics\benchmark-results\direct-send-<id>`. Nanossegundos são strings decimais sem perda de precisão. São preservados estados, erros, budgets, tentativas recusadas, calibração e eventos em RAM com limite. Arquivos são gravados fora da janela medida; o histórico é consultado depois. Não exporta credenciais, telefones, random_id ou texto de mensagens.

Resultado incerto permanece incerto mesmo quando a mensagem aparece no histórico, sem fabricar T4. Ausência no histórico não autoriza reenvio. Mensagem inesperada antes da abertura controlada interrompe a campanha. Se todas as chamadas foram explicitamente recusadas e a janela de histórico está completa sem a mensagem, o protocolo registra ausência esperada, não uma confirmação falsa.

Um update com version=0 depende da mesma barreira observada e do grupo isolado já documentados no benchmark. Não garante eliminar todas as ambiguidades sob alterações externas concorrentes.

## Validação

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_direct_send -q
```

Testes simulam recusas seguidas de sucesso, identidade do request, exclusão de concorrência, orçamento, FloodWait, PeerFlood, falha de conexão sem retry, aceitação antes de T0, delta negativo válido e impedimento de abertura tardia após falha. O piloto real foi executado no grupo privado autorizado; os relatórios permanecem fora do Git. Amostras pequenas não determinam uma estratégia vencedora nem posições em grupos reais.

## Janela de 30 segundos e FloodWait

O parâmetro `--lead-ms` aceita até 30000 ms. O perfil exploratório de 30 s usa uma administradora e uma participante, intervalo mínimo de 500 ms, uma chamada em voo e no máximo 72 chamadas de envio. `--direct-only` desativa a rodada de referência para medir apenas essa janela. A duração efetiva de uma chamada pode reduzir a frequência abaixo da configurada.

```powershell
.\.venv\Scripts\python.exe -X utf8 -u -m diagnostics.direct_send --config "$privateDir\benchmark.local.json" --controlled-group --direct-only --blocks 1 --interval-ms 500 --lead-ms 30000 --jitter-ms 0 --late-ms 5000 --max-attempts 72 --calibration-count 1 --cooldown 15
```

O administrador programa a abertura relativa a 30 s após armar; não é uma promessa sobre o horário de loja. Ao primeiro FloodWait, SlowModeWait ou PeerFlood, a campanha encerra. Se o limite chegar antes da abertura, a abertura programada é cancelada e a limpeza tenta restaurar o estado original. Não altera contas nem ignora o prazo para continuar testando.

FloodWait e SlowModeWait criam uma retenção persistente por alias de sessão em `%LOCALAPPDATA%\Queuebot\diagnostics\flood_holds.json`; o próximo teste deste módulo recusa iniciar antes do prazo mais a margem. PeerFlood sem prazo exige revisão manual. A retenção é conservadora e local a este protocolo; não controla outros programas nem outras autorizações da mesma conta. O teste pode terminar sem FloodWait e isso não demonstra uma taxa universal segura.

## Grupo público controlado e perfil de 10 segundos

Por padrão, o preflight exige grupo privado para isolar o experimento. Isso é uma decisão do harness, não uma exigência da API. O operador pode usar `--allow-public-controlled` junto de `--controlled-group` para um grupo público expressamente confirmado como sendo de testes. Todas as outras verificações de conta, associação, administração, permissões, slow mode, orçamento e retenções continuam obrigatórias. A autorização pública é registrada no manifesto e no hash da configuração. Não altera o worker ou o cliente pessoal.

A janela de 30 segundos foi preparada mas não chegou a executar tentativas, pois o grupo anterior não estava mais acessível. O operador reduziu o perfil solicitado para 10 segundos antes da abertura: intervalo mínimo 500 ms, uma chamada em voo, até 32 tentativas incluindo 5 segundos após abertura, e parada imediata em limitação. O novo grupo é configurado por arquivo privado, sem sobrescrever os registros ou relatórios anteriores.

## Estudo finito de frequência

Para a investigação solicitada, foram definidos três perfis de diagnóstico antes da execução: 250 ms com teto de 64 tentativas, 200 ms com teto de 80, e nenhuma pausa adicional com teto de 120. Cada perfil faz uma calibração, uma rodada de 10 s antes da abertura e até 5 s após, com 60 s de descanso entre perfis. Esse descanso não representa prazo oficial de recuperação de limites. Há no máximo 267 chamadas de envio incluindo calibração nos três perfis; chamadas de preparação e verificação são contadas à parte nos manifestos.

O intervalo 0 não cria envios concorrentes: a resposta da chamada anterior continua sendo aguardada e o loop cede controle ao event loop. A frequência real nesse caso depende da duração das respostas de recusa. O teto e a janela continuam finitos; não há tentativa de manter carga indefinidamente até bloquear uma conta. Qualquer limitação, incerteza, falta de conferência de histórico ou duplicata encerra a sequência inteira, sem iniciar outro perfil. FloodPremiumWait e FloodTestPhoneWait são registrados junto de FloodWait/SlowModeWait; PeerFlood sem duração exige revisão manual.

Os limites acima descrevem o laboratório da época. O [Windows](LOCAL_WINDOWS.md) e o [servidor](ENVIO_AGENDADO_SERVIDOR.md) usam hoje o [mesmo motor](../cloud/scheduled_engine.py). Um teste curto sem FloodWait não estabelece limite seguro universal, nem mede utilização contínua por muitas contas. O histórico anterior e outros usos da mesma conta não são isolados por este laboratório.

A frequência observada é calculada a partir da mediana entre inícios reais de chamadas, não apenas do parâmetro solicitado. Relatórios completos, calibração, recusas e eventuais limites ficam na pasta privada `rate-study-<id>`, com referência a cada execução. Nenhuma fase é omitida em razão de resultado ruim.
