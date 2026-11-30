# Deploy do Queuebot — GitHub, Vercel e Supabase

O projeto usa Vercel Functions para HTTP e **Vercel Daemons (beta pública)** para
manter o Telegram conectado. Publicar só a Function não executa o robô continuamente.
Não há dependência de Render ou de um computador pessoal na arquitetura preparada.

## 1. Criar o banco no Supabase

Crie um projeto e abra **Connect**. Copie as duas URIs PostgreSQL:

| Variável | Opção no Supabase | Porta |
|---|---|---|
| DATABASE_URL | Transaction pooler | 6543 |
| WORKER_DATABASE_URL | Session pooler | 5432 |

Substitua `[YOUR-PASSWORD]` pela senha do banco e mantenha `?sslmode=require`.
Caracteres especiais na senha devem estar codificados para URL. Use as URIs
fornecidas pelo seu próprio projeto; não copie o hostname de exemplo literalmente.

O pooler de sessão preserva a conexão do lock que impede dois workers simultâneos.
Não use o pooler transacional para WORKER_DATABASE_URL. Conexão direta 5432 também
serve quando a rede da hospedagem suporta o endereço fornecido pelo Supabase.
Prepared statements são desativados no driver para compatibilidade com o pooler.

Não é necessário Supabase Auth nem enviar anon/service_role keys ao frontend.
O esquema versionado está em `supabase/migrations/20261129105856_queuebot_initial_schema.sql`.
Antes de aplicá-lo, confira as tabelas existentes do projeto pelo MCP. A migração
cria as sete tabelas `qb_*`, índices e RLS, sem apagar tabelas nem inserir segredos.
O controle de convites está no backend. O worker cria as tabelas `qb_*` e habilita
RLS sem policies públicas. Conecte com a role proprietária fornecida na URI do
projeto; ela precisa criar tabelas e usar advisory locks.

## 2. Gerar os dois segredos

Após instalar `requirements.txt`, execute localmente:

```powershell
.\.venv\Scripts\python.exe -m cloud.manage generate-key
.\.venv\Scripts\python.exe -m cloud.manage generate-invite
```

Guarde o primeiro valor como SESSION_ENCRYPTION_KEY e o segundo como
BOOTSTRAP_INVITE_CODE. Não os envie em mensagens, commits ou screenshots. A chave
de criptografia deve ser mantida nos redeploys: trocá-la impede ler sessões salvas.
O convite de bootstrap é pessoal e será usado para seu primeiro acesso de administrador.

## 3. Subir o código para um repositório privado no GitHub

`.gitignore` já exclui credenciais, bancos, sessões e snapshots de testes. Na raiz:

```powershell
git init -b main
.\.venv\Scripts\python.exe scripts/check_secrets.py
git add .
.\.venv\Scripts\python.exe scripts/check_secrets.py
git commit -m "Prepare Queuebot web deployment"
git remote add origin https://github.com/SEU-USUARIO/queuebot.git
git push -u origin main
```

Crie o repositório vazio antes de adicionar o remote. Se o Git já foi inicializado,
pule o `git init`. Não use upload manual incluindo arquivos ocultos de credenciais.
O verificador também detecta arquivos privados que tenham sido forçados para o Git.

## 4. Importar na Vercel

1. **Add New → Project → Import Git Repository**.
2. Selecione o repositório e mantenha a raiz do projeto como diretório de deploy.
3. Framework **FastAPI**. Não configure diretório de saída nem comando de build
   de Next.js/Vite. A interface está em `public/` e os scripts são locais.
4. Use Python 3.12. `.python-version` e `pyproject.toml` já indicam versão/entrypoint.
5. Defina as variáveis abaixo para **Production** antes de publicar.

O `pyproject.toml` declara as dependências instaladas pelo build Python da Vercel.
Mantenha seus pins alinhados com `requirements.txt`, usado pelo CLI, Docker e CI.
Se os logs mostrarem `ModuleNotFoundError: No module named 'fastapi'`, confirme
que o deploy inclui o manifesto atualizado e faça redeploy sem reutilizar o cache
de build anterior.

| Variável | Valor |
|---|---|
| DATABASE_URL | URI transacional do Supabase, com SSL |
| WORKER_DATABASE_URL | URI do pooler de sessão do mesmo banco, com SSL |
| SESSION_ENCRYPTION_KEY | Chave gerada no passo 2 |
| BOOTSTRAP_INVITE_CODE | Convite gerado no passo 2 |
| TELEGRAM_API_ID | API ID da sua aplicação em my.telegram.org |
| TELEGRAM_API_HASH | API Hash da mesma aplicação |
| PUBLIC_APP_URL | URL final HTTPS, por exemplo https://queuebot-seu-nome.vercel.app |
| APP_ENV | production |

