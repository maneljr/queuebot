# Queda e recuperacao da conexao Telegram

O heartbeat do worker indica que o processo esta vivo. Ele nao garante que cada
conta mantenha uma conexao Telegram ativa. O worker agora observa o future
`client.disconnected` de cada transporte e consome suas excecoes, inclusive durante
login e tentativas de conexao que falharam. Isso trata a origem do aviso
`Future exception was never retrieved` associado a esse future, sem silenciar
globalmente os logs ou as excecoes do programa.

Em uma queda de uma conta previamente autorizada:

1. Encerra a rodada em espera como `disconnected`. Se um envio ja estiver em curso,
   aguarda seu resultado; `confirmed` e `uncertain` nao sao substituidos.
2. Atualiza o estado da conta para desconectada e avisa no painel.
3. Tenta recuperar apenas a conexao apos esperas de 2, 5 e 15 segundos. Sao no
   maximo tres tentativas, cada uma limitada a 30 segundos. As esperas ocorrem em
   uma tarefa da conta, sem bloquear o loop de comandos/heartbeat do worker.
4. Verifica se o usuario ainda pode acessar e se a geracao de bloqueio administrativo
   continua valida antes de tentar. Sessao revogada/nao autorizada exige login manual.
5. Ao recuperar, valida a identidade novamente e informa que a rodada anterior nao
   foi retomada. Ao esgotar tentativas, pede Retomar conexao ou novo login.

Um novo transporte ganha seu proprio monitor. Desconectar explicitamente ou encerrar
o worker cancela o monitor e suas esperas; nao inicia uma nova tentativa automatica.
Falhas de login nao entram no ciclo de recuperacao de contas ja autorizadas.
Tambem nao ha restauracao automatica das contas/rodadas ao reiniciar o processo.

O Telethon continua com `auto_reconnect=False` e `connection_retries=0`. A recuperacao
e controlada pelo Queuebot para garantir que a rodada anterior seja encerrada antes
de restabelecer o transporte. O envio continua com `request_retries=0` depois da
autorizacao. Nao ha reenvio, rearmamento ou consulta de banco no gatilho de abertura.

Os logs de queda identificam a conta pelo UUID interno; nao incluem nome, telefone,
codigo, senha ou sessao Telegram. Esses identificadores permitem correlacionar a
ocorrencia com o historico. Logs que forem compartilhados externamente devem ter
os UUIDs removidos se nao forem necessarios para a investigacao.

Esta correcao exige reiniciar o worker e a API locais, ou publicar a nova versao
da API e do Daemon na Vercel. Nao requer migracao de banco ou novas variaveis.
