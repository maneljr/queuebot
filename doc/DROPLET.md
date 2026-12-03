# Queuebot no Droplet da DigitalOcean

O deploy usa Docker Compose com tres servicos: `proxy` (Caddy/HTTPS), `web`
(painel/API) e `worker` (Telegram). O Supabase continua sendo o banco persistente.
O worker nao publica portas. A porta 8080 do web so fica acessivel na rede interna
do proxy. Externamente sao publicados apenas HTTP 80 e HTTPS 443.

O worker tem um perfil separado: iniciar o site nao inicia as sessoes Telegram.
Isso permite preparar a migracao antes de desligar o worker da Vercel. Nao crie
recursos nem altere DNS com base apenas no preparo local: esta etapa ainda depende
do seu Droplet e das configuracoes privadas.

## 1. Servidor e DNS

Use um Droplet Linux x86_64 com Docker Engine e Docker Compose **2.30 ou superior**.
A imagem Docker do Marketplace da DigitalOcean facilita a instalacao. O formato
`raw` usado para o arquivo de runtime precisa dessa versao do Compose.

NYC3 e uma opcao inicial para medir; nao uma garantia de melhor latencia.
Compare a bateria com a mesma conta em outra regiao antes de decidir. As sessoes
consultadas durante a preparacao estavam no DC1, mas o datacenter da sessao nao
substitui a medicao da rota de rede.

No Cloud Firewall da DigitalOcean permita TCP 80/443 publicos e SSH 22 apenas das
origens administrativas necessarias. Nao abra 8080 nem PostgreSQL no Droplet.
Mantenha o sistema atualizado e o acesso SSH por chave. Docker publica portas
diretamente: nao dependa apenas de regras UFW para proteger uma porta publicada.

Antes do corte, um subdominio de teste apontado para o IP permite validar HTTPS.
No corte final, o A de `queuebot.com.br` deve apontar para o Droplet. Se houver
AAAA, ele tambem deve apontar para uma conectividade IPv6 funcional desse servidor
ou ser removido durante o corte. O Caddy emite/renova certificados automaticamente
quando o dominio resolve para o servidor e os desafios ACME conseguem chegar.

