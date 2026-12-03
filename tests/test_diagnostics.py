import asyncio
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import functions, types
from diagnostics.queue_probe import experiment, ranks, private_path, ROOT, row_result


def message(mid):
    return types.Message(id=mid, peer_id=types.PeerChannel(123),
        date=datetime.now(timezone.utc), message='not exported')


class AnalysisTests(unittest.TestCase):
    def test_rank_uses_message_order_not_ack_order_and_ignores_service_messages(self):
        service=types.MessageService(id=12, peer_id=types.PeerChannel(123),
            date=datetime.now(timezone.utc),action=types.MessageActionChatEditTitle('test'))
        result,count=ranks([message(14),message(10),service,message(11),message(13),message(13)],10,
            {'fast_ack':14,'slow_ack':11,'missing':99})
        self.assertEqual(result, {'fast_ack':3,'slow_ack':1,'missing':None})
        self.assertEqual(count,3)

    def test_results_and_sessions_cannot_be_written_into_repository(self):
        with self.assertRaises(ValueError): private_path(ROOT/'public'/'probe.json')
        with self.assertRaises(ValueError): private_path(ROOT)

    def test_event_can_arrive_before_control_rpc_ack_without_negative_latency_claim(self):
        runner=Obj(open_dispatch_ns=1_200_000,status='confirmed',terminal={'message_id':4})
        row=row_result('A',2,runner,1_000_000,1_500_000,1)
        self.assertEqual(row['open_request_to_dispatch_ms'],.2)
        self.assertEqual(row['dispatch_minus_open_ack_ms'],-.3)


class ControlledExperimentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.args=Obj(controller='admin',participant=['A','B'],group=-1000000000123,
            open_controlled_group=True,config='unused',output=self.folder.name,
            send=True,timeout=5,settle=1,location='unit-test')
        self.messages=[message(10)]
        self.open_count=0
        self.send_count=0
        self.clients=[]
        outer=self
        class Client:
            def __init__(self,label):
                self.label=label
                self.is_admin=label=='admin'
                self.session=Obj(dc_id=2)
                self.handler=None
                self.connected=False
                self.tasks=[]
            async def connect(self): self.connected=True
            async def disconnect(self): self.connected=False
            def is_connected(self): return self.connected
            async def is_user_authorized(self): return True
            async def get_me(self): return Obj(id={'admin':1,'A':2,'B':3}[self.label],bot=False)
            async def get_entity(self,peer):
                return types.Channel(id=123,title='Controlled',photo=types.ChatPhotoEmpty(),
                    date=datetime.now(timezone.utc),megagroup=True,creator=self.is_admin,
                    default_banned_rights=types.ChatBannedRights(until_date=None,send_plain=True))
            async def get_input_entity(self,peer): return types.InputPeerChannel(123,1)
            def add_event_handler(self,handler,event): self.handler=handler
            def remove_event_handler(self,handler): self.handler=None
            async def get_messages(self,peer,limit): return [message(10)]
            async def iter_messages(self,*args,**kwargs):
                for item in outer.messages: yield item
            async def __call__(self,request):
                if isinstance(request,functions.channels.GetParticipantRequest):
                    return Obj(participant=types.ChannelParticipant(user_id=2,date=datetime.now(timezone.utc)))
                if isinstance(request,functions.messages.EditChatDefaultBannedRightsRequest):
                    outer.open_count+=1
                    for client in outer.clients:
                        if client.handler:
                            task=asyncio.create_task(client.handler(types.UpdateChatDefaultBannedRights(
                                types.PeerChannel(123),types.ChatBannedRights(until_date=None),version=1)))
                            self.tasks.append(task)
                    await asyncio.gather(*self.tasks)
                    return Obj()
                if isinstance(request,functions.messages.SendMessageRequest):
                    outer.send_count+=1
                    mid=10+outer.send_count
                    outer.messages.append(message(mid))
                    return Obj(id=mid)
                raise AssertionError(type(request).__name__)
        def make(label,*args,**kwargs):
            client=Client(label)
            outer.clients.append(client)
            return client
        self.make=make
        self.factory=patch('diagnostics.queue_probe.client_for',side_effect=make)
        self.factory.start()

    async def asyncTearDown(self):
        self.factory.stop()
        self.folder.cleanup()

    async def run_probe(self):
        with redirect_stdout(io.StringIO()): result=await experiment(self.args)
        files=list(Path(self.folder.name).glob('*.json'))
        return result,json.loads(files[0].read_text(encoding='utf-8'))

    async def test_controlled_open_measures_each_account_and_records_actual_order(self):
        result,report=await self.run_probe()
        self.assertEqual(result,0)
        self.assertEqual(self.open_count,1)
        self.assertEqual(self.send_count,2)
        self.assertTrue(report['history_complete'])
        self.assertEqual([x['position'] for x in report['participants']],[1,2])
        self.assertTrue(all(x['status']=='confirmed' for x in report['participants']))
        self.assertTrue(all(x['open_request_to_dispatch_ms'] is not None for x in report['participants']))
        self.assertNotIn('not exported', json.dumps(report))
        self.assertFalse(any(c.connected for c in self.clients))

    async def test_simulation_observes_opening_without_sending_or_inventing_position(self):
        self.args.send=False
        result,report=await self.run_probe()
        self.assertEqual(self.send_count,0)
        self.assertTrue(all(x['status']=='simulated' and x['position'] is None for x in report['participants']))

    async def test_opening_requires_explicit_controlled_group_flag(self):
        self.args.open_controlled_group=False
        with self.assertRaises(ValueError): await experiment(self.args)
        self.assertEqual(len(self.clients),0)

    async def test_same_account_session_cannot_be_controller_and_participant(self):
        self.args.participant=['admin']
        with self.assertRaises(ValueError): await experiment(self.args)
        self.assertEqual(len(self.clients),0)

    async def test_truncated_history_does_not_claim_a_position(self):
        self.messages=[message(i) for i in range(11,1012)]
        _,report=await self.run_probe()
        self.assertFalse(report['history_complete'])
        self.assertTrue(all(x['position'] is None for x in report['participants']))

    async def test_uncertain_control_rpc_is_not_retried_and_partial_report_is_saved(self):
        self.factory.stop()
        factory=self.make
        def failing(label,*args,**kwargs):
            client=factory(label,*args,**kwargs)
            if label=='admin':
                original_type=type(client)
                class BrokenController(original_type):
                    async def __call__(self,request):
                        if isinstance(request,functions.messages.EditChatDefaultBannedRightsRequest):
                            self_outer.open_count+=1
                            raise TimeoutError()
                        return await super().__call__(request)
                self_outer=self
                client.__class__=BrokenController
            return client
        self.factory=patch('diagnostics.queue_probe.client_for',side_effect=failing)
        self.factory.start()
        result,report=await self.run_probe()
        self.assertEqual(result,1)
        self.assertEqual(self.open_count,1)
        self.assertEqual(report['error_type'],'TimeoutError')
        self.assertFalse(report['history_complete'])
        self.assertTrue(all(x['position'] is None for x in report['participants']))
        self.assertFalse(any(c.connected for c in self.clients))


if __name__=='__main__': unittest.main()
