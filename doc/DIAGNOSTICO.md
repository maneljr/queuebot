# Diagnostico de atraso e posicao

O experimento usa o mesmo `RoundRunner` do produto, com uma conta administradora
e ate dez contas participantes comuns em um **supergrupo de teste controlado**.
Todos os clientes rodam no mesmo processo e usam o mesmo relogio monotonicamente
crescente. Nao usa o banco, nao reserva creditos e nao altera o worker de producao.

## Preparar as contas

Use o Python do ambiente do Queuebot, com `requirements.txt` instalado. Execute
os comandos a partir da pasta do projeto. As credenciais `TELEGRAM_API_ID` e
`TELEGRAM_API_HASH` sao lidas do arquivo privado habitual `cloud.env`, fora do Git.
Se necessario, informe `--config /caminho/privado/cloud.env` **antes** do subcomando.

Crie sessoes exclusivas para diagnostico; nao copie sessoes do banco ou do worker.
Cada comando pede o telefone, codigo e, quando necessario, a senha do Telegram no
terminal. Os participantes podem autenticar suas contas no ambiente de teste com
o operador. Essas sessoes dao acesso as contas: mantenha-as em armazenamento privado.

```bash
python -m diagnostics.queue_probe login --session controle
python -m diagnostics.queue_probe login --session participante_a
python -m diagnostics.queue_probe login --session participante_b
```

No Windows elas ficam em `%LOCALAPPDATA%/Queuebot/diagnostics/sessions`. Em outros
sistemas, em `~/.local/share/queuebot/diagnostics/sessions`, ou sob `QUEUEBOT_HOME`.
Nao ha reutilizacao de sessao do produto. A conta `controle` precisa ser criadora
ou administradora com permissao de alterar restricoes. As outras precisam ser
contas diferentes, membros comuns, sem restricao individual. O programa verifica
essas condicoes antes de abrir o grupo. Cada conta deve estar no grupo previamente.

## Rodar primeiro sem mensagens

Feche o envio de mensagens manualmente no grupo. Substitua o ID de exemplo pelo
ID do **grupo de teste**. A flag explicita autoriza uma abertura real, inclusive no
modo de simulacao. Nao execute contra um grupo de fila real.

```bash
python -m diagnostics.queue_probe run \
  --controller controle \
  --participant participante_a --participant participante_b \
  --group -1001234567890 --open-controlled-group --location local
```

O programa conecta todas as contas, arma os participantes e so entao envia uma
unica RPC de abertura pela conta controladora. Na simulacao mede a deteccao sem
mandar mensagens; as posicoes ficam vazias. O grupo permanece aberto ao terminar.

## Medir a ordem real

Feche o grupo novamente e acrescente `--send` ao mesmo comando. Isso envia uma
mensagem de teste por conta participante. Cada execucao tem um marcador distinto.
Depois da resposta, o programa espera 3 segundos e consulta o historico pela conta
controladora. `--settle 10` permite observar por mais tempo, ate 15 segundos.

O relatorio JSON fica fora do repositorio, em `Queuebot/diagnostics/results`.
Tambem e possivel usar `--output` apontando para outra pasta privada. O programa
recusa sessoes/resultados dentro do repositorio. Nao exporta texto das mensagens,
telefones, nomes pessoais ou chaves de sessao. Exporta IDs do grupo/mensagens e os
apelidos de teste fornecidos na CLI; trate esses relatorios como privados.

Nenhuma abertura ou mensagem e repetida automaticamente. Se a abertura der timeout,
ela pode ter acontecido: confira o grupo antes de repetir. O relatorio parcial e
salvo. Nao ha fechamento automatico, exclusao de mensagens ou restauração de
permissoes em caso de falha. Prepare o proximo teste manualmente.

## Interpretar sem confundir as medidas

| Campo | O que mede |
| --- | --- |
| `open_rpc_ms` | Inicio do comando de abertura ate sua resposta |
| `open_request_to_dispatch_ms` | Inicio do comando de abertura ate entrada no callback Raw da conta participante |
| `dispatch_minus_open_ack_ms` | Callback menos resposta da abertura; pode ser negativo |
| `event_to_send_ms` | Entrada no handler do produto ate iniciar a RPC de envio |
| `send_to_ack_ms` | Inicio do envio ate resposta; nao e o instante exato de insercao no grupo |
| `position` | Ordem das mensagens comuns apos o ultimo ID anterior ao comando de abertura |
| `dc_id` | Datacenter da sessao de teste, sem inferir distancia geografica |
| `loop_lag_ms` | Amostras de atraso do event loop, a cada 20 ms; nao mede fila interna do Telethon |

O Telegram nao fornece o instante preciso de aplicacao da abertura. Esse instante
fica dentro da janela inicio/resposta da RPC. Logo, nao chamamos
`open_request_to_dispatch_ms` de latencia exata de entrega do evento. O callback Raw
tambem vem depois do processamento interno do Telethon; nao e uma marca no socket.
Datas de mensagens no servidor tem precisao de segundos e nao servem para medir
milissegundos. Os clocks adicionais existem apenas no experimento e acrescentam
um pequeno custo de observacao; o codigo de producao nao foi alterado.

A ordem usa IDs reais e ignora mensagens de servico. Inclui outras mensagens comuns
publicadas depois do marcador, inclusive de administradores: num grupo isolado isso
permite conferir a ordem do teste, mas nao equivale automaticamente a uma regra de
fila comercial. Posicao vazia significa que a mensagem nao foi observada ou que nao
houve envio. Se houver mais de 1000 itens no intervalo, `history_complete=false`
e nenhuma posicao e afirmada. O intervalo termina na consulta apos `--settle`.

## Bateria recomendada

1. Fazer uma simulacao para confirmar contas e permissoes.
2. Fazer cinco execucoes com envio, fechando o grupo entre elas.
3. Comparar dispersao da chegada ao callback entre contas, ordem e tempos de RPC.
4. Repetir em outro ambiente, sempre com todas as contas e o controlador juntos.
   Use `--location` para identificar cada ambiente e registre a regiao real a parte.
5. Para investigar o Vercel, rodar a bateria em ambiente equivalente ao Daemon.
   Um teste local nao mede o caminho de rede do Daemon de producao nem sua carga.

Chegada tardia ao callback, com `event_to_send_ms` baixo, localiza o atraso antes do
handler; ainda precisamos distinguir rede, entrega de updates e processamento
interno. RPC lenta sozinha nao prova insercao tardia. Event loop com atraso pode
indicar disputa de processamento, mas a correlacao precisa se repetir. Nao usar uma
unica execucao para escolher hospedagem ou linguagem.

Esta ferramenta esta pronta para a bateria; a execucao real exige autenticar as
sessoes dedicadas e escolher um grupo de teste. Nao ha envio automatico para os
usuarios cadastrados ou consultas de historico de seus grupos privados.

Para consolidar os relatorios, observar o custo de enfileiramento e comparar
criptografia offline, siga [ANALISE_LATENCIA.md](ANALISE_LATENCIA.md).
