import asyncio
from datetime import datetime, timezone
import json
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from telethon import errors, functions, types
from local_client.console import (normalize_phone, app_credentials, authorize,
    choose_group, prepare_and_wait, acknowledge_interrupted, InstanceLock)


def channel(blocked=True, admin=False):
    return types.Channel(id=123,title='Grupo controlado',photo=types.ChatPhotoEmpty(),
        date=datetime.now(timezone.utc),megagroup=True,creator=admin,
        default_banned_rights=types.ChatBannedRights(until_date=None,send_plain=blocked))


class InputTests(unittest.TestCase):
    def test_brazilian_ddd_is_normalized_and_international_prefix_preserved(self):
        self.assertEqual(normalize_phone('(11) 99999-0000'),'+5511999990000')
        self.assertEqual(normalize_phone('+55 11 99999-0000'),'+5511999990000')
        self.assertEqual(normalize_phone('+1 202 555 0100'),'+12025550100')
        with self.assertRaises(ValueError): normalize_phone('not a phone')
        with self.assertRaises(ValueError): normalize_phone('123')

    def test_invalid_config_error_does_not_echo_private_content(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'aplicativo.json'
            path.write_text(json.dumps(dict(api_id=1,api_hash='test-only-private-value')))
            with self.assertRaises(ValueError) as exc: app_credentials(path)
            self.assertNotIn('test-only-private-value',str(exc.exception))

    def test_only_one_instance_can_hold_session_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            with InstanceLock(folder):
                with self.assertRaises(ValueError):
                    with InstanceLock(folder): pass
            with InstanceLock(folder): pass


class ConsoleFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.output = patch('sys.stdout',new=io.StringIO())
        self.output.start()

    async def asyncTearDown(self):
        self.output.stop()

    async def test_open_group_is_rejected_without_sending(self):
        class Client:
            async def iter_dialogs(self,**kwargs):
                yield Obj(entity=channel())
            async def get_entity(self,group): return channel(blocked=False)
        async def answer(prompt): return '1'
        with patch('local_client.console.ask',side_effect=answer):
            with self.assertRaisesRegex(ValueError,'já está aberto'):
                await choose_group(Client())

    async def test_existing_personal_login_never_prompts_and_disables_send_retries(self):
        class Client:
            _request_retries=2
            async def connect(self): pass
            async def is_user_authorized(self): return True
            async def get_me(self): return types.User(id=2,first_name='Teste')
        client=Client()
        with patch('local_client.console.ask',side_effect=AssertionError('no login prompt')):
            await authorize(client)
        self.assertEqual(client._request_retries,0)

    async def test_new_login_handles_invalid_code_and_two_step_password_without_resending_code(self):
        class Client:
            _request_retries=2
            code_requests=0
            passwords=0
            async def connect(self): pass
            async def is_user_authorized(self): return False
            async def send_code_request(self,phone):
                self.phone=phone
                self.code_requests+=1
            async def sign_in(self,**kwargs):
                if kwargs.get('code')=='11111': raise errors.PhoneCodeInvalidError(None)
                if 'code' in kwargs: raise errors.SessionPasswordNeededError(None)
                self.passwords+=1
                if self.passwords==1: raise errors.PasswordHashInvalidError(None)
            async def get_me(self): return types.User(id=2,first_name='Teste')
        client=Client()
        with patch('local_client.console.ask',side_effect=[
                '11999990000','11111','22222','unit-test-wrong','unit-test-correct']) as prompts:
            await authorize(client)
        self.assertEqual(client.code_requests,1)
        self.assertEqual(client.phone,'+5511999990000')
        self.assertEqual(client.passwords,2)
        self.assertIn('visível ao digitar',prompts.call_args.args[0])
        self.assertEqual(prompts.await_count,5)
        self.assertEqual(client._request_retries,0)

    async def test_actual_round_runner_sends_once_without_permission_changes(self):
        class Client:
            handler=None
            task=None
            sends=0
            async def get_input_entity(self,group): return types.InputPeerChannel(123,1)
            async def get_entity(self,peer): return channel()
            def is_connected(self): return True
            def add_event_handler(self,handler,event):
                self.handler=handler
                self.task=asyncio.create_task(self.open())
            def remove_event_handler(self,handler): self.handler=None
            async def open(self):
                await asyncio.sleep(.02)
                update=types.UpdateChatDefaultBannedRights(types.PeerChannel(123),types.ChatBannedRights(until_date=None),0)
                handler=self.handler
                await handler(update)
                await handler(update)
            async def __call__(self,request):
                if not isinstance(request,functions.messages.SendMessageRequest):
                    raise AssertionError('The local client must never edit permissions')
                self.sends+=1
                return Obj(id=100)
        client=Client()
        with tempfile.TemporaryDirectory() as folder:
            record=await prepare_and_wait(client,channel(),Obj(id=2),'test-only message',folder,60)
            saved=json.loads(next((Path(folder)/'results').glob('*.json')).read_text())
        if client.task: await client.task
        self.assertEqual((record['status'],client.sends),('confirmed',1))
        self.assertEqual(saved['message_id'],100)
        self.assertNotIn('test-only message',json.dumps(saved))
        self.assertIsNone(client.handler)

    async def test_cancel_review_does_not_clear_unresolved_previous_round(self):
        with tempfile.TemporaryDirectory() as folder:
            result=Path(folder)/'results'
            result.mkdir()
            path=result/'round-old.json'
            path.write_text(json.dumps(dict(status='uncertain')))
            async def answer(prompt): return ''
            with patch('local_client.console.ask',side_effect=answer):
                with self.assertRaises(ValueError): await acknowledge_interrupted(folder)
            self.assertEqual(json.loads(path.read_text())['status'],'uncertain')

    async def test_very_fast_completion_during_start_is_not_reported_as_unsent(self):
        class Client:
            async def get_input_entity(self,group): return types.InputPeerChannel(123,1)
        class Runner:
            def __init__(self,*args):
                self.status='confirmed'
                self.terminal=dict(status='confirmed',message_id=100)
                self.done=asyncio.Event()
                self.task=None
            async def start(self): self.done.set()
        with tempfile.TemporaryDirectory() as folder,patch('local_client.console.RoundRunner',Runner):
            record=await prepare_and_wait(Client(),channel(),Obj(id=2),'test-only',folder,60)
        self.assertEqual(record['status'],'confirmed')
