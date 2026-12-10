import asyncio
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timezone
import json
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import types, errors
from diagnostics.benchmark_engine import Coordinator, Trial, Limits, RateLimited, BudgetExceeded, deltas
from diagnostics.benchmark_report import export, report, summarize, percentile
from diagnostics.benchmark import TelegramAdapter, DEFAULTS, SessionLocks, config_read, execute


class FakeAdapter:
    def __init__(self, eligible=True, source='event', action_error=None, admin_error=None):
        self.eligible, self.source = eligible, source
        self.action_error, self.admin_error = action_error, admin_error
        self.sent, self.reads, self.concurrent, self.maximum = 0, 0, 0, 0
        self.coord = None
        self.clock = lambda: __import__('time').perf_counter_ns()

    def arm(self, coord):
        self.coord = coord

    def disarm(self, coord):
        self.coord = None

    async def open(self, t, clock, deadline_ms):
        t.admin_request_ns = clock()
        t.deadline_ns = t.admin_request_ns + deadline_ms*1_000_000
        if self.admin_error:
            raise self.admin_error
        if self.source in ('event', 'both') and t.strategy != 'active_limited':
            self.coord.candidate('event', clock(), True, t.trial_id)
            if self.source == 'both':
                self.coord.candidate('poll', clock(), True, t.trial_id)
        await asyncio.sleep(.002)
        t.admin_ack_ns = clock()

    async def read_condition(self):
        self.reads += 1
        self.concurrent += 1
        self.maximum = max(self.maximum, self.concurrent)
        try:
            await asyncio.sleep(.001)
            return self.clock(), self.eligible
        finally:
            self.concurrent -= 1

    async def send(self, t, clock):
        t.action_request_ns = clock()
        self.sent += 1
        await asyncio.sleep(.001)
        if self.action_error:
            raise self.action_error
        t.action_ack_ns = clock()
        t.message_id = 42


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def limits(self, **values):
        return Limits(**{**dict(interval_ms=100, deadline_ms=300, api_timeout_ms=100), **values})

    async def run_trial(self, strategy='hybrid', adapter=None):
        t = Trial('run', 1, strategy)
        a = adapter or FakeAdapter()
        c = Coordinator(t, a, self.limits())
        await c.run(1)
        return t, a, c

    async def test_event_poll_simultaneous_claim_initiates_one_action(self):
        t, a, c = await self.run_trial(adapter=FakeAdapter(source='both'))
        self.assertEqual((t.status, a.sent, t.app_action_count), ('SUCCESS', 1, 1))
        self.assertEqual(t.detection_source, 'event')
        self.assertGreaterEqual(t.duplicate_candidate_count, 1)
        self.assertLessEqual(t.action_decision_ns, t.action_request_ns)
        self.assertEqual(a.maximum, 1)

    async def test_poll_wins_when_no_event_and_does_not_overlap(self):
        t, a, _ = await self.run_trial(adapter=FakeAdapter(source='none'))
        self.assertEqual(t.detection_source, 'poll')
        self.assertEqual(a.sent, 1)
        self.assertEqual(a.maximum, 1)

    async def test_reactive_does_not_silently_poll(self):
        t, a, _ = await self.run_trial('reactive')
        self.assertEqual(a.reads, 0)
        self.assertEqual(t.status, 'SUCCESS')

    async def test_timeout_never_sends_after_deadline(self):
        t, a, c = await self.run_trial('reactive', FakeAdapter(source='none'))
        self.assertEqual(t.status, 'TIMEOUT')
        self.assertFalse(c.candidate('event', c.clock(), True, t.trial_id))
        self.assertEqual(a.sent, 0)

    async def test_admin_error_stops_without_send(self):
        t, a, _ = await self.run_trial(adapter=FakeAdapter(admin_error=ValueError('private phone')))
        self.assertEqual(t.status, 'ERROR')
        self.assertIsNotNone(t.admin_error_ns)
        self.assertIsNone(t.admin_ack_ns)
        self.assertEqual(a.sent, 0)
        self.assertNotIn('private', json.dumps(t.record()))

    async def test_missing_send_ack_unknown_no_retry(self):
        t, a, _ = await self.run_trial(adapter=FakeAdapter(action_error=ConnectionError('private')))
        self.assertEqual(t.status, 'UNKNOWN_OUTCOME')
        self.assertEqual(a.sent, 1)
        self.assertIsNone(t.action_ack_ns)

    async def test_action_timeout_is_unknown_and_never_retried(self):
        a=FakeAdapter()
        async def stalled(t,clock):
            a.sent+=1
            t.action_request_ns=clock()
            await asyncio.sleep(1)
        a.send=stalled
        t, a, _=await self.run_trial(adapter=a)
        self.assertEqual((t.status,a.sent),('UNKNOWN_OUTCOME',1))
        self.assertIsNone(t.action_ack_ns)

    async def test_late_ack_preserved_but_not_counted_as_success_in_deadline(self):
        a=FakeAdapter()
        async def late(t,clock):
            a.sent+=1
            t.action_request_ns=clock()
            await asyncio.sleep(.13)
            t.action_ack_ns=clock()
        a.send=late
        t=Trial('run',0,'reactive')
        c=Coordinator(t,a,self.limits(deadline_ms=100,api_timeout_ms=200))
        await c.run(1)
        self.assertEqual(t.status,'SUCCESS')
        self.assertGreater(t.action_ack_ns,t.deadline_ns)
        self.assertEqual(summarize([t.record()])['reactive']['success_within_deadline'],0)

    async def test_interrupt_waits_for_potentially_accepted_send(self):
        a=FakeAdapter()
        entered=asyncio.Event()
        async def slow(t,clock):
            a.sent+=1
            t.action_request_ns=clock()
            entered.set()
            await asyncio.sleep(.03)
            t.action_ack_ns=clock()
        a.send=slow
        t=Trial('run',0,'reactive')
        c=Coordinator(t,a,self.limits())
        task=asyncio.create_task(c.run(1))
        await entered.wait()
        await asyncio.sleep(.005)  # admin ack already returned; coordinator awaits send
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual((a.sent,t.status),(1,'SUCCESS'))
        self.assertIsNotNone(t.action_ack_ns)
        self.assertTrue(c.send_task.done())

    async def test_flood_in_action_and_admin_is_not_retried(self):
        for where in ('action_error','admin_error'):
            t, a, _ = await self.run_trial(adapter=FakeAdapter(**{where:RateLimited(25,'op','participant')}))
            self.assertEqual((t.status, t.flood_wait_seconds), ('RATE_LIMITED',25))
            self.assertLessEqual(a.sent, 1)
            self.assertTrue(any(e['kind']=='rate_limited' for e in t.events))

    async def test_observation_before_admin_ack_is_preserved(self):
        t, _, _ = await self.run_trial()
        self.assertLess(deltas(t.record())['observation_minus_admin_ack_ms'], 0)

    async def test_poll_flood_before_t0_prevents_admin_open(self):
        a = FakeAdapter()
        async def flood():
            raise RateLimited(30, 'read', 'participant')
        a.read_condition = flood
        t, a, _ = await self.run_trial(adapter=a)
        self.assertEqual(t.status, 'RATE_LIMITED')
        self.assertIsNone(t.admin_request_ns)
        self.assertEqual(a.sent,0)

    async def test_stale_generation_and_pre_t0_never_claim(self):
        t = Trial('run', 0, 'hybrid', status='ARMED')
        c = Coordinator(t, FakeAdapter(), self.limits(), clock=lambda:100)
        self.assertFalse(c.candidate('event', 100, True, t.trial_id))
        t.admin_request_ns, t.deadline_ns = 50, 200
        self.assertFalse(c.candidate('event', 100, True, 'previous-trial'))
        self.assertIsNone(c.send_task)

    async def test_poll_start_interval_and_negative_to_positive_budget(self):
        now = [0]
        starts = []
        a = FakeAdapter(source='none')
        t = Trial('run', 1, 'active_limited', status='ARMED', admin_request_ns=0, deadline_ns=900_000_000)
        async def read():
            starts.append(now[0])
            now[0] += 1_000_000
            return now[0], len(starts)==3
        async def sleep(delay):
            now[0] += round(delay*1e9)
        a.read_condition = read
        c = Coordinator(t, a, self.limits(), clock=lambda:now[0], sleep=sleep)
        await c.poll()
        await c.send_task
        self.assertEqual(starts, [0,100_000_000,200_000_000])
        self.assertEqual(a.sent,1)

    async def test_poll_budget_includes_baseline_and_stops(self):
        now = [0]
        a = FakeAdapter(eligible=False)
        async def read(): return now[0], False
        async def sleep(delay): now[0] += round(delay*1e9)
        a.read_condition = read
        t = Trial('run', 0, 'active_limited', status='ARMED')
        c = Coordinator(t,a,self.limits(max_polls=2),clock=lambda:now[0],sleep=sleep)
        await c.poll()
        self.assertEqual(t.poll_count,2)
        self.assertEqual(t.stop_reason,'poll_budget_or_deadline')

    async def test_interruption_does_not_leave_poll_task_or_send(self):
        t = Trial('run',1,'hybrid')
        a = FakeAdapter(eligible=False,source='none')
        c = Coordinator(t,a,self.limits())
        task = asyncio.create_task(c.run(1000))
        await asyncio.sleep(.005)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual((t.status,a.sent),('CANCELLED',0))
        self.assertTrue(c.poll_task.done())
        self.assertIsNone(a.coord)

    async def test_buffer_bounded_and_overflow_explicit(self):
        t = Trial('run',0,'reactive')
        c = Coordinator(t,FakeAdapter(),self.limits(event_capacity=8))
        for _ in range(20): c.event('candidate')
        self.assertEqual((len(t.events), t.telemetry_overflow_count),(8,12))


