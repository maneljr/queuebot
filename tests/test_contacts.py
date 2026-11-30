import unittest
import time
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
from sqlalchemy import select, func, update
from sqlalchemy.exc import IntegrityError

from tests import test_customers as customer_tests
from cloud.contact import CONSENT_TEXT, CONSENT_VERSION
from cloud.database import (contact_preferences, contact_events, login_contact_choices,
                            login_attempts, customers, heartbeat)
from cloud.worker import Account


class ContactTests(unittest.TestCase):
    setUp = customer_tests.CustomerTests.setUp
    tearDown = customer_tests.CustomerTests.tearDown

    def login(self, consent=False, phone='5511999999999'):
        token = self.db.start_login('qr', {}, marketing_consent=consent)
        job = self.db.claim_login()
        self.db.complete_login(job['id'], 77, 'Cliente de teste', 'cliente_teste', 'test-session', phone=phone)
        access = self.db.take_login_access(token)
        user_id = self.db.authenticate(access)['id']
        return user_id, access

    def test_unchecked_signup_does_not_save_phone(self):
        user_id, _ = self.login()
        self.assertEqual(self.db.contact_preference(user_id), {'consent':False,'phone_available':False})
        with self.db.engine.connect() as c:
            self.assertIsNone(c.scalar(select(contact_preferences.c.phone_cipher)))

    def test_opt_in_saves_only_verified_phone_encrypted_with_dated_evidence(self):
        user_id, access = self.login(True)
        with self.db.engine.connect() as c:
            preference = c.execute(select(contact_preferences)).mappings().one()
            self.assertNotIn('5511999999999', preference['phone_cipher'])
            self.assertEqual(self.db.unseal(preference['phone_cipher']), '+5511999999999')
            self.assertTrue(preference['granted_at'])
            event = c.execute(select(contact_events)).mappings().one()
            self.assertEqual(event['consent_version'], CONSENT_VERSION)
            self.assertEqual(event['consent_text'], CONSENT_TEXT)
            self.assertTrue(event['consent'])
            self.assertNotIn('5511999999999', str(event))
        self.client.cookies.set('queuebot_access', access)
        state = self.client.get('/api/state')
        self.assertEqual(state.json()['contact_preferences'], {'consent':True,'phone_available':True})
        self.assertNotIn('5511999999999', state.text)
        self.assertNotIn('phone_cipher', state.text)

    def test_failed_or_unfinished_login_does_not_create_marketing_contact(self):
        token = self.db.start_login('phone', {'phone':'+5511999999999'}, marketing_consent=True)
        job = self.db.claim_login()
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(contact_preferences)), 0)
        self.db.cancel_login(token)
        with self.assertRaises(ValueError):
            self.db.complete_login(job['id'],77,'Teste',None,'test-session',phone='5511999999999')
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(contact_events)), 0)

    def test_opt_in_works_if_telegram_does_not_supply_phone(self):
        user_id, _ = self.login(True, phone=None)
        self.assertEqual(self.db.contact_preference(user_id), {'consent':True,'phone_available':False})

    def test_invalid_verified_phone_is_not_persisted(self):
        user_id, _ = self.login(True, phone='not-a-phone')
        self.assertFalse(self.db.contact_preference(user_id)['phone_available'])

    def test_withdrawal_removes_phone_even_when_worker_is_offline(self):
        user_id, access = self.login(True)
        self.client.cookies.set('queuebot_access', access)
        with self.db.engine.begin() as c:
            c.execute(update(heartbeat).values(seen_at=0))
        response = self.client.post('/api/contact-preferences',json={'consent':False},headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()['contact_preferences']['phone_available'])
        with self.db.engine.connect() as c:
            preference = c.execute(select(contact_preferences)).mappings().one()
            self.assertIsNone(preference['phone_cipher'])
            self.assertFalse(preference['consent'])
            self.assertTrue(preference['withdrawn_at'])
            self.assertEqual(c.scalars(select(contact_events.c.consent).order_by(contact_events.c.occurred_at)).all(), [True,False])

    def test_duplicate_preferences_do_not_duplicate_consent_events(self):
        user_id, _ = self.login(True)
        self.db.set_contact_preference(user_id,True,phone='5511999999999')
        self.db.set_contact_preference(user_id,False)
        self.db.set_contact_preference(user_id,False)
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(contact_events)),2)

    def test_returning_login_does_not_silently_withdraw_existing_consent(self):
        user_id, _ = self.login(True)
        self.login(False)
        self.assertTrue(self.db.contact_preference(user_id)['consent'])

    def test_pending_choice_can_be_changed_before_identity_confirmation(self):
        token = self.db.start_login('qr',{},marketing_consent=True)
        job = self.db.claim_login()
        self.db.set_login_contact_choice(token, False)
        self.db.complete_login(job['id'],77,'Teste',None,'test-session',phone='5511999999999')
        user_id=self.db.authenticate(self.db.take_login_access(token))['id']
        self.assertFalse(self.db.contact_preference(user_id)['phone_available'])
        with self.assertRaises(ValueError): self.db.set_login_contact_choice(token,True)

    def test_contact_preference_requires_own_authentication_and_csrf_header(self):
        self.assertEqual(self.client.post('/api/contact-preferences',json={'consent':False},headers=self.headers).status_code,401)
        _, access=self.login(True)
        self.client.cookies.set('queuebot_access',access)
        self.assertEqual(self.client.post('/api/contact-preferences',json={'consent':False}).status_code,403)
        self.assertEqual(self.client.post('/api/contact-preferences',json={'consent':False,'phone':'spoofed'},headers=self.headers).status_code,422)

    def test_browser_cannot_supply_phone_or_change_version_for_opt_in(self):
        _, access=self.login()
        self.client.cookies.set('queuebot_access',access)
        response=self.client.post('/api/commands',json={'kind':'contact','data':{'consent':True,'phone':'+5511999999999'}},headers=self.headers)
        self.assertEqual(response.status_code,422)
        response=self.client.post('/api/commands',json={'kind':'contact','data':{'consent':True}},headers=self.headers)
        self.assertEqual(response.status_code,202)
        job=self.db.claim()
        self.assertEqual(job['payload']['consent_version'],CONSENT_VERSION)
        self.assertEqual(job['payload']['consent_text'],CONSENT_TEXT)

    def test_signup_requires_real_boolean_and_choice_is_cookie_isolated(self):
        bad=self.client.post('/api/login/start',json={'kind':'qr','marketing_consent':'yes'},headers=self.headers)
        self.assertEqual(bad.status_code,422)
        self.client.post('/api/login/start',json={'kind':'qr','marketing_consent':True},headers=self.headers)
        other=TestClient(self.client.app)
        response=other.post('/api/login/contact-choice',json={'consent':False},headers=self.headers)
        self.assertEqual(response.status_code,409)
        self.assertTrue(self.client.get('/api/login/state').json()['contact_consent'])
        other.close()

    def test_declining_contact_does_not_reduce_welcome_credits(self):
        self.db.signup_credits=15
        user_id,_=self.login(False)
        self.assertEqual(self.db.customer(user_id)['credits_available'],15)

    def test_database_rejects_phone_storage_without_consent(self):
        self.login(False)
        with self.assertRaises(IntegrityError):
            with self.db.engine.begin() as c:
                c.execute(update(contact_preferences).values(phone_cipher='not-allowed'))

    def test_expired_login_choices_are_purged_without_deleting_customer_preferences(self):
        self.login(True)
        self.db.start_login('qr',{},marketing_consent=True)
        with self.db.engine.begin() as c:
            c.execute(update(login_attempts).values(expires_at=0))
        self.db.maintenance()
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(login_contact_choices)),0)
            self.assertEqual(c.scalar(select(func.count()).select_from(contact_preferences)),1)


class ContactWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_contact_command_uses_phone_of_authenticated_account(self):
        db=Mock()
        db.set_contact_preference.return_value={'consent':True,'phone_available':True}
        client=Mock()
        client.is_connected.return_value=True
        client.is_user_authorized=AsyncMock(return_value=True)
        account=Account('customer',db,Obj(api_id=1,api_hash='test'))
        account.client=client
        account.me=Obj(id=77,phone='5511999999999')
        result=await account.execute('contact',{'consent':True,'consent_version':CONSENT_VERSION,'consent_text':CONSENT_TEXT})
        self.assertEqual(result,{'contact_preferences':{'consent':True,'phone_available':True}})
        db.set_contact_preference.assert_called_once_with('customer',True,phone='5511999999999',version=CONSENT_VERSION,wording=CONSENT_TEXT)


if __name__=='__main__':unittest.main()
