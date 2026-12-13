# Queuebot

O Queuebot prepara uma mensagem de uma conta pessoal do Telegram para um supergrupo em que ela seja participante comum. Depois que o servidor confirmar o preparo, o navegador pode ser fechado.

**Para entender o projeto**, consulte o [índice da wiki](wiki/index.md), as [decisões](wiki/decisoes.md) e as [evidências de desempenho](wiki/desempenho.md). As orientações para agentes ficam em [AGENTS.md](../AGENTS.md).

## Uso pelos participantes

1. Acesse o painel e entre pelo QR Code ou telefone do Telegram. O [cadastro](CREDITS.md) dispensa convite. Se o Telegram pedir a senha de duas etapas, use a senha que você definiu no aplicativo.
2. Confirme que a mesma conta está conectada, escolha o grupo e escreva a mensagem.
3. Escolha **Assim que detectar a abertura** ou **Tentar no horário combinado**. No primeiro modo, um grupo já aberto precisa fechar e abrir novamente. No [agendamento](ENVIO_AGENDADO_SERVIDOR.md), confira a janela em Brasília. O envio pode ocorrer até 10 segundos antes do horário se o grupo já permitir mensagens.
4. Para testar sem enviar ou gastar créditos, marque a simulação. Clique em **Preparar envio** e aguarde a confirmação do preparo. Confira o resultado no histórico.

Sair do painel preserva o preparo. **Cancelar envio preparado** encerra a espera. **Desconectar Telegram** encerra o preparo e tenta revogar a sessão. A [área de administração](ADMIN.md) exige permissão de administrador.

## Publicação e operação

O [Droplet da DigitalOcean](DROPLET.md) atende o domínio e executa o worker. O Supabase armazena os dados. A [alternativa na Vercel](DEPLOY.md) mantém o worker desligado na configuração versionada. Só um worker deve controlar as sessões. Verifique os comandos e preparos ativos antes de reiniciá-lo.

## Como funciona

```mermaid
flowchart LR
  P[Painel no Droplet] --> A[API FastAPI]
  A --> B[(PostgreSQL Supabase)]
  B <--> W[Worker Python + Telethon]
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
`PUBLIC_APP_URL=http://localhost:8000`. Consulte [DEPLOY.md](DEPLOY.md) para gerar a chave e configurar o primeiro acesso administrativo. As credenciais Telegram são da aplicação; cada usuário
autoriza sua própria sessão. A sessão do CLI não é reutilizada pelo painel.

Em um terminal:

```powershell
.\.venv\Scripts\python.exe -m cloud.worker
```

Em outro:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Abra http://localhost:8000. O código BOOTSTRAP_INVITE_CODE serve para o acesso administrativo inicial. SQLite é somente para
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
do repositório. No Droplet, a configuração privada fica fora do Git, em `/etc/queuebot`. Arquivos
legados `data/`, `versions/`, `.env` e sessões continuam excluídos do Git/build.
Consulte [SECRETS.md](SECRETS.md) para os nomes das variáveis e os caminhos locais.

## Limites do piloto

- Um Daemon, uma região e uma rodada ativa por usuário. Não aumente réplicas nem
  execute outro worker com o mesmo banco sem adaptar a coordenação.
- Reinício encerra as rodadas pendentes como interrompidas. Elas nunca são
  rearmadas automaticamente; resultados incertos exigem conferir o grupo.
- Revogação é aplicada pelo controle do worker na próxima verificação; mensagem
  já enviada não é apagada. Perda de conexão não gera tentativas repetidas.
- O painel acompanha o estado pelo banco. O worker conectado reage ao evento ou executa a janela agendada conforme o modo escolhido.
- A duração da chamada aceita inclui a resposta do Telegram. A posição real depende da fila e precisa ser observada à parte. Consulte o [protocolo de medição](wiki/experimento.md).

Referências: [Vercel Daemons](https://vercel.com/docs/daemons),
[FastAPI na Vercel](https://vercel.com/docs/frameworks/backend/fastapi),
[Conexões Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres),
[Sessões Telethon](https://docs.telethon.dev/en/stable/concepts/sessions.html).
