from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from diagnostics.direct_send import check_holds, persist_holds, experiment


class FloodHoldTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,9,tzinfo=timezone.utc)
        self.cfg=dict(controller='control-test',participant='participant-test',flood_margin_seconds=2)

    def test_wait_survives_new_process_and_includes_margin(self):
        adapter=Obj(floods=[dict(session='participant',seconds=30,operation='SendMessageRequest')])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'holds.json'
            persist_holds(adapter,self.cfg,[],path=path,now=self.now)
            with self.assertRaises(ValueError): check_holds(self.cfg,path,self.now+timedelta(seconds=31))
            check_holds(self.cfg,path,self.now+timedelta(seconds=33))
            saved=json.loads(path.read_text())
        self.assertEqual(set(saved),{'participant-test'})

    def test_new_shorter_limit_never_shortens_existing_hold(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'holds.json'
            path.write_text(json.dumps({'participant-test':dict(until_utc=(self.now+timedelta(seconds=100)).isoformat())}))
            adapter=Obj(floods=[dict(session='participant',seconds=10,operation='SendMessageRequest')])
            persist_holds(adapter,self.cfg,[],path=path,now=self.now)
            with self.assertRaises(ValueError): check_holds(self.cfg,path,self.now+timedelta(seconds=50))

    def test_peer_flood_without_duration_requires_manual_review(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'holds.json'
            trial=Obj(error_type='PeerFloodError')
            persist_holds(Obj(floods=[]),self.cfg,[(trial,[],[])],path=path,now=self.now)
            with self.assertRaisesRegex(ValueError,'sem prazo'):
                check_holds(self.cfg,path,self.now+timedelta(days=1))

    def test_peer_flood_during_calibration_also_blocks_later_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'holds.json'
            persist_holds(Obj(floods=[]),self.cfg,[],path=path,now=self.now,
                calibration=[dict(error_type='PeerFloodError',outcome='rate_limited')])
            with self.assertRaisesRegex(ValueError,'sem prazo'):
                check_holds(self.cfg,path,self.now+timedelta(days=1))


class BeforeConnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_hold_prevents_constructing_any_telegram_client(self):
        with (patch('diagnostics.direct_send.config_read',return_value={}),
              patch('diagnostics.direct_send.check_holds',side_effect=ValueError('wait')),
              patch('diagnostics.direct_send.TelegramAdapter') as factory):
            with self.assertRaisesRegex(ValueError,'wait'):
                await experiment(Obj(config='unused'))
        factory.assert_not_called()
