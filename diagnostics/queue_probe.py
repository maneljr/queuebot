"""Controlled-group experiment. Run as python -m diagnostics.queue_probe."""
import argparse
import asyncio
from copy import copy
from datetime import datetime, timezone
import json
import os
import platform
import telethon
from pathlib import Path
import re
import secrets
import statistics
import time

from dotenv import dotenv_values
from telethon import TelegramClient, functions, types

from cloud.runner import RoundRunner
from core import text_allowed
from .send_trace import SendTrace
from .crypto_benchmark import crypto_backend
from local_config import cloud_config_path, private_home

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r'^[a-zA-Z0-9_-]{1,40}$')


def private_path(path):
    path = Path(path).expanduser().resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError('Use uma pasta privada fora do repositorio para sessoes e resultados.')
    return path


def session_path(name):
    if not NAME.fullmatch(name):
        raise ValueError('Nome da sessao: use ate 40 letras, numeros, _ ou -.')
    folder = private_path(private_home() / 'diagnostics' / 'sessions')
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (name + '.session')


def credentials(config):
    values = dotenv_values(private_path(config))
    api_id = int(os.getenv('TELEGRAM_API_ID') or values.get('TELEGRAM_API_ID') or 0)
    api_hash = os.getenv('TELEGRAM_API_HASH') or values.get('TELEGRAM_API_HASH')
    if not api_id or not api_hash:
        raise ValueError('Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no arquivo privado.')
    return api_id, api_hash


def client_for(name, config, *, login=False, transport="full"):
    path = session_path(name)
    if not login and not path.is_file():
        raise ValueError(f'Primeiro autentique a sessao de teste {name} com o comando login.')
    api_id, api_hash = credentials(config)
    # Login must follow Telegram DC migration before retrying auth.SendCode.
    # Measured calls keep retries disabled; these are separate client instances.
    connections = {'full': telethon.network.connection.ConnectionTcpFull,
                   'abridged': telethon.network.connection.ConnectionTcpAbridged}
    if transport not in connections:
        raise ValueError('Transporte de teste desconhecido.')
    return TelegramClient(str(path), api_id, api_hash, connection=connections[transport],
        request_retries=2 if login else 0,
        connection_retries=0, auto_reconnect=False, flood_sleep_threshold=0,
        sequential_updates=True, raise_last_call_error=True,
        device_model='Queuebot diagnostico', app_version='1.0')


class MemoryStore:
    def __init__(self):
        self.values = {}

    def update_round(self, round_id, **values):
        self.values.update({k:v for k,v in values.items() if k != 'only_active'})


