# Segredos e conexoes de producao

Cadastre as variaveis em **Vercel > projeto > Settings > Environment Variables**.
Use **Secret**, com escopo **Production**, para:

- DATABASE_URL: URI transacional do Supabase, porta 6543, senha URL-encoded e SSL.
- WORKER_DATABASE_URL: URI do pooler de sessao do mesmo banco, porta 5432 e SSL.
- SESSION_ENCRYPTION_KEY: chave Fernet gerada uma vez e preservada nos redeploys.
- BOOTSTRAP_INVITE_CODE: convite privado do primeiro administrador.
- TELEGRAM_API_HASH: credencial da aplicacao Telegram.
- TELEGRAM_API_ID: identificador da aplicacao, tambem pode ser armazenado como Secret.

Como **Config**, defina PUBLIC_APP_URL (dominio final HTTPS) e APP_ENV=production.
GitHub Secrets nao ficam disponiveis automaticamente na Vercel: so sao consumidos
se um workflow explicitamente os usar. O deploy por integracao Git da Vercel usa
as variaveis configuradas na propria Vercel. Nao e necessario duplicar os segredos.

Nenhum valor real deve ir para arquivos no repositorio, YAML, Dockerfile ou comando
de build. O modelo .env.cloud.example possui somente placeholders. O host do pooler
deve ser copiado do projeto; a referencia do projeto nao permite deduzi-lo.

Copie os dados do seu projeto em Supabase > Connect. Nao publique as URIs
PostgreSQL completas: elas contem a senha do banco. Registros do ambiente real
ficam apenas nos documentos internos ignorados pelo Git.

Em producao, a aplicacao le somente variaveis de ambiente. Para desenvolvimento,
um arquivo opcional pode ficar FORA do repositorio: `%LOCALAPPDATA%\Queuebot\cloud.env`
no Windows, ou no caminho definido por QUEUEBOT_CLOUD_CONFIG. O CLI usa
`%LOCALAPPDATA%\Queuebot\cli.env` e armazena sessao/metrica em `Queuebot\cli\`.
QUEUEBOT_HOME permite escolher outro diretorio privado, sempre fora do projeto.

O acesso MCP autoriza administrar o projeto, mas nao substitui as credenciais de
execucao do servidor nem revela a senha atual do Postgres. Nao redefina a senha
sem considerar os outros servicos conectados ao banco.

Fontes: https://vercel.com/changelog/environment-variables-now-use-config-and-secret-types
e https://supabase.com/docs/guides/database/connecting-to-postgres .
