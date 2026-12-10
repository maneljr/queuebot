import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace as Obj
import unittest

from telethon import errors
from diagnostics.direct_send import DirectObserver, attempt_loop, attempt_once, control_open
from diagnostics.benchmark_engine import Trial, RateLimited, deltas


class Fake:
    def __init__(self,outcomes,clock):
        self.outcomes=list(outcomes)
        self.clock=clock
        self.request=Obj(random_id=12345)
        self.seen=[]
        self.active=0
        self.max_active=0
    async def send(self,trial,clock):
        self.active+=1
        self.max_active=max(self.max_active,self.active)
        self.seen.append(self.request.random_id)
        trial.action_request_ns=clock()
        try:
            await asyncio.sleep(0)
            result=self.outcomes.pop(0)
            if isinstance(result,BaseException): raise result
            trial.action_ack_ns=clock()+1000
            trial.message_id=42
        finally:
            self.active-=1


class DirectSendTests(unittest.IsolatedAsyncioTestCase):
    def setup_round(self,outcomes):
        self.now=1_000_000_000
        clock=lambda:self.now
        adapter=Fake(outcomes,clock)
        trial=Trial('run',0,'direct_send',admin_request_ns=self.now-1000,deadline_ns=self.now+10_000_000_000)
        observer=DirectObserver(trial,adapter,clock=clock)
        async def sleep(seconds):
            self.now+=round(seconds*1e9)
            await asyncio.sleep(0)
        return adapter,trial,observer,clock,sleep

    async def test_explicit_refusals_then_success_reuse_one_request_and_never_overlap(self):
        a,t,c,clock,sleep=self.setup_round([errors.ChatWriteForbiddenError(None),errors.ChatSendPlainForbiddenError(None),'ok'])
        attempts=[]
        await attempt_loop(a,c,attempts,500,10,t.deadline_ns,clock,sleep)
        self.assertEqual(t.status,'SUCCESS')
        self.assertEqual(a.seen,[12345,12345,12345])
        self.assertEqual(a.max_active,1)
        self.assertEqual(t.app_action_count,3)
        self.assertEqual(t.known_retry_count,2)
        self.assertEqual([r['outcome'] for r in attempts],['refused_closed','refused_closed','accepted'])
        self.assertIsNone(attempts[0]['action_ack_ns'])
        self.assertEqual(t.action_request_ns,attempts[2]['action_request_ns'])

    async def test_connection_failure_is_unknown_and_is_not_retried(self):
        a,t,c,clock,sleep=self.setup_round([ConnectionError('unit-test-private'), 'ok'])
        attempts=[]
        await attempt_loop(a,c,attempts,500,10,t.deadline_ns,clock,sleep)
        self.assertEqual((t.status,len(a.seen)),('UNKNOWN_OUTCOME',1))
        self.assertNotIn('unit-test-private',str(attempts))

    async def test_flood_wait_stops_immediately(self):
        a,t,c,clock,sleep=self.setup_round([RateLimited(30,'send','participant'),'ok'])
        attempts=[]
        await attempt_loop(a,c,attempts,500,10,t.deadline_ns,clock,sleep)
        self.assertEqual((t.status,t.flood_wait_seconds),('RATE_LIMITED',30))
        self.assertEqual(len(a.seen),1)

    async def test_peer_flood_without_duration_also_stops(self):
        a,t,c,clock,sleep=self.setup_round([errors.PeerFloodError(None),'ok'])
        await attempt_loop(a,c,[],500,10,t.deadline_ns,clock,sleep)
        self.assertEqual((t.status,len(a.seen)),('RATE_LIMITED',1))

    async def test_budget_exhaustion_has_no_fabricated_success_timestamps(self):
        a,t,c,clock,sleep=self.setup_round([errors.ChatWriteForbiddenError(None)]*3)
        attempts=[]
        await attempt_loop(a,c,attempts,500,2,t.deadline_ns,clock,sleep)
        self.assertEqual((t.status,len(a.seen)),('TIMEOUT',2))
        self.assertIsNone(t.action_ack_ns)
        self.assertIsNone(t.action_request_ns)

    async def test_unexpected_acceptance_before_control_is_not_a_valid_latency_sample(self):
        a,t,c,clock,sleep=self.setup_round(['ok'])
        t.admin_request_ns=None
        await attempt_loop(a,c,[],500,10,t.deadline_ns,clock,sleep)
        self.assertEqual(t.status,'UNEXPECTED_SUCCESS')
        self.assertEqual(len(a.seen),1)

    async def test_request_before_t0_with_ack_after_t0_keeps_negative_request_delta(self):
        a,t,c,clock,sleep=self.setup_round(['ok'])
        t.admin_request_ns=clock()+500
        await attempt_once(a,c,[],clock)
        self.assertEqual(t.status,'SUCCESS')
        self.assertLess(deltas(t.record())['reaction_ms'],0)
        self.assertGreater(deltas(t.record())['completion_ms'],0)

    async def test_event_observer_does_not_start_an_extra_send(self):
        a,t,c,clock,sleep=self.setup_round(['ok'])
        self.assertFalse(c.candidate('event',clock(),True,t.trial_id))
        self.assertEqual(t.first_event_observed_ns,clock())
        self.assertIsNone(c.send_task)
        self.assertEqual(a.seen,[])

    async def test_failed_preopening_trial_prevents_late_admin_open(self):
        a,t,c,clock,sleep=self.setup_round(['ok'])
        c.finish('RATE_LIMITED')
        async def forbidden(*args): raise AssertionError('must not open after early limit')
        a.open=forbidden
        await control_open(a,c,5000,clock)
