from collections import Counter
import json
import tempfile
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import types
from diagnostics.latency_probe import probe
from diagnostics.benchmark import DEFAULTS
from diagnostics.benchmark_engine import RateLimited


class ReadOnlyProbeTests(unittest.IsolatedAsyncioTestCase):
    def adapter(self, error=None):
        class Adapter:
            instance=None
            def __init__(self,*args):
                Adapter.instance=self
                self.peers={'participant':types.InputChannel(123,1)}
                self.calls=Counter()
                self.floods=[]
                self.closed=False
            async def preflight(self): pass
            async def rpc(self,session,category,request):
                self.calls[f'{session}.{category}']+=1
                if error: raise error
                return Obj(),time.perf_counter_ns()
            async def disconnect(self): self.closed=True
        return Adapter

    async def test_reads_only_four_operations_and_exports_no_credentials(self):
        fake=self.adapter()
        with tempfile.TemporaryDirectory() as folder,patch('diagnostics.latency_probe.TelegramAdapter',fake):
            code,path=await probe(DEFAULTS,'test-only-secret-path',folder,samples=1)
            text=(path/'rpc-probe.json').read_text()
            result=json.loads(text)
        self.assertEqual(code,0)
        self.assertEqual(len(result['observations']),4)
        self.assertEqual((result['group_changes'],result['messages_sent']),(0,0))
        self.assertNotIn('test-only-secret-path',text)
        self.assertTrue(fake.instance.closed)

    async def test_rate_limit_stops_without_retries_and_still_disconnects(self):
        fake=self.adapter(RateLimited(45,'PingRequest','participant'))
        with tempfile.TemporaryDirectory() as folder,patch('diagnostics.latency_probe.TelegramAdapter',fake):
            code,path=await probe(DEFAULTS,'unused',folder,samples=5)
            result=json.loads((path/'rpc-probe.json').read_text())
        self.assertEqual((code,result['required_wait_seconds']),(1,45))
        self.assertEqual(sum(fake.instance.calls.values()),1)
        self.assertTrue(fake.instance.closed)
