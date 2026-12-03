import asyncio
import tempfile
import unittest
from copy import copy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from telethon import types
from telethon import errors
from telethon.sessions import StringSession

from cloud.api import create_app
from cloud.database import Database, accounts, commands, users
from cloud.runner import RoundRunner
from cloud.settings import Settings
from cloud.worker import Account


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.key = Fernet.generate_key().decode()
        url = 'sqlite:///' + (Path(self.folder.name) / 'test.sqlite3').as_posix()
        self.settings = Settings(url, self.key)
        self.db = Database(url, self.key)
        self.db.initialize()
        self.admin_code = 'test-admin-' + 'a' * 32
        self.db.bootstrap(self.admin_code)
        self.db.pulse()
        self.client = TestClient(create_app(self.settings, self.db))
        self.headers = {'X-Queuebot-Action': '1', 'Origin': 'http://localhost:8000'}

    def tearDown(self):
        self.client.close()
        self.db.engine.dispose()
        self.folder.cleanup()

    def login(self, code=None):
        response = self.client.post('/api/access', json={'code': code or self.admin_code}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def test_private_endpoints_require_access_and_cookie_is_httponly(self):
        self.assertEqual(self.client.get('/api/state').status_code, 401)
        response = self.login()
        self.assertIn('HttpOnly', response.headers['set-cookie'])
        state = self.client.get('/api/state')
        self.assertEqual(state.status_code, 200)
        self.assertTrue(state.json()['user']['is_admin'])
        self.assertIn('no-store', state.headers['cache-control'])

    def test_security_headers_do_not_depend_on_vercel_proxy(self):
        import json
        expected=json.loads((Path(__file__).parents[1]/'vercel.json').read_text())['headers'][0]['headers']
        for path in ('/', '/api/health', '/assets/app.js'):
            response=self.client.get(path)
            self.assertEqual(response.status_code,200)
            for header in expected:
                self.assertEqual(response.headers[header['key']],header['value'])

    def test_csrf_and_foreign_origin_rejected(self):
        self.assertEqual(self.client.post('/api/access', json={'code':self.admin_code}).status_code, 403)
        foreign = {**self.headers, 'Origin': 'https://outro.example'}
        self.assertEqual(self.client.post('/api/access', json={'code':self.admin_code}, headers=foreign).status_code, 403)

    def test_development_loopback_alias_is_allowed_on_same_port_only(self):
        headers = {**self.headers, 'Origin': 'http://127.0.0.1:8000'}
        self.assertEqual(self.client.post('/api/access', json={'code':self.admin_code}, headers=headers).status_code, 200)
        for origin in ('http://127.0.0.1:8001', 'http://localhost:9000',
                       'http://localhost.evil:8000', 'http://127.0.0.1:bad',
                       'http://evil@localhost:8000', 'https://localhost:8000'):
            with self.subTest(origin=origin):
                response = self.client.post('/api/access', json={'code':self.admin_code},
                    headers={**self.headers, 'Origin':origin})
                self.assertEqual(response.status_code,403)

    def test_production_never_accepts_development_origin_aliases(self):
        from dataclasses import replace
        production = replace(self.settings, production=True, app_url='https://queuebot.com.br')
        self.assertTrue(production.allows_origin('https://queuebot.com.br'))
        for origin in ('http://localhost:8000', 'http://127.0.0.1:8000', 'https://evil.example'):
            self.assertFalse(production.allows_origin(origin))
        # Even a misconfigured production URL must not enable alias matching.
        self.assertFalse(replace(self.settings, production=True).allows_origin('http://127.0.0.1:8000'))

    def test_invites_and_commands_are_isolated_per_user(self):
        self.login()
        invitation = self.client.post('/api/invites', json={'name':'Ana'}, headers=self.headers)
        self.assertEqual(invitation.status_code, 200)
        friend = invitation.json()
        code = friend['url'].split('#invite=')[1]
        queued = self.client.post('/api/commands', json={'kind':'groups'}, headers=self.headers).json()
        self.login(code)
        self.assertEqual(self.client.get('/api/invites').status_code, 403)
        self.assertEqual(self.client.get('/api/commands/' + queued['id']).status_code, 404)
        self.assertEqual(self.client.get('/api/state').json()['user']['name'], 'Ana')

    def test_sensitive_command_payload_encrypted_and_removed_when_claimed(self):
        self.login()
        secret = 'senha-somente-para-teste'
        response = self.client.post('/api/commands', json={'kind':'password','data':{'password':secret}}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        with self.db.engine.connect() as c:
            row = c.execute(select(commands)).mappings().first()
            self.assertNotIn(secret, row['payload_cipher'])
        command = self.db.claim()
        self.assertEqual(command['payload'], {'password':secret})
        with self.db.engine.connect() as c:
            self.assertIsNone(c.scalar(select(commands.c.payload_cipher)))

    def test_session_and_qr_state_encrypted_at_rest(self):
        self.login()
        user = self.client.get('/api/state').json()['user']
        self.db.save_account(user['id'], state={'status':'qr_ready','qr_image':'qr-secret'}, session='session-secret')
        with self.db.engine.connect() as c:
            row = c.execute(select(accounts)).mappings().first()
            self.assertNotIn('session-secret', row['session_cipher'])
            self.assertNotIn('qr-secret', row['state_cipher'])
        state = self.client.get('/api/state').json()
        self.assertNotIn('session_cipher', str(state))
        self.assertTrue(state['has_session'])

    def test_validation_does_not_echo_password_or_payload(self):
        self.login()
        secret = 'do-not-echo-' + 'x' * 300
        response = self.client.post('/api/commands', json={'kind':'password','data':{'password':secret}}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(secret, response.text)

    def test_revoked_invite_cannot_authenticate(self):
        invitation = self.db.invite('Ana')
        self.login(invitation['code'])
        self.db.revoke(invitation['id'])
        self.assertEqual(self.client.get('/api/state').status_code, 401)
        self.assertIsNone(self.db.access(invitation['code']))

    def test_offline_worker_prevents_arming(self):
        self.login()
        from cloud.database import heartbeat
        with self.db.engine.begin() as c:
            c.execute(heartbeat.update().values(seen_at=0))
        response = self.client.post('/api/commands', json={'kind':'arm','data':{
            'group_id':-100123,'message':'Nome','seconds':60,'send':True}}, headers=self.headers)
        self.assertEqual(response.status_code, 503)

    def test_recovery_marks_uncertain_rounds_without_rearming(self):
        self.login()
        user = self.client.get('/api/state').json()['user']
        round_id = self.db.reserve_round(user['id'], -100123, 'Testes', 'Nome', True, 60)
        self.db.enqueue(user['id'], 'groups', {})
        self.db.claim()
        self.db.recover()
        self.assertEqual(self.db.history(user['id'])[0]['status'], 'interrupted')
        self.assertIsNone(self.db.claim())

    def test_rate_limit_is_persistent_and_exact(self):
        self.assertTrue(self.db.rate_limit('example', 2))
        self.assertTrue(self.db.rate_limit('example', 2))
        self.assertFalse(self.db.rate_limit('example', 2))

    def test_logout_revokes_browser_access(self):
        self.login()
        self.assertEqual(self.client.post('/api/logout', headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get('/api/state').status_code, 401)

    def test_postgres_schema_compiles(self):
        from sqlalchemy.dialects import postgresql
        from sqlalchemy.schema import CreateTable
        from cloud.database import metadata
        for table in metadata.sorted_tables:
            sql = str(CreateTable(table).compile(dialect=postgresql.dialect()))
            self.assertIn(table.name, sql)


def channel(blocked=True, personal=False):
    return types.Channel(id=123, title='Testes', photo=types.ChatPhotoEmpty(),
        date=datetime.now(timezone.utc), megagroup=True,
        default_banned_rights=types.ChatBannedRights(until_date=None, send_plain=blocked),
        banned_rights=types.ChatBannedRights(until_date=None, send_plain=True) if personal else None)


def opened(blocked=False):
    return types.UpdateChatDefaultBannedRights(types.PeerChannel(123),
        types.ChatBannedRights(until_date=None, send_plain=blocked), version=0)


class CloudRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.writes = []
        outer = self
        class DB:
            def update_round(self, round_id, **values):
                outer.writes.append(values)
        class Client:
            sends = 0
            reads = 0
            snapshot = channel()
            async def get_entity(self, peer):
                self.reads += 1
                return copy(self.snapshot)
            def add_event_handler(self, handler, event):
                self.handler = handler
            def remove_event_handler(self, handler):
                self.handler = None
            def is_connected(self):
                return True
            async def __call__(self, request):
                self.sends += 1
                outer.assertEqual(len(outer.writes), 1, 'Somente a escrita inicial pode preceder o envio')
                return Obj(id=9)
        self.client = Client()
        self.runner = RoundRunner(self.client, DB(), 'test', types.InputPeerChannel(123,1),
                                  123, 7, 'Nome', True, 60)

    async def asyncTearDown(self):
        await self.runner.stop()
        if self.runner.task:
            await self.runner.task

    async def test_direct_event_has_no_rpc_or_write_before_send(self):
        await self.runner.start()
        await self.runner.handle(opened())
        self.assertEqual(self.client.reads, 1)
        self.assertEqual(self.client.sends, 1)
        self.assertEqual(self.writes[-1]['status'], 'confirmed')
        self.assertEqual(self.writes[-1]['permission_source'], 'event_default_rights')

    async def test_duplicate_events_do_not_send_twice(self):
        await self.runner.start()
        await asyncio.gather(self.runner.handle(opened()), self.runner.handle(opened()))
        self.assertEqual(self.client.sends, 1)

    async def test_personal_restriction_is_not_removed_by_opening(self):
        self.client.snapshot = channel(personal=True)
        await self.runner.start()
        await self.runner.handle(opened())
        self.assertEqual(self.client.sends, 0)

    async def test_cancelled_round_does_not_send_when_opened(self):
        await self.runner.start()
        await self.runner.stop()
        await self.runner.handle(opened())
        self.assertEqual(self.client.sends, 0)
        self.assertEqual(self.writes[-1]['status'], 'cancelled')

    async def test_terminal_state_during_refresh_cannot_send_late(self):
        await self.runner.start()
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow_refresh(peer):
            entered.set()
            await release.wait()
            return channel(blocked=False)

        self.client.get_entity = slow_refresh
        handler = asyncio.create_task(self.runner.handle(types.UpdateChannel(channel_id=123)))
        await entered.wait()
        await self.runner.finish('disconnected')
        release.set()
        await handler
        self.assertEqual(self.client.sends, 0)
        self.assertEqual(self.runner.terminal['status'], 'disconnected')


class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        outer = self
        self.records = []
        class DB:
            def bind_telegram(self, user_id, telegram_id, name=None, username=None):
                pass
            def save_account(self, user_id, **values):
                outer.records.append(values)
        class QR:
            url = 'local-unit-test-not-a-login'
            expires = datetime.now(timezone.utc)
            async def wait(self, timeout):
                raise errors.SessionPasswordNeededError(request=None)
        class Client:
            session = StringSession()
            connected = True
            signed_in = False
            logged_out = False
            needs_password = False
            def is_connected(self):
                return self.connected
            async def connect(self):
                self.connected = True
            async def disconnect(self):
                self.connected = False
            async def is_user_authorized(self):
                return self.signed_in
            async def qr_login(self):
                return QR()
            async def get_me(self):
                return Obj(id=7, first_name='Teste', bot=False)
            async def sign_in(self, **kwargs):
                if self.needs_password and 'password' not in kwargs:
                    raise errors.SessionPasswordNeededError(request=None)
                self.signed_in = True
            async def send_code_request(self, phone):
                return Obj(phone_code_hash='test-hash')
            async def log_out(self):
                self.logged_out = True
                self.signed_in = False
            async def iter_dialogs(self):
                ordinary = channel()
                admin = channel()
                admin.id = 456
                admin.admin_rights = types.ChatAdminRights(change_info=True)
                for item in (ordinary, admin):
                    yield Obj(entity=item, name=item.title)
        self.client = Client()
        self.account = Account('test-user', DB(), Obj(api_id=1,api_hash='unit-test'))
        self.account.client = self.client

    async def asyncTearDown(self):
        await self.account.disconnect()

    async def test_qr_can_transition_to_two_factor_password(self):
        await self.account.execute('qr', {})
        await asyncio.wait_for(self.account.qr_task, 2)
        self.assertEqual(self.records[0]['state']['status'], 'qr_ready')
        self.assertEqual(self.records[-1]['state']['status'], 'password_required')

    async def test_password_signin_saves_session_not_password(self):
        password = 'unit-test-only-password'
        await self.account.execute('password', {'password':password})
        self.assertTrue(self.client.signed_in)
        self.assertEqual(self.records[-1]['state']['status'], 'connected')
        self.assertNotIn(password, str(self.records))
        self.assertEqual(self.client._request_retries, 0)

    async def test_phone_code_requires_two_factor_when_enabled(self):
        self.client.needs_password = True
        await self.account.execute('phone', {'phone':'+5511999999999'})
        self.assertEqual(self.records[-1]['state']['status'], 'code_required')
        await self.account.execute('code', {'code':'12345'})
        self.assertEqual(self.records[-1]['state']['status'], 'password_required')

    async def test_group_picker_disables_admin_accounts(self):
        self.client.signed_in = True
        groups = (await self.account.execute('groups', {}))['groups']
        self.assertEqual(sum(group['can_arm'] for group in groups), 1)
        self.assertEqual(len(groups), 2)

    async def test_disconnect_revokes_telegram_session(self):
        self.client.signed_in = True
        await self.account.execute('disconnect', {})
        self.assertTrue(self.client.logged_out)
        self.assertTrue(self.records[-1]['clear_session'])


if __name__ == '__main__':
    unittest.main()
