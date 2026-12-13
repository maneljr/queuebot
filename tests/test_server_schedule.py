import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch, AsyncMock

from cryptography.fernet import Fernet
from fastapi import HTTPException
from telethon import errors, functions, types

from cloud.api import CommandIn, validate_command
from cloud.database import Database
from cloud.send_schedule import schedule_plan
from cloud.scheduled_engine import ScheduledSender, Schedule
from cloud.scheduled_runner import ScheduledRoundRunner
from cloud.worker import Account
from tests.test_scheduled_sender import Clock, Client


class ScheduleContractTests(unittest.TestCase):
    def test_form_is_brasilia_even_with_another_server_timezone(self):
        now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
        self.assertEqual(schedule_plan('scheduled', '2026-12-09T20:00', now=now),
                         datetime(2026, 12, 9, 23, tzinfo=timezone.utc))
        self.assertEqual(schedule_plan('scheduled', '2026-12-09T23:00:00+00:00', now=now),
                         datetime(2026, 12, 9, 23, tzinfo=timezone.utc))

    def test_invalid_mode_past_and_missing_time_rejected(self):
        for mode, target in [('invalid', None), ('event', '2026-12-09T20:00'),
                             ('scheduled', None), ('scheduled', '2000-01-01T20:00'),
                             ('scheduled', '2099-01-01T20:00'), ('scheduled', 'invalid')]:
            with self.subTest(mode=mode, target=target), self.assertRaises(ValueError):
                schedule_plan(mode, target)

    def test_api_preserves_old_event_requests_and_validates_scheduled_requests(self):
        data = dict(group_id=-100123, message='Test only')
        old = validate_command(CommandIn(kind='arm', data=data))
        self.assertEqual(old['mode'], 'event')
        self.assertIsNone(old['scheduled_for'])
        target = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        result = validate_command(CommandIn(kind='arm', data=dict(data, mode='scheduled', scheduled_for=target)))
        self.assertEqual(result['scheduled_for'], target)
        for extra in [dict(mode='scheduled'), dict(mode='other'), dict(send='false'), dict(mode='event', scheduled_for=target)]:
            with self.subTest(extra=extra), self.assertRaises(HTTPException):
                validate_command(CommandIn(kind='arm', data=dict(data, **extra)))


class ServerScheduledTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.url = 'sqlite:///' + (Path(self.folder.name)/'test.sqlite3').as_posix()
        self.key = Fernet.generate_key().decode()
        self.db = Database(self.url, self.key)
        self.db.initialize()
        token = self.db.start_login('qr', {})
        job = self.db.claim_login()
        self.db.complete_login(job['id'], 2, 'Test only', None, 'test-session')
        self.user_id = self.db.authenticate(self.db.take_login_access(token))['id']
        self.clock = Clock()
        self.plan = Schedule(self.clock.now() + timedelta(seconds=20))

    async def asyncTearDown(self):
        self.db.engine.dispose()
        self.folder.cleanup()

    def runner(self, *, send=True, outcomes=None, client=None):
        round_id = self.db.reserve_round(self.user_id, -100123, 'Controlled test', 'Test only',
                                        send, 60, scheduled_for=self.plan.opens_at.timestamp())
        self.client = client or Client(self.clock, self.plan.opens_at, outcomes)
        runner = ScheduledRoundRunner(self.client, self.db, round_id, types.InputPeerChannel(123, 1),
            123, 2, 'Test only', send, 60, scheduled_for=self.plan.opens_at, protect=True)
        runner.sender = ScheduledSender(runner.client, runner.peer, 123, 2, 'Test only', self.plan,
            now=self.clock.now, monotonic=self.clock.monotonic, clock_ns=self.clock.ns, sleep=self.clock.sleep)
        return runner

    async def finish(self, runner):
        await runner.start()
        await runner.task
        self.assertTrue(runner.saved)
        return self.db.history(self.user_id)[0]

    async def test_sequential_refusals_single_request_and_one_credit_after_acceptance(self):
        runner = self.runner()
        # No DB operation may occur between send attempts, including before acceptance.
        original = self.db.update_round
        calls = []
        def record(*args, **kwargs):
            calls.append((len(self.client.requests), kwargs['status']))
            return original(*args, **kwargs)
        with patch.object(self.db, 'update_round', side_effect=record):
            row = await self.finish(runner)
        self.assertEqual(row['status'], 'confirmed')
        self.assertGreater(row['attempt_count'], 5)
        self.assertEqual(row['refusal_count'], row['attempt_count'] - 1)
        self.assertEqual(self.client.maximum, 1)
        self.assertEqual(len({r.random_id for r in self.client.requests}), 1)
        self.assertEqual(calls[0], (0, 'waiting_schedule'))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 14)
        self.assertEqual(self.db.customer(self.user_id)['credits_reserved'], 0)
        await runner.stop()
        self.assertEqual(self.db.history(self.user_id)[0]['status'], 'confirmed')

    async def test_admin_trace_saved_only_after_credit_settlement(self):
        from cloud.admin import AdminService
        runner = self.runner(outcomes=[errors.ChatWriteForbiddenError(None), Obj(id=42)])
        original = self.db.save_attempt_metrics
        checkpoints = []
        def record(key, result):
            checkpoints.append((len(self.client.requests), self.db.history(self.user_id)[0]['status'],
                                self.db.customer(self.user_id)['credits_reserved']))
            original(key, result)
            original(key, result)
        with patch.object(self.db, 'save_attempt_metrics', side_effect=record):
            row = await self.finish(runner)
        self.assertEqual(checkpoints, [(2, 'confirmed', 0)])
        self.assertNotIn('telemetry', row)
        trace = AdminService(self.db).round_detail(runner.id)['telemetry']
        self.assertEqual(trace['first_offset_ms'], -10000)
        self.assertEqual(trace['accepted_offset_ms'], -9850)
        self.assertEqual(trace['window_delay_ms'], 0)
        self.assertEqual(trace['gap']['median_ms'], 0)
        self.assertEqual(trace['refusal']['last_ms'], 150)
        self.assertIsNone(trace['attempts'][0]['gap_ms'])
        self.assertEqual(trace['attempts'][1]['outcome'], 'accepted')
        self.assertNotIn('Test only', str(trace))

    async def test_telemetry_failure_does_not_reopen_or_charge_again(self):
        runner = self.runner(outcomes=[Obj(id=42)])
        with patch.object(self.db, 'save_attempt_metrics', side_effect=OSError), self.assertLogs('cloud.scheduled_runner'):
            row = await self.finish(runner)
        await runner.save_terminal()
        self.assertEqual(row['status'], 'confirmed')
        self.assertEqual(len(self.client.requests), 1)
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 14)

    async def test_unknown_result_never_retried_and_credit_kept_for_review(self):
        runner = self.runner(outcomes=[ConnectionResetError()])
        row = await self.finish(runner)
        self.assertEqual((row['status'], row['attempt_count']), ('uncertain', 1))
        from cloud.admin import AdminService
        trace = AdminService(self.db).round_detail(runner.id)['telemetry']
        self.assertIsNone(trace['accepted_offset_ms'])
        self.assertIsNone(trace['gap'])
        self.assertIsNone(trace['refusal'])
        self.assertEqual(trace['attempts'][0]['outcome'], 'unknown')
        self.assertEqual(self.db.customer(self.user_id)['credits_reserved'], 1)
        self.assertEqual(len(self.client.requests), 1)

    async def test_late_opening_within_two_minutes_is_accepted(self):
        client = Client(self.clock, self.plan.opens_at + timedelta(seconds=90))
        row = await self.finish(self.runner(client=client))
        self.assertEqual(row['status'], 'confirmed')
        self.assertGreater(row['attempt_count'], 500)

    async def test_never_opens_stops_at_deadline_and_refunds(self):
        client = Client(self.clock, self.plan.ends_at + timedelta(hours=1))
        row = await self.finish(self.runner(client=client))
        self.assertEqual(row['status'], 'expired')
        self.assertTrue(all(start < 140 for start in client.starts))
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 15)

    async def test_simulation_sends_nothing_and_costs_nothing(self):
        row = await self.finish(self.runner(send=False))
        self.assertEqual(row['status'], 'simulated')
        self.assertEqual(row['attempt_count'], 0)
        self.assertEqual(self.client.requests, [])
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 15)

    async def test_cancel_waiting_and_recover_never_rearms(self):
        runner = self.runner()
        runner.sender.cancel()
        row = await self.finish(runner)
        self.assertEqual(row['status'], 'cancelled')
        self.assertEqual(row['attempt_count'], 0)
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 15)
        again = self.runner()
        self.db.update_round(again.id, status='waiting_schedule')
        self.db.recover()
        self.assertEqual(self.db.history(self.user_id)[0]['status'], 'interrupted')
        self.assertEqual(self.db.customer(self.user_id)['credits_reserved'], 1)
        self.assertEqual(self.client.requests, [])

    async def test_cancel_inflight_keeps_accepted_result_and_never_duplicates(self):
        started, release = asyncio.Event(), asyncio.Event()
        client = Client(self.clock, self.plan.opens_at)
        original = client.__class__.__call__
        async def blocked_call(instance, request):
            if isinstance(request, functions.messages.SendMessageRequest):
                started.set()
                await release.wait()
                instance.outcomes = [Obj(id=42)]
            return await original(instance, request)
        with patch.object(Client, '__call__', blocked_call):
            runner = self.runner(client=client)
            await runner.start()
            await started.wait()
            stopping = asyncio.create_task(runner.stop())
            await asyncio.sleep(0)
            self.assertFalse(stopping.done())
            release.set()
            await stopping
        self.assertEqual(self.db.history(self.user_id)[0]['status'], 'confirmed')
        self.assertEqual(len(client.requests), 1)

    async def test_rate_limits_persist_and_block_other_modes_after_reconnect(self):
        row = await self.finish(self.runner(outcomes=[errors.FloodWaitError(None, capture=30)]))
        self.assertEqual((row['status'], row['attempt_count']), ('rate_limited', 1))
        fresh = Database(self.url, self.key)
        try:
            with self.assertRaises(ValueError): fresh.check_telegram_hold(2)
            account = Account(self.user_id, fresh, Obj(api_id=1, api_hash='test-only'))
            account.client, account.me = self.client, Obj(id=2)
            account.require_authorized = AsyncMock()
            with self.assertRaisesRegex(ValueError, 'pausa'):
                await account.execute('arm', dict(group_id=-100123, message='test', send=True, seconds=60))
        finally:
            fresh.engine.dispose()
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 15)

    async def test_peer_flood_indefinite_hold_is_not_shortened_by_later_wait(self):
        row = await self.finish(self.runner(outcomes=[errors.PeerFloodError(None)]))
        self.assertEqual(row['status'], 'rate_limited')
        self.db.save_telegram_hold(2, 'FloodWaitError', 1)
        with patch('cloud.database.time.time', return_value=9999999999):
            with self.assertRaises(ValueError): self.db.check_telegram_hold(2)

    async def test_failed_result_storage_is_retryable_without_resending(self):
        runner = self.runner(outcomes=[Obj(id=42)])
        with patch.object(self.db, 'save_schedule_result', side_effect=OSError):
            await runner.start()
            await runner.task
            self.assertFalse(runner.saved)
        await runner.save_terminal()
        self.assertTrue(runner.saved)
        self.assertEqual(len(self.client.requests), 1)
        self.assertEqual(self.db.customer(self.user_id)['credits_available'], 14)
