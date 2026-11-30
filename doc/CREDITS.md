# Cadastro e créditos — versão 2

## Fluxo do cliente

O cliente abre o endereço normal do Queuebot e entra por QR Code ou telefone,
usando o fluxo Telethon existente. Não precisa de convite nem bot adicional no
BotFather. O QR autoriza uma sessão completa no servidor; a interface informa
isso antes da conexão. A sessão do navegador dura até sete dias, salvo revogação.

Até confirmar a autenticação, existem apenas tentativas temporárias de login,
com validade máxima de dez minutos. O cadastro em `qb_users` e `qb_customers`
é criado depois de o servidor obter a identidade autenticada do Telegram.
Cada ID Telegram possui um único cadastro e novos cadastros recebem 15 créditos de teste durante a campanha. Repetir o
login recupera o mesmo cliente, não concede novos créditos e preserva um envio
que já esteja preparado em outra sessão. Trocar de navegador exige autenticar
novamente; não é preciso desconectar a sessão de envio existente.

O painel mostra o ID interno do cliente, saldo disponível e reservas. A conexão
de envio deve corresponder à conta Telegram vinculada. Nome e username são
informativos e podem mudar; identifique o pagamento pelo ID interno.

## Implantação

Aplique a migração `supabase/migrations/20261129193317_queuebot_customers_credits.sql`
antes de publicar a versão 2. Ela acrescenta quatro tabelas protegidas com RLS e
duas funções administrativas. Não altera saldos ou sessões de clientes existentes.
Não há variável de ambiente adicional. Atualize API e Daemon no mesmo deploy.
O worker também cria tabelas ausentes, mas as funções SQL de operação manual
dependem da migração. A configuração local continua usando seu banco separado.

O código administrativo continua aceito em "Acesso administrativo ou código
anterior". Os convites anteriores continuam compatíveis: a primeira conexão
vincula a conta Telegram e recebe o bônus de primeiro cadastro vigente. Não crie novos convites
para clientes: envie a URL principal. O administrador anterior sem conta vinculada
mantém o modo interno de teste; depois de vincular Telegram, também usa créditos.

## Encontrar o cliente no SQL Editor do Supabase

```sql
select u.id as cliente_id, u.name as nome, c.telegram_id, c.username,
       c.credits_available as disponiveis, c.credits_reserved as reservados
from public.qb_customers c
join public.qb_users u on u.id = c.user_id
order by u.created_at desc;
```

## Conceder créditos manualmente

No SQL Editor, substitua o ID e use uma referência única para cada pagamento:

```sql
select public.qb_grant_credits('ID_INTERNO_DO_CLIENTE', 5, 'pagamento-001');
```

Repetir a mesma referência com o mesmo cliente e quantidade não duplica o saldo.
Reutilizar a referência com dados diferentes retorna erro. A função atualiza saldo
e histórico na mesma transação. Prefira essa função a editar diretamente as colunas
no Table Editor, o que deixaria o histórico financeiro inconsistente.

## Quando o crédito é usado

| Resultado | Tratamento |
|---|---|
| Preparar envio real | Reserva 1 crédito e reduz o disponível |
| Telegram confirmou | Consome a reserva |
| Cancelado, janela encerrada ou falha antes de enviar | Devolve a reserva |
| Resultado incerto ou reinício durante uma participação | Mantém reservado para conferência |
| Simulação | Não reserva nem consome créditos |

A reserva é atômica no banco e antecede a espera. O caminho da abertura continua
em memória: detectar, enviar e só depois persistir. Sem saldo não se prepara envio
real, inclusive por chamadas diretas à API. Uma participação por cliente pode
ficar ativa por vez. Falhas ao persistir são repetidas sem repetir o envio ou a cobrança.

## Conferir resultados incertos

Consulte as reservas pendentes e confira o histórico real do grupo no Telegram:

```sql
select r.id as participacao_id, r.user_id as cliente_id, r.group_name,
       r.status, r.message, r.created_at
from public.qb_rounds r
join public.qb_credit_reservations cr on cr.round_id = r.id
where cr.status = 'review'
order by r.created_at desc;

-- Mensagem efetivamente enviada: consumir a reserva.
select public.qb_resolve_credit('ID_DA_PARTICIPACAO', true);

-- Confirmado que não enviou: devolver o crédito.
select public.qb_resolve_credit('ID_DA_PARTICIPACAO', false);
```

Execute apenas uma das duas opções após conferir. A resolução é idempotente e
não altera a evidência original da participação. As funções operam com privilégios
do chamador: não são executáveis pelas roles públicas anon/authenticated.
Não existe endpoint público para conceder ou resolver créditos.

## Limites desta versão

Pagamento e conferência são manuais. Vários compradores no mesmo grupo concorrem
entre si; o produto não garante primeiro lugar. Faça um piloto com poucos clientes
e meça capacidade e latência antes de aumentar o volume. Os testes automatizados
usam clientes simulados; o login real requer confirmação no Telegram do cliente.

## Testar créditos no banco local SQLite

Use o Python do ambiente virtual do projeto. Os comandos carregam o `cloud.env`
privado e não conectam ao Telegram:

```bash
python -m cloud.manage customers
python -m cloud.manage grant-credits --customer-id ID_INTERNO_DO_CLIENTE --credits 5 --reference teste-local-001
```

Isso afeta somente o banco configurado localmente. Não altere o ambiente local
para apontar ao banco de produção durante testes de desenvolvimento.

## Campanha de testes aberta

Compartilhe o endereço principal com qualquer pessoa. Novos clientes recebem
15 créditos, registrados como `welcome` em `qb_credit_events`. A concessão ocorre
na mesma transação que cria o cliente e apenas após autenticar o Telegram.
Entrar novamente, trocar de navegador ou repetir requisições não renova o bônus.
Clientes que já existiam mantêm seu saldo atual, sem recarga retroativa.

`SIGNUP_TRIAL_CREDITS` é opcional e vale `15` por padrão. Para encerrar a campanha,
defina `SIGNUP_TRIAL_CREDITS=0` no ambiente da API e do Daemon e faça redeploy.
A tela de entrada consulta a configuração efetiva, sem anunciar um bônus desativado.
Créditos já concedidos continuam válidos; a configuração afeta cadastros futuros.
Não há migração adicional: o bônus usa as tabelas e o histórico existentes.
