"""Bounded scheduled-send experiment in a dedicated controlled supergroup only."""
import argparse
import asyncio
from copy import copy
from datetime import datetime, timezone, timedelta
import json
import hashlib
import logging
import math
from pathlib import Path
import random
import time
import uuid

from telethon import errors, types
from core import text_allowed
from local_config import cloud_config_path, private_home
from .benchmark import TelegramAdapter, SessionLocks, config_read, manifest_for
from .benchmark_engine import Trial, Coordinator, Limits, RateLimited, deltas
from .benchmark_report import lossless, percentile
from .queue_probe import private_path, session_path
from .send_trace import SendTrace


CLOSED_REFUSALS = (errors.ChatWriteForbiddenError, errors.ChatSendPlainForbiddenError)
ACTION_FIELDS = ('action_decision_ns', 'action_request_ns', 'action_ack_ns', 'action_error_ns',
                 'message_id', 'message_seen_admin_ns', 'sender_enter_ns', 'sender_queued_ns',
                 'sender_response_ns', 'sender_calls')


class DirectObserver(Coordinator):
    """Record opening events, but NEVER let them initiate a second sender."""
    def candidate(self, source, observed_ns, eligible, generation=None):
        t = self.trial
        self.event('candidate', observed_ns, source=source, eligible=eligible)
        if (generation == t.trial_id and eligible and t.admin_request_ns is not None
                and t.admin_request_ns <= observed_ns < t.deadline_ns
                and t.first_event_observed_ns is None):
            t.first_event_observed_ns = observed_ns
        return False


async def attempt_once(adapter, observer, attempts, clock=time.perf_counter_ns):
    """Only explicitly refused closed-chat requests can lead to another attempt."""
    t = observer.trial
    for field in ACTION_FIELDS:
        setattr(t, field, None)
    t.action_decision_ns = clock()
    t.app_action_count += 1
    t.known_retry_count = max(0, t.app_action_count-1)
    record = dict(number=t.app_action_count, outcome='in_flight', error_type=None)
    # Trace each attempt independently, with the same request/random_id per round.
    if getattr(adapter, 'trace', None):
        adapter.trace.restore()
    if hasattr(adapter, 'clients'):
        adapter.trace = SendTrace(adapter.clients['participant'], adapter.request)
        adapter.trace.install()
    try:
        t.status = 'ACTION_IN_FLIGHT'
        await adapter.send(t, clock)
        if t.action_ack_ns is None:
            raise RuntimeError('Missing action ack')
        record['outcome'] = 'accepted'
    except CLOSED_REFUSALS as exc:
        t.action_error_ns = clock()
        record.update(outcome='refused_closed', error_type=type(exc).__name__)
    except asyncio.CancelledError:
        t.action_error_ns = clock()
        record.update(outcome='unknown', error_type='CancelledError')
        observer.finish('UNKNOWN_OUTCOME', 'cancelled_in_flight')
        raise
    except Exception as exc:
        t.action_error_ns = clock()
        record.update(outcome='rate_limited' if isinstance(exc, (RateLimited, errors.PeerFloodError)) else 'unknown',
                      error_type=type(exc).__name__)
        if isinstance(exc, errors.PeerFloodError):
            t.error_type = type(exc).__name__
            observer.finish('RATE_LIMITED', 'PeerFloodError')
        else:
            observer.fail(exc, 'direct_send')
    finally:
        if hasattr(adapter, 'collect_trace'):
            adapter.collect_trace(t)
        record.update({field:getattr(t, field) for field in ACTION_FIELDS})
        attempts.append(record)
    if record['outcome'] == 'refused_closed':
        # No successful T3/T4 is fabricated from a rejected call.
        for field in ACTION_FIELDS:
            setattr(t, field, None)
        if not observer.done.is_set():
            t.status = 'ARMED'
        return 'refused_closed'
    if record['outcome'] == 'accepted':
        if t.admin_request_ns is None or t.action_ack_ns < t.admin_request_ns:
            observer.finish('UNEXPECTED_SUCCESS', 'accepted_before_control_open')
        elif t.admin_error_ns is not None:
            observer.finish('ERROR', 'admin_open_failed_but_action_confirmed')
        else:
            t.detection_source = 'direct_send'
            observer.finish('SUCCESS')
    return record['outcome']