São variáveis de servidor. Nunca use prefixos públicos como NEXT_PUBLIC_. Cada
variável com credencial deve ser cadastrada na Vercel como **Secret**. Use **Config**
para PUBLIC_APP_URL e APP_ENV. GitHub Secrets não são automaticamente transferidos
para a Vercel; neste deploy, mantenha os segredos de execução na própria Vercel.
Consulte [SECRETS.md](SECRETS.md). Nenhum segredo real deve ficar na pasta do projeto.

Cada
amigo autoriza uma conta própria; ninguém precisa criar um API ID adicional.
PUBLIC_APP_URL deve corresponder ao domínio usado no navegador; a API bloqueia
alterações provenientes de outras origens. Ao adicionar domínio próprio, atualize
essa variável e faça redeploy.

Em previews, use um banco separado e configurações próprias. O Daemon roda somente
em produção durante a beta; um preview sem worker próprio não envia mensagens.
Não compartilhe o banco/credenciais de produção com deploys de código não revisado.

## 5. Confirmar que o Daemon está ativo

O `vercel.json` declara `telegram`, usa `Dockerfile.worker` e executa uma instância
em `iad1`. O daemon recebe as mesmas variáveis de ambiente do projeto. Não coloque
segredos em Dockerfile, build arguments explícitos ou comandos de inicialização.

Após o deploy de produção, abra **Daemons/Logs** e confirme:

```text
Queuebot worker iniciado. Rodadas interrompidas nao serao rearmadas.
```

O worker inicializa o banco e o primeiro administrador automaticamente. A URL
`/api/health` deve retornar `worker_online: true`. Não há credenciais nesse endpoint.
Não é preciso chamar `cloud.manage init` a cada deploy.

Os Daemons são beta e têm limites por plano. Uma instância ocupa memória mesmo
quando espera. No Hobby, atingir a quota pode parar os Daemons até o próximo período.
Confira [limites atuais](https://vercel.com/docs/daemons/limits); use uma configuração
de plano adequada se depender do serviço em horários definidos. `iad1` pode ser
trocada depois de medir, mantendo apenas uma região/instância neste piloto.

## 6. Cadastrar clientes e conceder créditos

Na versão 2, envie o endereço principal do aplicativo. O cliente entra com Telegram
por QR Code ou telefone e é cadastrado automaticamente, com 15 créditos de teste durante a campanha.
Ele informa o ID de cliente exibido no painel; você concede os créditos manualmente
no SQL Editor do Supabase. Não é necessário configurar bot adicional no BotFather.

Aplique primeiro a migração de clientes/créditos e publique API e Daemon juntos.
O código BOOTSTRAP_INVITE_CODE continua disponível no acesso administrativo.
Consulte [CREDITS.md](CREDITS.md) para recargas, reservas e conferência de resultados.

## Operação e recuperação

- Confira o heartbeat no painel antes de preparar. O painel impede novas ações
  quando o worker está offline; não promete que uma Function mantém o processo vivo.
- Deploys/reinícios encerram rodadas em espera. O usuário precisa preparar de novo,
  após conferir o grupo se o resultado anterior estiver incerto.
- Senha/código em fila ficam criptografados e expiram em até 60 s; a manutenção do
  worker os limpa quando roda. Ao iniciar o comando, o payload é removido do banco.
- As sessões também são criptografadas. Backups do banco e da chave precisam de
  proteção separada. RLS protege acesso pela Data API; a role do backend é privilegiada.
- Use as opções de backup do Supabase apropriadas ao seu plano. Não aumente o
  número de workers nem conecte dois ambientes ao mesmo banco de produção.
- O CLI em `main.py` continua independente. Não importe sua sessão pessoal para
  a imagem ou para o GitHub. Faça um novo login no painel.

## Diagnóstico rápido

| Sintoma | Verificação |
|---|---|
| Serviço offline | Daemon iniciado, variáveis de produção e quota Vercel |
| Falha no lock / porta 6543 | WORKER_DATABASE_URL deve usar session pooler 5432 |
| Erro ao conectar ao banco | URI, senha URL-encoded, projeto Supabase ativo e SSL |
| Convite inválido | Use o código original ou peça novo convite; não publique o bootstrap |
| Origem não autorizada | PUBLIC_APP_URL igual ao domínio acessado, seguido de redeploy |
| Grupo não aparece | Conta correta, participação no grupo e grupo do tipo supergrupo |
| Grupo indisponível | Conta é administradora; use uma conta participante para esse fluxo |
| Reiniciou antes de enviar | A rodada não é retomada; confira o histórico e prepare novamente |

Fontes: [Daemons](https://vercel.com/docs/daemons),
[configuração](https://vercel.com/docs/daemons/config-reference),
[FastAPI](https://vercel.com/docs/frameworks/backend/fastapi),
[Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres).

## Domínio e campanha aberta

Configure `PUBLIC_APP_URL` com o endereço HTTPS principal, sem barra final.
Após mudar o domínio na Vercel, atualize essa variável e faça redeploy para
manter a validação de origem correta. `SIGNUP_TRIAL_CREDITS` vale 15 por padrão;
use 0 para encerrar o bônus de novos cadastros. Não é necessário modificar o banco.
