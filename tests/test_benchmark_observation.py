import asyncio
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from telethon.network.connection import ConnectionTcpAbridged
from diagnostics.benchmark_engine import Trial, Coordinator, Limits
from diagnostics.queue_probe import client_for
from tests import test_benchmark as helpers


class ObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_losing_poll_is_observed_after_event_wins_with_only_one_action(self):
        adapter=helpers.FakeAdapter()
        original_read=adapter.read_condition
        async def read_after_first():
            stamp, _=await original_read()
            return stamp,adapter.reads>1
        adapter.read_condition=read_after_first
        trial=Trial('run',0,'hybrid')
        coordinator=Coordinator(trial,adapter,Limits(interval_ms=100,deadline_ms=300,
            api_timeout_ms=100,observation_grace_ms=250))
        await coordinator.run(1)
        self.assertEqual(trial.status,'SUCCESS')
        self.assertEqual(adapter.sent,1)
        self.assertEqual(trial.detection_source,'event')
        self.assertIsNotNone(trial.first_event_observed_ns)
        self.assertIsNotNone(trial.first_poll_observed_ns)
        self.assertGreater(trial.first_poll_observed_ns,trial.action_request_ns)
        self.assertLessEqual(adapter.reads,trial.poll_count)
        self.assertTrue(coordinator.poll_task.done())

    async def test_active_records_earlier_event_without_using_it_to_send(self):
        adapter=helpers.FakeAdapter(source='none')
        original_read=adapter.read_condition
        async def read_after_first():
            stamp, _=await original_read()
            return stamp,adapter.reads>1
        adapter.read_condition=read_after_first
        original=adapter.open
        async def open_with_event(trial,clock,deadline):
            await original(trial,clock,deadline)
            adapter.coord.candidate('event',clock(),True,trial.trial_id)
        adapter.open=open_with_event
        trial=Trial('run',0,'active_limited')
        coordinator=Coordinator(trial,adapter,Limits(interval_ms=100,deadline_ms=300,api_timeout_ms=100))
        await coordinator.run(1)
        self.assertEqual(trial.status,'SUCCESS')
        self.assertEqual(trial.detection_source,'poll')
        self.assertLess(trial.first_event_observed_ns,trial.first_poll_observed_ns)
        self.assertEqual(adapter.sent,1)

    async def test_missing_loser_keeps_null_and_finishes_with_bounded_wait(self):
        adapter=helpers.FakeAdapter(eligible=False)
        trial=Trial('run',0,'hybrid')
        coordinator=Coordinator(trial,adapter,Limits(interval_ms=100,deadline_ms=300,
            api_timeout_ms=100,max_polls=1,observation_grace_ms=100))
        await asyncio.wait_for(coordinator.run(1),.5)
        self.assertIsNone(trial.first_poll_observed_ns)
        self.assertEqual((trial.status,adapter.sent),('SUCCESS',1))

    async def test_transport_setting_is_explicit_and_does_not_enable_send_retries(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch('diagnostics.queue_probe.session_path',return_value=Path(folder)/'test.session'), \
             patch('diagnostics.queue_probe.credentials',return_value=(1,'test-only-api-hash')), \
             patch('diagnostics.queue_probe.TelegramClient') as constructor:
            (Path(folder)/'test.session').touch()
            client_for('dedicated','unused',transport='abridged')
        self.assertIs(constructor.call_args.kwargs['connection'],ConnectionTcpAbridged)
        self.assertEqual(constructor.call_args.kwargs['request_retries'],0)