async def attempt_loop(adapter, observer, attempts, interval_ms, max_attempts, end_ns,
                       clock=time.perf_counter_ns, sleep=asyncio.sleep):
    t = observer.trial
    t.status = 'ARMED'
    while not observer.done.is_set() and len(attempts) < max_attempts and clock() < end_ns:
        started = clock()
        outcome = await attempt_once(adapter, observer, attempts, clock)
        if outcome != 'refused_closed' or observer.done.is_set():
            return
        pause = max(0, (started+interval_ms*1_000_000-clock())/1e9)
        if clock()+round(pause*1e9) >= end_ns:
            break
        await sleep(pause)
    if not observer.done.is_set():
        observer.finish('TIMEOUT', 'direct_attempt_budget_or_window')


async def control_open(adapter, observer, delay_ms, clock=time.perf_counter_ns):
    try:
        try:
            await asyncio.wait_for(observer.done.wait(), delay_ms/1000)
            return  # a limit/error/early acceptance prevents a later opening
        except asyncio.TimeoutError:
            pass
        await adapter.open(observer.trial, clock, observer.limits.deadline_ms)
    except asyncio.CancelledError:
        observer.trial.admin_error_ns = clock()
        raise
    except Exception as exc:
        observer.trial.admin_error_ns = clock()
        observer.fail(exc, 'admin_open')


async def direct_round(adapter, trial, attempts, delay_ms, interval_ms, max_attempts, late_ms):
    observer = DirectObserver(trial, adapter, Limits(deadline_ms=late_ms))
    trial.variant = 'scheduled-direct-after-explicit-closed-refusal'
    trial.deadline_ns = time.perf_counter_ns()+(delay_ms+late_ms)*1_000_000
    end_ns = trial.deadline_ns
    adapter.arm(observer)
    tasks = asyncio.gather(control_open(adapter, observer, delay_ms),
        attempt_loop(adapter, observer, attempts, interval_ms, max_attempts, end_ns))
    try:
        await asyncio.shield(tasks)
        await adapter.wait_observers()
    except asyncio.CancelledError:
        # Stop future calls, allow one already in flight to settle before cleanup.
        observer.finish('CANCELLED', 'user_interrupt')
        await asyncio.shield(tasks)
        raise
    finally:
        adapter.disarm(observer)


def normalized(rights):
    rights = rights or types.ChatBannedRights(until_date=None)
    value = rights.to_dict()
    for key,item in value.items():
        if key not in ('_', 'until_date') and item is None:
            value[key] = False
    until = value.get('until_date')
    if until is None or (hasattr(until, 'timestamp') and until.timestamp() <= 0):
        value['until_date'] = None
    return value


async def restore(adapter, manifest):
    if adapter.original is None:
        manifest['restoration'] = 'not_changed'
        return
    try:
        await adapter.edit(adapter.original, 'cleanup')
        channel, _ = await adapter.snapshot('admin', 'cleanup')
        manifest['restoration'] = 'verified' if normalized(channel.default_banned_rights) == normalized(adapter.original) else 'mismatch'
    except Exception as exc:
        manifest['restoration'] = 'deferred_rate_limit' if isinstance(exc, RateLimited) else 'failed_'+type(exc).__name__
        if isinstance(exc, RateLimited):
            manifest['required_wait_seconds'] = exc.seconds


