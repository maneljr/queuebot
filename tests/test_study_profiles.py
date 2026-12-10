import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from diagnostics.benchmark import config_read
from diagnostics.benchmark_engine import Coordinator, Trial, deltas
from tests import test_benchmark as helpers


class StudyProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_already_open_send_has_no_fabricated_opening_timestamps(self):
        adapter=helpers.FakeAdapter()
        trial=Trial('run',0,'already_open',deadline_ns=time.perf_counter_ns()+1_000_000_000)
        coordinator=Coordinator(trial,adapter)
        await coordinator.send()
        self.assertEqual((trial.status,adapter.sent),('SUCCESS',1))
        self.assertIsNone(trial.admin_request_ns)
        self.assertIsNone(trial.participant_observed_ns)
        self.assertIsNone(deltas(trial.record())['reaction_ms'])
        self.assertIsNone(deltas(trial.record())['completion_ms'])
        self.assertGreater(deltas(trial.record())['action_rpc_ms'],0)

    async def test_explicit_single_strategy_accepts_long_idle_but_not_duplicate_modes(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'benchmark.local.json'
            data=dict(group_id=-1000000000001,strategies=['reactive'],delay_min_ms=60000,delay_max_ms=60000)
            path.write_text(json.dumps(data))
            with patch('diagnostics.benchmark.session_path',return_value=Path(folder)/'dedicated.session'):
                cfg=config_read(path)
            self.assertEqual(cfg['strategies'],['reactive'])
            self.assertEqual(cfg['delay_max_ms'],60000)
            data['strategies']=['reactive','reactive']
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError): config_read(path)
