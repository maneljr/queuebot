import asyncio
from datetime import datetime,timezone
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch,AsyncMock

from telethon import types,functions
from diagnostics.benchmark import TelegramAdapter,DEFAULTS,BenchmarkValidationError


class PublicControlledTests(unittest.IsolatedAsyncioTestCase):
    async def test_preflight_public_requires_explicit_opt_in_and_still_checks_membership(self):
        for public,allow in ((True,False),(True,True),(False,False)):
            with self.subTest(public=public,allow=allow):
                class Client:
                    def __init__(self):
                        self.session=Obj(dc_id=1)
                        self.disconnected=asyncio.get_running_loop().create_future()
                    async def connect(self): pass
                    async def disconnect(self):
                        if not self.disconnected.done(): self.disconnected.set_result(None)
                    def add_event_handler(self,*args): pass
                    def remove_event_handler(self,*args): pass
                clients=[Client(),Client()]
                cfg={**DEFAULTS,'allow_public_controlled':allow}
                with patch('diagnostics.benchmark.client_for',side_effect=clients):
                    adapter=TelegramAdapter(cfg,'unused')
                adapter.resolve=AsyncMock(return_value=types.InputChannel(123,1))
                seen=[]
                async def rpc(session,category,request,*args):
                    seen.append(type(request))
                    if isinstance(request,functions.users.GetUsersRequest):
                        return [types.User(id=1 if session=='admin' else 2)],1
                    if isinstance(request,functions.channels.GetChannelsRequest):
                        group=types.Channel(id=123,title='Controlled',photo=types.ChatPhotoEmpty(),
                            date=datetime.now(timezone.utc),megagroup=True,creator=session=='admin',
                            username='test_only_public' if public else None,
                            default_banned_rights=types.ChatBannedRights(until_date=None,send_plain=True))
                        return Obj(chats=[group]),1
                    if isinstance(request,functions.channels.GetFullChannelRequest):
                        return Obj(full_chat=Obj(slowmode_seconds=0)),1
                    if isinstance(request,functions.channels.GetParticipantRequest):
                        return Obj(participant=types.ChannelParticipant(user_id=2,date=datetime.now(timezone.utc))),1
                    raise AssertionError('Unexpected or mutating RPC')
                adapter.rpc=rpc
                try:
                    if public and not allow:
                        with self.assertRaises(BenchmarkValidationError): await adapter.preflight()
                    else:
                        await adapter.preflight()
                        self.assertIn(functions.channels.GetParticipantRequest,seen)
                        self.assertTrue(adapter.handler_installed)
                finally:
                    await adapter.disconnect()