def save(folder, manifest, calibration, trials):
    folder.mkdir(parents=True, exist_ok=True)
    (folder/'manifest.json').write_text(json.dumps(lossless(manifest), ensure_ascii=False, indent=2),encoding='utf-8')
    (folder/'calibration.json').write_text(json.dumps(lossless(calibration),ensure_ascii=False,indent=2),encoding='utf-8')
    rows = []
    for trial, attempts, events in trials:
        rows.append(dict(**trial.record(), attempts=attempts, telemetry=trial.events))
    (folder/'trials.jsonl').write_text(''.join(json.dumps(lossless(row),ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
    lines = ['# Tentativa direta versus evento', '',
        f"Estado: {manifest['status']}; restauração: {manifest.get('restoration','pendente')}.", '',
        'T0 é solicitação do administrador, não aplicação no servidor. T3 pode preceder T0 em tentativa direta; isso significa uma chamada em voo, não envio autorizado enquanto fechado.',
        'A comparação principal é T4−T0 entre rodadas separadas. Não mede inserção exata no servidor nem posição sob concorrência.', '',
        '| Estratégia | Iniciadas | Confirmadas | P50 T4−T0 (ms) | P95 T4−T0 (ms) | Tentativas de envio |',
        '| --- | ---: | ---: | ---: | ---: | ---: |']
    for strategy in ('reactive','direct_send'):
        subset=[r for r in rows if r['strategy']==strategy]
        good=[r for r in subset if r['status']=='SUCCESS']
        values=[deltas(r)['completion_ms'] for r in good if deltas(r)['completion_ms'] is not None]
        fmt=lambda v:'—' if v is None else f'{v:.3f}'
        lines.append(f"| {strategy} | {len(subset)} | {len(good)} | {fmt(percentile(values,.5))} | {fmt(percentile(values,.95))} | {sum(r['app_action_count'] for r in subset)} |")
    lines += ['', 'Sem exclusão de falhas. Percentis nearest rank; amostra pequena, p95 instável. Refusas explícitas não têm T4. Rate limit e resultado incerto interrompem a campanha.',
        'A aplicação mantém uma tentativa em voo e o mesmo random_id por ação lógica. Isso não é garantia distribuída de exatamente uma mensagem.',
        'Os eventos são observados, sem autorizar envio extra no modo direto. Um update não contém trial_id; depende de grupo isolado e barreiras controladas.', '',
        'Calibração e tentativas recusadas são preservadas no dataset. Nenhuma mensagem, telefone, credencial ou random_id é exportado.']
    (folder/'summary.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def check_holds(cfg, path=None, now=None):
    path = Path(path) if path else private_home()/'diagnostics'/'flood_holds.json'
    if not path.is_file():
        return
    current = now or datetime.now(timezone.utc)
    holds = json.loads(path.read_text(encoding='utf-8'))
    for label in (cfg['controller'], cfg['participant']):
        hold = holds.get(label)
        if not hold:
            continue
        if hold.get('manual_review_required'):
            raise ValueError('Há restrição sem prazo informado pelo Telegram. Verifique a conta antes de outro teste.')
        until = datetime.fromisoformat(hold['until_utc'])
        if until > current:
            seconds = math.ceil((until-current).total_seconds())
            raise ValueError(f'Aguarde mais {seconds} segundos antes de testar novamente esta sessão.')


def persist_holds(adapter, cfg, trials, path=None, now=None, calibration=()):
    path = Path(path) if path else private_home()/'diagnostics'/'flood_holds.json'
    floods = getattr(adapter, 'floods', [])
    peer_flood = (any(t.error_type == 'PeerFloodError' for t,_,_ in trials)
                  or any(r.get('error_type') == 'PeerFloodError' for r in calibration))
    if not floods and not peer_flood:
        return
    current = now or datetime.now(timezone.utc)
    holds = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    for event in floods:
        label = cfg['controller'] if event['session'] == 'admin' else cfg['participant']
        until = current+timedelta(seconds=event['seconds']+cfg['flood_margin_seconds'])
        previous = holds.get(label, {})
        if previous.get('manual_review_required'):
            continue
        if previous.get('until_utc'):
            until = max(until, datetime.fromisoformat(previous['until_utc']))
        holds[label] = dict(until_utc=until.isoformat(), operation=event['operation'])
    if peer_flood:
        holds[cfg['participant']] = dict(manual_review_required=True, operation='PeerFloodError')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(holds,indent=2),encoding='utf-8')
    temporary.replace(path)


async def experiment(args):
    cfg = config_read(args.config)
    check_holds(cfg)
    cfg['allow_public_controlled'] = bool(getattr(args, 'allow_public_controlled', False))
    # All configured application calls, including refusals, share this finite budget.
    cfg['max_total_calls'] = min(cfg['max_total_calls'], 500)
    adapter = TelegramAdapter(cfg, args.credentials)
    run_id = uuid.uuid4().hex
    folder = private_path(args.output)/('direct-send-'+run_id)
    manifest = manifest_for(cfg,run_id)
    manifest.update(status='starting', experiment='scheduled-direct-vs-reactive',
        planned_trials=(1 if args.direct_only else 2)*args.blocks, interval_ms=args.interval_ms,
        expected_lead_ms=args.lead_ms, opening_jitter_ms=args.jitter_ms,
        late_window_ms=args.late_ms, max_attempts=args.max_attempts,
        calibration_count=args.calibration_count, cooldown_seconds=args.cooldown,
        comparison_enabled=not args.direct_only)
    manifest['client_policy'].pop('known_application_retries',None)
    manifest['client_policy'].update(application_max_attempts=args.max_attempts,
        explicit_repeat_errors=[kind.__name__ for kind in CLOSED_REFUSALS])
    manifest['definitions'].update(T1='reactive eligible observation only; direct event logged separately',
        T2='direct: decision to start accepted or uncertain attempt, possibly before T0',
        T3='direct: request of accepted or uncertain attempt; refusals have separate attempt timestamps')
    params={key:manifest[key] for key in ('experiment','planned_trials','interval_ms','expected_lead_ms',
        'opening_jitter_ms','late_window_ms','max_attempts','calibration_count','cooldown_seconds')}
    manifest['config']['direct_send_parameters']=params
    manifest['config_hash']=hashlib.sha256(json.dumps(manifest['config'],sort_keys=True).encode()).hexdigest()
    trials, calibration = [], []
    rng = random.Random(cfg['seed'])
    try:
        await adapter.preflight()
        initial, _ = await adapter.snapshot('participant','preparation')
        manifest['initially_open']=text_allowed(initial)
        if manifest['initially_open']:
            await adapter.prepare()
        manifest['session_dc_ids'] = {k:c.session.dc_id for k,c in adapter.clients.items()}
        manifest['status'] = 'calibrating'
        # No permission changes in calibration. One explicit refusal at a time.
        trial = Trial(run_id,-1,'calibration')
        trial.deadline_ns = time.perf_counter_ns()+60_000_000_000
        adapter.prepare_request(trial)
        observer = DirectObserver(trial,adapter)
        for number in range(args.calibration_count):
            outcome = await attempt_once(adapter,observer,calibration)
            if outcome != 'refused_closed':
                manifest['stop_reason'] = 'calibration_'+outcome
                break
            if number+1 < args.calibration_count:
                await asyncio.sleep(1)
        save(folder,manifest,calibration,trials)
        if manifest.get('stop_reason'):
            manifest['status'] = 'stopped'
            return 1,folder
        print('Calibração concluída: recusas explícitas confirmadas; nenhuma mensagem aceita.',flush=True)
        schedule = []
        for block in range(args.blocks):
            delay = args.lead_ms+rng.randint(-args.jitter_ms,args.jitter_ms)
            modes=['direct_send'] if args.direct_only else ['reactive','direct_send']
            rng.shuffle(modes)
            schedule.extend(dict(block=block,strategy=mode,opening_delay_ms=delay) for mode in modes)
        manifest['schedule'] = schedule
        manifest['status'] = 'running'
        for index,item in enumerate(schedule):
            t = Trial(run_id,item['block'],item['strategy'])
            attempts=[]
            events=[]
            trials.append((t,attempts,events))
            counts=adapter.calls.copy()
            try:
                await adapter.prepare()
                baseline=await adapter.baseline()
                adapter.prepare_request(t)
                if item['strategy']=='direct_send':
                    await direct_round(adapter,t,attempts,item['opening_delay_ms'],args.interval_ms,args.max_attempts,args.late_ms)
                else:
                    coordinator=Coordinator(t,adapter,Limits(deadline_ms=args.late_ms))
                    events=coordinator.trial.events
                    trials[-1]=(t,attempts,events)
                    await coordinator.run(item['opening_delay_ms'])
                    await adapter.wait_observers()
                    adapter.collect_trace(t)
                if t.status=='RATE_LIMITED':
                    manifest['stop_reason']='rate_limited'
                    break
                verified=await adapter.reconcile(t,baseline)
                if (attempts and all(a['outcome']=='refused_closed' for a in attempts)
                        and t.reconciliation_status=='not_seen_in_snapshot'):
                    t.reconciliation_status='no_message_expected_all_calls_refused'
                    verified=True
                if not verified:
                    manifest['stop_reason']='reconciliation_required'
                    break
                await adapter.edit(adapter.rights(True))
                closed,_=await adapter.snapshot('participant','verification')
                if text_allowed(closed):
                    raise ValueError('Falha ao restaurar bloqueio.')
                if t.status not in ('SUCCESS','TIMEOUT'):
                    manifest['stop_reason']=t.status
                    break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                t.status='ERROR'
                t.error_type=type(exc).__name__
                manifest['stop_reason']=type(exc).__name__
                break
            finally:
                t.calls=dict(adapter.calls-counts)
                save(folder,manifest,calibration,trials)
            print(f"{index+1}/{len(schedule)}: {t.strategy} — {t.status}; chamadas de envio={t.app_action_count}",flush=True)
            if index+1 < len(schedule):
                await asyncio.sleep(args.cooldown)
        manifest['status']='stopped' if manifest.get('stop_reason') else 'complete'
    except asyncio.CancelledError:
        manifest.update(status='interrupted',stop_reason='user_interrupt')
        raise
    except Exception as exc:
        manifest.update(status='error',stop_reason=type(exc).__name__)
        if isinstance(exc,RateLimited):
            manifest['required_wait_seconds']=exc.seconds
    finally:
        await restore(adapter,manifest)
        try:
            persist_holds(adapter,cfg,trials,calibration=calibration)
        except Exception as exc:
            manifest.update(status='error',stop_reason='rate_hold_write_failed',
                            rate_hold_write_error=type(exc).__name__)
        await adapter.disconnect()
        manifest['calls']=dict(adapter.calls)
        manifest['flood_events']=adapter.floods
        manifest['finished_utc']=datetime.now(timezone.utc).isoformat()
        save(folder,manifest,calibration,trials)
    return (0 if manifest['status']=='complete' and manifest['restoration']=='verified' else 1),folder


def main():
    parser=argparse.ArgumentParser(description='Teste limitado de tentativas diretas em grupo privado controlado.')
    parser.add_argument('--config',required=True)
    parser.add_argument('--credentials',default=str(cloud_config_path()))
    parser.add_argument('--output',default=str(private_home()/'diagnostics'/'benchmark-results'))
    parser.add_argument('--controlled-group',action='store_true')
    parser.add_argument('--allow-public-controlled',action='store_true',help='Permite grupo público explicitamente confirmado como controlado.')
    parser.add_argument('--blocks',type=int,default=2)
    parser.add_argument('--direct-only',action='store_true',help='Executa somente a janela de tentativas, sem referência reativa.')
    parser.add_argument('--interval-ms',type=int,default=500)
    parser.add_argument('--lead-ms',type=int,default=5000)
    parser.add_argument('--jitter-ms',type=int,default=250)
    parser.add_argument('--late-ms',type=int,default=5000)
    parser.add_argument('--max-attempts',type=int,default=22)
    parser.add_argument('--calibration-count',type=int,default=3)
    parser.add_argument('--cooldown',type=int,default=15)
    args=parser.parse_args()
    logging.disable(logging.CRITICAL)
    if (not args.controlled_group or not 1<=args.blocks<=10 or not 0<=args.interval_ms<=2000
            or not 1000<=args.lead_ms<=30000 or not 0<=args.jitter_ms<=500
            or not 1000<=args.late_ms<=10000 or not 2<=args.max_attempts<=120
            or not 1<=args.calibration_count<=5 or not 10<=args.cooldown<=120):
        parser.error('Use grupo controlado e limites dentro das faixas documentadas.')
    cfg=config_read(args.config)
    try:
        with SessionLocks([session_path(cfg['controller']),session_path(cfg['participant'])]):
            code,folder=asyncio.run(experiment(args))
        print(f'Relatório privado: {folder}')
        return code
    except KeyboardInterrupt:
        print('Interrompido. Confira o relatório e o grupo antes de repetir.')
        return 130


if __name__=='__main__':
    raise SystemExit(main())
