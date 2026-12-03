import asyncio
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from telethon import errors
from telethon.sessions import StringSession
from telethon import types
from datetime import datetime, timezone
from cloud.worker import Account
from cloud.runner import RoundRunner


class ConnectionRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.records=[]
        self.binds=0
        self.allowed=True
        self.block_id=None
        self.loop_errors=[]
        self.loop=asyncio.get_running_loop()
        self.previous_handler=self.loop.get_exception_handler()
        self.loop.set_exception_handler(lambda loop,context:self.loop_errors.append(context))
        outer=self
        class DB:
            def save_account(self,user_id,**values): outer.records.append(values)
            def bind_telegram(self,*args): outer.binds+=1
            def user(self,user_id): return {'disabled':not outer.allowed,'admin_block_id':outer.block_id}
        class Client:
            def __init__(self):
                self.session=StringSession()
                self.connected=False
                self.connects=0
                self.failures=0
                self.authorized=True
                self.future=outer.loop.create_future()
                self.future.set_result(None)
            @property
            def disconnected(self): return asyncio.shield(self.future)
            def is_connected(self): return self.connected
            async def connect(self):
                self.connects+=1
                if self.failures:
                    self.failures-=1
                    raise ConnectionResetError()
                self.connected=True
                self.future=outer.loop.create_future()
            async def disconnect(self):
                self.connected=False
                if not self.future.done(): self.future.set_result(None)
            async def is_user_authorized(self): return self.authorized
            async def get_me(self): return Obj(id=7,first_name='Test',bot=False)
            async def log_out(self): self.authorized=False
            def drop(self):
                self.connected=False
                self.future.set_exception(ConnectionResetError('test-only'))
            def add_event_handler(self,handler,event): pass
            def remove_event_handler(self,handler): pass
            async def get_entity(self,peer):
                return types.Channel(id=123,title='Test',photo=types.ChatPhotoEmpty(),
                    date=datetime.now(timezone.utc),megagroup=True,
                    default_banned_rights=types.ChatBannedRights(until_date=None,send_plain=True))
            async def __call__(self,request):
                outer.send_count+=1
                outer.send_started.set()
                await outer.send_release.wait()
                raise ConnectionResetError('test-only')
        self.client=Client()
        self.account=Account('test-customer',DB(),Obj())
        self.account.client=self.client
        self.account.recovery_delays=(0,0,0)
        self.send_count=0
        self.send_started=asyncio.Event()
        self.send_release=asyncio.Event()
        await self.account.require_authorized()
        self.assertEqual(self.client.connects,1)

    async def asyncTearDown(self):
        await self.account.disconnect()
        await asyncio.sleep(0)
        self.loop.set_exception_handler(self.previous_handler)
        self.assertFalse(self.loop_errors, self.loop_errors)

    async def settle(self, task):
        await asyncio.wait_for(asyncio.shield(task),2)
        await asyncio.sleep(0)

    async def test_drop_stops_waiting_round_then_reconnects_without_rearming(self):
        runner=Obj(stop=AsyncMock(),task=None)
        self.account.runner=runner
        monitor=self.account.connection_task
        self.client.drop()
        await self.settle(monitor)
        runner.stop.assert_awaited_once_with('disconnected')
        self.assertEqual(self.client.connects,2)
        self.assertEqual(self.records[-1]['state']['status'],'connected')
        self.assertIn('não foi retomado',self.records[-1]['state']['notice'])
        self.assertIsNot(self.account.connection_task,monitor)
        self.assertEqual(self.client._request_retries,0)

    async def test_three_failed_attempts_stop_with_actionable_offline_state(self):
        self.client.failures=5
        monitor=self.account.connection_task
        self.client.drop()
        await self.settle(monitor)
        self.assertEqual(self.client.connects,4)
        self.assertFalse(self.client.is_connected())
        self.assertEqual(self.records[-1]['state']['status'],'disconnected')
        self.assertIn('três tentativas',self.records[-1]['state']['error'])
        self.assertEqual(self.binds,1)

    async def test_revoked_user_or_new_block_generation_is_not_reconnected(self):
        self.block_id='new-block'
        monitor=self.account.connection_task
        self.client.drop()
        await self.settle(monitor)
        self.assertEqual(self.client.connects,1)
        self.assertEqual(self.records[-1]['state']['status'],'disconnected')

    async def test_expired_session_stops_recovery_and_requests_login(self):
        self.client.authorized=False
        monitor=self.account.connection_task
        self.client.drop()
        await self.settle(monitor)
        # Also settle the monitor created for the failed authorization transport.
        if self.account.connection_task is not monitor:
            await self.settle(self.account.connection_task)
        self.assertEqual(self.client.connects,2)
        self.assertEqual(self.records[-1]['state']['status'],'disconnected')

    async def test_explicit_disconnect_cancels_recovery_instead_of_connecting_again(self):
        self.account.recovery_delays=(60,60,60)
        self.client.drop()
        # Wait for the loss to be published, without relying on wall-clock sleeps.
        for _ in range(1000):
            if any(r['state']['status']=='disconnected' for r in self.records): break
            await asyncio.sleep(.001)
        await self.account.disconnect()
        self.assertIsNone(self.account.connection_task)
        self.assertEqual(self.client.connects,1)

    async def test_manual_restore_during_backoff_does_not_get_overwritten_as_reconnecting(self):
        self.account.recovery_delays=(.1,.1,.1)
        monitor=self.account.connection_task
        self.client.drop()
        for _ in range(1000):
            if any(r['state']['status']=='disconnected' for r in self.records): break
            await asyncio.sleep(.001)
        await self.account.execute('reconnect',{})
        # ensure_client may cancel the old monitor when it installs the new one.
        await asyncio.gather(monitor,return_exceptions=True)
        self.assertEqual(self.records[-1]['state']['status'],'connected')
        self.assertEqual(self.client.connects,2)

    async def test_uncertain_sender_result_is_never_retried_or_rewritten(self):
        updates=[]
        class Store:
            def update_round(self,round_id,**values): updates.append(values)
        runner=RoundRunner(self.client,Store(),'test',types.InputPeerChannel(123,1),123,7,'Test',True,10)
        self.account.runner=runner
        await runner.start()
        sender=asyncio.create_task(runner.handle(types.UpdateChatDefaultBannedRights(types.PeerChannel(123),
            types.ChatBannedRights(until_date=None),version=1)))
        await self.send_started.wait()
        monitor=self.account.connection_task
        self.client.drop()
        self.send_release.set()
        await sender
        await self.settle(monitor)
        self.assertEqual(runner.terminal['status'],'uncertain')
        self.assertEqual(updates[-1]['status'],'uncertain')
        self.assertEqual(self.send_count,1)
        self.assertEqual(self.client.connects,2)

    async def test_recovered_transport_is_monitored_for_subsequent_drops(self):
        for _ in range(2):
            monitor=self.account.connection_task
            self.client.drop()
            await self.settle(monitor)
        self.assertEqual(self.client.connects,3)
        self.assertEqual(self.records[-1]['state']['status'],'connected')

    async def test_disabled_account_is_not_reconnected(self):
        self.allowed=False
        monitor=self.account.connection_task
        self.client.drop()
        await self.settle(monitor)
        self.assertEqual(self.client.connects,1)


if __name__=='__main__':unittest.main()
