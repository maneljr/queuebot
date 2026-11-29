# Publicacao em repositorio publico

O Git deve conter codigo, testes, dependencias fixadas, licenca da fonte,
configuracoes de deploy, exemplos SEM valores reais e migracoes SQL do esquema.
Testes e migracoes sao parte do projeto; nao sao dados privados de execucao.

Ficam fora do Git: arquivos .env reais, sessoes Telegram, bancos/dados locais,
backups, arquivos de trabalho, logs, exportacoes, pacotes ZIP, ambientes virtuais,
dependencias instaladas, caches e estado local de provedores. Os registros internos
doc/SUPABASE.md, doc/VALIDATION.md, doc/PRODUCT.md e doc/DESIGN.md ficam apenas locais.
O guia publico doc/SECRETS.md continua no Git porque explica nomes e configuracao,
sem revelar valores. A referencia do seu projeto Supabase tambem foi removida dos
modelos e guias publicaveis, embora ela nao seja uma credencial.

Antes de publicar, na raiz:

```powershell
git status --short
.\.venv\Scripts\python.exe scripts/check_secrets.py
git add .
.\.venv\Scripts\python.exe scripts/check_secrets.py
git diff --cached --stat
```

O verificador inclui arquivos forcados com git add -f e analisa conteudo em busca
de credenciais locais conhecidas, chaves privadas, URIs PostgreSQL com senha e
padroes comuns de tokens. Ele exibe nomes de arquivos/motivos, nunca os valores.
O GitHub Actions executa essa verificacao em push e pull request. Ela pode bloquear
um check, mas nao impede o primeiro envio de um segredo ao GitHub: execute localmente
antes do push. Deteccao por padroes nao garante ausencia de todo tipo de segredo.

O .gitignore nao remove um arquivo que ja foi rastreado/commitado. Se isso ocorrer,
retire-o do indice com git rm --cached -- CAMINHO e revise o historico. Se um segredo
chegou a um remoto, remove-lo do commit atual nao revoga a credencial: rotacione-o
no provedor e trate o historico separadamente. Nao apague seus arquivos privados
locais para tentar limpar o Git.

Os segredos de producao ficam na Vercel, tipo Secret, escopo Production, conforme
[SECRETS.md](SECRETS.md). O codigo os le via variaveis de ambiente. Nunca os coloque
em vercel.json, Dockerfile, workflows, URLs do navegador ou arquivos de exemplo.
