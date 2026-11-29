# Alterações

## Painel compartilhável — 28/11/2026

- Painel responsivo em português, convites por pessoa e conta administrativa.
- Login Telegram por QR, telefone/código e senha de duas etapas; seleção de grupo
  por nome, sem IDs na configuração do participante.
- API FastAPI na Vercel e worker contínuo via Vercel Daemons (beta).
- Supabase PostgreSQL com conexões separadas para API e worker. Criptografia de
  sessões e payloads de login, RLS e isolamento dos dados por usuário.
- Worker exclusivo por advisory lock; comandos interrompidos não são repetidos.
  Rodadas anteriores ao reinício precisam de novo preparo pelo usuário.
- Motor reutiliza o caminho otimizado, sem persistência entre abertura e envio.
- Configuração Vercel/Docker, guia de deploy, CI e proteção de arquivos privados.
- CLI e dados locais preservados; a sessão pessoal não é distribuída nem importada
  automaticamente no painel. Validação local não equivale a deploy remoto concluído.

## Persistência após o envio — 28/11/2026

- Remove o commit entre a detecção da abertura e a chamada ao Telegram, em ambas
  as estratégias. A reserva persistente ocorre somente antes de armar.
- Resultado e métricas são gravados após resposta ou falha. Falha de disco não
  dispara reenvio nem deixa o programa aguardando indefinidamente.
- Rodada interrompida pode permanecer `reserved`, inclusive se a chamada ao Telegram
  ocorreu; exige conferir o histórico. O mesmo ID continua bloqueado.
- Histórico preservado; nova coluna persistence_policy distingue pre_send e post_send.
  pre_send_commit_ms é 0 para os novos disparos.
- 22 testes locais, incluindo ordem de persistência, indisponibilidade do banco
  após envio e interrupção durante a chamada.
- Snapshot da revisão anterior em versions/python-optimized-1, sem credenciais
  nem sessão. Nenhuma nova rodada real foi armada nesta alteração.

## Python otimizado — 28/11/2026

- Estratégias `optimized` (padrão) e `baseline` no mesmo programa e banco.
- Estado inicial buscado na API; bloqueios gerais recebidos em updates aplicados
  em memória sem remover restrições individuais.
- Entidade completa do evento UpdateChannel usada quando disponível. Consulta de
  fallback para entidade ausente/mínima, lacuna de versão ou mudança da própria conta.
- Updates processados em sequência; eventos de outros membros ignorados.
- Requisição preparada antes de armar; logs do disparo emitidos após a chamada.
- Reserva e commit anteriores ao envio preservados. Checagem da expiração também
  após consultas, impedindo disparo por consulta que termine depois da janela.
- Migração aditiva do SQLite: estratégia, fonte de permissões, número de consultas
  no gatilho e duração do commit. Rodadas e resultados anteriores preservados.
- 19 testes locais, incluindo duplicação, restrições individuais, fallback,
  ordenação por versão, expiração durante consulta e migração de histórico.

Validação local usa cliente falso; seus tempos não são medições da rede Telegram.
A implementação não foi armada para enviar novas mensagens nesta alteração.
