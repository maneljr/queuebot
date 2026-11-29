"""MVP para um unico supergrupo privado controlado. Python 3.12+."""
import argparse
import asyncio
import csv
import os
import secrets
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, events, functions, types, utils

from core import Gate, Store, text_allowed, utc_now
from permissions import PermissionState
from local_config import private_home

ROOT = Path(__file__).resolve().parent
DATA = private_home() / 'cli'


async def watch(client, group, args, store, self_id=None):
    peer = await client.get_input_entity(group)
    gate, lock, done = Gate(), asyncio.Lock(), asyncio.Event()
    fatal = []
    ready = False
    deadline = None
    state = None
    attempt_metrics = {}
    strategy = args.strategy
    # Resolve peer, texto e random_id antes de receber o gatilho.
    request = functions.messages.SendMessageRequest(
        peer=peer, message=args.message, random_id=secrets.randbits(63)) if args.send else None

    async def check(event_ns=None, event_utc=None, update=None):
        nonlocal state
        async with lock:
            if done.is_set():
                return
            if deadline is not None and time.monotonic() >= deadline:
                store.update(args.round, status='expired')
                done.set()
                print('Janela encerrada sem envio.')
                return
            start = time.perf_counter_ns()
            source = 'refresh'
            rpc_count = 0
            if update is not None and strategy == 'optimized':
                source = state.apply(update)
                if source == 'ignored':
                    return
            if source == 'refresh':
                fresh = await client.get_entity(peer)
                rpc_count = 1
                if state is None:
                    state = PermissionState(fresh)
                else:
                    state.channel = fresh
                source = ('initial_rpc' if update is None else
                          'baseline_rpc' if strategy == 'baseline' else 'fallback_rpc')
            allowed = text_allowed(state.channel)
            check_ms = (time.perf_counter_ns() - start) / 1e6
            # Uma consulta lenta nao pode disparar depois da janela de espera.
            if deadline is not None and time.monotonic() >= deadline:
                store.update(args.round, status='expired')
                done.set()
                print('Janela encerrada sem envio.')
                return
            fire = gate.update(allowed)
            if not fire:
                print(f'Permissao de texto: {allowed}; fonte={source}; '
                      f'verificacao={check_ms:.2f} ms', flush=True)
                return
            # A reserva ja foi persistida antes de armar. Nada de SQLite no disparo.
            attempt_metrics.update(event_utc=event_utc, check_ms=check_ms,
                                   permission_source=source, permission_rpc_count=rpc_count,
                                   pre_send_commit_ms=0.0)
            if not args.send:
                store.update(args.round, status='simulated', **attempt_metrics)
                print(f'SIMULACAO: abertura detectada; fonte={source}; '
                      'nenhuma mensagem enviada.')
                done.set()
                return
            send_ns = time.perf_counter_ns()
            attempt_metrics['event_to_send_ms'] = (send_ns - event_ns) / 1e6
            # Sem retry de aplicacao; resultado incerto nunca causa novo envio.
            result = await client(request)
            ack_ns = time.perf_counter_ns()
            attempt_metrics['send_to_ack_ms'] = (ack_ns - send_ns) / 1e6
            message_id = getattr(result, 'id', None)
            for update in getattr(result, 'updates', []):
                if isinstance(update, types.UpdateMessageID):
                    message_id = update.id
                elif isinstance(update, (types.UpdateNewMessage, types.UpdateNewChannelMessage)):
                    message_id = update.message.id
            store.update(args.round, status='confirmed', message_id=message_id, **attempt_metrics)
            print(f'CONFIRMADO: message_id={message_id}; '
                  f'fonte={source}; RPCs de permissao no gatilho={rpc_count}; '
                  f'evento->envio={(send_ns-event_ns)/1e6:.2f} ms; '
                  f'envio->resposta={(ack_ns-send_ns)/1e6:.2f} ms')
            done.set()

    async def handler(update):
        if not ready or done.is_set():
            return
        relevant = (
            isinstance(update, types.UpdateChannel) and update.channel_id == group.id
            or isinstance(update, types.UpdateChatDefaultBannedRights)
            and utils.get_peer_id(update.peer) == utils.get_peer_id(group)
            or isinstance(update, types.UpdateChannelParticipant)
            and update.channel_id == group.id
            and (self_id is None or update.user_id == self_id)
        )
        if not relevant:
            return
        event_ns, event_utc = time.perf_counter_ns(), utc_now()
        try:
            await asyncio.wait_for(check(event_ns, event_utc, update), timeout=30)
        except Exception as exc:
            # RPC pode ter sido aceita antes de uma queda: nao repetir.
            fatal.append(type(exc).__name__)
            try:
                store.update(args.round, status='stopped_check_history',
                             error_type=type(exc).__name__, **attempt_metrics)
            except Exception as save_exc:
                # Banco indisponivel depois da chamada nao pode repetir ou travar a rodada.
                print(f'Falha ao salvar resultado: {type(save_exc).__name__}. '
                      'A reserva continua bloqueada; confira o historico.', flush=True)
            finally:
                done.set()

    client.add_event_handler(handler, events.Raw())
    try:
        store.reserve(args.round, utils.get_peer_id(group),
                      'send' if args.send else 'dry-run', strategy)
        await check()  # Estado inicial nunca dispara.
        ready = True
        print(f'Rodada {args.round} armada por {args.timeout}s; estrategia={strategy}. '
              'Se ja estiver aberto, feche e abra novamente. Ctrl+C encerra.', flush=True)
        deadline = time.monotonic() + args.timeout
        while not done.is_set():
            if not client.is_connected():
                store.update(args.round, status='stopped_check_history' if gate.claimed else 'disconnected')
                raise RuntimeError('Conexao encerrada. Verifique o historico antes de nova rodada.')
            if time.monotonic() >= deadline and not gate.claimed:
                store.update(args.round, status='expired')
                done.set()
                print('Janela encerrada sem envio.')
                return
            try:
                await asyncio.wait_for(done.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
        if fatal:
            raise RuntimeError(f'Rodada interrompida: {fatal[0]}. Consulte o historico; sem reenvio.')
    finally:
        ready = False
        client.remove_event_handler(handler)


async def online(args, store):
    api_id, api_hash = os.getenv('TELEGRAM_API_ID'), os.getenv('TELEGRAM_API_HASH')
    if not api_id or not api_hash or api_hash == 'preencha_aqui':
        raise ValueError('Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no ambiente ou em Queuebot/cli.env privado.')
    client = TelegramClient(str(DATA / 'participant'), int(api_id), api_hash,
                            request_retries=2, connection_retries=0,
                            auto_reconnect=False, flood_sleep_threshold=0,
                            raise_last_call_error=True, sequential_updates=True)
    async with client:
        # Telethon 1.45.0: allow DC migration during login only.
        client._request_retries = 0
        me = await client.get_me()
        if me.bot:
            raise ValueError('Use uma conta de usuario, nao bot.')
        if args.command == 'login':
            print(f'Conta autenticada: ID {me.id}.')
        elif args.command == 'groups':
            async for dialog in client.iter_dialogs():
                group = dialog.entity
                if isinstance(group, types.Channel) and group.megagroup and not group.username:
                    print(f'{utils.get_peer_id(group)}\t{dialog.name}')
        else:
            group_id = int(os.environ['TELEGRAM_TEST_GROUP_ID'])
            # Carrega acesso do grupo privado na sessao antes de resolver ID.
            group = None
            async for dialog in client.iter_dialogs():
                if dialog.id == group_id:
                    group = dialog.entity
                    break
            if not isinstance(group, types.Channel) or not group.megagroup:
                raise ValueError('Configure o ID de um supergrupo de teste presente nos seus chats.')
            text_allowed(group)  # Recusa participante administrador.
            args.message = os.getenv('TELEGRAM_MESSAGE', '')
            if not args.message.strip() or len(args.message) > 4096:
                raise ValueError('Configure TELEGRAM_MESSAGE com 1 a 4096 caracteres.')
            print(f'Grupo: {group.title}; ID {group_id}; modo={"ENVIO" if args.send else "SIMULACAO"}')
            await watch(client, group, args, store, self_id=me.id)


def main():
    load_dotenv(private_home() / 'cli.env')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('login', 'groups', 'report'):
        commands.add_parser(name)
    run = commands.add_parser('run')
    run.add_argument('--round', required=True, help='Identificador unico da rodada')
    run.add_argument('--send', action='store_true', help='Envia; sem esta flag apenas simula')
    run.add_argument('--strategy', choices=('baseline', 'optimized'), default='optimized',
                     help='baseline consulta a API; optimized usa updates com fallback')
    run.add_argument('--timeout', type=int, default=300, choices=range(10, 3601), metavar='10..3600')
    args = parser.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    store = Store(DATA / 'metrics.sqlite3')
    try:
        if args.command == 'report':
            cursor = store.db.execute('SELECT * FROM rounds ORDER BY created_utc')
            with (DATA / 'metrics.csv').open('w', newline='', encoding='utf-8-sig') as output:
                writer = csv.writer(output)
                writer.writerow([col[0] for col in cursor.description])
                writer.writerows(cursor)
            print(DATA / 'metrics.csv')
        else:
            asyncio.run(online(args, store))
    except KeyboardInterrupt:
        print('Interrompido. Confira o historico antes de iniciar outra rodada.')
        return 130
    except Exception as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    finally:
        store.db.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
