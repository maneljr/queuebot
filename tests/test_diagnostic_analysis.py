import asyncio
from copy import deepcopy
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from diagnostics.analyze import analyze, distribution
from diagnostics.send_trace import SendTrace


def report(location='local',send=True,version=2,started=1):
    return dict(version=version,location=location,send=send,result='complete',started_at=started,
        runtime={'python':'3.12.0','telethon':'1.45.0'},participants=[
            dict(participant='A',status='confirmed' if send else 'simulated',
                open_request_to_dispatch_ms=100,event_to_send_ms=.05,send_to_ack_ms=500),
            dict(participant='B',status='confirmed' if send else 'simulated',
                open_request_to_dispatch_ms=120,event_to_send_ms=.06,send_to_ack_ms=600)])


class DiagnosticAnalysisTests(unittest.TestCase):
    def test_distribution_excludes_missing_invalid_negative_and_boolean_values(self):
        result=distribution([0,10,20,None,float('nan'),float('inf'),-1,True,'300'])
        self.assertEqual(result['n'],3)
        self.assertEqual(result['p50'],10)
        self.assertEqual(result['p95'],19)
        self.assertEqual(result['maximum'],20)

    def test_environments_modes_and_measurement_versions_are_separate(self):
        result=analyze([report(),report('server'),report(send=False),report(version=1)])
        self.assertEqual(len(result['cohorts']),4)
        self.assertTrue(all(c['complete_reports']==1 for c in result['cohorts']))

    def test_duplicates_do_not_inflate_sample_and_spread_uses_same_run_only(self):
        source=report()
        other=report(started=2)
        other['participants'][0]['open_request_to_dispatch_ms']=1000
        other['participants'][1]['open_request_to_dispatch_ms']=1030
        result=analyze([source,deepcopy(source),other])
        c=result['cohorts'][0]
        self.assertEqual(result['duplicates_ignored'],1)
        self.assertEqual(c['metrics']['send_to_ack_ms']['n'],4)
        self.assertEqual(c['within_run_arrival_spread_ms']['p50'],25)

    def test_failed_experiments_and_uncertain_sends_are_counted_without_becoming_success_samples(self):
        failed=report(started=2)
        failed['result']='error'
        source=report()
        source['participants'][1]['status']='uncertain'
        result=analyze([source,failed])
        c=result['cohorts'][0]
        self.assertEqual(c['reports'],2)
        self.assertEqual(c['complete_reports'],1)
        self.assertEqual(c['outcomes']['uncertain'],1)
        self.assertEqual(c['metrics']['send_to_ack_ms']['n'],1)
        self.assertEqual(c['metrics']['dispatch_to_enqueue_ms']['n'],0)

    def test_invalid_reports_are_rejected_instead_of_coerced_into_real_measurements(self):
        bad=report();bad['send']='false'
        result=analyze([None,[],bad,{'version':999}])
        self.assertEqual(result['invalid_reports'],4)
        self.assertEqual(result['cohorts'],[])


class SenderTraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_instrumentation_preserves_future_and_forwards_unrelated_requests(self):
        loop=asyncio.get_running_loop()
        future=loop.create_future()
        calls=[]
        def original(request,ordered=False):
            calls.append((request,ordered))
            return future
        sender=Obj(send=original)
        target,other=object(),object()
        trace=SendTrace(Obj(_sender=sender),target)
        with patch('diagnostics.send_trace.telethon.__version__','1.45.0'):
            self.assertTrue(trace.install())
        self.assertIs(sender.send(other,ordered=True),future)
        self.assertEqual(trace.calls,0)
        self.assertIs(sender.send(target,ordered=True),future)
        future.set_result('ok')
        await asyncio.sleep(0)
        metrics=trace.metrics(trace.enter_ns-1_000_000)
        self.assertEqual(metrics['enqueue_calls'],1)
        self.assertEqual(metrics['dispatch_to_enqueue_ms'],1)
        self.assertGreaterEqual(metrics['serialization_and_enqueue_ms'],0)
        self.assertGreaterEqual(metrics['enqueue_to_response_ms'],0)
        self.assertIsNone(metrics['sender_response_error'])
        self.assertEqual(calls,[(other,True),(target,True)])
        trace.restore()
        self.assertIs(sender.send,original)

    async def test_failed_request_is_not_retried_or_changed_into_success(self):
        future=asyncio.get_running_loop().create_future()
        calls=[]
        def original(request):calls.append(request);return future
        sender=Obj(send=original)
        target=object()
        trace=SendTrace(Obj(_sender=sender),target)
        with patch('diagnostics.send_trace.telethon.__version__','1.45.0'):trace.install()
        received=sender.send(target)
        future.set_exception(ConnectionResetError('not exported'))
        with self.assertRaises(ConnectionResetError):await received
        await asyncio.sleep(0)
        self.assertEqual(trace.metrics(None)['sender_response_error'],'ConnectionResetError')
        self.assertEqual(calls,[target])
        trace.restore()

    async def test_unknown_telethon_version_leaves_sender_untouched(self):
        sender=Obj(send=lambda request:None)
        original=sender.send
        trace=SendTrace(Obj(_sender=sender),object())
        with patch('diagnostics.send_trace.telethon.__version__','99.0'):
            self.assertFalse(trace.install())
        self.assertIs(sender.send,original)
        self.assertFalse(trace.metrics(None)['enqueue_trace_available'])