class ReportingTests(unittest.TestCase):
    def test_export_preserves_ns_null_negative_delta_and_denominators(self):
        t = Trial('run',0,'hybrid',status='SUCCESS')
        large=10**18+123
        t.admin_request_ns=large
        t.admin_ack_ns=large+4_000_000
        t.participant_observed_ns=large+1_000_000
        t.action_request_ns=large+2_000_000
        t.action_ack_ns=large+3_000_000
        t.deadline_ns=large+10_000_000
        failure=Trial('run',0,'hybrid',status='TIMEOUT')
        warmup=Trial('run',0,'hybrid',warmup=True,status='SUCCESS')
        with tempfile.TemporaryDirectory() as folder:
            export(folder,dict(run_id='run',planned_trials=3),[t,failure,warmup])
            rows=[json.loads(s) for s in (Path(folder)/'trials.jsonl').read_text().splitlines()]
            self.assertEqual(rows[0]['admin_request_ns'],str(large))
            self.assertIsNone(rows[1]['action_ack_ns'])
            self.assertEqual(deltas(rows[0])['observation_minus_admin_ack_ms'],-3)
            summary=report(folder)['hybrid']
            self.assertEqual((summary['denominator'],summary['success_rate']),(2,.5))
            self.assertEqual(summary['metrics']['reaction_ms']['n'],1)

    def test_percentiles_nearest_rank_small_samples(self):
        self.assertEqual(percentile([1,2,100],.95),100)
        self.assertIsNone(percentile([],.95))


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def adapter(self):
        with patch('diagnostics.benchmark.client_for', return_value=None):
            return TelegramAdapter(dict(DEFAULTS), 'unused')

    async def test_floodwait_hold_also_blocks_cleanup_without_second_api_call(self):
        a=self.adapter()
        count=[]
        async def client(request):
            count.append(request)
            raise errors.FloodWaitError(request, capture=12)
        a.clients['admin']=client
        with self.assertRaises(RateLimited): await a.rpc('admin','administrative',Obj())
        with self.assertRaises(RateLimited): await a.rpc('admin','cleanup',Obj())
        self.assertEqual(len(count),1)
        self.assertEqual(a.floods[0]['seconds'],12)

    async def test_budget_stops_before_api_with_separate_bounded_cleanup_reserve(self):
        a=self.adapter()
        a.total=a.cfg['max_total_calls']
        seen=[]
        async def client(req): seen.append(req); return Obj()
        a.clients['admin']=client
        with self.assertRaises(BudgetExceeded): await a.rpc('admin','verification',Obj())
        await a.rpc('admin','cleanup',Obj())
        a.cleanup_count=a.cfg['cleanup_call_reserve']
        with self.assertRaises(BudgetExceeded): await a.rpc('admin','cleanup',Obj())
        self.assertEqual(len(seen),1)

    async def test_update_version_dedup_and_ambiguous_gap_never_send(self):
        a=self.adapter()
        a.peers['participant']=Obj(channel_id=123)
        a.channel=types.Channel(id=123,title='test',photo=types.ChatPhotoEmpty(),
            date=datetime.now(timezone.utc),megagroup=True)
        t=Trial('run',0,'hybrid',status='ARMED',admin_request_ns=1,deadline_ns=10**20)
        c=Coordinator(t,a)
        a.coord=c
        a.last_version=a.close_version=10
        def update(version): return types.UpdateChatDefaultBannedRights(types.PeerChannel(123),types.ChatBannedRights(until_date=None),version)
        await a.handle(update(9))
        self.assertIsNone(c.send_task)
        await a.handle(update(12))
        self.assertEqual(t.status,'ERROR')
        self.assertEqual(t.stop_reason,'ambiguous_update_generation')
        self.assertIsNone(c.send_task)

    async def test_reconciliation_keeps_missing_and_truncated_history_unresolved(self):
        a=self.adapter()
        a.request=Obj(message='Queuebot benchmark token')
        t=Trial('run',0,'hybrid',status='UNKNOWN_OUTCOME',app_action_count=1)
        async def history(*args): return Obj(messages=[]), 0
        a.history=history
        self.assertFalse(await a.reconcile(t,1))
        self.assertEqual(t.status,'UNKNOWN_OUTCOME')
        self.assertEqual(t.reconciliation_status,'not_seen_in_snapshot')
        t.duplicate_message_count=None
        async def full(*args): return Obj(messages=[Obj()]*100),0
        a.history=full
        self.assertFalse(await a.reconcile(t,1))
        self.assertIsNone(t.duplicate_message_count)

    async def test_duplicate_messages_stop_reconciliation(self):
        a=self.adapter()
        a.request=Obj(message='Queuebot benchmark token')
        t=Trial('run',0,'hybrid',status='SUCCESS',app_action_count=1)
        def msg(mid):
            return types.Message(id=mid,peer_id=types.PeerChannel(123),
                date=datetime.now(timezone.utc),message=a.request.message)
        async def history(*args): return Obj(messages=[msg(2),msg(3)]),0
        a.history=history
        self.assertFalse(await a.reconcile(t,1))
        self.assertEqual(t.duplicate_message_count,1)
        self.assertEqual(t.reconciliation_status,'duplicate_messages')


