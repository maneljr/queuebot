"""Windows local campaign: python -m diagnostics.benchmark --help."""
import argparse
import asyncio
from collections import Counter
from copy import copy
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import random
import secrets
import statistics
import time
import uuid

import telethon
from telethon import events, functions, types, utils

from core import text_allowed
from local_config import private_home, cloud_config_path
from .queue_probe import client_for, private_path, session_path
from .crypto_benchmark import crypto_backend
from .send_trace import SendTrace
from .benchmark_engine import (Coordinator, Trial, Limits, STRATEGIES,
                               BudgetExceeded, RateLimited)
from .benchmark_report import export, report


DEFAULTS = dict(controller='controle', participant='participante-1', group_id=0,
    seed=20261208, warmup_blocks=2, measured_blocks=10,
    interval_ms=2000, max_polls=5, deadline_ms=10000, api_timeout_ms=15000,
    event_capacity=256, delay_min_ms=500, delay_max_ms=2500, cooldown_seconds=15,
    max_total_calls=1000, cleanup_call_reserve=8, flood_margin_seconds=2,
    network='not-informed', vpn_proxy='not-informed', observation_grace_ms=0, transport='full', strategies=list(STRATEGIES))


def config_read(path):
    path = private_path(path)
    raw = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(raw, dict) or set(raw) - set(DEFAULTS):
        raise ValueError('Configuracao deve conter apenas os campos do exemplo publico.')
    cfg = {**DEFAULTS, **raw}
    for key in DEFAULTS:
        if isinstance(DEFAULTS[key], int) and type(cfg[key]) is not int:
            raise ValueError(f'{key}: informe um inteiro.')
    Limits(**{k:cfg[k] for k in Limits.__dataclass_fields__}).validate()
    if (not isinstance(cfg['strategies'], list) or not cfg['strategies']
            or any(s not in STRATEGIES for s in cfg['strategies'])
            or len(set(cfg['strategies'])) != len(cfg['strategies'])):
        raise ValueError('strategies precisa listar modos unicos entre reactive, active_limited e hybrid.')
    if cfg['transport'] not in ('full', 'abridged'):
        raise ValueError('transport precisa ser full ou abridged.')
    if (cfg['group_id'] >= -1000000000000 or cfg['controller'] == cfg['participant']
            or not 0 <= cfg['warmup_blocks'] <= 20 or not 1 <= cfg['measured_blocks'] <= 100
            or not 100 <= cfg['delay_min_ms'] <= cfg['delay_max_ms'] <= 120000
            or not 1 <= cfg['cooldown_seconds'] <= 3600
            or not 20 <= cfg['max_total_calls'] <= 10000
            or not 4 <= cfg['cleanup_call_reserve'] <= 100
            or not 0 <= cfg['flood_margin_seconds'] <= 60):
        raise ValueError('Configuracao invalida; confira grupo, sessoes e limites no exemplo.')
    # Labels are private inputs, not exported; also validated by session_path.
    session_path(cfg['controller'])
    session_path(cfg['participant'])
    for key in ('network', 'vpn_proxy'):
        if not isinstance(cfg[key], str) or len(cfg[key]) > 80 or any(c in cfg[key] for c in '\r\n'):
            raise ValueError(f'{key}: use uma descricao curta sem dados pessoais.')
    return cfg


class SessionLocks:
    """OS locks on sidecars: crash releases the lock, no session content is read."""
    def __init__(self, paths):
        self.paths, self.handles = paths, []

    def __enter__(self):
        try:
            for path in sorted(self.paths):
                handle = Path(str(path)+'.benchmark.lock').open('a+b')
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    if not handle.read(1):
                        handle.write(b'0')
                        handle.flush()
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.handles.append(handle)
            return self
        except Exception:
            if 'handle' in locals() and handle not in self.handles:
                handle.close()
            self.__exit__(None, None, None)
            raise ValueError('Sessao em uso por outro benchmark; encerre a outra instancia.') from None

    def __exit__(self, *args):
        for handle in reversed(self.handles):
            handle.close()
        self.handles.clear()


