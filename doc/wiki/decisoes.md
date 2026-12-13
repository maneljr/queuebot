# Decisões e alternativas

[Índice](index.md) · [Arquitetura](arquitetura.md) · [Evidências](desempenho.md)

Estas escolhas descrevem a revisão `61df47f`. Registre mudanças futuras com a revisão que as substitui e a evidência que motivou a troca.

## Onde executar

**Decisão em `9d2a89b`, aplicada ao ambiente em dezembro de 2026.** Manter a conexão MTProto em um processo contínuo no Droplet. O navegador serve para preparar e consultar. Isso permite operar com a página fechada. O custo é administrar uma instância e planejar os reinícios. A [configuração anterior](../DEPLOY.md) usava um daemon na Vercel. A migração deu controle sobre a execução, sem demonstrar que uma região é a mais rápida. Só comparar regiões com mesma conta, método e carga.

## Como iniciar o envio

**Decisão em `61df47f`.** Preservar o evento como padrão e oferecer [agendamento explícito](../ENVIO_AGENDADO_SERVIDOR.md). O evento funciona mesmo sem previsão de horário. O agendamento reduz a dependência da entrega do evento, custa mais chamadas e pode enviar cedo se o grupo estiver aberto. O [laboratório](../ENVIO_DIRETO.md) comparou perfis distintos da configuração atual.

O motor abre a janela 10 segundos antes e deixa de iniciar chamadas 120 segundos após a hora combinada. Aguarda cada resposta, sem pausa extra. O teto de 10.000 é uma proteção interna, sem equivalência com um limite oficial do Telegram. Começar ainda mais cedo não reduz, por si só, a demora de uma resposta. Reavaliar pelo [experimento proposto](experimento.md).

## Como evitar duplicatas

**Decisão em `61df47f`.** Um único executor usa a mesma requisição e o mesmo `random_id` por preparo agendado. Só duas recusas explícitas permitem nova tentativa, `ChatWriteForbiddenError` e `ChatSendPlainForbiddenError`. Elas não provam a causa exata da restrição. O cancelamento aguarda a chamada em curso. Sucesso ou resultado incerto encerram a sequência. Pausas indicadas pelo Telegram são [persistidas por conta](../../cloud/telegram_hold.py). Uma reconexão não rearma o preparo. Repetir apenas a gravação de um resultado pendente evita disparar outra mensagem.

## Como cobrar e identificar o cliente

**Decisões registradas em [créditos](../CREDITS.md) e [contatos](../CONTACTS.md).** A identidade vem do Telegram autenticado. O bônus padrão de 15 créditos da campanha é configurável e concedido uma vez por cadastro (`56e686a`). O contato para ofertas exige consentimento separado (`746c067`).

Uma participação real reserva um crédito. A confirmação o consome. Cancelamento sem envio ou expiração devolvem a reserva. Incerteza e interrupção exigem conferência. Simulações são gratuitas. Reavaliar mudanças financeiras com os testes de [clientes](../../tests/test_customers.py) e [agendamento](../../tests/test_server_schedule.py), incluindo falha de persistência e cancelamento durante a chamada.

## Telemetria posterior ao resultado · 13/12/2026

Usar as marcas em RAM e consolidar a série em uma thread após o desfecho e a liquidação. A [rotina de cálculo](../../cloud/attempt_metrics.py) separa a espera pela recusa do tempo até a próxima chamada. A [consulta sob demanda](../ADMIN.md) evita carregar a série na lista ou no painel do participante. A prioridade é preservar o resultado financeiro se a coleta falhar. Em troca, uma queda pode perder a série. Reavaliar armazenamento e retenção conforme o volume crescer.
