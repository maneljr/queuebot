"""Daemon continuo. Nunca execute este modulo como uma Vercel Function."""
import asyncio
import base64
import io
import signal
import time
from contextlib import contextmanager
from pathlib import Path

import qrcode
from sqlalchemy import text
from telethon import TelegramClient, errors, types, utils
from telethon.sessions import StringSession

from core import text_allowed
from .crypto_backend import crypto_backend
from .database import Database
from .runner import RoundRunner
from .scheduled_runner import ScheduledRoundRunner
from .send_schedule import schedule_plan
from .settings import Settings


def qr_image(url):
    output = io.BytesIO()
    qrcode.make(url).save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()


def friendly_error(exc):
    messages = {
        'PhoneNumberInvalidError': 'Número inválido. Inclua o código do país, por exemplo +55.',
        'PhoneCodeInvalidError': 'Código incorreto. Confira a mensagem do Telegram.',
        'PhoneCodeExpiredError': 'O código expirou. Solicite outro código.',
        'PasswordHashInvalidError': 'Senha do Telegram incorreta. Confira e tente novamente.',
        'SessionRevokedError': 'A conexão foi revogada no Telegram. Conecte a conta novamente.',
        'AuthKeyUnregisteredError': 'Sua conexão expirou. Conecte o Telegram novamente.',
        'ApiIdInvalidError': 'O serviço precisa revisar as credenciais da aplicação Telegram.',
        'FloodWaitError': 'O Telegram pediu uma pausa. Aguarde antes de tentar novamente.',
        'TimeoutError': 'O Telegram demorou a responder. Tente novamente.',
    }
    if type(exc).__name__ in messages:
        return messages[type(exc).__name__]
    if isinstance(exc, ValueError):
        return str(exc)  # Somente mensagens de dominio produzidas por este modulo.
    return 'Não foi possível concluir. Confira sua conexão ou tente novamente em alguns instantes.'