class BenchmarkValidationError(ValueError):
    """Only fixed validation messages written by this module, safe for reports."""
    pass


class TelegramAdapter:
    def __init__(self, cfg, credentials_file):
        self.cfg = cfg
        self.clients = {name:client_for(cfg[key], credentials_file, transport=cfg['transport'])
                        for name, key in (('admin','controller'), ('participant','participant'))}
        self.calls = Counter()
        self.total = 0
        self.cleanup_count = 0
        self.blocked_until = {}
        self.coord = None
        self.original = None
        self.channel = None
        self.peers = {}
        self.close_version = None
        self.last_version = None
        self.last_allowed = None
        self.close_generation = 0
        self.arm_close_generation = None
        self.update_version_modes = set()
        self.closed_event = asyncio.Event()
        self.opened_event = asyncio.Event()
        self.handler_installed = False
        self.trace = None
        self.admin_message_seen = asyncio.Event()
        self.disconnected = asyncio.Event()
        self.monitors = []
        self.floods = []

    async def rpc(self, session, category, request, before=None, after=None):
        remaining = self.blocked_until.get(session, 0) - time.monotonic()
        if remaining > 0:
            raise RateLimited(int(remaining)+1, type(request).__name__, session)
        cleanup = category == 'cleanup'
        if cleanup:
            if self.cleanup_count >= self.cfg['cleanup_call_reserve']:
                raise BudgetExceeded('cleanup reserve exhausted')
            self.cleanup_count += 1
        elif self.total >= self.cfg['max_total_calls']:
            raise BudgetExceeded('global call budget exhausted')
        else:
            self.total += 1
        self.calls[f'{session}.{category}'] += 1

        async def invoke():
            if before:
                before()
            result = await self.clients[session](request)
            stamp = time.perf_counter_ns()
            if after:
                after(stamp)
            return result, stamp
        try:
            return await asyncio.wait_for(invoke(), self.cfg['api_timeout_ms']/1000)
        except (telethon.errors.FloodWaitError, telethon.errors.SlowModeWaitError,
                telethon.errors.FloodPremiumWaitError, telethon.errors.FloodTestPhoneWaitError) as exc:
            seconds = exc.seconds
            self.blocked_until[session] = time.monotonic()+seconds+self.cfg['flood_margin_seconds']
            self.floods.append(dict(session=session, operation=type(request).__name__,
                at_ns=time.perf_counter_ns(), seconds=seconds, calls_used=self.total,
                error_type=type(exc).__name__))
            raise RateLimited(seconds, type(request).__name__, session) from None

    async def resolve(self, session):
        # Explicit paginated RPCs; entity cache alone cannot find a private group.
        offset_id, offset_date, offset_peer = 0, None, types.InputPeerEmpty()
        for _ in range(10):
            result, _ = await self.rpc(session, 'preparation', functions.messages.GetDialogsRequest(
                offset_date=offset_date, offset_id=offset_id, offset_peer=offset_peer, limit=100, hash=0))
            for chat in result.chats:
                if isinstance(chat, types.Channel) and utils.get_peer_id(chat) == self.cfg['group_id']:
                    if not chat.access_hash:
                        raise BenchmarkValidationError('Grupo sem access hash completo.')
                    return types.InputChannel(chat.id, chat.access_hash)
            if len(result.dialogs) < 100 or not result.messages:
                break
            last = result.dialogs[-1]
            msg = next((m for m in result.messages if m.id == last.top_message
                        and utils.get_peer_id(m.peer_id) == utils.get_peer_id(last.peer)), None)
            entities = {utils.get_peer_id(e): e for e in [*result.chats, *result.users]}
            if msg is None or utils.get_peer_id(last.peer) not in entities:
                break
            offset_id, offset_date = msg.id, msg.date
            offset_peer = utils.get_input_peer(entities[utils.get_peer_id(last.peer)])
        raise BenchmarkValidationError('Grupo privado nao encontrado nos dialogos das duas contas (limite: 1000).')

    async def snapshot(self, session, category):
        result, observed = await self.rpc(session, category,
            functions.channels.GetChannelsRequest([self.peers[session]]))
        channel = next((c for c in result.chats if isinstance(c, types.Channel)
                        and c.id == self.peers[session].channel_id), None)
        if channel is None or channel.min or not channel.megagroup or channel.left:
            raise BenchmarkValidationError('Snapshot incompleto ou conta fora do supergrupo.')
        return channel, observed

    async def monitor(self, session):
        try:
            await asyncio.shield(self.clients[session].disconnected)
        except asyncio.CancelledError:
            return
        except Exception:
            pass  # consume the transport exception; no raw account details
        self.disconnected.set()
        if self.coord:
            self.coord.fail(ConnectionError(), f'{session}_disconnected')

    async def preflight(self):
        identities = []
        for name, client in self.clients.items():
            await asyncio.wait_for(client.connect(), self.cfg['api_timeout_ms']/1000)
            users, _ = await self.rpc(name, 'preparation',
                                     functions.users.GetUsersRequest([types.InputUserSelf()]))
            me = users[0]
            if not isinstance(me, types.User) or me.bot:
                raise BenchmarkValidationError('Autentique duas contas pessoais antes do preflight.')
            identities.append(me.id)
            self.peers[name] = await self.resolve(name)
            self.monitors.append(asyncio.create_task(self.monitor(name)))
        if len(set(identities)) != 2:
            raise BenchmarkValidationError('Administrador e participante precisam ser contas diferentes.')
        admin, _ = await self.snapshot('admin', 'preparation')
        if ((admin.username or getattr(admin, 'usernames', None))
                and not self.cfg.get('allow_public_controlled', False)):
            raise BenchmarkValidationError('Use um supergrupo privado exclusivo para testes.')
        if not admin.creator and not (admin.admin_rights and admin.admin_rights.ban_users):
            raise BenchmarkValidationError('A conta administradora nao pode alterar permissoes.')
        full, _ = await self.rpc('admin', 'preparation',
                               functions.channels.GetFullChannelRequest(self.peers['admin']))
        self.slowmode_seconds = getattr(full.full_chat, 'slowmode_seconds', None) or 0
        if self.slowmode_seconds or getattr(full.full_chat, 'send_paid_messages_stars', None):
            raise BenchmarkValidationError('Desative slow mode e mensagens pagas no grupo de teste.')
        participant, _ = await self.snapshot('participant', 'preparation')
        text_allowed(participant)  # rejects creator/admin
        await self.check_member()
        self.channel = participant
        self.original = copy(admin.default_banned_rights or types.ChatBannedRights(until_date=None))
        # Preserve every permission except send_messages/send_plain in the campaign.
        opened = copy(self.channel)
        opened.default_banned_rights = self.rights(False)
        if not text_allowed(opened):
            raise BenchmarkValidationError('Outras restricoes impedem texto mesmo apos liberar send_messages/send_plain.')
        self.clients['participant'].add_event_handler(self.handle, events.Raw())
        self.clients['admin'].add_event_handler(self.handle_admin, events.Raw())
        self.handler_installed = True

    async def check_member(self):
        member, _ = await self.rpc('participant', 'preparation',
            functions.channels.GetParticipantRequest(self.peers['participant'], types.InputPeerSelf()))
        if type(member.participant) not in (types.ChannelParticipant, types.ChannelParticipantSelf):
            raise BenchmarkValidationError('Participante precisa ser membro comum sem restricao ou excecao individual.')

    def rights(self, blocked):
        rights = copy(self.original)
        rights.send_messages = blocked
        rights.send_plain = blocked
        # Baselines must not expire while measuring; original expiration is restored at end.
        rights.until_date = None
        return rights

    async def edit(self, rights, category='administrative'):
        try:
            await self.rpc('admin', category,
                functions.messages.EditChatDefaultBannedRightsRequest(self.peers['admin'], rights))
        except telethon.errors.ChatNotModifiedError:
            # An idempotent restore still requires the following fresh-state verification.
            return False
        return True

    async def prepare(self):
        await self.check_member()
        current, _ = await self.snapshot('participant', 'preparation')
        self.channel = current
        # Force a fresh observable open->closed baseline when starting blocked.
        # Preflight is read-only; only `run --controlled-group` reaches this change.
        if not text_allowed(current):
            self.opened_event.clear()
            await self.edit(self.rights(False))
            try:
                await asyncio.wait_for(self.opened_event.wait(), self.cfg['api_timeout_ms']/1000)
            except asyncio.TimeoutError:
                raise BenchmarkValidationError('Sinal reativo de abertura nao observado; cenario nao suportado.') from None
        self.closed_event.clear()
        await self.edit(self.rights(True))
        try:
            await asyncio.wait_for(self.closed_event.wait(), self.cfg['api_timeout_ms']/1000)
        except asyncio.TimeoutError:
            raise BenchmarkValidationError('Sinal reativo de fechamento nao observado; cenario nao suportado.') from None
        fresh, _ = await self.snapshot('participant', 'preparation')
        if text_allowed(fresh):
            raise BenchmarkValidationError('Baseline nao bloqueou efetivamente o participante.')
        self.channel = fresh
        if self.disconnected.is_set():
            raise ConnectionError('Transport disconnected')

    async def handle(self, update):
        stamp = time.perf_counter_ns()  # entry, before filtering/formatting
        coord = self.coord  # generation bound at callback entry
        if not (isinstance(update, types.UpdateChatDefaultBannedRights)
                and isinstance(update.peer, types.PeerChannel)
                and update.peer.channel_id == self.peers['participant'].channel_id):
            return
        version = update.version
        if version > 0 and self.last_version is not None and version <= self.last_version:
            if coord:
                coord.event('stale_update', stamp, version=version)
            return
        previous_version = self.last_version
        if version > 0:
            self.last_version = version
        self.update_version_modes.add("positive_version" if version > 0 else "zero_version_barrier")
        if not isinstance(update.default_banned_rights, types.ChatBannedRights):
            if coord:
                coord.fail(ValueError(), 'incomplete_update')
            return
        snapshot = copy(self.channel)
        snapshot.default_banned_rights = update.default_banned_rights
        allowed = text_allowed(snapshot)
        previous_allowed = self.last_allowed
        if version == 0 and previous_allowed == allowed:
            if coord:
                coord.event('duplicate_state_update', stamp, allowed=allowed)
                if allowed:
                    coord.trial.duplicate_candidate_count += 1
            return
        self.last_allowed = allowed
        if not allowed:
            self.close_version = version
            self.close_generation += 1
            self.closed_event.set()
        else:
            self.opened_event.set()
        if coord:
            if version > 0:
                correlated = (self.close_version is not None and version == self.close_version+1
                              and previous_version == self.close_version)
            else:
                # Supergroups observed in the live pilot use version=0 for both changes.
                # Correlate with the observed closed barrier, never fabricate a server version.
                correlated = (previous_allowed is False and self.close_version == 0
                              and self.close_generation == self.arm_close_generation)
            if allowed and not correlated:
                coord.event('ambiguous_correlation', stamp, version=version)
                coord.fail(ValueError(), 'ambiguous_update_generation')
                return
            coord.candidate('event', stamp, allowed, coord.trial.trial_id)

    async def handle_admin(self, update):
        stamp = time.perf_counter_ns()
        coord = self.coord
        if (coord and coord.trial.action_request_ns is not None
                and isinstance(update, (types.UpdateNewChannelMessage, types.UpdateNewMessage))
                and isinstance(update.message, types.Message)
                and isinstance(update.message.peer_id, types.PeerChannel)
                and update.message.peer_id.channel_id == self.peers['admin'].channel_id
                and update.message.message == self.request.message):
            if coord.trial.message_seen_admin_ns is None:
                coord.trial.message_seen_admin_ns = stamp
            self.admin_message_seen.set()

    async def wait_observers(self):
        try:
            await asyncio.wait_for(self.admin_message_seen.wait(), 1)
        except asyncio.TimeoutError:
            pass

    def collect_trace(self, trial):
        if self.trace:
            trial.sender_enter_ns = self.trace.enter_ns
            trial.sender_queued_ns = self.trace.queued_ns
            trial.sender_response_ns = self.trace.response_ns
            trial.sender_calls = self.trace.calls
            self.trace.restore()
            self.trace = None

    def arm(self, coord):
        self.arm_close_generation = self.close_generation
        self.admin_message_seen.clear()
        self.coord = coord

    def disarm(self, coord):
        if self.coord is coord:
            self.coord = None

    async def read_condition(self):
        channel, observed = await self.snapshot('participant', 'active')
        return observed, text_allowed(channel)

    async def open(self, trial, clock, deadline_ms):
        def before():
            trial.admin_request_ns = clock()
            trial.deadline_ns = trial.admin_request_ns + deadline_ms * 1_000_000
        def after(stamp):
            trial.admin_ack_ns = stamp
        await self.rpc('admin', 'administrative',
            functions.messages.EditChatDefaultBannedRightsRequest(self.peers['admin'], self.rights(False)),
            before, after)

    def prepare_request(self, trial):
        peer = self.peers['participant']
        self.request = functions.messages.SendMessageRequest(
            types.InputPeerChannel(peer.channel_id, peer.access_hash),
            'Queuebot benchmark ' + trial.trial_id, random_id=secrets.randbits(63))
        if self.trace:
            self.trace.restore()
        self.trace = SendTrace(self.clients['participant'], self.request)
        self.trace.install()

    async def send(self, trial, clock):
        def before():
            if clock() >= trial.deadline_ns:
                raise TimeoutError('deadline before API invocation')
            trial.action_request_ns = clock()
        def after(stamp):
            trial.action_ack_ns = stamp
        result, _ = await self.rpc('participant', 'action', self.request, before, after)
        mid = getattr(result, 'id', None)
        for update in getattr(result, 'updates', []):
            if isinstance(update, types.UpdateMessageID) and update.random_id == self.request.random_id:
                mid = update.id
            elif isinstance(update, (types.UpdateNewMessage, types.UpdateNewChannelMessage)):
                if getattr(update.message, 'message', None) == self.request.message:
                    mid = update.message.id
        trial.message_id = mid

    async def baseline(self):
        result, _ = await self.history(0, 1)
        return max((m.id for m in result.messages), default=0)

    async def history(self, baseline, limit):
        peer = self.peers['admin']
        return await self.rpc('admin', 'verification', functions.messages.GetHistoryRequest(
            types.InputPeerChannel(peer.channel_id, peer.access_hash), offset_id=0, offset_date=None,
            add_offset=0, limit=limit, max_id=0, min_id=baseline, hash=0))

    async def reconcile(self, trial, baseline):
        result, _ = await self.history(baseline, 100)
        messages = result.messages
        # >=100 could truncate concurrent/outside messages. Do not claim complete.
        if len(messages) >= 100:
            trial.reconciliation_status = 'history_incomplete'
            return False
        matches = [m for m in messages if m.id > baseline and isinstance(m, types.Message)
                   and m.message == self.request.message]
        trial.duplicate_message_count = max(0, len(matches)-1)
        if len(matches) == 1:
            trial.reconciliation_status = 'one_message_verified'
            trial.message_id = matches[0].id
        elif len(matches) > 1:
            trial.reconciliation_status = 'duplicate_messages'
            return False
        else:
            trial.reconciliation_status = 'not_seen_in_snapshot'
        # Missing history cannot prove that a previously sent action was not accepted.
        return trial.app_action_count == 0 or (len(matches) == 1)

    async def disconnect(self):
        if self.handler_installed:
            self.clients['participant'].remove_event_handler(self.handle)
            self.clients['admin'].remove_event_handler(self.handle_admin)
        if self.trace:
            self.trace.restore()
        for monitor in self.monitors:
            monitor.cancel()
        await asyncio.gather(*self.monitors, return_exceptions=True)
        await asyncio.gather(*(c.disconnect() for c in self.clients.values()), return_exceptions=True)


