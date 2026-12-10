import asyncio
from datetime import datetime,timezone,timedelta
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import errors,functions,types
from local_client.scheduled import (BRASILIA,Schedule,parse_schedule,ScheduledSender,
    ProtectedClient,check_hold)
from local_client.console import verify_scheduled,delivery_mode,prepare_selection


class Clock:
    def __init__(self):
        self.wall=datetime(2026,12,9,12,tzinfo=timezone.utc)
        self.mono=0.
    def now(self): return self.wall
    def monotonic(self): return self.mono
    def ns(self): return round(self.mono*1e9)
    def advance(self,seconds):
        self.wall+=timedelta(seconds=seconds)
        self.mono+=seconds
    async def sleep(self,seconds):
        self.advance(seconds)
        await asyncio.sleep(0)


class Client:
    def __init__(self,clock,opens_at,outcomes=None):
        self.clock,self.opens_at,self.outcomes=clock,opens_at,list(outcomes) if outcomes is not None else None
        self.connected=True
        self.starts=[]
        self.requests=[]
        self.active=self.maximum=0
        self.admin=False
    def is_connected(self): return self.connected
    async def __call__(self,request):
        if isinstance(request,functions.channels.GetChannelsRequest):
            return Obj(chats=[types.Channel(id=123,title='controlled',photo=types.ChatPhotoEmpty(),
                date=self.clock.now(),megagroup=True,creator=self.admin,
                default_banned_rights=types.ChatBannedRights(until_date=None,send_plain=True))])
        if isinstance(request,functions.channels.GetParticipantRequest):
            return Obj(participant=types.ChannelParticipant(user_id=2,date=self.clock.now()))
        if isinstance(request,functions.messages.GetHistoryRequest): return Obj(messages=[Obj(id=1)])
        if not isinstance(request,functions.messages.SendMessageRequest):
            raise AssertionError('Unexpected or mutating request')
        self.starts.append(self.clock.mono)
        self.requests.append(request)
        self.active+=1
        self.maximum=max(self.maximum,self.active)
        try:
            self.clock.advance(.15)
            await asyncio.sleep(0)
            if self.outcomes is not None:
                outcome=self.outcomes.pop(0)
                if isinstance(outcome,BaseException): raise outcome
            elif self.clock.now()<self.opens_at:
                raise errors.ChatWriteForbiddenError(request)
            return Obj(id=42)
        finally:
            self.active-=1


class ScheduleParsingTests(unittest.TestCase):
    def setUp(self): self.now=datetime(2026,12,9,12,tzinfo=timezone.utc)
    def test_hour_is_today_in_brasilia(self):
        plan=parse_schedule('20:00',self.now)
        self.assertEqual(plan.opens_at,datetime(2026,12,9,23,tzinfo=timezone.utc))
        self.assertEqual((plan.opens_at-plan.starts_at).total_seconds(),10)
    def test_past_time_never_silently_rolls_to_tomorrow(self):
        with self.assertRaisesRegex(ValueError,'já passou'): parse_schedule('08:00',self.now)
        with self.assertRaises(ValueError): parse_schedule('20:99',self.now)
    def test_explicit_next_day_and_midnight_window(self):
        now=datetime(2026,12,10,2,59,tzinfo=timezone.utc)
        plan=parse_schedule('10/12/2026 00:00',now)
        self.assertEqual(plan.starts_at.astimezone(BRASILIA).day,9)
        self.assertEqual(plan.opens_at.astimezone(BRASILIA).day,10)
    def test_21_hour_schedule_starts_20_59_50_and_ends_21_02(self):
        plan=parse_schedule('21:00',self.now)
        self.assertEqual(plan.starts_at.astimezone(BRASILIA).strftime('%H:%M:%S'),'20:59:50')
        self.assertEqual(plan.ends_at.astimezone(BRASILIA).strftime('%H:%M:%S'),'21:02:00')

    def test_more_than_24_hours_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'24 horas'): parse_schedule('11/12/2026 20:00',self.now)


