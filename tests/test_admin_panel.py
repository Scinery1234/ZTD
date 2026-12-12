"""
The admin panel: usage counts per person and per coach (never content), and
free Premium passes that end on their own.

    python -m pytest tests/test_admin_panel.py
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
from backend.app import app, db, limiter, User, UsageCount  # noqa: E402

limiter.enabled = False
KEY = {'X-Admin-Key': 'admin-k'}


class AdminPanelTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'admin-k'})
        self.env.start()
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        appmod._seen_today.clear()
        appmod._last_pass_sweep[0] = 0
        r = self.client.post('/api/auth/register', json={'name': 'Pat', 'email': 'pat@example.com',
                                                        'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {r.get_json()['token']}"}

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.env.stop()

    def user(self):
        db.session.expire_all()
        return User.query.filter_by(email='pat@example.com').first()

    def usage(self):
        return self.client.get('/api/admin/usage', headers=KEY).get_json()

    def give(self, days=10):
        return self.client.post('/api/admin/premium-pass', headers=KEY,
                                json={'email': 'pat@example.com', 'days': days})

    # --- access ---
    def test_admin_routes_need_the_key(self):
        self.assertEqual(self.client.get('/api/admin/usage').status_code, 403)
        self.assertEqual(self.client.get('/api/admin/usage', headers={'X-Admin-Key': 'nope'}).status_code, 403)
        self.assertEqual(self.client.post('/api/admin/premium-pass', json={'email': 'pat@example.com'}).status_code, 403)
        page = self.client.get('/admin')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'pat@example.com', page.data)   # the page itself holds no data

    # --- usage ---
    def test_coach_messages_voice_and_activity_are_counted_per_person(self):
        uid = self.user().id
        appmod._record_usage(uid, 'coach:cbt')
        appmod._record_usage(uid, 'coach:cbt', voice=True)
        appmod._record_usage(uid, 'assistant')
        self.client.get('/api/auth/me', headers=self.auth)       # any signed-in request = active today
        self.client.get('/api/auth/me', headers=self.auth)
        data = self.usage()
        mods = {m['id']: m for m in data['modules']}
        self.assertEqual(mods['cbt']['messages'], 2)
        self.assertEqual(mods['cbt']['name'], 'CBT Coach')
        self.assertEqual(mods['assistant']['messages'], 1)
        u = data['users'][0]
        self.assertEqual((u['messages'], u['voice_turns'], u['active_days']), (3, 1, 1))
        self.assertEqual(data['summary']['active_7d'], 1)

    def test_usage_holds_counts_never_content(self):
        uid = self.user().id
        appmod._record_usage(uid, 'coach:cbt')
        cols = {c.name for c in UsageCount.__table__.columns}
        self.assertEqual(cols, {'id', 'user_id', 'day', 'feature', 'count'})

    # --- premium pass ---
    def test_pass_gives_premium_for_ten_days_and_shows_on_the_account(self):
        r = self.give()
        self.assertEqual(r.status_code, 200)
        u = self.user()
        self.assertEqual(u.tier, 'premium')
        self.assertAlmostEqual((u.premium_until - datetime.utcnow()).days, 9, delta=1)
        sub = self.client.get('/api/stripe/subscription', headers=self.auth).get_json()
        self.assertEqual(sub['tier'], 'premium')
        self.assertTrue(sub['premium_until'])

    def test_giving_again_extends_it(self):
        self.give()
        first = self.user().premium_until
        self.give()
        self.assertAlmostEqual((self.user().premium_until - first).days, 10, delta=0)

    def test_pass_ends_by_itself_back_to_the_old_plan(self):
        u = self.user()
        u.tier = 'pro'
        db.session.commit()
        self.give()
        u = self.user()
        u.premium_until = datetime.utcnow() - timedelta(minutes=1)
        db.session.commit()
        appmod._last_pass_sweep[0] = 0                         # the sweep runs at most once a minute
        self.client.get('/api/auth/me', headers=self.auth)    # any API request runs the sweep
        u = self.user()
        self.assertEqual((u.tier, u.premium_until, u.pass_prev_tier), ('pro', None, None))

    def test_ending_a_pass_early(self):
        self.give()
        self.client.delete('/api/admin/premium-pass', headers=KEY, json={'email': 'pat@example.com'})
        self.assertEqual((self.user().tier, self.user().premium_until), ('free', None))

    def test_paying_during_a_pass_keeps_premium_after_it_would_have_ended(self):
        self.give()
        u = self.user()
        session = {'metadata': {'tier': 'premium', 'user_id': str(u.id)}, 'subscription': 'sub_1',
                   'client_reference_id': str(u.id), 'id': 'cs_1'}
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
             mock.patch.object(appmod.stripe.Webhook, 'construct_event',
                               return_value={'type': 'checkout.session.completed', 'data': {'object': session}}), \
             mock.patch.object(appmod, '_checkout_user', return_value=u):
            self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})
        u = self.user()
        self.assertEqual((u.tier, u.premium_until), ('premium', None))

    def test_no_pass_for_someone_already_premium(self):
        u = self.user()
        u.tier = 'premium'
        db.session.commit()
        self.assertEqual(self.give().status_code, 409)


if __name__ == '__main__':
    unittest.main()