def instrumentation_cost(capacity=256, iterations=10000):
    samples, buffer = [], []
    for i in range(iterations):
        start = time.perf_counter_ns()
        stamp = time.perf_counter_ns()
        if len(buffer) == capacity:
            buffer.clear()
        buffer.append((stamp, i))
        samples.append(time.perf_counter_ns()-start)
    return dict(iterations=iterations, median_ns=round(statistics.median(samples)),
                p95_ns=sorted(samples)[int(.95*len(samples))-1], maximum_ns=max(samples),
                scope='two clock reads + lightweight tuple append, local synthetic only; not subtracted')


def manifest_for(cfg, run_id):
    public_cfg = {k:v for k,v in cfg.items() if k not in ('group_id','controller','participant')}
    return dict(schema_version=1, run_id=run_id, status='starting',
        started_utc=datetime.now(timezone.utc).isoformat(),
        config=public_cfg,
        config_hash=hashlib.sha256(json.dumps(public_cfg, sort_keys=True).encode()).hexdigest(),
        seed=cfg['seed'], group_alias='controlled-group',
        planned_trials=len(cfg['strategies'])*(cfg['warmup_blocks']+cfg['measured_blocks']),
        environment=dict(platform=platform.platform(), python=platform.python_version(),
            cpu=platform.processor(), cpu_count=os.cpu_count(), telethon=telethon.__version__,
            crypto_backend=crypto_backend(), network=cfg['network'], vpn_proxy=cfg['vpn_proxy']),
        clock=dict(name='perf_counter_ns', **vars(time.get_clock_info('perf_counter'))),
        client_policy=dict(request_retries=0, connection_retries=0, auto_reconnect=False,
                           flood_sleep_threshold=0, sequential_updates=True, known_application_retries=0),
        definitions=dict(T0='immediately before admin Telethon call',
            admin_ack='immediately after admin Telethon return', T1='raw handler entry or read RPC return',
            T2='exclusive local claim', T3='immediately before final Telethon call',
            T4='immediately after successful final Telethon return',
            polling='channels.GetChannelsRequest; fresh RPC, own banned_rights + defaults; no entity-cache read',
            reaction='T3-T0', completion='T4-T0', integers='*_ns decimal strings',
            signal='UpdateChatDefaultBannedRights: contiguous positive version, or zero-version closed-state barrier in isolated group',
            production_mapping='core.text_allowed and raw SendMessageRequest shared; independent coordinator, not cloud.RoundRunner'),
        instrumentation=instrumentation_cost(cfg['event_capacity']))


