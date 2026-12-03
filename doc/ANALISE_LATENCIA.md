# Analise dos experimentos de latencia

Primeiro gere os relatorios conforme [DIAGNOSTICO.md](DIAGNOSTICO.md), usando
sempre um grupo controlado. A analise nao envia mensagens nem acessa o banco:

```bash
python -m diagnostics.analyze
python -m diagnostics.analyze --location local
```

Por padrao le os `queue-probe-*.json` da pasta privada de diagnostico. Use
`--directory /caminho/privado/results` para outra pasta. Se nao ha arquivos, informa
que a bateria ainda precisa ser executada; nao fabrica amostras de rede.

O JSON consolidado separa ambiente, simulacao/envio e versoes do medidor, Python e
Telethon. Exibe, por metrica, quantidade de amostras validas, mediana, p95 e maximo,
alem dos resultados de cada conta. Falhas continuam contadas; nao entram como
latencias de envios confirmados. Experimentos incompletos nao entram nas estatisticas
de sucesso. Arquivos identicos nao multiplicam a amostra. Valores ausentes nao viram
zero, e valores nao finitos ou negativos sao rejeitados nessas metricas.

Cinco execucoes sao um ponto de partida para detectar um padrao. O p95 ainda sera
instavel numa amostra pequena. Nao selecionar apenas a melhor execucao ou misturar
maquinas/modos diferentes para afirmar melhora.

## Marcas adicionais da versao 2

O cronometro antigo `event_to_send_ms` termina antes da chamada ao cliente Telegram.
Portanto nao inclui todo o trabalho do Telethon. No experimento agora observamos
tambem o metodo interno `_sender.send` do Telethon **1.45.0**, versao fixa do projeto:

| Metrica | Limite da observacao |
| --- | --- |
| `dispatch_to_enqueue_ms` | Entrada do callback Raw ate entrada no sender; inclui verificacoes do robô e resolucao da requisicao no cliente |
| `serialization_and_enqueue_ms` | Tempo da chamada original do sender: serializacao e colocacao na fila |
| `enqueue_to_response_ms` | Retorno do sender ate o callback do Future de resposta; inclui fila local, transporte, servidor e retorno |
| `within_run_arrival_spread_ms` | Diferenca entre callbacks mais cedo/mais tarde dentro da MESMA abertura |

O observador encaminha a requisicao original uma unica vez e devolve o mesmo Future,
sem modificar o payload ou repetir envios. Outros pedidos do cliente passam sem
medicao. Ele e removido ao terminar o experimento. Nao existe no worker de producao.
Se a versao/interface nao e a inspecionada, os campos adicionais ficam indisponiveis.
Os clocks e o callback extra acrescentam custo de observacao apenas no diagnostico.

Enfileirar **nao** significa escrever no socket nem receber a mensagem no servidor.
O callback de resposta e agendado pelo event loop: tambem nao e uma marca de chegada
ao socket. Datas do servidor continuam sem precisao suficiente para essa separacao.
Uma resposta demorada, sozinha, nao identifica rede, Telegram ou fila local como causa.

## Decidir a proxima mudanca

1. Comparar mediana, dispersao e maximos em varias rodadas com as mesmas contas.
2. Se o atraso ocorre antes do callback, investigar conexao, entrega/processamento de
   updates e ambiente. Nao atribuir esse trecho ao nosso handler.
3. Se `dispatch_to_enqueue_ms` e alto, comparar com `event_to_send_ms` e o atraso do
   event loop para localizar o custo anterior ao enfileiramento.
4. Se serializacao/enfileiramento e alto, investigar o sender sem contornar seus
   controles de sessao, ordenacao e confirmacao.
5. Para o trecho apos enfileirar, repetir a mesma bateria em ambientes diferentes
   antes de escolher outra regiao/hospedagem. Registrar cada ambiente em `--location`.
6. Alterar uma variavel por vez, repetir a bateria e manter apenas ganhos recorrentes.

O objetivo inicial e reduzir o atraso medido no grupo controlado. A verificacao das
posicoes em grupos reais fica para depois. As metricas antigas do banco continuam
uteis como referencia, mas nao permitem preencher retroativamente essas novas marcas.

## Custo de criptografia (offline)

```bash
python -m diagnostics.crypto_benchmark --iterations 200
```

Mede cifragem/decifragem de blocos sinteticos de 128, 512 e 2048 bytes pelo mesmo
AES-IGE usado pelo Telethon. Nao abre conexoes, usa contas, le banco nem envia
mensagens. Mostra o mecanismo efetivo (`cryptg`, `libssl` ou `pyaes`), mediana, p95
e maximo. Chave e dados sao gerados para o teste e descartados.

Essa medicao nao inclui o protocolo completo nem indica o atraso em producao.
Execute no ambiente de destino antes de atribuir o custo do computador local ao
servidor. Os relatorios controlados agora registram `crypto_backend`, e a analise
separa mecanismos diferentes para nao misturar amostras.

## Primeira aceleracao incorporada

`cryptg==0.6.1` foi acrescentado a `requirements.txt` e `pyproject.toml`. O Telethon
seleciona automaticamente essa extensao, sem mudar o fluxo de mensagens ou a
politica de tentativas. Referencias: [Telethon](https://docs.telethon.dev/en/stable/basic/installation.html#optional-dependencies)
e [cryptg no PyPI](https://pypi.org/project/cryptg/0.6.1/).

No benchmark local Windows/Python 3.12.13, com 200 amostras sinteticas por tamanho,
a mediana da cifragem passou de 0,406 para 0,0007 ms (128 bytes), 1,450 para 0,0013 ms
(512 bytes) e 5,589 para 0,0035 ms (2048 bytes). Decifragem tambem foi comparada.
Testes cruzados conferem igualdade dos bytes cifrados e recuperacao do texto original
entre a referencia Python e a extensao nativa, com chaves/IVs sinteticos.

Esses numeros medem SOMENTE criptografia nessa maquina. Nao representam ganho
de rede, tempo total de envio ou posicao. O servidor pode ja usar libssl e tera
outro custo de referencia. Repita no ambiente de destino e na bateria controlada.

Para reproduzir a comparacao offline, sem desinstalar nada:

```bash
python -m diagnostics.crypto_benchmark --iterations 200 --compare-python
```

A selecao temporaria da referencia Python ocorre apenas no processo desse comando.
Nao execute essa funcao embutida em um worker ativo. O comando nao cria clientes
Telegram. Reinicie os processos locais depois de instalar a dependencia para que
selecionem a extensao no proximo import. Na inicializacao o worker imprime
`Criptografia Telegram: cryptg`, permitindo conferir o mecanismo efetivamente usado.
Na Vercel, a instalacao e selecao dependem do proximo deploy.
