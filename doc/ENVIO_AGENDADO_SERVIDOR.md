# Envio agendado no servidor

O domínio `queuebot.com.br` é atendido pelo Droplet da DigitalOcean. O painel e um único worker contínuo executam em Docker Compose, com HTTPS pelo Caddy. A Vercel permanece como alternativa para o painel; seu worker Telegram fica com zero instâncias.

## Uso

1. Conecte seu Telegram e escolha o grupo e a mensagem.
2. Em **Quando enviar?**, escolha **Tentar no horário combinado**.
3. Informe data e hora da abertura em **Brasília**, nas próximas 24 horas.
4. Confira a janela e confirme o preparo. Depois pode fechar o navegador.

As chamadas começam 10 segundos antes e deixam de ser iniciadas 120 segundos depois do horário previsto. Cada nova tentativa aguarda a resposta da anterior, sem intervalo adicional. O limite absoluto é de 10.000 chamadas por preparo. Somente recusas explícitas de grupo fechado autorizam outra tentativa. Se o grupo já estiver aberto, a mensagem poderá ser enviada antes da hora prevista.

A primeira resposta de sucesso encerra o preparo. Cada preparo utiliza o mesmo identificador de mensagem do Telegram. Resultado incerto, queda de conexão e erro inesperado encerram as tentativas sem reenvio automático. Uma chamada iniciada antes do prazo pode terminar depois dele; seu resultado ainda é registrado.

FloodWait, SlowModeWait e demais pausas encerram a rodada e são guardadas por conta no banco. Uma restrição sem prazo exige revisão administrativa. Reconectar não remove a pausa. O modo por evento respeita a mesma pausa ao preparar.

## Créditos e histórico

É reservado um crédito por participação, independentemente de quantas recusas houver. Confirmação consome um crédito. Cancelamento antes do envio, fim da janela e limitação explícita devolvem a reserva. Resultado incerto e interrupção do worker deixam o crédito em conferência.

Simulações não enviam mensagens e não reservam créditos. No modo agendado, conferem o grupo no horário previsto; não representam uma medição de envio.

O histórico do cliente identifica agendamentos, horário de Brasília, tentativas e recusas, além da resposta final. As tabelas novas são `qb_round_schedules` e `qb_telegram_holds`, protegidas por RLS sem acesso público. A migração é aditiva e não altera saldos nem sessões anteriores.

## Publicação

Execute a migração com `python -m cloud.manage init` na imagem nova antes de trocar o painel. O worker também inicializa as tabelas ao iniciar. Antes de reiniciar o worker, confira se não há participações ou comandos ativos. Reinícios encerram preparos e nunca os rearmam automaticamente. Preserve a chave de criptografia e os arquivos de configuração privados em `/etc/queuebot`.

O loop de tentativas mantém métricas na memória e grava o resultado depois de terminar. Não há consulta ao banco entre recusas. Esse modo pode reduzir a espera pelo evento; não garante posição na fila.