async def execute(cfg, credentials_file, output, preflight_only=False, baseline_mode=False):
    if telethon.__version__ != '1.45.0' or platform.python_version_tuple()[:2] != ('3','12'):
        raise ValueError('Use CPython 3.12 e Telethon 1.45.0 para esta campanha reproduzivel.')
    adapter = TelegramAdapter(cfg, credentials_file)
    run_id = uuid.uuid4().hex
    folder = private_path(Path(output) / run_id)
    manifest = manifest_for(cfg, run_id)
    trials = []
    rng = random.Random(cfg['seed'])
    try:
        await adapter.preflight()
        manifest['slowmode_seconds'] = adapter.slowmode_seconds
        manifest['session_dc_ids'] = {name:client.session.dc_id for name,client in getattr(adapter, 'clients', {}).items()}
        manifest['mode'] = 'already_open' if baseline_mode else 'opening_comparison'
        manifest['planned_trials'] = (1 if baseline_mode else len(cfg['strategies']))*(cfg['warmup_blocks']+cfg['measured_blocks'])
        if preflight_only:
            manifest['status'] = 'preflight_passed'
            return 0, folder
        manifest['status'] = 'running'
        schedule = []
        for block in range(cfg['warmup_blocks']+cfg['measured_blocks']):
            strategies = ['already_open'] if baseline_mode else list(cfg['strategies'])
            rng.shuffle(strategies)
            for strategy in strategies:
                schedule.append(dict(block_id=block, strategy=strategy,
                    warmup=block < cfg['warmup_blocks'],
                    delay_ms=rng.randint(cfg['delay_min_ms'], cfg['delay_max_ms'])))
        manifest['schedule'] = schedule
        for item in schedule:
            t = Trial(run_id, item['block_id'], item['strategy'], item['warmup'])
            trials.append(t)
            before_counts = adapter.calls.copy()
            coordinator = Coordinator(t, adapter, Limits(**{k:cfg[k] for k in Limits.__dataclass_fields__}))
            try:
                if baseline_mode:
                    await adapter.check_member()
                    await adapter.edit(adapter.rights(False))
                    channel, _ = await adapter.snapshot('participant', 'preparation')
                    if not text_allowed(channel):
                        raise BenchmarkValidationError('Baseline de envio precisa do grupo aberto.')
                else:
                    await adapter.prepare()
                baseline = await adapter.baseline()
                adapter.prepare_request(t)
                coordinator.event('arm_delay', delay_ms=item['delay_ms'])
                if baseline_mode:
                    t.variant = 'already-open-no-opening-trigger'
                    t.deadline_ns = time.perf_counter_ns()+cfg['api_timeout_ms']*1_000_000
                    adapter.arm(coordinator)
                    try:
                        await coordinator.send()
                        try:
                            await asyncio.wait_for(adapter.admin_message_seen.wait(), 1)
                        except asyncio.TimeoutError:
                            pass
                    finally:
                        adapter.disarm(coordinator)
                else:
                    t.variant = 'read-only-polling-observe-loser' if cfg['observation_grace_ms'] else 'read-only-polling'
                    await coordinator.run(item['delay_ms'])
                if hasattr(adapter, 'collect_trace'):
                    adapter.collect_trace(t)
                if t.status == 'RATE_LIMITED' or (t.status == 'ERROR' and t.app_action_count == 0):
                    manifest['stop_reason'] = t.stop_reason or t.status
                    break
                reconciled = await adapter.reconcile(t, baseline)
                if not reconciled:
                    manifest['stop_reason'] = 'reconciliation_required'
                    break
                # Post-window cleanup; baseline close update also creates the next barrier.
                await adapter.edit(adapter.rights(True))
                closed, _ = await adapter.snapshot('participant', 'verification')
                if text_allowed(closed):
                    raise ValueError('Restauracao do estado fechado falhou.')
                if t.status not in ('SUCCESS','TIMEOUT'):
                    manifest['stop_reason'] = t.stop_reason or t.status
                    break
            except asyncio.CancelledError:
                if t.status in ('PREPARING','ARMED','CLAIMED'):
                    coordinator.finish('CANCELLED', 'interrupted')
                raise
            except Exception as exc:
                coordinator.fail(exc, 'preparation_or_verification')
                manifest['stop_reason'] = type(exc).__name__
                if isinstance(exc, BenchmarkValidationError):
                    manifest['validation_error'] = str(exc)
                break
            finally:
                t.calls = dict(adapter.calls-before_counts)
                # A whole trial is settled before any files or terminal output.
                export(folder, manifest, trials)
            print(f"{len(trials)}/{len(schedule)}: {t.strategy} — {t.status}")
            if len(trials) < len(schedule):
                await asyncio.sleep(cfg['cooldown_seconds'])
        manifest['status'] = 'stopped' if manifest.get('stop_reason') else 'complete'
    except asyncio.CancelledError:
        manifest['status'], manifest['stop_reason'] = 'interrupted', 'user_interrupt'
        raise
    except Exception as exc:
        manifest['status'], manifest['stop_reason'] = 'error', type(exc).__name__
        if isinstance(exc, BenchmarkValidationError):
            manifest['validation_error'] = str(exc)
        if isinstance(exc, RateLimited):
            manifest['required_wait_seconds'] = exc.seconds
    finally:
        # Never retry affected calls before FloodWait; rpc enforces the hold even for cleanup.
        if not preflight_only and adapter.original is not None:
            try:
                await adapter.edit(adapter.original, 'cleanup')
                restored, _ = await adapter.snapshot('admin', 'cleanup')
                actual = restored.default_banned_rights or types.ChatBannedRights(until_date=None)
                def normalized(rights):
                    value = rights.to_dict()
                    until = value.get('until_date')
                    if until is None or (hasattr(until, 'timestamp') and until.timestamp() <= 0):
                        value['until_date'] = None
                    return value
                manifest['restoration'] = 'verified' if normalized(actual) == normalized(adapter.original) else 'mismatch'
            except Exception as exc:
                manifest['restoration'] = 'deferred_rate_limit' if isinstance(exc, RateLimited) else 'failed_'+type(exc).__name__
                if isinstance(exc, RateLimited):
                    manifest['required_wait_seconds'] = exc.seconds
        else:
            manifest['restoration'] = 'not_changed'
        await adapter.disconnect()
        manifest['calls'] = dict(adapter.calls)
        manifest['flood_events'] = adapter.floods
        manifest['update_version_modes'] = sorted(getattr(adapter, 'update_version_modes', set()))
        manifest['finished_utc'] = datetime.now(timezone.utc).isoformat()
        export(folder, manifest, trials)
    okay = manifest['status'] in ('complete','preflight_passed') and manifest['restoration'] in ('verified','not_changed')
    return (0 if okay else 1), folder