class Account:
    def __init__(self, user_id, db, settings, *, onboarding=False):
        self.user_id, self.db, self.settings = user_id, db, settings
        self.onboarding, self.login_completed = onboarding, False
        self.login_session_saved = False
        self.lock = asyncio.Lock()
        self.client = None
        self.qr_task = None
        self.qr = None
        self.phone = None
        self.code_hash = None
        self.me = None
        self.runner = None
        self.admin_block_id = None
        self.connection_task = None
        self.closing = False
        self.recovery_notice = None
        self.recovery_delays = (2, 5, 15)

    async def state(self, status, **values):
        if self.onboarding:
            await asyncio.to_thread(self.db.save_login_state, self.user_id, {'status': status, **values})
        else:
            await asyncio.to_thread(self.db.save_account, self.user_id, state={'status': status, **values})

    def observe_connection(self, *, watch=True):
        """Consume Telethon's disconnect future even during login/failed connects."""
        if not self.client:
            return
        future = getattr(self.client, 'disconnected', None)
        if future is None:
            return
        def consume(done):
            if not done.cancelled():
                done.exception()
        future.add_done_callback(consume)
        if not watch:
            return
        previous = self.connection_task
        if previous and previous is not asyncio.current_task() and not previous.done():
            previous.cancel()
        self.connection_task = asyncio.create_task(self.watch_connection(self.client, future))
        # The monitor itself must never leave an unobserved exception either.
        self.connection_task.add_done_callback(consume)

    async def stop_connection_watch(self):
        task, self.connection_task = self.connection_task, None
        if task and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def recovery_user_allowed(self):
        user = await asyncio.to_thread(self.db.user, self.user_id)
        return bool(user and not user['disabled']
                    and user.get('admin_block_id') == self.admin_block_id)

    async def watch_connection(self, client, future):
        try:
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass  # Connection errors are handled below, without logging secrets.
            async with self.lock:
                if self.client is not client or self.closing or self.login_completed or client.is_connected():
                    return
                was_authorized = self.me is not None and not self.onboarding
                self.me = None
                self.recovery_notice = 'Conexão restabelecida. O preparo anterior não foi retomado; confira o histórico antes de preparar outro.'
                # Stop waits for an in-flight sender: confirmed/uncertain are never rewritten.
                if self.runner:
                    await self.runner.stop('disconnected')
                await self.state('disconnected', error='A conexão com o Telegram caiu. Nenhum envio será repetido automaticamente.')
                print(f'Telegram desconectado; conta={self.user_id}; rodada nao rearmada.', flush=True)
                if not was_authorized:
                    return
            for attempt, delay in enumerate(self.recovery_delays, 1):
                await asyncio.sleep(delay)
                async with self.lock:
                    if self.client is not client or self.closing:
                        return
                    if client.is_connected() and self.me is not None:
                        return  # A manual command already restored this connection.
                    if not await self.recovery_user_allowed():
                        return
                    await self.state('reconnecting', attempt=attempt,
                        error=f'A conexão caiu. Tentando reconectar ({attempt}/{len(self.recovery_delays)}). O preparo anterior não será retomado.')
                    try:
                        await asyncio.wait_for(self.require_authorized(), 30)
                        # ensure_client installs the monitor for the NEW transport.
                        return
                    except asyncio.CancelledError:
                        raise
                    except (errors.SessionRevokedError, errors.AuthKeyUnregisteredError,
                            errors.AuthKeyDuplicatedError, errors.UserDeactivatedError, ValueError):
                        self.me = None
                        await client.disconnect()
                        await self.state('disconnected', error='Não foi possível autorizar a sessão. Conecte sua conta novamente.')
                        return
                    except Exception:
                        self.me = None
                        await client.disconnect()
            async with self.lock:
                if self.client is client and not self.closing:
                    await self.state('disconnected', error='Não foi possível recuperar a conexão após três tentativas. Use Retomar conexão ou conecte novamente. O preparo anterior não foi retomado.')
        except asyncio.CancelledError:
            raise
        except Exception:
            # A database/control failure must not terminate the worker or expose payloads.
            print(f'Falha no controle da conexao; conta={self.user_id}; reconexao automatica encerrada.', flush=True)


    async def ensure_client(self):
        if self.client is None:
            account = None if self.onboarding else await asyncio.to_thread(self.db.account, self.user_id)
            session = (self.db.unseal(account['session_cipher']) or '') if account else ''
            self.client = TelegramClient(StringSession(session), self.settings.api_id,
                self.settings.api_hash, request_retries=2, connection_retries=0,
                auto_reconnect=False, flood_sleep_threshold=0, sequential_updates=True,
                raise_last_call_error=True, device_model='Queuebot', app_version='2.0')
        if not self.client.is_connected():
            self.closing = False
            if self.me is not None:
                self.me = None
                self.recovery_notice = 'Conexão restabelecida. O preparo anterior não foi retomado; confira o histórico antes de preparar outro.'
                if self.runner:
                    await self.runner.stop('disconnected')
                await self.state('disconnected', error='A conexão caiu. O preparo anterior foi encerrado.')
            # Observe the future before another connect replaces its transport generation.
            self.observe_connection(watch=False)
            try:
                await asyncio.wait_for(self.client.connect(), 15)
            except BaseException:
                self.observe_connection(watch=False)
                raise
            self.observe_connection()
        return self.client

    async def authorized(self):
        self.me = await self.client.get_me()
        if not self.me or self.me.bot:
            raise ValueError('Conecte uma conta pessoal do Telegram, não uma conta de bot.')
        if self.onboarding:
            stored = await asyncio.to_thread(self.db.complete_login, self.user_id, self.me.id,
                self.me.first_name or 'Cliente Telegram', getattr(self.me, 'username', None),
                StringSession.save(self.client.session), phone=getattr(self.me, 'phone', None))
            self.login_completed = True
            self.login_session_saved = stored
            if not stored:
                await self.client.log_out()
            await self.client.disconnect()
            self.client, self.me = None, None
            return
        try:
            await asyncio.to_thread(self.db.bind_telegram, self.user_id, self.me.id,
                self.me.first_name, getattr(self.me, 'username', None))
        except ValueError:
            await self.client.disconnect()
            self.client, self.me = None, None
            await self.state('wrong_account')
            raise
        self.client._request_retries = 0  # Telethon 1.45.0: sem retry de RPC em rodadas.
        await asyncio.to_thread(self.db.save_account, self.user_id,
            state={'status': 'connected', 'name': self.me.first_name or 'Conta conectada',
                   **({'notice': self.recovery_notice} if self.recovery_notice else {})},
            session=StringSession.save(self.client.session))

    async def require_authorized(self):
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            await self.state('disconnected')
            raise ValueError('Conecte sua conta do Telegram para continuar.')
        if self.me is None:
            await self.authorized()

    async def cancel_qr(self):
        if self.qr_task and not self.qr_task.done():
            self.qr_task.cancel()
            try:
                await self.qr_task
            except asyncio.CancelledError:
                pass
        self.qr_task, self.qr = None, None

    async def wait_qr(self, qr):
        try:
            await qr.wait(timeout=35)
            async with self.lock:
                if self.qr is qr:
                    await self.authorized()
        except errors.SessionPasswordNeededError:
            async with self.lock:
                if self.qr is qr:
                    await self.state('password_required')
        except asyncio.CancelledError:
            raise
        except ValueError as exc:
            await self.state('error' if self.onboarding else 'wrong_account', error=friendly_error(exc))
        except Exception:
            async with self.lock:
                if self.qr is qr:
                    await self.state('qr_expired')

    async def execute(self, kind, payload):
        async with self.lock:
            if kind == 'qr':
                await self.ensure_client()
                if await self.client.is_user_authorized():
                    await self.authorized()
                    return {}
                await self.cancel_qr()
                self.client._request_retries = 2
                self.qr = await self.client.qr_login()
                image = await asyncio.to_thread(qr_image, self.qr.url)
                await self.state('qr_ready', qr_image=image, expires_at=self.qr.expires.timestamp())
                self.qr_task = asyncio.create_task(self.wait_qr(self.qr))
                return {}
            if kind == 'phone':
                await self.ensure_client()
                if await self.client.is_user_authorized():
                    await self.authorized()
                    return {}
                await self.cancel_qr()
                self.client._request_retries = 2
                sent = await self.client.send_code_request(payload['phone'])
                self.phone, self.code_hash = payload['phone'], sent.phone_code_hash
                await self.state('code_required')
                return {}
            if kind == 'code':
                if not self.client or not self.phone or not self.code_hash:
                    raise ValueError('Solicite um novo código para continuar.')
                try:
                    await self.client.sign_in(phone=self.phone, code=payload['code'],
                                              phone_code_hash=self.code_hash)
                except errors.SessionPasswordNeededError:
                    await self.state('password_required')
                    return {}
                await self.authorized()
                self.phone, self.code_hash = None, None
                return {}
            if kind == 'password':
                if not self.client:
                    raise ValueError('Inicie a conexão com o Telegram novamente.')
                await self.client.sign_in(password=payload['password'])
                await self.authorized()
                self.phone, self.code_hash = None, None
                return {}
            if kind == 'reconnect':
                await self.require_authorized()
                await self.authorized()
                return {}
            if kind == 'disconnect':
                await self.disconnect(revoke=True)
                return {}
            if kind == 'stop':
                if self.runner:
                    await self.runner.stop()
                return {}
            await self.require_authorized()
            if kind == 'contact':
                preference = await asyncio.to_thread(self.db.set_contact_preference, self.user_id,
                    payload['consent'], phone=getattr(self.me, 'phone', None),
                    version=payload['consent_version'], wording=payload['consent_text'])
                return {'contact_preferences': preference}
            if kind == 'groups':
                result = []
                async for dialog in self.client.iter_dialogs():
                    entity = dialog.entity
                    if isinstance(entity, types.Channel) and entity.megagroup and not entity.left:
                        admin = bool(entity.creator or entity.admin_rights)
                        result.append({'id': utils.get_peer_id(entity), 'name': dialog.name,
                                       'can_arm': not admin,
                                       'reason': 'Sua conta administra este grupo.' if admin else ''})
                return {'groups': sorted(result, key=lambda group: group['name'].casefold())}
            if kind == 'arm':
                target = schedule_plan(payload.get('mode', 'event'), payload.get('scheduled_for'))
                await asyncio.to_thread(self.db.check_telegram_hold, self.me.id)
                if self.runner:
                    if not self.runner.terminal:
                        raise ValueError('Você já tem um envio preparado. Cancele antes de preparar outro.')
                    await self.runner.save_terminal()
                    if not self.runner.saved:
                        raise ValueError('O resultado anterior ainda não foi salvo. Aguarde antes de preparar outro envio.')
                try:
                    entity = await self.client.get_entity(payload['group_id'])
                except (ValueError, TypeError):
                    raise ValueError('Atualize a lista e selecione um grupo disponível.') from None
                if not isinstance(entity, types.Channel) or not entity.megagroup or entity.left:
                    raise ValueError('Selecione um grupo em que sua conta participa.')
                try:
                    text_allowed(entity)
                except ValueError:
                    raise ValueError('Use uma conta participante, sem administração neste grupo.') from None
                peer = await self.client.get_input_entity(entity)
                round_id = await asyncio.to_thread(self.db.reserve_round, self.user_id,
                    payload['group_id'], entity.title, payload['message'], payload['send'], payload['seconds'],
                    scheduled_for=target.timestamp() if target else None)
                runner_type = ScheduledRoundRunner if target else RoundRunner
                self.runner = runner_type(self.client, self.db, round_id, peer, entity.id, self.me.id,
                    payload['message'], payload['send'], payload['seconds'], protect=True,
                    **({'scheduled_for': target} if target else {}))
                await self.runner.start()
                return {'round_id': round_id}
            raise ValueError('Ação não disponível.')

    async def disconnect(self, revoke=False):
        self.closing = True
        await self.stop_connection_watch()
        await self.cancel_qr()
        if self.runner:
            await self.runner.stop('cancelled' if revoke else 'interrupted')
            if self.runner.task:
                await asyncio.gather(self.runner.task, return_exceptions=True)
        if revoke:
            await self.ensure_client()
            if await self.client.is_user_authorized():
                await self.client.log_out()
            await asyncio.to_thread(self.db.save_account, self.user_id,
                                   state={'status': 'disconnected'}, clear_session=True)
        self.closing = True
        await self.stop_connection_watch()
        if self.client:
            await self.client.disconnect()
        self.client, self.me, self.phone, self.code_hash = None, None, None, None