Referencias: [Docker no Marketplace](https://docs.digitalocean.com/products/marketplace/catalog/docker/),
[Cloud Firewalls](https://docs.digitalocean.com/products/networking/firewalls/getting-started/quickstart/),
[HTTPS do Caddy](https://caddyserver.com/docs/automatic-https).

## 2. Codigo e configuracao privada

No servidor, com os privilegios necessarios para `/opt`, `/etc` e Docker:

```bash
git clone https://github.com/maneljr/queuebot.git /opt/queuebot
cd /opt/queuebot
sudo install -d -m 700 /etc/queuebot
sudo cp -n deploy/droplet.env.example /etc/queuebot/deploy.env
sudo cp -n .env.cloud.example /etc/queuebot/runtime.env
sudo chmod 600 /etc/queuebot/deploy.env /etc/queuebot/runtime.env
sudoedit /etc/queuebot/deploy.env
sudoedit /etc/queuebot/runtime.env
```

Se `/opt/queuebot` ja existir, use o checkout existente e `git pull --ff-only`.
Os `cp -n` preservam configuracoes existentes; revise o conteudo sem sobrescrever
segredos. Nao execute comandos que imprimam todo o ambiente nos logs.

`deploy.env` so tem configuracao do Compose:

```dotenv
QUEUEBOT_DOMAIN=queuebot.com.br
QUEUEBOT_ENV_FILE=/etc/queuebot/runtime.env
QUEUEBOT_IMAGE_TAG=local
```

O dominio deve conter somente o hostname, sem protocolo, caminho ou barra final.
Para validar num subdominio, altere QUEUEBOT_DOMAIN antes de iniciar o proxy.
PUBLIC_APP_URL e APP_ENV sao definidos pelo Compose: `https://<QUEUEBOT_DOMAIN>`
e `production`, respectivamente. Isso mantem o proxy e a validacao de origem iguais.
VERCEL/VERCEL_ENV sao limpos no container para que a API sirva os arquivos locais.

Em `runtime.env`, preencha os mesmos valores privados usados em producao:

| Variavel | Regra |
| --- | --- |
| DATABASE_URL | Supabase, pooler transacional 6543 ou conexao compativel |
| WORKER_DATABASE_URL | Supabase, conexao direta ou pooler de sessao 5432 |
| SESSION_ENCRYPTION_KEY | **Preservar a chave atual** para ler as sessoes salvas |
| BOOTSTRAP_INVITE_CODE | Preservar o valor administrativo atual |
| TELEGRAM_API_ID / TELEGRAM_API_HASH | Credenciais atuais da aplicacao Telegram |
| SIGNUP_TRIAL_CREDITS | Campanha atual; 15 por padrao |

O runtime e lido como `KEY=valor` literal: nao use `export` nem aspas envolvendo os
valores. `$`, `#` e outros caracteres sao preservados pelo formato raw do Compose;
senhas dentro da URI PostgreSQL continuam exigindo URL encoding. Esses arquivos
ficam em `/etc/queuebot`, fora do Git e do contexto de build. Docker/administradores
do host conseguem acessar as variaveis dos containers; restrinja esse acesso.
GitHub Secrets ou Vercel Secrets nao sao copiados automaticamente para o Droplet.

## 3. Build e verificacao, sem iniciar o worker

```bash
sudo bash scripts/droplet.sh build
sudo bash scripts/droplet.sh check
```

O segundo comando verifica configuracao e conexao ao banco, sem conectar contas
Telegram. No primeiro deploy com um banco vazio, inicialize o esquema antes de
`check`/`web`, usando `docker compose` com o mesmo arquivo de configuracao:

```bash
sudo docker compose --env-file /etc/queuebot/deploy.env run --rm --no-deps web python -m cloud.manage init
```

Essa inicializacao e aditiva e nao conecta sessoes. No banco existente, as tabelas
ja devem existir. Depois, inicie somente o HTTP:

```bash
sudo bash scripts/droplet.sh web
sudo bash scripts/droplet.sh status
```

Valide a pagina inicial, assets e `/painel` usando o dominio configurado. O health
check HTTP verifica a conexao ao banco; a ausencia de worker nao o torna 503.
Se o banco nao responder, o proxy aguarda o web ficar saudavel.

**Antes do corte, `worker_online=true` pode se referir ao worker antigo da Vercel.**
Nao use login Telegram, preparo de envio ou benchmark de producao pelo novo site
nessa fase: os comandos no mesmo banco ainda poderiam ser processados pelo antigo.

## 4. Corte do worker e dominio

Escolha uma janela sem preparos aguardando. Pare o worker da Vercel e confirme seu
encerramento antes de iniciar o novo. Nao basta fechar a aba ou mudar o DNS.
Se ainda houver uma instancia ativa, o advisory lock do banco impede o novo worker
de entrar; ele pode ficar reiniciando ate que o antigo solte o lock.

```bash
sudo bash scripts/droplet.sh start-worker
sudo bash scripts/droplet.sh status
sudo bash scripts/droplet.sh logs
```

Confira `Criptografia Telegram: cryptg`, inicializacao sem conflito de lock e
`/api/health` com heartbeat atual. Depois da migracao, use Retomar conexao para as
contas de teste. Preservar a chave permite reutilizar sessoes validas, mas nao
restaura conexoes em memoria ou rodadas. Teste somente no grupo controlado primeiro.

Quando trocar o hostname/subdominio para `queuebot.com.br`, atualize `deploy.env`,
DNS e execute `sudo bash scripts/droplet.sh update` em janela sem preparos. O site
antigo pode continuar acessivel durante propagacao, mas seu worker deve ficar parado.

## 5. Atualizar, parar e acompanhar

```bash
cd /opt/queuebot
git pull --ff-only
sudo bash scripts/droplet.sh update
sudo bash scripts/droplet.sh status
sudo bash scripts/droplet.sh logs
```

`update` faz o build antes de parar processos; se o build falhar, nao para o worker.
Depois para o worker que estava rodando, substitui o web/proxy e inicia o worker
novamente. Um worker que ja estava parado permanece parado. Isso evita ativa-lo
acidentalmente durante a preparacao ou manutencao. Nenhuma rodada e rearmada.
O script nao faz git pull sozinho e nao executa reset/limpeza do checkout.

O worker recebe SIGTERM e tem ate 90 segundos para encerrar. Containers usam
`unless-stopped`: voltam apos reinicio do host se nao tiverem sido parados
explicitamente. Falhas de saude do web aparecem como unhealthy, mas essa politica
nao reinicia um processo so porque seu health check falhou. O worker trata quedas
de transporte por conta; acompanhe heartbeat/logs e disponibilidade do banco.

Para parar apenas o Telegram:

```bash
sudo bash scripts/droplet.sh stop-worker
```

Se uma atualizacao falhar apos parar o worker, ele pode permanecer parado: confira
status/logs e corrija antes de `start-worker`. Para voltar a uma revisao anterior,
use um checkout limpo dessa revisao, os mesmos segredos e refaca build/deploy em
janela de manutencao. Nunca reative o worker da Vercel antes de parar e confirmar
o encerramento do worker do Droplet. Nao apague os volumes do Caddy; contem os
certificados. O banco e as sessoes permanecem no Supabase.

## 6. Comparar latencia

Siga [DIAGNOSTICO.md](DIAGNOSTICO.md) e [ANALISE_LATENCIA.md](ANALISE_LATENCIA.md)
num ambiente de teste com sessoes dedicadas, usando `--location digitalocean-nyc3`.
Os modulos de diagnostico nao sao incluidos nas imagens de producao. Rode-os em
um ambiente separado no servidor, com as dependencias do projeto, sem reutilizar
as sessoes em uso pelo worker. A troca de provedor so deve ser avaliada depois
de medidas equivalentes, nao pela posicao de um unico envio.

## Validacao automatica

Os testes conferem a configuracao resolvida do Compose, preservacao de valores
literais, ausencia de portas publicadas no web/worker, perfil separado e ordem de
atualizacao (build antes de parar, stop antes de start). O CI tambem constroi as
imagens e executa smoke tests offline com banco sintetico, sem acessar contas reais.
Executar `docker compose config` sem `--quiet` pode exibir segredos; use o script.