def main():
    parser = argparse.ArgumentParser(description='Benchmark local controlado, duas contas, tres estrategias.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('preflight', 'run', 'baseline'):
        command = commands.add_parser(name)
        command.add_argument('--config', required=True, help='JSON privado fora do repositorio.')
        command.add_argument('--credentials', default=str(cloud_config_path()))
        command.add_argument('--output', default=str(private_home()/'diagnostics'/'benchmark-results'))
        if name in ('run', 'baseline'):
            command.add_argument('--controlled-group', action='store_true', help='Autoriza abrir/fechar o grupo e enviar mensagens de teste.')
    offline = commands.add_parser('report')
    offline.add_argument('--input', required=True)
    commands.add_parser('instrumentation')
    args = parser.parse_args()
    # This standalone CLI captures typed errors in RAM instead of logging on the hot path.
    logging.disable(logging.CRITICAL)
    try:
        if args.command == 'report':
            report(private_path(args.input))
            print('Resumo offline atualizado.')
            return 0
        if args.command == 'instrumentation':
            print(json.dumps(instrumentation_cost(), indent=2))
            return 0
        if args.command in ('run', 'baseline') and not args.controlled_group:
            raise ValueError('Use --controlled-group apenas para um grupo privado exclusivo de testes.')
        cfg = config_read(args.config)
        with SessionLocks([session_path(cfg['controller']), session_path(cfg['participant'])]):
            code, folder = asyncio.run(execute(cfg, args.credentials, args.output, args.command == 'preflight', args.command == 'baseline'))
        print(f'Resultados privados: {folder}')
        if code:
            result = json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
            print(result.get('validation_error') or ('Falha: '+str(result.get('stop_reason'))))
        return code
    except KeyboardInterrupt:
        print('Interrompido; confira o ultimo manifesto e a restauracao do grupo.')
        return 130
    except Exception as exc:
        print(str(exc) if isinstance(exc, ValueError) else 'Falha: '+type(exc).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
