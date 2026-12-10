import asyncio
import io
import unittest
from unittest.mock import patch

from local_client.console import account_menu, run


class AccountMenuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.output=patch('sys.stdout',new=io.StringIO())
        self.output.start()

    async def asyncTearDown(self):
        self.output.stop()

    def client(self,logout_ok=True):
        class Client:
            def __init__(self):
                self.session=object()
                self.logouts=0
                self.disconnects=0
                self.disconnected=asyncio.get_running_loop().create_future()
            async def disconnect(self):
                self.disconnects+=1
                if not self.disconnected.done(): self.disconnected.set_result(None)
            async def log_out(self):
                self.logouts+=1
                if logout_ok:
                    await self.disconnect()
                    self.session=None
                return logout_ok
        return Client()

    async def test_menu_invalid_choice_reprompts_then_switches(self):
        with patch('local_client.console.ask',side_effect=['9','2']) as prompts:
            self.assertEqual(await account_menu(),'switch')
        self.assertEqual(prompts.await_count,2)

    async def test_menu_enter_continues(self):
        with patch('local_client.console.ask',return_value=''):
            self.assertEqual(await account_menu(),'continue')

    async def test_logout_without_new_account_revokes_session_and_exits(self):
        client=self.client()
        with (patch('local_client.console.app_credentials',return_value=(1,'test-only')),
              patch('local_client.console.TelegramClient',return_value=client) as factory,
              patch('local_client.console.authorize',return_value=object()),
              patch('local_client.console.account_menu',return_value='logout_exit')):
            self.assertEqual(await run('unused','unused',60),0)
        self.assertEqual(client.logouts,1)
        self.assertEqual(client.disconnects,1)
        self.assertIsNone(client.session)
        self.assertEqual(factory.call_count,1)

    async def test_switch_revokes_only_old_client_and_authenticates_a_fresh_client(self):
        first,second=self.client(),self.client()
        with (patch('local_client.console.app_credentials',return_value=(1,'test-only')),
             patch('local_client.console.TelegramClient',side_effect=[first,second]) as factory,
             patch('local_client.console.authorize',return_value=object()) as authorize,
             patch('local_client.console.account_menu',side_effect=['switch','exit']),
             patch('local_client.console.prepare_selection',side_effect=AssertionError('no group or send'))):
            result=await run('unused','unused',60)
        self.assertEqual(result,0)
        self.assertEqual(factory.call_count,2)
        self.assertEqual(authorize.await_count,2)
        self.assertEqual((first.logouts,second.logouts),(1,0))
        self.assertEqual((first.disconnects,second.disconnects),(1,1))

    async def test_exit_keeps_saved_login_and_does_not_prepare_group(self):
        client=self.client()
        with (patch('local_client.console.app_credentials',return_value=(1,'test-only')),
             patch('local_client.console.TelegramClient',return_value=client),
             patch('local_client.console.authorize',return_value=object()),
             patch('local_client.console.account_menu',return_value='exit'),
             patch('local_client.console.prepare_selection',side_effect=AssertionError('no send'))):
            self.assertEqual(await run('unused','unused',60),0)
        self.assertEqual(client.logouts,0)
        self.assertIsNotNone(client.session)

    async def test_unconfirmed_logout_stops_switch_without_removing_session(self):
        client=self.client(logout_ok=False)
        with (patch('local_client.console.app_credentials',return_value=(1,'test-only')),
             patch('local_client.console.TelegramClient',return_value=client) as factory,
             patch('local_client.console.authorize',return_value=object()),
             patch('local_client.console.account_menu',return_value='switch')):
            with self.assertRaisesRegex(ValueError,'confirmar a desconexão'):
                await run('unused','unused',60)
        self.assertEqual(factory.call_count,1)
        self.assertIsNotNone(client.session)
