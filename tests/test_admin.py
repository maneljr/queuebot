import unittest
from datetime import datetime, timezone

from sqlalchemy import select, update, func
from tests import test_customers as customer_tests
from cloud.database import users, rounds, credit_events, credit_reservations, admin_audit


class AdminTests(unittest.TestCase):
    tearDown=customer_tests.CustomerTests.tearDown
    register=customer_tests.CustomerTests.register
    reserve=customer_tests.CustomerTests.reserve

    def setUp(self):
        customer_tests.CustomerTests.setUp(self)
        self.code='admin-test-'+ 'a'*32
        self.db.bootstrap(self.code)
        response=self.client.post('/api/access',json={'code':self.code},headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.admin=self.db.authenticate(self.client.cookies.get('queuebot_access'))['id']

    def operation(self,reference='admin-test-0001',**extra):
        return {'reference':reference,'reason':'Operação de teste confirmada','confirmed':True,**extra}

    def test_all_admin_routes_require_a_session_and_member_cannot_enter(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/painel',follow_redirects=False).status_code,303)
        paths=['/me','/overview','/customers','/rounds','/credits','/audit','/customers/example','/rounds/example']
        for path in paths:self.assertEqual(self.client.get('/api/admin'+path).status_code,401,path)
        _,access=self.register()
        self.client.cookies.set('queuebot_access',access)
        self.assertEqual(self.client.get('/painel').status_code,403)
        for path in paths:self.assertEqual(self.client.get('/api/admin'+path).status_code,403,path)
        denied=self.client.post('/api/admin/customers/example/credits',json=self.operation(amount=5),headers=self.headers)
        self.assertEqual(denied.status_code,403)

    def test_admin_html_is_private_and_role_is_rechecked(self):
        response=self.client.get('/painel')
        self.assertEqual(response.status_code,200)
        self.assertIn('no-store',response.headers['cache-control'])
        self.assertIn('admin.js',response.text)
        with self.db.engine.begin() as c:c.execute(update(users).where(users.c.id==self.admin).values(is_admin=False))
        self.assertEqual(self.client.get('/api/admin/me').status_code,403)

    def test_empty_overview_and_invalid_period(self):
        response=self.client.get('/api/admin/overview')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['totals']['accounts'],0)
        self.assertEqual(len(response.json()['series']),7)
        self.assertIsNone(response.json()['latency']['event_to_send']['p50'])
        for query in ['start=2026-12-10&end=2026-12-01','start=2026-01-01&end=2026-12-01','start=bad']:
            self.assertEqual(self.client.get('/api/admin/overview?'+query).status_code,422)

    def test_grant_is_atomic_audited_and_idempotent(self):
        user_id,_=self.register()
        path='/api/admin/customers/'+user_id+'/credits'
        payload=self.operation(amount=5)
        first=self.client.post(path,json=payload,headers=self.headers)
        second=self.client.post(path,json=payload,headers=self.headers)
        self.assertEqual(first.status_code,200,first.text)
        self.assertFalse(first.json()['already_applied'])
        self.assertTrue(second.json()['already_applied'])
        self.assertEqual(self.db.customer(user_id)['credits_available'],5)
        with self.db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(credit_events).where(credit_events.c.kind=='grant')),1)
            audit=c.execute(select(admin_audit)).mappings().one()
            self.assertEqual(audit['actor_id'],self.admin)
            self.assertEqual(audit['target_id'],user_id)

    def test_conflicting_reference_cannot_change_balance(self):
        user_id,_=self.register()
        path='/api/admin/customers/'+user_id+'/credits'
        self.client.post(path,json=self.operation(amount=5),headers=self.headers)
        self.assertEqual(self.client.post(path,json=self.operation(amount=7),headers=self.headers).status_code,409)
        self.assertEqual(self.db.customer(user_id)['credits_available'],5)

    def test_mutations_require_csrf_confirmation_and_strict_amount(self):
        user_id,_=self.register()
        path='/api/admin/customers/'+user_id+'/credits'
        self.assertEqual(self.client.post(path,json=self.operation(amount=5)).status_code,403)
        self.assertEqual(self.client.post(path,json=self.operation(amount=5,confirmed=False),headers=self.headers).status_code,422)
        for amount in [-1,0,True,10001,'5']:
            self.assertEqual(self.client.post(path,json=self.operation(amount=amount),headers=self.headers).status_code,422)
        self.assertEqual(self.client.post(path,json=self.operation(amount=5,is_admin=True),headers=self.headers).status_code,422)

    def test_grant_to_unlinked_access_is_rejected(self):
        invitation=self.db.invite('Sem vínculo')
        response=self.client.post('/api/admin/customers/'+invitation['id']+'/credits',json=self.operation(amount=5),headers=self.headers)
        self.assertEqual(response.status_code,409)

    def test_block_revokes_tokens_and_unblock_does_not_restore_old_session(self):
        user_id,access=self.register()
        path='/api/admin/customers/'+user_id+'/access'
        payload=self.operation(blocked=True)
        self.assertEqual(self.client.post(path,json=payload,headers=self.headers).status_code,200)
        self.assertIsNone(self.db.authenticate(access))
        self.assertTrue(self.db.user(user_id)['disabled'])
        self.assertEqual(self.client.post(path,json=self.operation('admin-unblock-0001',blocked=False),headers=self.headers).status_code,200)
        self.assertFalse(self.db.user(user_id)['disabled'])
        self.assertIsNone(self.db.authenticate(access))
        # A delayed replay of the old block request must not block again.
        response=self.client.post(path,json=payload,headers=self.headers)
        self.assertTrue(response.json()['already_applied'])
        self.assertFalse(self.db.user(user_id)['disabled'])

    def test_administrators_cannot_be_blocked(self):
        response=self.client.post('/api/admin/customers/'+self.admin+'/access',json=self.operation(blocked=True),headers=self.headers)
        self.assertEqual(response.status_code,409)
        self.assertFalse(self.db.user(self.admin)['disabled'])

    def test_filters_pagination_and_literal_search(self):
        first,_=self.register(77)
        second,_=self.register(88)
        self.db.grant_credits(first,3,'filter-test')
        response=self.client.get('/api/admin/customers?credit=positive&size=1')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['total'],1)
        self.assertEqual(response.json()['items'][0]['id'],first)
        self.assertEqual(self.client.get('/api/admin/customers?credit=zero').json()['total'],1)
        self.assertEqual(self.client.get('/api/admin/customers?q=%25').json()['total'],0)
        self.assertEqual(self.client.get('/api/admin/customers?page=0').status_code,422)
        self.assertEqual(self.client.get('/api/admin/customers?order=malicious').status_code,422)

    def test_no_secret_or_contact_phone_is_returned(self):
        user_id,_=self.register()
        self.db.set_contact_preference(user_id,True,phone='5511999999999')
        for path in ['/customers','/customers/'+user_id,'/overview','/credits','/audit']:
            response=self.client.get('/api/admin'+path)
            self.assertEqual(response.status_code,200,response.text)
            for secret in ['5511999999999','phone_cipher','session_cipher','invite_hash','test-session']:
                self.assertNotIn(secret,response.text)

    def test_period_counts_confirmations_by_event_day_not_prepare_day(self):
        first,_=self.register(77)
        second,_=self.register(88)
        self.db.grant_credits(first,1,'test-real')
        real=self.reserve(first)
        simulation=self.reserve(second,send=False)
        begin=datetime(2026,12,1,3,tzinfo=timezone.utc).timestamp()
        event=datetime.fromtimestamp(begin+300,timezone.utc).isoformat()
        self.db.update_round(real,status='confirmed',event_at=event,event_to_send_ms=1.5,send_to_ack_ms=20)
        self.db.update_round(simulation,status='simulated')
        with self.db.engine.begin() as c:
            c.execute(update(users).where(users.c.id==first).values(created_at=begin-1))
            c.execute(update(users).where(users.c.id==second).values(created_at=begin+1))
            c.execute(update(rounds).where(rounds.c.id==real).values(created_at=begin-100))
            c.execute(update(rounds).where(rounds.c.id==simulation).values(created_at=begin+200))
        response=self.client.get('/api/admin/overview?start=2026-12-01&end=2026-12-01')
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data['period_metrics'],{'signups':1,'participants':1,'prepared':1,'real':0,'simulations':1,'confirmed':1})
        self.assertEqual(data['series'][0],{'date':'2026-12-01','signups':1,'real':0,'simulation':1,'confirmed':1})
        self.assertEqual(data['latency']['event_to_send']['p50'],1.5)

    def make_review(self):
        user_id,_=self.register()
        self.db.grant_credits(user_id,1,'review-credit')
        round_id=self.reserve(user_id)
        self.db.update_round(round_id,status='uncertain')
        return user_id,round_id

    def test_review_queue_includes_old_reservations_outside_date_filter(self):
        _,round_id=self.make_review()
        with self.db.engine.begin() as c:c.execute(update(rounds).where(rounds.c.id==round_id).values(created_at=1))
        response=self.client.get('/api/admin/rounds?status=review&start=2026-12-01&end=2026-12-01')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['total'],1)

    def test_refund_resolution_is_once_and_opposite_decision_rejected(self):
        user_id,round_id=self.make_review()
        path='/api/admin/rounds/'+round_id+'/resolve'
        payload=self.operation(sent=False)
        first=self.client.post(path,json=payload,headers=self.headers)
        second=self.client.post(path,json=payload,headers=self.headers)
        self.assertEqual(first.status_code,200,first.text)
        self.assertTrue(second.json()['already_applied'])
        self.assertEqual(self.db.customer(user_id)['credits_available'],1)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],0)
        self.assertEqual(self.client.post(path,json=self.operation('opposite-0001',sent=True),headers=self.headers).status_code,409)
        self.assertEqual(self.db.history(user_id)[0]['status'],'uncertain')

    def test_confirmed_after_review_consumes_reservation(self):
        user_id,round_id=self.make_review()
        response=self.client.post('/api/admin/rounds/'+round_id+'/resolve',json=self.operation(sent=True),headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.db.customer(user_id)['credits_available'],0)
        self.assertEqual(self.db.customer(user_id)['credits_reserved'],0)
        self.assertEqual(self.client.get('/api/admin/audit').json()['total'],1)

    def test_fast_unblock_still_changes_old_connection_generation(self):
        user_id,_=self.register()
        self.assertIsNone(self.db.user(user_id)['admin_block_id'])
        path='/api/admin/customers/'+user_id+'/access'
        self.client.post(path,json=self.operation(blocked=True),headers=self.headers)
        block_id=self.db.user(user_id)['admin_block_id']
        self.assertIsNotNone(block_id)
        self.client.post(path,json=self.operation('admin-unblock-0001',blocked=False),headers=self.headers)
        self.assertEqual(self.db.user(user_id)['admin_block_id'],block_id)
        self.assertFalse(self.db.user(user_id)['disabled'])


class AdminWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_connection_is_revoked_even_after_fast_unblock(self):
        import asyncio
        from types import SimpleNamespace as Obj
        from unittest.mock import Mock, AsyncMock
        from cloud.worker import Worker
        db=Mock()
        db.user.return_value={'disabled':False,'admin_block_id':'new-block'}
        worker=Worker(Obj(),db)
        account=Obj(admin_block_id=None,lock=asyncio.Lock(),disconnect=AsyncMock(),client=None,runner=None)
        worker.accounts['customer']=account
        await worker.housekeeping()
        account.disconnect.assert_awaited_once_with(revoke=True)
        self.assertNotIn('customer',worker.accounts)


if __name__=='__main__':unittest.main()
