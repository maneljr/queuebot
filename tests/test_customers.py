import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update, func

from cloud.api import create_app
from cloud.database import (Database, accounts, customers, credit_events, credit_reservations,
                            login_attempts, tokens, users)
from cloud.settings import Settings
from cloud.worker import Account, Worker


class CustomerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.key = Fernet.generate_key().decode()
        self.url = 'sqlite:///' + (Path(self.folder.name)/'test.sqlite3').as_posix()
        self.db = Database(self.url, self.key)
        self.db.initialize()
        self.db.pulse()
        self.settings = Settings(self.url, self.key)
        self.client = TestClient(create_app(self.settings, self.db))
        self.headers = {'X-Queuebot-Action':'1', 'Origin':'http://localhost:8000'}

    def tearDown(self):
        self.client.close()
        self.db.engine.dispose()
        self.folder.cleanup()

    def register(self, telegram_id=77):
        token = self.db.start_login('qr', {})
        job = self.db.claim_login()
        self.db.complete_login(job['id'], telegram_id, 'Ana', 'ana', 'test-session')
        access = self.db.take_login_access(token)
        return self.db.authenticate(access)['id'], access

    def reserve(self, user_id, send=True):
        return self.db.reserve_round(user_id, -100123, 'Testes', 'Ana', send, 60)

    def test_first_login_stores_customer_only_after_telegram_confirmation(self):
        r = self.client.post('/api/login/start', json={'kind':'qr'}, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertIn('HttpOnly', r.headers['set-cookie'])
        self.assertNotIn('token', r.json())
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(customers)), 0)
            self.assertEqual(c.scalar(select(func.count()).select_from(users)), 0)
        job = self.db.claim_login()
        self.db.complete_login(job['id'], 77, 'Ana', 'ana', 'private-test-session')
        response = self.client.get('/api/login/state')
        self.assertTrue(response.json()['completed'])
        self.assertNotIn('private-test-session', response.text)
        self.assertIn('HttpOnly', response.headers['set-cookie'])
        self.assertNotIn('access_cipher', response.text)
        state = self.client.get('/api/state').json()
        self.assertEqual(state['customer']['credits_available'], 0)
        self.assertEqual(state['customer']['telegram_id'], 77)

    def test_repeat_login_preserves_identity_balance_and_active_sender_session(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id, 5, 'payment-one')
        again, _ = self.register()
        self.assertEqual(user_id, again)
        self.assertEqual(self.db.customer(user_id)['credits_available'], 5)
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(users)), 1)
            self.assertEqual(self.db.unseal(c.scalar(select(accounts.c.session_cipher))), 'test-session')

    def test_zero_credit_cannot_prepare_real_send_but_can_simulate(self):
        user_id, access = self.register()
        with self.assertRaises(ValueError): self.reserve(user_id)
        self.client.cookies.set('queuebot_access', access)
        data = {'kind':'arm','data':{'group_id':-100123,'message':'Ana','seconds':60,'send':True}}
        self.assertEqual(self.client.post('/api/commands',json=data,headers=self.headers).status_code,402)
        data['data']['send'] = False
        self.assertEqual(self.client.post('/api/commands',json=data,headers=self.headers).status_code,202)
        round_id = self.reserve(user_id,send=False)
        self.db.update_round(round_id,status='simulated')
        self.assertEqual(self.db.customer(user_id)['credits_available'],0)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],0)

    def test_credit_reserved_before_wait_and_consumed_once_after_confirmation(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id,2,'payment-two')
        round_id = self.reserve(user_id)
        self.assertEqual(self.db.customer(user_id)['credits_available'],1)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],1)
        self.db.update_round(round_id,status='waiting_open')
        self.db.update_round(round_id,status='confirmed',message_id=42)
        self.db.update_round(round_id,status='confirmed',message_id=42)
        self.db.update_round(round_id,status='cancelled')
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],0)
        self.assertEqual(self.db.customer(user_id)['credits_available'],1)
        self.assertEqual(self.db.history(user_id)[0]['status'],'confirmed')

    def test_safe_failures_refund_only_once(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id,1,'initial')
        for status in ['cancelled','expired','failed','disconnected']:
            round_id = self.reserve(user_id)
            self.db.update_round(round_id,status=status)
            self.db.update_round(round_id,status=status)
            self.assertEqual(self.db.customer(user_id)['credits_available'],1)
            self.assertEqual(self.db.customer(user_id)['credits_reserved'],0)

    def test_uncertain_result_and_restart_hold_credits_for_manual_review(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id,2,'initial')
        first = self.reserve(user_id)
        self.db.update_round(first,status='uncertain')
        second = self.reserve(user_id)
        self.db.recover()
        self.db.recover()
        self.assertEqual(self.db.customer(user_id)['credits_available'],0)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],2)
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalars(select(credit_reservations.c.status)).all(),['review','review'])

    def test_concurrent_requests_cannot_spend_one_credit_twice(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id,1,'single-credit')
        def attempt(_):
            try: return self.reserve(user_id)
            except ValueError: return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt,range(4)))
        self.assertEqual(sum(bool(r) for r in results),1)
        self.assertEqual(self.db.customer(user_id)['credits_available'],0)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],1)

    def test_payment_reference_prevents_duplicate_grant_and_conflicting_reuse(self):
        user_id, _ = self.register()
        self.db.grant_credits(user_id,5,'payment')
        self.db.grant_credits(user_id,5,'payment')
        with self.assertRaises(ValueError): self.db.grant_credits(user_id,7,'payment')
        self.assertEqual(self.db.customer(user_id)['credits_available'],5)

    def test_customer_cannot_connect_a_different_telegram_account(self):
        user_id, _ = self.register()
        self.db.bind_telegram(user_id,77)
        with self.assertRaises(ValueError): self.db.bind_telegram(user_id,88)

    def test_disabled_customer_cannot_register_again(self):
        user_id, _ = self.register()
        self.db.revoke(user_id)
        with self.assertRaises(ValueError): self.register()

    def test_login_cookie_isolated_and_no_profile_is_accepted_from_browser(self):
        self.client.post('/api/login/start',json={'kind':'qr'},headers=self.headers)
        other = TestClient(create_app(self.settings,self.db))
        self.assertEqual(other.get('/api/login/state').status_code,401)
        response = self.client.post('/api/login/start',json={'kind':'qr','data':{'telegram_id':77}},headers=self.headers)
        self.assertEqual(response.status_code,422)
        self.assertEqual(self.client.post('/api/login/start',json={'kind':'qr'}).status_code,403)
        other.close()

    def test_login_password_encrypted_then_removed_and_access_delivered_once(self):
        token = self.db.start_login('phone',{'phone':'+5511999999999'})
        job = self.db.claim_login()
        self.db.finish_login_command(job['id'])
        self.db.enqueue_login(token,'password',{'password':'private-test-password'})
        with self.db.engine.connect() as c:
            self.assertNotIn('private-test-password',c.scalar(select(login_attempts.c.payload_cipher)))
        self.assertEqual(self.db.claim_login()['payload']['password'],'private-test-password')
        with self.db.engine.connect() as c:
            self.assertIsNone(c.scalar(select(login_attempts.c.payload_cipher)))
        self.db.complete_login(job['id'],77,'Ana',None,'test-session')
        self.assertIsNotNone(self.db.take_login_access(token))
        self.assertIsNone(self.db.take_login_access(token))

    def test_expired_login_cannot_create_customer(self):
        token = self.db.start_login('qr',{})
        job = self.db.claim_login()
        self.db.cancel_login(token)
        with self.assertRaises(ValueError):
            self.db.complete_login(job['id'],77,'Ana',None,'test-session')
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(customers)),0)

    def test_invalid_negative_balance_is_rejected_by_database(self):
        user_id, _ = self.register()
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            with self.db.engine.begin() as c:
                c.execute(update(customers).where(customers.c.user_id==user_id).values(credits_available=-1))


class LoginWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_telegram_verified_identity_completes_registration_and_disconnects_transport(self):
        from unittest.mock import AsyncMock, Mock
        db = Mock()
        db.complete_login.return_value = True
        client = Mock()
        client.get_me = AsyncMock(return_value=Obj(id=77,bot=False,first_name='Ana',username='ana'))
        client.disconnect = AsyncMock()
        account = Account('attempt',db,Obj(api_id=1,api_hash='test'),onboarding=True)
        account.client = client
        with patch('cloud.worker.StringSession.save',return_value='test-session'):
            await account.authorized()
        db.complete_login.assert_called_once_with('attempt',77,'Ana','ana','test-session')
        db.save_account.assert_not_called()
        client.disconnect.assert_awaited_once()
        self.assertTrue(account.login_completed)

    async def test_wrong_sender_identity_disconnects_without_saving_its_session(self):
        from unittest.mock import AsyncMock, Mock
        db = Mock()
        db.bind_telegram.side_effect = ValueError('Conta diferente')
        client = Mock()
        client.get_me = AsyncMock(return_value=Obj(id=88,bot=False,first_name='Outra'))
        client.disconnect = AsyncMock()
        account = Account('customer',db,Obj(api_id=1,api_hash='test'))
        account.client = client
        with self.assertRaises(ValueError): await account.authorized()
        client.disconnect.assert_awaited_once()
        self.assertNotIn('session',db.save_account.call_args.kwargs)


if __name__=='__main__': unittest.main()
