"""
Tester list: add an email in the admin panel and that person's 10-day
Premium pass starts the first time they sign up or sign in.

    python -m pytest tests/test_tester_pass.py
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
from backend.app import app, db, limiter, User, TesterInvite  # noqa: E402

limiter.enabled = False
KEY = {'X-Admin-Key': 'admin-k'}


class TesterPassTests(unittest.TestCase):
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

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.env.stop()

    def add(self, email, days=10):
        return self.client.post('/api/admin/testers', headers=KEY, json={'email': email, 'days': days})

    def register(self, email):
        return self.client.post('/api/auth/register', json={'name': 'Sam', 'email': email, 'password': 'password123'})

    def get_user(self, email):
        db.session.expire_all()
        return User.query.filter_by(email=email).first()

    def list_testers(self):
        return {t['email']: t for t in self.client.get('/api/admin/testers', headers=KEY).get_json()['testers']}

    def test_tester_without_daily_tips(self):
        self.client.post('/api/admin/testers', headers=KEY, json={'email': 'quiet@example.com', 'tips': False})
        self.assertFalse(self.list_testers()['quiet@example.com']['tips'])
        self.register('quiet@example.com')
        u = self.get_user('quiet@example.com')
        self.assertEqual(u.tier, 'premium')
        self.assertTrue(u.trial_emails_off)
        sent = []
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'x'}), \
             mock.patch.object(appmod, '_send_email_result', side_effect=lambda *a, **k: sent.append(a) or (True, None)):
            appmod.send_due_trial_emails()
        self.assertEqual(sent, [])
        # The default still sends them
        self.add('chatty@example.com')
        self.assertTrue(self.list_testers()['chatty@example.com']['tips'])
        self.register('chatty@example.com')
        self.assertFalse(self.get_user('chatty@example.com').trial_emails_off)

    def test_needs_admin_key(self):
        self.assertEqual(self.client.get('/api/admin/testers').status_code, 403)
        self.assertEqual(self.client.post('/api/admin/testers', json={'email': 'a@b.com'}).status_code, 403)

    def test_adding_does_not_start_the_pass(self):
        self.assertEqual(self.add('New@Example.com ').status_code, 200)
        t = self.list_testers()['new@example.com']
        self.assertEqual(t['status'], 'waiting')
        self.assertFalse(t['has_account'])
        self.assertIsNone(t['premium_until'])

    def test_pass_starts_on_sign_up(self):
        self.add('new@example.com')
        r = self.register('new@example.com')
        self.assertEqual(r.get_json()['user']['tier'], 'premium')
        u = self.get_user('new@example.com')
        self.assertEqual(u.pass_prev_tier, 'free')
        self.assertAlmostEqual((u.premium_until - datetime.utcnow()).total_seconds(), 10 * 86400, delta=120)
        self.assertEqual(self.list_testers()['new@example.com']['status'], 'active')

    def test_pass_starts_on_sign_in_for_existing_account(self):
        self.register('old@example.com')
        self.add('old@example.com')
        self.assertEqual(self.get_user('old@example.com').tier, 'free')
        self.assertEqual(self.list_testers()['old@example.com']['status'], 'waiting')
        r = self.client.post('/api/auth/login', json={'email': 'old@example.com', 'password': 'password123'})
        self.assertEqual(r.get_json()['user']['tier'], 'premium')

    def test_pass_starts_on_app_load_when_already_signed_in(self):
        token = self.register('live@example.com').get_json()['token']
        self.add('live@example.com')
        r = self.client.get('/api/auth/me', headers={'Authorization': f'Bearer {token}'})
        self.assertEqual(r.get_json()['tier'], 'premium')

    def test_pass_is_used_once(self):
        self.add('once@example.com')
        self.register('once@example.com')
        until = self.get_user('once@example.com').premium_until
        for _ in range(3):
            self.client.post('/api/auth/login', json={'email': 'once@example.com', 'password': 'password123'})
        self.assertEqual(self.get_user('once@example.com').premium_until, until)
        self.assertEqual(self.add('once@example.com').status_code, 409)

    def test_pass_ends_on_its_own(self):
        self.add('end@example.com')
        self.register('end@example.com')
        u = self.get_user('end@example.com')
        u.premium_until = datetime.utcnow() - timedelta(minutes=1)
        db.session.commit()
        appmod._last_pass_sweep[0] = 0
        self.client.get('/api/health')
        self.assertEqual(self.get_user('end@example.com').tier, 'free')
        self.assertEqual(self.list_testers()['end@example.com']['status'], 'ended')
        # signing in again doesn't restart it
        self.client.post('/api/auth/login', json={'email': 'end@example.com', 'password': 'password123'})
        self.assertEqual(self.get_user('end@example.com').tier, 'free')

    def test_paid_premium_is_left_alone(self):
        self.register('paid@example.com')
        u = self.get_user('paid@example.com')
        u.tier = 'premium'
        db.session.commit()
        self.add('paid@example.com')
        self.client.post('/api/auth/login', json={'email': 'paid@example.com', 'password': 'password123'})
        u = self.get_user('paid@example.com')
        self.assertEqual(u.tier, 'premium')
        self.assertIsNone(u.premium_until)

    def test_remove_before_sign_in(self):
        self.add('gone@example.com')
        self.client.delete('/api/admin/testers', headers=KEY, json={'email': 'gone@example.com'})
        self.assertEqual(TesterInvite.query.count(), 0)
        self.assertEqual(self.register('gone@example.com').get_json()['user']['tier'], 'free')

    def test_invalid_email_rejected(self):
        self.assertEqual(self.add('not-an-email').status_code, 400)


if __name__ == '__main__':
    unittest.main()
