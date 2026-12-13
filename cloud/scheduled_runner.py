"""Scheduled server lifecycle. The loop does no DB reads/writes between refusals."""
import asyncio
import logging

from .runner import RoundRunner
from .scheduled_engine import Schedule, ScheduledSender
from .telegram_hold import WAIT_ERRORS


class ScheduledRoundRunner(RoundRunner):
    def __init__(self, *args, scheduled_for, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan = Schedule(scheduled_for)
        self.sender = ScheduledSender(self.client, self.peer, self.group_id, self.self_id,
                                      self.request.message, self.plan)
        self.result = None
        self.stop_status = None

    async def save_terminal(self):
        if self.terminal and not self.saved and self.result is not None:
            try:
                await asyncio.to_thread(self.db.save_schedule_result, self.id, self.result)
            except Exception:
                return
        was_saved = self.saved
        await super().save_terminal()
        # Diagnostic storage is independent of confirmation, credits and Telegram retries.
        if self.saved and not was_saved and self.result and self.result.get('attempts'):
            try:
                await asyncio.to_thread(self.db.save_attempt_metrics, self.id, self.result)
            except Exception as exc:
                logging.getLogger(__name__).warning('Telemetria indisponível (%s)', type(exc).__name__)
            finally:
                self.result['attempts'].clear()

    async def stop(self, status='cancelled'):
        self.stop_status = status
        self.sender.cancel()
        # Never cancel an in-flight RPC; let its accepted/unknown result settle first.
        if self.task and self.task is not asyncio.current_task():
            await asyncio.shield(self.task)

    async def run(self):
        try:
            await asyncio.to_thread(self.db.check_telegram_hold, self.self_id)
            self.status = 'waiting_schedule'
            await asyncio.to_thread(self.db.update_round, self.id, status=self.status,
                                    expires_at=self.plan.ends_at.timestamp())
            self.ready.set()
            if self.send:
                # Check a durable hold again during warmup, not between send attempts.
                preflight = self.sender.preflight
                async def checked_preflight():
                    await asyncio.to_thread(self.db.check_telegram_hold, self.self_id)
                    return await preflight()
                self.sender.preflight = checked_preflight
                self.result = await self.sender.run()
            else:
                status = await self.sender.wait_until(self.plan.opens_at)
                if not status:
                    await self.sender.preflight()
                self.result = dict(self.sender.result, status=status or 'simulated')
            status = self.result['status']
            if status == 'cancelled': status = self.stop_status or status
            if status == 'failed_preflight': status = 'failed'
            if status in ('clock_changed', 'suspended'): status = 'failed'
            if status == 'attempt_limit': status = 'expired'
            error = None
            if status == 'rate_limited':
                seconds = self.result.get('flood_wait_seconds')
                error = 'O Telegram pediu uma pausa' + (f' de {seconds} segundos.' if seconds is not None else ' sem informar prazo. Solicite uma revisão.')
            elif status == 'uncertain':
                error = 'Resultado incerto. Confira o grupo antes de preparar outro envio. Nenhuma tentativa adicional foi feita.'
            elif status == 'failed':
                error = 'O agendamento foi encerrado na conferência do grupo, da conta ou do relógio. Prepare novamente após conferir esses dados.'
            await self.finish(status, message_id=self.result.get('message_id'),
                send_to_ack_ms=self.result.get('send_to_ack_ms'), permission_source='scheduled', error=error)
        except asyncio.CancelledError:
            self.sender.cancel()
            self.result = self.sender.result
            await self.finish('interrupted', error='Execução interrompida. Confira o grupo antes de preparar novamente.')
            raise
        except WAIT_ERRORS as exc:
            self.result = dict(self.sender.result, error_type=type(exc).__name__)
            await self.finish('rate_limited', error='O Telegram pediu uma pausa. Nenhuma mensagem adicional será enviada.')
        except Exception:
            self.initial_error = 'Não foi possível preparar o agendamento. Confira a conexão, a conta e o horário.'
            self.result = self.sender.result
            await self.finish('failed', error=self.initial_error)
        finally:
            self.ready.set()
