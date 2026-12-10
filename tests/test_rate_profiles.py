from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import errors
from diagnostics.benchmark import TelegramAdapter,DEFAULTS
from diagnostics.benchmark_engine import RateLimited
from diagnostics.direct_send import attempt_loop
from tests import test_direct_send as helpers


class RateProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_extra_pause_still_serializes_and_stops_at_budget(self):
        helper=helpers.DirectSendTests()
        adapter,trial,observer,clock,sleep=helper.setup_round([errors.ChatWriteForbiddenError(None)]*5)
        attempts=[]
        await attempt_loop(adapter,observer,attempts,0,3,trial.deadline_ns,clock,sleep)
        self.assertEqual((len(adapter.seen),adapter.max_active),(3,1))
        self.assertEqual(trial.status,'TIMEOUT')
        self.assertIsNone(trial.action_ack_ns)

    async def test_all_wait_variants_stop_rpc_and_prevent_another_call(self):
        for error_type in (errors.FloodWaitError,errors.SlowModeWaitError,
                           errors.FloodPremiumWaitError,errors.FloodTestPhoneWaitError):
            with self.subTest(error_type=error_type.__name__):
                with patch('diagnostics.benchmark.client_for',return_value=None):
                    adapter=TelegramAdapter(dict(DEFAULTS),'unused')
                calls=[]
                async def blocked(request):
                    calls.append(request)
                    raise error_type(request,capture=30)
                adapter.clients['participant']=blocked
                for _ in range(2):
                    with self.assertRaises(RateLimited):
                        await adapter.rpc('participant','action',Obj())
                self.assertEqual(len(calls),1)
                self.assertEqual(adapter.floods[0]['seconds'],30)
                self.assertEqual(adapter.floods[0]['error_type'],error_type.__name__)