class ProbeRunner(RoundRunner):
    """Extra clocks exist only in the experiment, never in the production worker."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.open_dispatch_ns = None

    async def handle(self, update):
        dispatch_ns = time.perf_counter_ns()
        if (self.ready.is_set() and not self.done.is_set()
                and isinstance(update, types.UpdateChatDefaultBannedRights)
                and isinstance(update.peer, types.PeerChannel)
                and update.peer.channel_id == self.group_id
                and self.state is not None):
            # No RPC, file write or await before delegating to the actual sender.
            snapshot = copy(self.state.channel)
            snapshot.default_banned_rights = update.default_banned_rights
            if not self.gate.claimed and self.gate.previous is False and text_allowed(snapshot):
                self.open_dispatch_ns = dispatch_ns
        await super().handle(update)


def ranks(messages, baseline_id, sent_ids):
    ordinary = sorted({m.id for m in messages if m.id > baseline_id
                       and isinstance(m, types.Message)})
    positions = {mid:i+1 for i,mid in enumerate(ordinary)}
    return {label:positions.get(mid) for label,mid in sent_ids.items()}, len(ordinary)


def row_result(label, dc, runner, open_before, open_ack, rank):
    trace = runner.open_dispatch_ns
    trace_metrics = runner.enqueue_trace.metrics(trace) if getattr(runner, 'enqueue_trace', None) else {}
    return dict(participant=label, dc_id=dc, status=runner.status, **trace_metrics,
        message_id=(runner.terminal or {}).get('message_id'), position=rank,
        open_request_to_dispatch_ms=(trace-open_before)/1e6 if trace and open_before is not None else None,
        dispatch_minus_open_ack_ms=(trace-open_ack)/1e6 if trace and open_ack else None,
        **{key:(runner.terminal or {}).get(key) for key in
           ('event_at','permission_source','check_ms','event_to_send_ms','send_to_ack_ms','error')})


async def loop_monitor(samples):
    loop = asyncio.get_running_loop()
    while True:
        expected = loop.time() + .02
        await asyncio.sleep(.02)
        if len(samples) < 10000:
            samples.append(max(0, (loop.time()-expected)*1000))


async def connect_existing(client):
    await asyncio.wait_for(client.connect(), 15)
    if not await asyncio.wait_for(client.is_user_authorized(), 15):
        raise ValueError('Sessao nao autorizada. Execute login novamente para essa sessao de teste.')
    return await asyncio.wait_for(client.get_me(), 15)


async def experiment(args):
    if not args.open_controlled_group:
        raise ValueError('A abertura exige --open-controlled-group em um grupo de teste controlado.')
    labels = args.participant
    if len(labels) > 10 or len(set([args.controller, *labels])) != len(labels)+1:
        raise ValueError('Use de 1 a 10 sessoes participantes distintas da controladora.')
    output_dir = private_path(args.output or private_home() / 'diagnostics' / 'results')
    output_dir.mkdir(parents=True, exist_ok=True)
    report_file = output_dir / ('queue-probe-' + secrets.token_hex(8) + '.json')
    clients, runners, monitor = [], [], None
    report = dict(version=2,
        runtime={'python':platform.python_version(),'telethon':telethon.__version__,
                 'crypto_backend':crypto_backend()}, started_at=datetime.now(timezone.utc).isoformat(),
        group_id=args.group, send=args.send, location=args.location,
        process_clock='perf_counter_ns (one process)',
        result=None, participants=[], history_complete=False,
        definitions=dict(dispatch='Entrada do callback Raw do Telethon; nao e chegada ao socket.',
            opening='A aplicacao ocorre dentro da janela request/ack do comando; instante exato indisponivel.',
            position='Ordem das mensagens comuns apos o ultimo ID anterior ao comando de abertura.',
            ack='Resposta da RPC; nao e horario exato de entrada da mensagem no grupo.',
            enqueue='Entrada/retorno do sender Telethon, antes/depois de serializar e enfileirar. Nao marca escrita no socket.',
            server_dates='Datas do Telegram tem precisao de segundos; nao usar para latencia subsegundo.'))
    before = ack = None
    history = []
    samples = []
    baseline = 0
    dcs = {}
    try:
        controller = client_for(args.controller, args.config)
        clients.append(controller)
        admin = await connect_existing(controller)
        group = await controller.get_entity(args.group)
        if not isinstance(group, types.Channel) or not group.megagroup:
            raise ValueError('O grupo precisa ser um supergrupo de teste.')
        rights = group.admin_rights
        if not group.creator and not (rights and rights.ban_users):
            raise ValueError('A conta controladora precisa poder alterar permissoes do grupo.')
        if not group.default_banned_rights or not (group.default_banned_rights.send_messages or group.default_banned_rights.send_plain):
            raise ValueError('Bloqueie as mensagens manualmente antes de iniciar o teste.')
        identities = {admin.id}
        run_tag = secrets.token_hex(4)
        for label in labels:
            client = client_for(label, args.config)
            clients.append(client)
            me = await connect_existing(client)
            if not me or me.bot or me.id in identities:
                raise ValueError('Cada sessao deve representar uma conta pessoal diferente.')
            identities.add(me.id)
            channel = await client.get_entity(args.group)
            if text_allowed(channel):
                raise ValueError('Uma conta participante ainda ve o grupo aberto. Feche e tente novamente.')
            member = await client(functions.channels.GetParticipantRequest(channel, 'me'))
            if not isinstance(member.participant, (types.ChannelParticipant, types.ChannelParticipantSelf)):
                raise ValueError('Use participantes comuns, sem administracao ou restricao individual.')
            store = MemoryStore()
            runner = ProbeRunner(client, store, label, await client.get_input_entity(channel),
                channel.id, me.id, f'Queuebot teste {run_tag} {label}', args.send, args.timeout)
            runner.enqueue_trace = SendTrace(client, runner.request)
            runner.enqueue_trace.install()
            runners.append((label,runner))
            dcs[label] = client.session.dc_id
        await asyncio.gather(*(r.start() for _,r in runners))
        latest = await controller.get_messages(group, limit=1)
        baseline = latest[0].id if latest else 0
        if any(r.done.is_set() for _,r in runners):
            raise ValueError('O grupo abriu antes do comando de controle. Repita em um grupo isolado.')
        report['baseline_message_id'] = baseline
        report['controller_dc_id'] = controller.session.dc_id
        monitor = asyncio.create_task(loop_monitor(samples))
        opened = copy(group.default_banned_rights)
        opened.send_messages = False
        opened.send_plain = False
        # Explicit one-shot control action. No retry or automatic reclosing.
        report['open_request_at'] = datetime.now(timezone.utc).isoformat()
        before = time.perf_counter_ns()
        await asyncio.wait_for(controller(functions.messages.EditChatDefaultBannedRightsRequest(group, opened)), 30)
        ack = time.perf_counter_ns()
        report['open_ack_at'] = datetime.now(timezone.utc).isoformat()
        report['open_rpc_ms'] = (ack-before)/1e6
        await asyncio.wait_for(asyncio.gather(*(r.done.wait() for _,r in runners)), args.timeout+2)
        # Stop and settle all handlers before observing history and saving the file.
        for _, runner in runners:
            await runner.task
        await asyncio.sleep(args.settle)
        async for message in controller.iter_messages(group, min_id=baseline, reverse=True, limit=1001):
            history.append(message)
        report['history_complete'] = len(history) <= 1000
        report['result'] = 'complete'
    except asyncio.CancelledError:
        report['result'] = 'interrupted'
        raise
    except Exception as exc:
        # Error types only: RPC messages can contain private account identifiers.
        report['result'] = 'error'
        report['error_type'] = type(exc).__name__
        if isinstance(exc, ValueError):
            report['explanation'] = str(exc)
    finally:
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        for _, runner in runners:
            await runner.stop()
            if runner.task:
                await asyncio.gather(runner.task, return_exceptions=True)
        positions, count = ranks(history, baseline, {label:(r.terminal or {}).get('message_id') for label,r in runners})
        report['ordinary_messages_in_window'] = count
        report['participants'] = [row_result(label,dcs.get(label),r,before,ack,
            positions.get(label) if report['history_complete'] else None) for label,r in runners]
        report['loop_lag_ms'] = dict(samples=len(samples),maximum=max(samples,default=None),
            median=statistics.median(samples) if samples else None)
        for _, runner in runners:
            runner.enqueue_trace.restore()
        # Disconnect keeps the dedicated diagnostic sessions; never log out real accounts.
        await asyncio.gather(*(client.disconnect() for client in clients), return_exceptions=True)
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'Relatorio privado: {report_file}')
        print(f'Resultado: {report["result"]}. O grupo nao e fechado automaticamente.')
        for item in report['participants']:
            print(f'{item["participant"]}: {item["status"]}; posicao={item["position"]}; resposta_ms={item["send_to_ack_ms"]}')
        if report.get('explanation'):
            print(report['explanation'])
    return 0 if report['result'] == 'complete' else 1


async def login(args):
    client = client_for(args.session, args.config, login=True)
    try:
        await client.start()
        print(f'Sessao de diagnostico {args.session} pronta. Nenhuma sessao do produto foi reutilizada.')
    finally:
        await client.disconnect()
    return 0


def main():
    parser = argparse.ArgumentParser(description='Mede abertura, callback e ordem em grupo controlado.')
    parser.add_argument('--config', default=str(cloud_config_path()), help='Arquivo privado com API ID/hash.')
    commands = parser.add_subparsers(dest='command', required=True)
    auth = commands.add_parser('login', help='Cria uma sessao dedicada de diagnostico.')
    auth.add_argument('--session', required=True)
    run = commands.add_parser('run', help='Abre uma vez o grupo controlado e observa os participantes.')
    run.add_argument('--controller', required=True)
    run.add_argument('--participant', action='append', required=True)
    run.add_argument('--group', type=int, required=True)
    run.add_argument('--open-controlled-group', action='store_true')
    run.add_argument('--send', action='store_true', help='Envia uma mensagem por conta; padrao apenas simula.')
    run.add_argument('--timeout', type=int, default=30, choices=range(5,121), metavar='5..120')
    run.add_argument('--settle', type=int, default=3, choices=range(1,16), metavar='1..15')
    run.add_argument('--output', help='Pasta privada de resultados, fora do repositorio.')
    run.add_argument('--location', default='local', help='Identificacao manual do ambiente de execucao.')
    args = parser.parse_args()
    try:
        return asyncio.run(login(args) if args.command == 'login' else experiment(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(str(exc) if isinstance(exc, ValueError) else f'Falha: {type(exc).__name__}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
