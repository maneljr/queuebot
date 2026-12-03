# Queuebot na DigitalOcean

A modalidade escolhida e **Droplet + Docker Compose**. O guia operacional esta
em [DROPLET.md](DROPLET.md), com preparacao do servidor, variaveis privadas,
HTTPS, corte do worker da Vercel, atualizacao e rollback.

- `Dockerfile.web`: painel/API e assets, porta interna 8080.
- `Dockerfile.worker`: Telegram continuo, sem porta publica.
- `compose.yaml`: web, worker e proxy Caddy com certificados persistentes.
- `deploy/droplet.env.example`: configuracao publica de exemplo, sem segredos.
- `scripts/droplet.sh`: verificacao, build, HTTP, controle do worker e atualizacao.

O banco permanece no Supabase. Preserve a chave de criptografia atual. As sessoes
ficam no banco, nunca no disco efemero dos containers. Iniciar o HTTP nao inicia
o worker: ele so deve ser ativado depois de encerrar a instancia antiga na Vercel.

NYC3 e a regiao inicial sugerida para medir. O deploy nao fixa uma regiao e permite
repetir o experimento em outro Droplet. A melhoria de latencia precisa ser medida
conforme [ANALISE_LATENCIA.md](ANALISE_LATENCIA.md).

Nenhum servidor foi contratado, DNS alterado ou worker de producao parado durante
a preparacao do codigo. Segredos devem ser cadastrados em `/etc/queuebot`, fora
do repositorio. Os Secrets do GitHub/Vercel nao sao transferidos automaticamente.
