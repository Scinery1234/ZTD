"""
The free 30-day Premium month offered at the end of /plan: a card through
Stripe Checkout with a 30-day trial, the account made for people without
one, a "set your password" email, a reminder 3 days before the first
charge, and one trial per person.

    python -m pytest tests/test_plan_trial.py
"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User, Goal, Task  # noqa: E402
from itsdangerous import URLSafeTimedSerializer  # noqa: E402

limiter.enabled = False

PLAN = {'name': 'Sam', 'areas': ['Health'], 'focuses': [{
    'area': 'Health', 'aspiration': 'I have more energy', 'why': '', 'focus': 'Walk three times a week',
    'kind': 'goal', 'milestones': ['Walk 5 km'], 'habit': 'A 10-minute walk', 'frequency': 'daily',
    'small': 'Walk to the letterbox', 'obstacle': 'forget', 'if_then': 'If I forget, I walk after lunch.',
    'first_step': {'text': 'Find my shoes', 'date': '2027-01-04', 'time': ''}}]}


class _Obj(dict):
    """Stripe objects work as dicts and with attribute access."""
    __getattr__ = dict.get


class PlanTrialTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            mock.patch.dict(os.environ, {'STRIPE_PREMIUM_PRICE_ID': 'price_prem', 'STRIPE_WEBHOOK_SECRET': 'whsec'}),
            mock.patch.object(appmod.stripe, 'api_key', 'sk_test'),
            mock.patch.object(appmod.stripe.Price, 'retrieve',
                              return_value=_Obj(unit_amount=1900, currency='aud', recurring={'interval': 'month'})),
            mock.patch.object(appmod.stripe.Customer, 'create', return_value=_Obj(id='cus_1')),
            mock.patch.object(appmod.stripe.Subscription, 'retrieve', return_value=_Obj(trial_end=None)),
        ]
        for p in self.patches:
            p.start()
        self.checkout = mock.patch.object(appmod.stripe.checkout.Session, 'create',
                                          return_value=_Obj(url='https://checkout.stripe.test/s', id='cs_1'))
        self.checkout_mock = self.checkout.start()
        self.sent = []
        self.mail = mock.patch.object(appmod, '_send_email',
                                      side_effect=lambda to, subj, html: self.sent.append((to, subj, html)) or True)
        self.mail.start()
        appmod._price_text_cache.clear()
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()
        for p in self.patches + [self.checkout, self.mail]:
            p.stop()

    def webhook(self, user, new_account='1'):
        session = {'metadata': {'tier': 'premium', 'user_id': str(user.id), 'kind': 'plan_trial',
                                'new_account': new_account},
                   'subscription': 'sub_1', 'customer': user.stripe_customer_id, 'id': 'cs_1'}
        with mock.patch.object(appmod.stripe.Webhook, 'construct_event',
                               return_value={'type': 'checkout.session.completed', 'data': {'object': session}}):
            return self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})

    def test_offer_shows_price_from_stripe(self):
        offer = self.client.get('/api/plan').get_json()['trial_offer']
        self.assertTrue(offer['available'])
        self.assertEqual(offer['days'], 30)
        self.assertEqual(offer['price'], 'A$19 a month')

    def test_signed_out_start_makes_account_sets_up_plan_and_opens_checkout(self):
        r = self.client.post('/api/plan/trial', json={**PLAN, 'email': 'Sam@Example.com'})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual(d['url'], 'https://checkout.stripe.test/s')
        self.assertTrue(d['token'] and d['new_account'])
        u = User.query.filter_by(email='sam@example.com').first()
        self.assertEqual((u.name, u.tier), ('Sam', 'free'))     # Premium only once the card is in
        self.assertEqual(Goal.query.filter_by(user_id=u.id).count(), 1)
        self.assertEqual(Task.query.filter_by(user_id=u.id).count(), 2)
        kw = self.checkout_mock.call_args.kwargs
        self.assertEqual(kw['mode'], 'subscription')
        self.assertEqual(kw['payment_method_collection'], 'always')
        self.assertEqual(kw['subscription_data']['trial_period_days'], 30)
        self.assertEqual(kw['line_items'][0]['price'], 'price_prem')
        self.assertEqual(kw['metadata']['kind'], 'plan_trial')
        # The token signs them in.
        me = self.client.get('/api/auth/me', headers={'Authorization': f"Bearer {d['token']}"})
        self.assertEqual(me.get_json()['email'], 'sam@example.com')

    def test_existing_account_must_sign_in_first(self):
        self.client.post('/api/auth/register', json={'name': 'Al', 'email': 'al@example.com', 'password': 'password123'})
        r = self.client.post('/api/plan/trial', json={**PLAN, 'email': 'al@example.com'})
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.get_json()['sign_in'])
        self.checkout_mock.assert_not_called()

    def test_card_added_starts_premium_and_emails_pass_with_set_password_link(self):
        self.client.post('/api/plan/trial', json={**PLAN, 'email': 'sam@example.com'})
        u = User.query.filter_by(email='sam@example.com').first()
        self.webhook(u)
        u = User.query.filter_by(email='sam@example.com').first()
        self.assertEqual(u.tier, 'premium')
        self.assertIsNotNone(u.card_trial_at)
        self.assertAlmostEqual((u.card_trial_ends - u.card_trial_at).days, 30, delta=1)
        to, subj, html = self.sent[-1]
        self.assertEqual(to, 'sam@example.com')
        self.assertIn('Premium', subj)
        self.assertIn('Set your password', html)
        self.assertIn('A$19 a month', html)
        # The set-password link works after the usual 1-hour reset window.
        token = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).dumps('sam@example.com', salt='pw-set')
        r = self.client.post('/api/auth/reset-password', json={'token': token, 'password': 'newpassword1'})
        self.assertEqual(r.status_code, 200)
        r = self.client.post('/api/auth/login', json={'email': 'sam@example.com', 'password': 'newpassword1'})
        self.assertEqual(r.status_code, 200)

    def test_signed_in_free_user_no_new_account_no_password_link(self):
        r = self.client.post('/api/auth/register', json={'name': 'Al', 'email': 'al@example.com', 'password': 'password123'})
        auth = {'Authorization': f"Bearer {r.get_json()['token']}"}
        self.assertTrue(self.client.get('/api/plan', headers=auth).get_json()['trial_offer']['available'])
        r = self.client.post('/api/plan/trial', headers=auth, json=PLAN)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()['new_account'])
        u = User.query.filter_by(email='al@example.com').first()
        self.webhook(u, new_account='0')
        self.assertNotIn('Set your password', self.sent[-1][2])

    def test_one_trial_per_person_and_not_for_payers(self):
        self.client.post('/api/plan/trial', json={**PLAN, 'email': 'sam@example.com'})
        u = User.query.filter_by(email='sam@example.com').first()
        self.webhook(u)
        login = self.client.post('/api/auth/login', json={'email': 'sam@example.com', 'password': 'x'})
        self.assertNotEqual(login.status_code, 200)
        from flask_jwt_extended import create_access_token
        auth = {'Authorization': f"Bearer {create_access_token(identity=str(u.id))}"}
        self.assertFalse(self.client.get('/api/plan', headers=auth).get_json()['trial_offer']['available'])
        self.assertEqual(self.client.post('/api/plan/trial', headers=auth, json=PLAN).status_code, 409)

    def test_ended_free_pass_holders_can_still_try(self):
        r = self.client.post('/api/auth/register', json={'name': 'Kia', 'email': 'k@example.com', 'password': 'password123'})
        u = User.query.filter_by(email='k@example.com').first()
        u.trial_started_at = datetime.utcnow() - timedelta(days=20)    # had the 10-day pass
        db.session.commit()
        auth = {'Authorization': f"Bearer {r.get_json()['token']}"}
        self.assertTrue(self.client.get('/api/plan', headers=auth).get_json()['trial_offer']['available'])

    def test_reminder_three_days_before_once(self):
        self.client.post('/api/plan/trial', json={**PLAN, 'email': 'sam@example.com'})
        u = User.query.filter_by(email='sam@example.com').first()
        self.webhook(u)
        n = len(self.sent)
        now = datetime.utcnow()
        self.assertEqual(appmod.send_card_trial_reminders(now), 0)                       # too early
        self.assertEqual(appmod.send_card_trial_reminders(now + timedelta(days=27, hours=1)), 1)
        self.assertEqual(appmod.send_card_trial_reminders(now + timedelta(days=28)), 0)   # once
        self.assertIn('ends in 3 days', self.sent[n][1])

    def test_no_reminder_after_cancelling(self):
        self.client.post('/api/plan/trial', json={**PLAN, 'email': 'sam@example.com'})
        u = User.query.filter_by(email='sam@example.com').first()
        self.webhook(u)
        with mock.patch.object(appmod.stripe.Webhook, 'construct_event',
                               return_value={'type': 'customer.subscription.deleted',
                                             'data': {'object': {'id': 'sub_1', 'metadata': {}}}}):
            self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})
        u = User.query.filter_by(email='sam@example.com').first()
        self.assertEqual(u.tier, 'free')
        self.assertEqual(appmod.send_card_trial_reminders(datetime.utcnow() + timedelta(days=27, hours=1)), 0)

    def test_not_offered_when_stripe_not_set_up(self):
        with mock.patch.dict(os.environ, {'STRIPE_PREMIUM_PRICE_ID': ''}):
            self.assertFalse(self.client.get('/api/plan').get_json()['trial_offer']['available'])
            self.assertEqual(self.client.post('/api/plan/trial', json={**PLAN, 'email': 'a@b.co'}).status_code, 503)


if __name__ == '__main__':
    unittest.main()
