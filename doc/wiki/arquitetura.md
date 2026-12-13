# Arquitetura e operação

[Índice](index.md) · [Decisões](decisoes.md) · [Medições](desempenho.md)

Referência verificada no código de `61df47f`. O último deploy acompanhado em 09/12/2026 publicou o painel e o worker no Droplet da DigitalOcean. A Vercel recebeu o painel com zero instâncias do worker. Verifique o estado atual antes de operar. Um push por si só não comprova atualização do Droplet.

## Caminho de uma participação

1. [Painel](../../public/assets/app.js) e [API](../../cloud/api.py) recebem grupo, mensagem, simulação e modo. O [contrato de horário](../../cloud/send_schedule.py) interpreta a data local em Brasília e aceita aberturas futuras em até 24 horas.
2. A API coloca o comando criptografado no [banco](../../cloud/database.py). O [worker](../../cloud/worker.py) confirma a identidade e o grupo, verifica pausas e reserva a rodada. A confirmação de preparo permite fechar o navegador.
3. **Por evento.** O [executor](../../cloud/runner.py) usa as [permissões](../../permissions.py) e a [transição de bloqueio para liberação](../../core.py). Se o grupo já está aberto ao preparar, precisa fechar e abrir novamente. Uma atualização incompleta pode exigir nova consulta ao Telegram.
4. **Por horário.** O [executor de servidor](../../cloud/scheduled_runner.py) usa o [motor compartilhado](../../cloud/scheduled_engine.py) com o [cliente Windows](../../local_client/scheduled.py). A conferência começa dois segundos antes da janela. Uma abertura antecipada pode resultar em envio antes da hora combinada. A simulação agendada só confere o grupo no horário.
5. O banco registra o desfecho em `qb_rounds`, o resumo agendado em `qb_round_schedules` e o crédito em `qb_credit_reservations` e `qb_credit_events`. As pausas por conta ficam em `qb_telegram_holds`. O painel lê o histórico. A atualização da página não inicia o disparo.

## Operação e privacidade

- [Droplet](../DROPLET.md) usa [Docker Compose](../../compose.yaml), Caddy, FastAPI e um worker Telethon. O bloqueio exclusivo no PostgreSQL evita dois workers no mesmo banco. A [configuração da Vercel](../../vercel.json) mantém o worker desligado. [Deploy antigo](../DEPLOY.md) descreve outra topologia.
- Desenvolvimento pode usar SQLite isolado. Produção usa Supabase/PostgreSQL. Alterações de esquema exigem compatibilidade com bases existentes, migração em [supabase/migrations](../../supabase/migrations) e proteção contra acesso público. Preserve as chaves que protegem sessões existentes.
- Diferencie [cadastro e saldo](../CREDITS.md), [contato opcional](../CONTACTS.md), [administração em /painel](../ADMIN.md) e [conexão do Telegram](../CONEXOES.md). Um worker online não comprova que uma conta está conectada. Sair do navegador preserva o preparo. Desconectar a conta encerra a participação.
- Antes de publicar, consulte [segredos](../SECRETS.md) e [publicação](../PUBLICATION.md). Após a troca, confira revisão servida, saúde da API, atividade recente do worker e exclusividade. Não teste enviando em nome de clientes.
