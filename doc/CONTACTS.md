# Telefone e autorização para contato futuro

A escolha é opcional, começa desmarcada e não afeta o acesso nem os 15 créditos.
O texto vigente e sua versão ficam em `cloud/contact.py`. Nenhuma mensagem de
marketing é enviada por esta implementação.

## Coleta no login

O cliente escolhe antes de entrar por QR Code ou telefone. A preferência pode
ser alterada enquanto o login está pendente. Até confirmar a conta, guardamos
apenas uma escolha temporária em `qb_login_contact_choices`, ligada ao token
HttpOnly daquele navegador. O telefone de autenticação já segue o fluxo temporário
criptografado do login e não é convertido em contato de marketing por si só.

Após autenticar, o worker consulta o perfil da própria conta via `get_me()`.
Se houver autorização, apenas o telefone desse perfil verificado pode ser
persistido para contato. O navegador não pode enviar um número arbitrário.
Se o Telegram não fornecer o telefone, a autorização é registrada e o painel
informa que não há número guardado. O login continua funcionando normalmente.

Uma caixa desmarcada em um login posterior não cancela silenciosamente uma
escolha anterior: o cliente vê a preferência efetiva no painel e pode cancelá-la.
Não há coleta retroativa nem autorização automática de cadastros anteriores.

## Painel

Em **Preferências de contato**, o cliente pode autorizar após conectar sua conta
ou retirar a autorização. O cancelamento funciona mesmo com o serviço Telegram
offline: remove imediatamente `phone_cipher` da base de contatos. Essa ação não
revoga a sessão Telegram usada pelo produto nem altera saldo ou participações.

## Dados e proteção

- `qb_contact_preferences`: estado atual, telefone criptografado, datas de
  autorização/cancelamento e versão/texto da finalidade.
- `qb_contact_consent_events`: histórico das mudanças de autorização, com data,
  versão, texto e origem; não contém telefone.
- `qb_login_contact_choices`: escolhas temporárias, excluídas ao expirar ou
  reiniciar o worker.

O telefone é criptografado com a chave Fernet do servidor, como as sessões.
A API retorna apenas se há autorização e telefone disponível, nunca o número
ou seu ciphertext. RLS e revogação de privilégios impedem acesso direto pelas
roles públicas `anon` e `authenticated`. Uma constraint também impede manter
telefone na preferência quando `consent` é falso.

Aplique `supabase/migrations/20261130000100_queuebot_contact_consent.sql` antes
de publicar API e Daemon juntos. Não há novas variáveis de ambiente. O worker
cria as tabelas no SQLite de desenvolvimento ao inicializar.

## Alterar a finalidade

Ao mudar o texto da autorização, atualize o texto visível no frontend, o texto
e a versão em `cloud/contact.py`. Uma nova autorização registra a nova versão.
Este recurso prepara a coleta opcional para ofertas futuras; pagamentos e
envio de campanhas não fazem parte desta implementação.
