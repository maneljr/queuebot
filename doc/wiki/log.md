# Histórico da wiki

[Índice](index.md) · [Regras de manutenção](../../AGENTS.md)

Acrescente entradas ao final. A data é a da análise. Ao incorporar um fato anterior, informe a data da observação ou a revisão de origem no corpo.

## [2026-12-13] incorporação | Contexto inicial

Consolidados [arquitetura](arquitetura.md) e [motivos das decisões](decisoes.md) a partir de `61df47f`, dos guias técnicos e da publicação acompanhada em 09/12. A configuração ativa usa um worker no Droplet. Corrigidas referências antigas no guia de entrada sobre convite, Vercel e modos de envio.

## [2026-12-13] análise | Posição relatada e ensaio pareado

Incluídos o relato de 47º lugar, o resumo sem identificadores da consulta de produção e a reanálise dos cinco pares com a observação da administradora. A [linha de base](desempenho.md) distingue os três tipos de evidência. O [próximo experimento](experimento.md) propõe medir o fim da última recusa e a demora local até a próxima chamada. Nenhuma alteração no mecanismo de envio decorre desta análise.

## [2026-12-13] implementação | Telemetria de tentativas

Adicionada série por participação no [administrativo](../ADMIN.md), com medição do início da janela, recusas, pausas locais e confirmação. Testes offline cobrem falha de armazenamento, resposta incerta, liquidação antes da gravação e paginação. Os dados históricos não foram reconstruídos. A [comparação controlada](experimento.md) continua aberta.

## [2026-12-13] interface | Tema claro e escuro

O [controle de tema](../../public/assets/theme.js) na entrada, no painel e na administração segue o sistema até a primeira escolha. A preferência local é compartilhada entre as abas da mesma origem e aplicada antes da primeira pintura. A [paleta](../../public/assets/theme.css) mantém o QR legível e diferencia estados e séries dos gráficos. Não há gravação de tema no servidor.

## [2026-12-16] interface | Posição e pessoas no grupo

O titular pode informar a posição e, se souber, o tamanho do grupo após um envio real confirmado. O painel administrativo mostra o relato nos detalhes da participação junto da telemetria. O relato manual permite coletar a posição da fila organizada pela loja. Ao comparar resultados, considere a cobertura e a precisão dos relatos.

## [2026-12-16] interface | Aviso após envio confirmado

O painel abre o formulário de posição quando encontra o envio real mais recente confirmado e sem posição. A abertura automática é lembrada por cliente no navegador. A pessoa pode fechar sem responder e voltar pelo histórico. O aviso também aparece quando a pessoa retorna ao painel depois da confirmação, desde que ainda não tenha sido exibido naquele navegador.
