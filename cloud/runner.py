"""Rodada em memoria. Banco consultado antes de armar e gravado apos o envio."""
import asyncio
import secrets
import time

from telethon import events, functions, types, utils

from core import Gate, text_allowed, utc_now
from permissions import PermissionState
from .telegram_hold import ProtectedTelegramClient, WAIT_ERRORS


class RoundRunner:
    def __init__(self, client, db, round_id, peer, group_id, self_id, message, send, seconds, *, protect=False):
        self.client = ProtectedTelegramClient(client, db, self_id) if protect else client
        self.db, self.id, self.peer = db, round_id, peer
        self.group_id, self.self_id = group_id, self_id
        self.send, self.seconds = send, seconds
        self.request = functions.messages.SendMessageRequest(
            peer=peer, message=message, random_id=secrets.randbits(63))
        self.gate, self.lock = Gate(), asyncio.Lock()
        self.ready, self.done = asyncio.Event(), asyncio.Event()
        self.state = None
        self.status = 'reserved'
        self.terminal = None
        self.saved = False
        self.task = None
        self.initial_error = None

    async def start(self):
        self.task = asyncio.create_task(self.run())
        await self.ready.wait()
        if self.initial_error:
            raise ValueError(self.initial_error)

    async def save_terminal(self):
        if self.terminal and not self.saved:
            try:
                if isinstance(self.client, ProtectedTelegramClient):
                    await self.client.save_hold()
                await asyncio.to_thread(self.db.update_round, self.id, **self.terminal)
                self.saved = True
            except Exception:
                # Somente o registro pode ser repetido; a chamada de envio nunca e repetida.
                pass

    async def finish(self, status, **metrics):
        if self.terminal:
            return
        self.status = status
        self.terminal = {'status': status, **metrics}
        self.done.set()
        await self.save_terminal()

    async def stop(self, status='cancelled'):
        async with self.lock:
            if not self.terminal:
                await self.finish(status)

    async def handle(self, update):
        if not self.ready.is_set() or self.done.is_set():
            return
        relevant = (
            isinstance(update, types.UpdateChannel) and update.channel_id == self.group_id
            or isinstance(update, types.UpdateChatDefaultBannedRights)
            and utils.get_peer_id(update.peer) == utils.get_peer_id(self.state.channel)
            or isinstance(update, types.UpdateChannelParticipant)
            and update.channel_id == self.group_id and update.user_id == self.self_id)
        if not relevant:
            return
        event_ns, event_at = time.perf_counter_ns(), utc_now()
        async with self.lock:
            if self.done.is_set():
                return
            if time.monotonic() >= self.deadline:
                await self.finish('expired')
                return
            metrics = {'event_at': event_at}
            try:
                source = self.state.apply(update)
                if source == 'ignored':
                    return
                check_start = time.perf_counter_ns()
                if source == 'refresh':
                    self.state.channel = await asyncio.wait_for(self.client.get_entity(self.peer), 15)
                    source = 'fallback_rpc'
                if self.done.is_set():
                    return
                allowed = text_allowed(self.state.channel)
                metrics.update(permission_source=source,
                               check_ms=(time.perf_counter_ns() - check_start) / 1e6)
                if time.monotonic() >= self.deadline:
                    await self.finish('expired')
                    return
                if not self.gate.update(allowed):
                    self.status = 'waiting_block' if allowed else 'waiting_open'
                    return
                # Hot path: nenhuma fila, consulta ao banco ou gravação antes desta chamada.
                if not self.send:
                    await self.finish('simulated', **metrics)
                    return
                send_ns = time.perf_counter_ns()
                metrics['event_to_send_ms'] = (send_ns - event_ns) / 1e6
                result = await asyncio.wait_for(self.client(self.request), 30)
                ack_ns = time.perf_counter_ns()
                metrics['send_to_ack_ms'] = (ack_ns - send_ns) / 1e6
                message_id = getattr(result, 'id', None)
                for item in getattr(result, 'updates', []):
                    if isinstance(item, types.UpdateMessageID):
                        message_id = item.id
                    elif isinstance(item, (types.UpdateNewMessage, types.UpdateNewChannelMessage)):
                        message_id = item.message.id
                await self.finish('confirmed', message_id=message_id, **metrics)
            except WAIT_ERRORS as exc:
                await self.finish('rate_limited', error='O Telegram pediu uma pausa. Nenhum reenvio automático será feito. ' + type(exc).__name__, **metrics)
            except Exception as exc:
                # Falha de rede pode ocorrer depois de o servidor aceitar a mensagem.
                await self.finish('uncertain', error='Não foi possível confirmar o resultado. '
                                  'Confira o histórico do grupo antes de preparar outro envio. '
                                  f'({type(exc).__name__})', **metrics)

    async def run(self):
        self.client.add_event_handler(self.handle, events.Raw())
        try:
            initial = await asyncio.wait_for(self.client.get_entity(self.peer), 15)
            allowed = text_allowed(initial)
            self.state = PermissionState(initial)
            self.gate.update(allowed)
            self.status = 'waiting_block' if allowed else 'waiting_open'
            self.deadline = time.monotonic() + self.seconds
            await asyncio.to_thread(self.db.update_round, self.id, status=self.status,
                                    expires_at=time.time() + self.seconds)
            self.ready.set()
            last_saved = self.status
            while not self.done.is_set():
                try:
                    await asyncio.wait_for(self.done.wait(), 0.5)
                except asyncio.TimeoutError:
                    pass
                if self.done.is_set():
                    break
                if not self.gate.claimed:
                    if not self.client.is_connected():
                        await self.finish('disconnected', error='Conexão perdida. A rodada foi encerrada sem reenvio automático.')
                    elif time.monotonic() >= self.deadline:
                        await self.finish('expired')
                    elif self.status != last_saved:
                        # Atualizacao de espera em tarefa separada do handler; nunca bloqueia o disparo.
                        await asyncio.to_thread(self.db.update_round, self.id,
                            only_active=True, status=self.status)
                        last_saved = self.status
        except asyncio.CancelledError:
            await self.finish('interrupted', error='Execução interrompida. Confira o histórico antes de preparar novamente.')
            raise
        except WAIT_ERRORS:
            self.initial_error = 'O Telegram pediu uma pausa. Aguarde antes de preparar outro envio.'
            await self.finish('rate_limited', error=self.initial_error)
        except Exception:
            self.initial_error = 'Não foi possível preparar este grupo. Confirme a conexão e use uma conta participante, sem administração.'
            await self.finish('failed', error=self.initial_error)
        finally:
            self.ready.set()
            self.client.remove_event_handler(self.handle)
