import asyncio
import sqlite3
import tempfile
import time
import unittest
from copy import copy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

from telethon import types, utils

from core import Store
from main import watch
from permissions import PermissionState


def rights(blocked):
    return types.ChatBannedRights(until_date=None, send_plain=blocked)


def channel(blocked=True, individual=False, minimal=False):
    return types.Channel(id=123, title='Testes', photo=types.ChatPhotoEmpty(),
                         date=datetime.now(timezone.utc), megagroup=True, min=minimal,
                         default_banned_rights=rights(blocked),
                         banned_rights=rights(True) if individual else None)


def defaults(blocked, version=0, group_id=123):
    return types.UpdateChatDefaultBannedRights(
        peer=types.PeerChannel(group_id), default_banned_rights=rights(blocked),
        version=version)


class FakeClient:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.reads = 0
        self.sends = 0
        self.after_read = None

    async def get_input_entity(self, group):
        return types.InputPeerChannel(group.id, 123456)

    async def get_entity(self, peer):
        self.reads += 1
        if self.after_read:
            self.after_read()
        return copy(self.snapshot)

    def add_event_handler(self, handler, event):
        self.handler = handler

    def remove_event_handler(self, handler):
        self.handler = None

    def is_connected(self):
        return True

    async def __call__(self, request):
        self.sends += 1
        return Obj(id=77)


class OptimizedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.folder.name) / 'rounds.db')
        self.task = None

    async def asyncTearDown(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.store.db.close()
        self.folder.cleanup()

    async def start(self, strategy='optimized', snapshot=None):
        self.client = FakeClient(snapshot or channel())
        args = Obj(round='test', send=True, message='Nome', timeout=10, strategy=strategy)
        self.task = asyncio.create_task(watch(self.client, self.client.snapshot,
                                             args, self.store, self_id=7))
        await asyncio.sleep(0)

    async def finish(self):
        await asyncio.wait_for(self.task, timeout=2)
        row = self.store.db.execute('SELECT status,permission_source,permission_rpc_count '
                                    'FROM rounds').fetchone()
        return row

    async def test_default_rights_skips_permission_rpc(self):
        await self.start()
        await self.client.handler(defaults(False))
        self.assertEqual(await self.finish(), ('confirmed', 'event_default_rights', 0))
        self.assertEqual(self.client.reads, 1)  # So a leitura inicial.
        self.assertEqual(self.client.sends, 1)

    async def test_persistence_happens_only_after_send(self):
        await self.start()
        original = self.store.update
        order = []

        def save(round_id, **values):
            self.assertEqual(self.client.sends, 1, 'Banco nao deve ser escrito antes do envio')
            order.append('save')
            return original(round_id, **values)

        with patch.object(self.store, 'update', side_effect=save):
            await self.client.handler(defaults(False))
            await self.finish()
        self.assertEqual(order, ['save'])
        row = self.store.db.execute('SELECT pre_send_commit_ms,persistence_policy FROM rounds').fetchone()
        self.assertEqual(row, (0.0, 'post_send'))

    async def test_database_failure_after_send_stops_without_retry(self):
        await self.start()
        with patch.object(self.store, 'update', side_effect=OSError('Disco indisponivel')):
            await self.client.handler(defaults(False))
            with self.assertRaises(RuntimeError):
                await asyncio.wait_for(self.task, timeout=2)
        self.assertEqual(self.client.sends, 1)
        self.assertEqual(self.store.db.execute('SELECT status FROM rounds').fetchone()[0], 'reserved')
        with self.assertRaises(ValueError):
            self.store.reserve('test', -100123, 'send', 'optimized')

    async def test_interruption_during_send_keeps_round_reserved(self):
        await self.start()

        async def interrupted(client, request):
            client.sends += 1
            raise asyncio.CancelledError()

        with patch.object(FakeClient, '__call__', interrupted):
            with self.assertRaises(asyncio.CancelledError):
                await self.client.handler(defaults(False))
        self.assertEqual(self.client.sends, 1)
        self.assertEqual(self.store.db.execute('SELECT status FROM rounds').fetchone()[0], 'reserved')
        with self.assertRaises(ValueError):
            self.store.reserve('test', -100123, 'send', 'optimized')

    async def test_duplicate_default_events_send_once(self):
        await self.start()
        await asyncio.gather(self.client.handler(defaults(False)),
                             self.client.handler(defaults(False)))
        await self.finish()
        self.assertEqual(self.client.sends, 1)
        self.assertEqual(self.client.reads, 1)

    async def test_initially_open_waits_for_close_then_open(self):
        await self.start(snapshot=channel(blocked=False))
        self.assertEqual(self.client.sends, 0)
        await self.client.handler(defaults(True))
        self.assertEqual(self.client.sends, 0)
        await self.client.handler(defaults(False))
        await self.finish()
        self.assertEqual(self.client.sends, 1)

    async def test_individual_restriction_survives_group_open(self):
        await self.start(snapshot=channel(individual=True))
        await self.client.handler(defaults(False))
        self.assertEqual(self.client.sends, 0)
        self.client.snapshot = channel(blocked=False)
        update = types.UpdateChannelParticipant(
            channel_id=123, date=None, actor_id=8, user_id=7, qts=1)
        await self.client.handler(update)
        self.assertEqual(await self.finish(), ('confirmed', 'fallback_rpc', 1))

    async def test_other_group_and_other_member_are_ignored(self):
        await self.start()
        await self.client.handler(defaults(False, group_id=999))
        await self.client.handler(types.UpdateChannelParticipant(
            channel_id=123, date=None, actor_id=8, user_id=99, qts=1))
        self.assertEqual(self.client.reads, 1)
        self.assertEqual(self.client.sends, 0)

    async def test_full_bundled_channel_skips_rpc(self):
        await self.start()
        update = types.UpdateChannel(channel_id=123)
        update._entities = {utils.get_peer_id(channel()): channel(blocked=False)}
        await self.client.handler(update)
        self.assertEqual(await self.finish(), ('confirmed', 'event_channel', 0))
        self.assertEqual(self.client.reads, 1)

    async def test_missing_bundled_channel_falls_back(self):
        await self.start()
        self.client.snapshot = channel(blocked=False)
        await self.client.handler(types.UpdateChannel(channel_id=123))
        self.assertEqual(await self.finish(), ('confirmed', 'fallback_rpc', 1))
        self.assertEqual(self.client.reads, 2)

    async def test_minimal_bundled_channel_does_not_override_individual_ban(self):
        await self.start(snapshot=channel(individual=True))
        self.client.snapshot = channel(blocked=False, individual=True)
        update = types.UpdateChannel(channel_id=123)
        update._entities = {utils.get_peer_id(channel()): channel(blocked=False, minimal=True)}
        await self.client.handler(update)
        self.assertEqual(self.client.reads, 2)
        self.assertEqual(self.client.sends, 0)

    async def test_baseline_still_queries_network(self):
        await self.start(strategy='baseline')
        self.client.snapshot = channel(blocked=False)
        await self.client.handler(defaults(False))
        self.assertEqual(await self.finish(), ('confirmed', 'baseline_rpc', 1))
        self.assertEqual(self.client.reads, 2)

    async def test_stale_version_does_not_open_group(self):
        await self.start()
        await self.client.handler(defaults(True, version=2))
        await self.client.handler(defaults(False, version=1))
        self.assertEqual(self.client.sends, 0)
        await self.client.handler(defaults(False, version=3))
        self.assertEqual(await self.finish(), ('confirmed', 'event_default_rights', 0))

    async def test_version_gap_uses_fresh_restricted_state(self):
        await self.start()
        await self.client.handler(defaults(True, version=2))
        self.client.snapshot = channel(blocked=False, individual=True)
        await self.client.handler(defaults(False, version=5))
        self.assertEqual(self.client.reads, 2)
        self.assertEqual(self.client.sends, 0)

    async def test_slow_fallback_cannot_send_after_deadline(self):
        clock = [100.0]
        fake_time = Obj(monotonic=lambda: clock[0], perf_counter_ns=time.perf_counter_ns)
        with patch('main.time', fake_time):
            await self.start()
            clock[0] = 109.0
            self.client.snapshot = channel(blocked=False)
            self.client.after_read = lambda: clock.__setitem__(0, 111.0)
            await self.client.handler(types.UpdateChannel(channel_id=123))
            row = await self.finish()
        self.assertEqual(row[0], 'expired')
        self.assertEqual(self.client.sends, 0)


class MigrationTests(unittest.TestCase):
    def test_existing_history_is_preserved_and_tagged_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.db'
            db = sqlite3.connect(path)
            db.execute('''CREATE TABLE rounds (
                round_id TEXT PRIMARY KEY, group_id INTEGER, mode TEXT,
                status TEXT, created_utc TEXT, event_utc TEXT,
                check_ms REAL, event_to_send_ms REAL, send_to_ack_ms REAL,
                message_id INTEGER, error_type TEXT)''')
            db.execute("INSERT INTO rounds (round_id,status,message_id) VALUES ('old','confirmed',3)")
            db.commit()
            db.close()
            store = Store(path)
            self.assertEqual(store.db.execute('SELECT round_id,status,message_id,strategy,persistence_policy '
                                               'FROM rounds').fetchone(),
                             ('old', 'confirmed', 3, 'baseline', 'pre_send'))
            with self.assertRaises(ValueError):
                store.reserve('old', -100123, 'send', 'optimized')
            store.db.close()


if __name__ == '__main__':
    unittest.main()
