import asyncio
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from telethon import types, errors
from diagnostics.benchmark import TelegramAdapter, DEFAULTS
from diagnostics.benchmark_engine import Trial, Coordinator


class LiveUpdateRegressionTests(unittest.IsolatedAsyncioTestCase):
    def adapter(self):
        with patch('diagnostics.benchmark.client_for',return_value=None):
            adapter=TelegramAdapter(dict(DEFAULTS),'unused')
        adapter.peers['participant']=types.InputChannel(123,1)
        adapter.channel=types.Channel(id=123,title='controlled',photo=types.ChatPhotoEmpty(),
            date=datetime.now(timezone.utc),megagroup=True)
        return adapter

    def update(self,blocked):
        return types.UpdateChatDefaultBannedRights(types.PeerChannel(123),
            types.ChatBannedRights(until_date=None,send_plain=blocked),version=0)

    async def test_zero_version_open_close_barrier_then_single_claim(self):
        adapter=self.adapter()
        await adapter.handle(self.update(False))
        self.assertTrue(adapter.opened_event.is_set())
        await adapter.handle(self.update(True))
        self.assertTrue(adapter.closed_event.is_set())
        trial=Trial('run',0,'hybrid',status='ARMED',admin_request_ns=1,deadline_ns=10**20)
        coord=Coordinator(trial,adapter)
        adapter.arm(coord)
        await adapter.handle(self.update(False))
        first=coord.send_task
        await adapter.handle(self.update(False))
        self.assertIs(coord.send_task,first)
        self.assertEqual(trial.status,'CLAIMED')
        self.assertEqual(trial.detection_source,'event')
        self.assertEqual(trial.duplicate_candidate_count,1)
        self.assertIn('zero_version_barrier',adapter.update_version_modes)
        first.cancel()
        await asyncio.gather(first,return_exceptions=True)

    async def test_zero_version_without_observed_closed_barrier_cannot_claim(self):
        adapter=self.adapter()
        trial=Trial('run',0,'reactive',status='ARMED',admin_request_ns=1,deadline_ns=10**20)
        coord=Coordinator(trial,adapter)
        adapter.arm(coord)
        await adapter.handle(self.update(False))
        self.assertIsNone(coord.send_task)
        self.assertEqual(trial.stop_reason,'ambiguous_update_generation')

    async def test_chat_not_modified_is_noop_not_fabricated_successful_rpc(self):
        adapter=self.adapter()
        adapter.peers['admin']=types.InputChannel(123,1)
        async def rpc(*args,**kwargs):
            raise errors.ChatNotModifiedError(None)
        adapter.rpc=rpc
        self.assertFalse(await adapter.edit(types.ChatBannedRights(until_date=None),'cleanup'))