class SessionLockTests(unittest.TestCase):
    def test_concurrent_benchmark_cannot_use_same_session(self):
        with tempfile.TemporaryDirectory() as folder:
            paths=[Path(folder)/'a.session',Path(folder)/'b.session']
            with SessionLocks(paths):
                with self.assertRaises(ValueError):
                    with SessionLocks(paths): pass
            with SessionLocks(paths): pass


class CampaignTests(unittest.IsolatedAsyncioTestCase):
    async def execute_simulated(self,*args,**kwargs):
        # Fake SUCCESS is an assertion result, never a Telegram delivery log.
        with redirect_stdout(io.StringIO()):
            return await execute(*args,**kwargs)

    def fake_adapter(self, failure=None, cleanup_failure=False):
        class CampaignAdapter(FakeAdapter):
            instance = None

            def __init__(self, cfg, credentials_file):
                super().__init__()
                CampaignAdapter.instance = self
                self.original = None
                self.calls=Counter()
                self.floods=[]
                self.restored=False
                self.closed=False
                self.slowmode_seconds=0

            async def preflight(self):
                self.original=types.ChatBannedRights(until_date=None,send_plain=True)

            async def prepare(self):
                if failure: raise failure

            async def baseline(self): return 0

            def prepare_request(self,t): pass

            async def reconcile(self,t,baseline):
                t.duplicate_message_count=0
                t.reconciliation_status='one_message_verified'
                return True

            def rights(self,blocked): return types.ChatBannedRights(until_date=None,send_plain=blocked)

            async def edit(self,rights,category='administrative'):
                if category=='cleanup':
                    if cleanup_failure: raise RateLimited(15,'restore','admin')
                    self.restored=True

            async def snapshot(self,session,category):
                return Obj(default_banned_rights=self.original), 0

            async def disconnect(self): self.closed=True
        return CampaignAdapter

    async def test_complete_three_strategy_cycle_exports_and_restores_original(self):
        fake=self.fake_adapter()
        cfg={**DEFAULTS,'warmup_blocks':0,'measured_blocks':1,'interval_ms':100,
             'delay_min_ms':1,'delay_max_ms':1,'cooldown_seconds':0,'deadline_ms':300}
        with tempfile.TemporaryDirectory() as folder, patch('diagnostics.benchmark.TelegramAdapter',fake):
            code,path=await self.execute_simulated(cfg,'unused',folder)
            manifest=json.loads((path/'manifest.json').read_text())
            rows=[json.loads(line) for line in (path/'trials.jsonl').read_text().splitlines()]
        self.assertEqual((code,manifest['status'],manifest['restoration']),(0,'complete','verified'))
        self.assertEqual({r['strategy'] for r in rows},{'reactive','active_limited','hybrid'})
        self.assertTrue(all(r['status']=='SUCCESS' for r in rows))
        self.assertTrue(fake.instance.restored and fake.instance.closed)

    async def test_preparation_failure_still_exports_error_and_attempts_restoration(self):
        fake=self.fake_adapter(failure=BudgetExceeded())
        cfg={**DEFAULTS,'warmup_blocks':0,'measured_blocks':1,'cooldown_seconds':0}
        with tempfile.TemporaryDirectory() as folder, patch('diagnostics.benchmark.TelegramAdapter',fake):
            code,path=await self.execute_simulated(cfg,'unused',folder)
            rows=[json.loads(line) for line in (path/'trials.jsonl').read_text().splitlines()]
        self.assertEqual(code,1)
        self.assertEqual(rows[0]['status'],'ERROR')
        self.assertIsNone(rows[0]['admin_request_ns'])
        self.assertTrue(fake.instance.restored and fake.instance.closed)

    async def test_cleanup_rate_limit_is_recorded_without_retry(self):
        fake=self.fake_adapter(failure=ValueError(),cleanup_failure=True)
        with tempfile.TemporaryDirectory() as folder, patch('diagnostics.benchmark.TelegramAdapter',fake):
            code,path=await self.execute_simulated(DEFAULTS,'unused',folder)
            manifest=json.loads((path/'manifest.json').read_text())
        self.assertEqual(code,1)
        self.assertEqual(manifest['restoration'],'deferred_rate_limit')
        self.assertEqual(manifest['required_wait_seconds'],15)
        self.assertTrue(fake.instance.closed)

    async def test_preflight_is_read_only(self):
        fake=self.fake_adapter()
        with tempfile.TemporaryDirectory() as folder, patch('diagnostics.benchmark.TelegramAdapter',fake):
            code,path=await self.execute_simulated(DEFAULTS,'unused',folder,preflight_only=True)
            manifest=json.loads((path/'manifest.json').read_text())
        self.assertEqual(code,0)
        self.assertEqual(manifest['restoration'],'not_changed')
        self.assertFalse(fake.instance.restored)
