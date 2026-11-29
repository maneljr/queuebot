import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

from telethon import types
from core import Gate, Store, text_allowed
from main import watch


class StateTests(unittest.TestCase):
    def test_starts_open_requires_close_then_open_and_never_fires_twice(self):
        gate = Gate()
        self.assertFalse(gate.update(True))
        self.assertFalse(gate.update(False))
        self.assertTrue(gate.update(True))
        self.assertFalse(gate.update(True))
        self.assertFalse(gate.update(False))
        self.assertFalse(gate.update(True))

    def test_individual_restriction_overrides_group_open(self):
        channel = Obj(banned_rights=Obj(send_plain=True), default_banned_rights=None)
        self.assertFalse(text_allowed(channel))
        channel.banned_rights = None
        self.assertTrue(text_allowed(channel))
        channel.admin_rights = Obj()
        with self.assertRaises(ValueError):
            text_allowed(channel)

    def test_persistent_round_reservation_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.db'
            store = Store(path)
            store.reserve('same', -100123, 'send')
            store.update('same', status='sending')
            store.db.close()
            store = Store(path)
            with self.assertRaises(ValueError):
                store.reserve('same', -100123, 'send')
            store.db.close()


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def scenario(self, send, fail=False):
        class Client:
            allowed = False
            calls = 0
            handler = None

            async def get_input_entity(self, group):
                return Obj()

            async def get_entity(self, peer):
                return Obj(default_banned_rights=Obj(send_plain=not self.allowed))

            def add_event_handler(self, handler, event):
                self.handler = handler

            def remove_event_handler(self, handler):
                self.handler = None

            def is_connected(self):
                return True

            async def __call__(self, request):
                self.calls += 1
                if fail:
                    raise TimeoutError('resultado incerto')
                return Obj(id=123)

        client = Client()
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'state.db')
            args = Obj(round='test', send=send, message='Nome', timeout=10, strategy='baseline')
            with patch('main.utils.get_peer_id', return_value=-100123):
                task = asyncio.create_task(watch(client, Obj(id=123), args, store))
                await asyncio.sleep(0)
                client.allowed = True
                update = types.UpdateChannel(channel_id=123)
                await asyncio.gather(client.handler(update), client.handler(update))
                if fail:
                    with self.assertRaises(RuntimeError):
                        await task
                else:
                    await task
            row = store.db.execute('SELECT status,message_id FROM rounds').fetchone()
            store.db.close()
        return client.calls, row

    async def test_duplicate_updates_send_once(self):
        calls, row = await self.scenario(True)
        self.assertEqual(calls, 1)
        self.assertEqual(row, ('confirmed', 123))

    async def test_dry_run_never_sends(self):
        calls, row = await self.scenario(False)
        self.assertEqual(calls, 0)
        self.assertEqual(row[0], 'simulated')

    async def test_uncertain_send_is_not_retried(self):
        calls, row = await self.scenario(True, fail=True)
        self.assertEqual(calls, 1)
        self.assertEqual(row[0], 'stopped_check_history')


if __name__ == '__main__':
    unittest.main()
