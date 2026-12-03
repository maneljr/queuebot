# Queuebot

Painel privado para preparar uma mensagem da sua conta Telegram e enviá-la uma
única vez quando o grupo liberar o envio. Seus amigos entram por convite, conectam
o Telegram e escolhem o grupo pelo nome. Não precisam instalar Python ou copiar IDs.

**Deploy no Droplet: [DROPLET.md](DROPLET.md), com Docker Compose, HTTPS e Supabase.**

A configuração anterior da Vercel continua disponível: Vercel Functions + Daemon contínuo + PostgreSQL. As Functions atendem
o painel; o Daemon mantém as conexões MTProto. Não é necessário manter o navegador
ou o computador dos participantes ligado depois que o preparo for confirmado.

## Publicar

Para o Droplet, siga [DROPLET.md](DROPLET.md). Para a configuração anterior da Vercel, siga [DEPLOY.md](DEPLOY.md). Estão incluídos `vercel.json`, `Dockerfile.worker`,
exemplo de variáveis, dependências fixadas, testes e workflow de CI do GitHub.
Os Daemons são uma funcionalidade beta da Vercel e possuem quotas/cobrança de
execução contínua. Confira a disponibilidade e os limites do seu plano antes de
contar com o serviço em um horário importante.

## Uso pelos participantes

1. Abra o convite recebido. Ele é pessoal e funciona como sua chave de acesso.
2. Clique em **Conectar por QR Code** ou **Usar meu telefone**.
3. Confirme a conexão no Telegram e forneça a senha de duas etapas, se solicitada.
4. Escolha o grupo, escreva a mensagem e selecione por quanto tempo aguardar.
5. Clique em **Preparar envio** e espere a confirmação de que está aguardando.

Se o grupo já estiver aberto, é necessário um novo bloqueio e uma nova liberação.
Há também simulação sem envio e cancelamento. Somente supergrupos em que a conta
é participante comum são elegíveis. O histórico mostra confirmação, expiração e
resultados que exigem conferir o Telegram. Não existe promessa de primeiro lugar.

O administrador encontra **Convidar pessoas** no painel. Cada convite é individual,
pode ser revogado e não permite ver a conta nem o histórico dos demais usuários.
Sair do painel não cancela um envio preparado; **Cancelar envio preparado** faz isso.
**Desconectar Telegram** encerra o preparo e tenta revogar a sessão no Telegram.

## Como funciona

```mermaid
flowchart LR
  P[Painel na Vercel] --> A[API FastAPI]
  A --> B[(PostgreSQL Supabase)]
  B <--> W[Daemon Python + Telethon]
  W <--> T[Telegram]
```

O banco transporta comandos de configuração e resultados. A reação à abertura fica
inteiramente no processo já conectado ao Telegram. Não passa pelo painel nem pela
fila do banco; a gravação do resultado acontece depois da chamada de envio.

Sessões, estados de login e payloads de comandos são criptografados com Fernet.
Payloads com códigos/senhas são apagados ao iniciar o comando; não vão para logs.
Cookies de acesso são HttpOnly, Secure em produção e têm validade de sete dias.
Pedidos de alteração exigem header próprio e verificação de origem. O backend usa
uma conexão privilegiada ao Postgres; RLS é habilitado nas tabelas sem policies para
acesso público. Nenhuma chave Supabase ou credencial Telegram é enviada ao navegador.

**Uma sessão Telegram concede acesso amplo à conta**, não somente ao grupo. A
infraestrutura e a chave de criptografia precisam permanecer sob seu controle.
Usuários podem revogar a sessão também em Telegram → Configurações → Dispositivos.

## Desenvolvimento local

Com Python 3.12 instalado, na raiz:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Para desenvolvimento, copie o modelo para FORA do repositório, em
`%LOCALAPPDATA%\Queuebot\cloud.env`, ou use variáveis de ambiente. Para testar sem
Supabase, use uma URL SQLite cujo arquivo também fique fora do projeto, retire
WORKER_DATABASE_URL, configure `APP_ENV=development` e
`PUBLIC_APP_URL=http://localhost:8000`. Gere a chave e o convite
com os comandos de DEPLOY.md. As credenciais Telegram são da aplicação; cada usuário
autoriza sua própria sessão. A sessão do CLI não é reutilizada pelo painel.

Em um terminal:

```powershell
.\.venv\Scripts\python.exe -m cloud.worker
```

Em outro:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Abra http://localhost:8000 e entre com BOOTSTRAP_INVITE_CODE. SQLite é somente para
desenvolvimento. Produção usa Supabase/PostgreSQL e um único Daemon.

## Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -q
node --check public/assets/app.js
.\.venv\Scripts\python.exe scripts/check_secrets.py
```

Os testes são locais e não enviam mensagens reais. Incluem isolamento de contas,
autorização, CSRF, criptografia, descarte de senhas/códigos da fila, reinício sem
reenvio e ausência de gravação no banco entre o evento e a chamada ao Telegram.

O CLI original continua disponível em `main.py`. Consulte [CLI.md](CLI.md).
O CLI armazena configuração, sessão e métricas em `%LOCALAPPDATA%\Queuebot`, fora
do repositório. Configuração da nuvem fica nas variáveis Secret da Vercel. Arquivos
legados `data/`, `versions/`, `.env` e sessões continuam excluídos do Git/build.
Consulte [SECRETS.md](SECRETS.md) para os nomes das variáveis e os caminhos locais.

## Limites do piloto

- Um Daemon, uma região e uma rodada ativa por usuário. Não aumente réplicas nem
  execute outro worker com o mesmo banco sem adaptar a coordenação.
- Reinício encerra as rodadas pendentes como interrompidas. Elas nunca são
  rearmadas automaticamente; resultados incertos exigem conferir o grupo.
- Revogação é aplicada pelo controle do worker na próxima verificação; mensagem
  já enviada não é apagada. Perda de conexão não gera tentativas repetidas.
- O polling do painel e da fila é para controle. O Telegram é acompanhado por
  eventos, sem polling contínuo de permissões.
- A localização inicial `iad1` é um ponto de partida, não uma região comprovadamente
  mais rápida. Meça o caminho completo antes de trocar a hospedagem.
- As métricas contam do recebimento do evento no handler, não da abertura no servidor.

Referências: [Vercel Daemons](https://vercel.com/docs/daemons),
[FastAPI na Vercel](https://vercel.com/docs/frameworks/backend/fastapi),
[Conexões Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres),
[Sessões Telethon](https://docs.telethon.dev/en/stable/concepts/sessions.html).
