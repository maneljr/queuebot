# Administração do Queuebot

## Acesso

Entre pelo mesmo site. Contas cujo registro em `qb_users` tem `is_admin=true`
veem o link **Administração** e podem abrir `/painel`. Todas as rotas de dados e
operações em `/api/admin` verificam a sessão e o papel no backend. Esconder o link
não é a proteção: clientes comuns recebem 403 e visitantes vão para o login.

O administrador existente pode usar o código administrativo já configurado no
acesso administrativo da página inicial. Não há senha nova, credencial no frontend
ou variável de ambiente adicional. A sessão usa o cookie HttpOnly atual; em produção,
usa Secure/HTTPS. Sair do painel revoga o token no servidor.

Se quiser usar sua conta Telegram normal como administrador, confirme o ID interno
mostrado no seu painel e marque `is_admin=true` **somente nesse registro** pelo
Table Editor do Supabase. Nome e username não identificam a pessoa com segurança.
A aplicação não promove usuários automaticamente e não oferece mudança de papel
pela API administrativa.

## Visões e filtros

- Visão geral: cadastros e preparos por dia, confirmações por data do evento,
  resultados dos preparos, mediana e percentil 95 de latência, saldos e operação.
- Clientes: busca por nome, username ou IDs; situação, saldo, ordem e paginação.
  Por padrão, inclui toda a base; uma opção restringe aos cadastros do período.
- Participações: busca por cliente/grupo, resultado, modo real/simulação e datas.
- Conferência: reservas incertas de todos os dias, inclusive fora do período.
- Créditos: entradas, reservas, consumo e devoluções; filtro por tipo e referência.
- Auditoria: ações feitas nesta área, com administrador, motivo e referência.

As datas usam America/Sao_Paulo. O limite por consulta é 90 dias. Administradores
não entram nos indicadores de clientes. Contas sem vínculo Telegram aparecem
separadamente. Sessão salva não indica pessoa online. Não há receita financeira
ou presença online inferida a partir de créditos ou de tokens do navegador.

As confirmações usam a data do evento; os preparos usam a data de criação. Por isso,
um envio preparado ontem e confirmado hoje entra nos indicadores corretos de cada
dia. As latências consideram até 20 mil confirmações mais recentes do período e
mostram o número de amostras. Histórico de comandos não é usado como medida de
atividade de longo prazo, pois os comandos antigos são removidos pela manutenção.

## Operações

A recarga exige quantidade, referência, motivo e confirmação do cliente. Referências
repetidas não duplicam os créditos. Se a resposta demorar, mantenha a referência e
consulte o histórico antes de repetir. Créditos de boas-vindas continuam independentes.

Bloquear revoga o acesso ao painel imediatamente. O worker encerra conexões e
preparos no controle periódico; um envio já em curso pode terminar antes disso.
O evento de bloqueio invalida conexões antigas mesmo após um desbloqueio rápido.
Desbloquear exige novo login; tokens antigos não voltam a valer. Administradores
não podem ser bloqueados pela área de clientes. Não há mudança de permissões por UI.

Para resolver uma reserva incerta, abra os detalhes e confira a mensagem no Telegram.
Marque se ela foi enviada (consumir reserva) ou não (devolver crédito), informe o
motivo e confirme. A reserva só pode ser liquidada uma vez. O resultado original da
participação não é reescrito: a decisão fica no histórico de créditos e na auditoria.

Operações administrativas não acessam o caminho crítico do envio. Números de contato,
sessões, tokens e convites não são expostos pelos endpoints administrativos.
A área exibe apenas o estado da autorização para contato futuro.

## Implantação

Aplique `supabase/migrations/20261201000100_queuebot_admin_audit.sql` antes de
publicar a API e o Daemon juntos. A migração só acrescenta a tabela de auditoria,
com RLS e privilégios públicos revogados; não altera clientes nem saldos.
O SQLite recebe a tabela ao inicializar o worker.

A página HTML fica em `cloud/templates/admin.html`, servida por uma rota autenticada,
e não em `public/`. Os assets públicos não contêm dados nem credenciais. Os gráficos
são SVG locais; não há script de terceiros ou CDN para receber dados de clientes.

A auditoria começa com esta versão. Recargas anteriores ou feitas diretamente no
SQL Editor continuam no histórico de créditos, mas não ganham um autor retroativo.

## Tempos das tentativas agendadas

Em **Participações → Detalhes**, a seção de tentativas aparece para novos agendamentos com chamadas registradas. A última página abre primeiro. As páginas anteriores mostram até 25 tentativas por vez. A primeira tentativa e a chamada aceita usam o horário combinado como referência. Um valor negativo indica que a chamada começou antes dele.

A duração mede do início da chamada local ao retorno observado. Pode incluir rede, execução no Telegram e processamento do cliente. Em limitação, pode incluir a persistência da pausa. A pausa local mede do retorno da recusa anterior ao início seguinte. O resumo mostra mediana, p95 por posto mais próximo, máximo e última amostra. Campos ausentes aparecem como travessão. A abertura real e a posição na loja continuam externas.

O worker guarda as marcas em RAM e grava um único documento por rodada em `qb_attempt_metrics` após salvar o resultado e liquidar a reserva. O documento não contém mensagem, conta, grupo ou sessão. Uma falha nessa gravação gera aviso sem repetir envio ou cobrança. A série pode faltar em caso de interrupção. As rodadas antigas e simulações sem disparo não têm série. A [migração](../supabase/migrations/20261213000100_queuebot_attempt_metrics.sql) habilita RLS e revoga acesso público.