@contextmanager
def singleton(db):
    if db.engine.dialect.name == 'postgresql':
        # Advisory lock exige conexao direta ou Supavisor em modo SESSAO (porta 5432).
        if db.engine.url.port == 6543:
            raise ValueError('WORKER_DATABASE_URL deve usar pooler de sessao (5432), nao transacional (6543).')
        connection = db.engine.connect().execution_options(isolation_level='AUTOCOMMIT')
        locked = False
        try:
            locked = connection.scalar(text('SELECT pg_try_advisory_lock(718402613)'))
            if not locked:
                raise RuntimeError('Outro worker esta ativo. Aguarde encerrar antes de iniciar esta instancia.')
            yield connection
        finally:
            try:
                if locked:
                    connection.execute(text('SELECT pg_advisory_unlock(718402613)'))
            except Exception:
                pass
            connection.close()
    else:
        # Exclusao local, inclusive no Windows. SQLite so e usado no desenvolvimento.
        path = Path(db.engine.url.database).resolve().with_suffix('.worker.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a+b') as handle:
            handle.seek(0)
            if not handle.read(1):
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            import os
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield None
            finally:
                if os.name == 'nt':
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)


class Worker:
    def __init__(self, settings, db):
        self.settings, self.db = settings, db
        self.accounts = {}
        self.logins = {}
        self.stopping = asyncio.Event()
        self.tasks = set()
        self.lease = None

    async def process(self, command):
        try:
            user = await asyncio.to_thread(self.db.user, command['user_id'])
            if not user or user['disabled']:
                raise ValueError('Acesso revogado.')
            account = self.accounts.get(command['user_id'])
            if account and account.admin_block_id != user.get('admin_block_id'):
                async with account.lock:
                    await account.disconnect(revoke=True)
                self.accounts.pop(command['user_id'], None)
                account = None
            if account is None:
                account = Account(command['user_id'], self.db, self.settings)
                account.admin_block_id = user.get('admin_block_id')
                self.accounts[command['user_id']] = account
            result = await account.execute(command['kind'], command['payload'])
            await asyncio.to_thread(self.db.finish_command, command['id'], result=result)
        except Exception as exc:
            # Nunca imprimir payload, telefone, senha, token ou sessao nos logs.
            error = friendly_error(exc)
            try:
                await asyncio.to_thread(self.db.finish_command, command['id'], error=error)
            except Exception:
                print('Falha ao registrar comando; nao sera repetido automaticamente.', flush=True)
        finally:
            command.pop('payload', None)

    async def process_login(self, command):
        try:
            account = self.logins.setdefault(command['id'], Account(command['id'], self.db, self.settings, onboarding=True))
            if not await asyncio.to_thread(self.db.login_pending, command['id']):
                return
            await account.execute(command['kind'], command['payload'])
            await asyncio.to_thread(self.db.finish_login_command, command['id'])
        except Exception as exc:
            try:
                await asyncio.to_thread(self.db.finish_login_command, command['id'], friendly_error(exc))
            except Exception:
                print('Falha no registro de login. Nenhuma credencial foi registrada nos logs.', flush=True)
        finally:
            command.pop('payload', None)

    async def housekeeping(self):
        for attempt_id, account in list(self.logins.items()):
            if account.login_completed or not await asyncio.to_thread(self.db.login_pending, attempt_id):
                async with account.lock:
                    account.closing = True
                    await account.stop_connection_watch()
                    await account.cancel_qr()
                    if account.client:
                        try:
                            if not account.login_session_saved and await account.client.is_user_authorized():
                                await account.client.log_out()
                        finally:
                            await account.client.disconnect()
                self.logins.pop(attempt_id, None)
        for user_id, account in list(self.accounts.items()):
            user = await asyncio.to_thread(self.db.user, user_id)
            if not user or user['disabled'] or account.admin_block_id != user.get('admin_block_id'):
                async with account.lock:
                    try:
                        await account.disconnect(revoke=True)
                    except Exception:
                        if account.client:
                            await account.client.disconnect()
                self.accounts.pop(user_id, None)
            elif account.runner and account.runner.terminal:
                await account.runner.save_terminal()

    async def run(self):
        if not self.settings.api_id or not self.settings.api_hash:
            raise ValueError('Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no Daemon.')
        await asyncio.to_thread(self.db.initialize)
        await asyncio.to_thread(self.db.bootstrap, self.settings.bootstrap_code)
        await asyncio.to_thread(self.db.recover)
        print(f'Criptografia Telegram: {crypto_backend()}', flush=True)
        print('Queuebot worker iniciado. Rodadas interrompidas nao serao rearmadas.', flush=True)
        next_pulse, next_maintenance = 0, 0
        try:
            while not self.stopping.is_set():
                try:
                    now = time.monotonic()
                    if now >= next_pulse:
                        if self.lease is not None:
                            try:
                                await asyncio.to_thread(self.lease.execute, text('SELECT 1'))
                            except Exception:
                                self.stopping.set()
                                raise RuntimeError('Conexao do lock perdida; encerrando o worker.') from None
                        await asyncio.to_thread(self.db.pulse)
                        next_pulse = now + 3
                    if now >= next_maintenance:
                        await asyncio.to_thread(self.db.maintenance)
                        await self.housekeeping()
                        next_maintenance = now + 3
                    if len(self.tasks) < 16:
                        command = await asyncio.to_thread(self.db.claim)
                        if command:
                            task = asyncio.create_task(self.process(command))
                            self.tasks.add(task)
                            task.add_done_callback(self.tasks.discard)
                    if len(self.tasks) < 16:
                        command = await asyncio.to_thread(self.db.claim_login)
                        if command:
                            task = asyncio.create_task(self.process_login(command))
                            self.tasks.add(task)
                            task.add_done_callback(self.tasks.discard)
                    await asyncio.wait_for(self.stopping.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    pass
                except Exception:
                    # Falha do banco interrompe somente o controle. O hot path fica em memoria.
                    print('Controle temporariamente indisponivel. Verifique conexao ao banco.', flush=True)
                    try:
                        await asyncio.wait_for(self.stopping.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        pass
        finally:
            # Aguarda comandos em andamento antes de fechar clientes; nunca rearma rodadas.
            if self.tasks:
                _, pending = await asyncio.wait(self.tasks, timeout=15)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            for account in list(self.logins.values()):
                account.closing = True
                await account.stop_connection_watch()
                await account.cancel_qr()
                if account.client:
                    await account.client.disconnect()
            await asyncio.gather(*(asyncio.wait_for(account.disconnect(), 35)
                                   for account in self.accounts.values()), return_exceptions=True)


async def main():
    settings = Settings.load(worker=True)
    db = Database(settings.database_url, settings.encryption_key, signup_credits=settings.signup_credits)
    with singleton(db) as lease:
        worker = Worker(settings, db)
        worker.lease = lease
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, worker.stopping.set)
            except NotImplementedError:
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(worker.stopping.set))
        await worker.run()
    db.engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