class SenderTests(unittest.IsolatedAsyncioTestCase):
    def setup_sender(self,offset=10,outcomes=None):
        clock=Clock()
        plan=Schedule(clock.now()+timedelta(seconds=offset))
        client=Client(clock,plan.opens_at,outcomes)
        sender=ScheduledSender(client,types.InputPeerChannel(123,1),123,2,'unit-test',plan,
            now=clock.now,monotonic=clock.monotonic,clock_ns=clock.ns,sleep=clock.sleep)
        return clock,client,sender

    async def test_refusals_until_open_then_one_confirmation_and_no_overlap(self):
        clock,client,sender=self.setup_sender()
        result=await sender.run()
        self.assertEqual((result['status'],result['attempt_count'],result['refusal_count']),('confirmed',67,66))
        self.assertEqual(client.maximum,1)
        self.assertEqual(len({id(r) for r in client.requests}),1)
        self.assertEqual(len({r.random_id for r in client.requests}),1)
        self.assertTrue(all(abs((b-a)-.15)<1e-8 for a,b in zip(client.starts,client.starts[1:])))
        self.assertEqual(result['interval_ms'],0)
        self.assertEqual(result['max_attempts'],10000)
        self.assertEqual(result['message_id'],42)

    async def test_opening_90_seconds_late_is_still_sent_once(self):
        clock,client,sender=self.setup_sender()
        client.opens_at=sender.plan.opens_at+timedelta(seconds=90)
        result=await sender.run()
        self.assertEqual(result['status'],'confirmed')
        self.assertGreater(result['attempt_count'],32)
        self.assertLess(result['attempt_count'],10000)
        self.assertEqual(client.maximum,1)
        self.assertEqual(len({r.random_id for r in client.requests}),1)
        self.assertLess(clock.now(),sender.plan.ends_at)

    async def test_never_opening_stops_by_time_without_reaching_high_budget(self):
        clock,client,sender=self.setup_sender()
        client.opens_at=sender.plan.ends_at+timedelta(seconds=10)
        end_seconds=(sender.plan.ends_at-clock.now()).total_seconds()
        result=await sender.run()
        self.assertEqual(result['status'],'expired')
        self.assertGreater(result['attempt_count'],32)
        self.assertLess(result['attempt_count'],10000)
        self.assertTrue(all(start<end_seconds for start in client.starts))
        self.assertEqual(result['refusal_count'],result['attempt_count'])
        self.assertIsNone(result['action_ack_ns'])
        self.assertIsNone(result['message_id'])

    async def test_no_sends_before_window(self):
        clock,client,sender=self.setup_sender(offset=60)
        await sender.run()
        self.assertGreaterEqual(client.starts[0],50)

    async def test_timeout_or_network_failure_never_leads_to_another_attempt(self):
        for error in (TimeoutError(),ConnectionError('unit-test-private')):
            clock,client,sender=self.setup_sender(outcomes=[error,'ok'])
            result=await sender.run()
            self.assertEqual((result['status'],len(client.requests)),('uncertain',1))
            self.assertNotIn('unit-test-private',str(result))

    async def test_flood_wait_and_peer_flood_stop(self):
        for error in (errors.FloodWaitError(None,capture=30),errors.SlowModeWaitError(None,capture=30),
                      errors.FloodPremiumWaitError(None,capture=30),errors.FloodTestPhoneWaitError(None,capture=30),
                      errors.PeerFloodError(None)):
            clock,client,sender=self.setup_sender(outcomes=[error,'ok'])
            result=await sender.run()
            self.assertEqual((result['status'],len(client.requests)),('rate_limited',1))

    async def test_attempt_budget_stops_explicit_refusals_without_an_extra_send(self):
        with patch('cloud.scheduled_engine.MAX_ATTEMPTS',2):
            clock,client,sender=self.setup_sender()
            result=await sender.run()
        self.assertEqual((result['status'],len(client.requests)),('attempt_limit',2))
        self.assertIsNone(result['action_ack_ns'])

    async def test_expired_or_cancelled_schedule_sends_nothing(self):
        clock,client,sender=self.setup_sender(offset=30)
        clock.advance((sender.plan.ends_at-clock.now()).total_seconds()+1)
        self.assertEqual((await sender.run())['status'],'expired')
        self.assertEqual(client.requests,[])
        clock,client,sender=self.setup_sender(offset=30)
        sender.cancel()
        self.assertEqual((await sender.run())['status'],'cancelled')
        self.assertEqual(client.requests,[])

    async def test_disconnection_and_clock_change_cancel_before_send(self):
        clock,client,sender=self.setup_sender(offset=30)
        client.connected=False
        self.assertEqual((await sender.run())['status'],'disconnected')
        clock,client,sender=self.setup_sender(offset=30)
        clock.wall+=timedelta(seconds=5)
        self.assertEqual((await sender.run())['status'],'clock_changed')
        self.assertEqual(client.requests,[])

    async def test_suspension_during_wait_does_not_resume_blindly(self):
        clock,client,sender=self.setup_sender(offset=30)
        async def oversleep(seconds):
            clock.advance(4)
            await asyncio.sleep(0)
        sender.sleep=oversleep
        self.assertEqual((await sender.run())['status'],'suspended')
        self.assertEqual(client.requests,[])

    async def test_promoted_administrator_is_rejected_before_send(self):
        clock,client,sender=self.setup_sender()
        client.admin=True
        self.assertEqual((await sender.run())['status'],'failed_preflight')
        self.assertEqual(client.requests,[])

    async def test_account_hold_survives_restart_and_applies_to_both_modes(self):
        clock=Clock()
        async def flood(request): raise errors.FloodWaitError(request,capture=30)
        with tempfile.TemporaryDirectory() as home:
            protected=ProtectedClient(flood,home,2)
            with self.assertRaises(errors.FloodWaitError): await protected(object())
            with self.assertRaisesRegex(ValueError,'pausa'): check_hold(home,2)


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    def message(self,mid,user):
        return types.Message(id=mid,peer_id=types.PeerChannel(123),from_id=types.PeerUser(user),
            date=datetime.now(timezone.utc),message='unit-test')
    async def test_duplicate_check_matches_account_and_text(self):
        for users,expected in (([2,3],'one_message_verified'),([2,2],'duplicates_detected')):
            messages=[self.message(index+2,user) for index,user in enumerate(users)]
            class Reader:
                async def iter_messages(self,*args,**kwargs):
                    for message in messages: yield message
            result=dict(status='confirmed')
            with tempfile.TemporaryDirectory() as home:
                await verify_scheduled(Reader(),Obj(),Obj(id=2),'unit-test',1,home,result)
            self.assertEqual(result['duplicate_check'],expected)
    async def test_schedule_prompt_retries_invalid_time(self):
        plan=Schedule(datetime.now(timezone.utc)+timedelta(minutes=20))
        with (patch('local_client.console.ask',side_effect=['2','bad','20:00']),
              patch('local_client.console.parse_schedule',side_effect=[ValueError('invalid'),plan]),
              patch('sys.stdout',new=io.StringIO())):
            mode,actual=await delivery_mode()
        self.assertEqual((mode,actual),('scheduled',plan))

    async def test_menu_dispatches_exactly_one_sender_for_each_mode(self):
        for mode in ('reactive','scheduled'):
            plan=Schedule(datetime.now(timezone.utc)+timedelta(minutes=20)) if mode=='scheduled' else None
            with (patch('local_client.console.acknowledge_interrupted'),
                  patch('local_client.console.check_hold'),
                  patch('local_client.console.choose_group',return_value=Obj(title='test-only',id=123)),
                  patch('local_client.console.ask',side_effect=['unit-test message','']),
                  patch('local_client.console.delivery_mode',return_value=(mode,plan)),
                  patch('local_client.console.prepare_scheduled',return_value={'status':'confirmed'}) as scheduled,
                  patch('local_client.console.prepare_and_wait',return_value={'status':'confirmed'}) as reactive,
                  patch('sys.stdout',new=io.StringIO())):
                result=await prepare_selection(object(),Obj(id=2),'unused',43200)
            self.assertEqual(result,0)
            self.assertEqual(scheduled.await_count,1 if mode=='scheduled' else 0)
            self.assertEqual(reactive.await_count,1 if mode=='reactive' else 0)
