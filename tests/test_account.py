"""
Account page routes: change name, password and email; open Stripe billing.

    python -m pytest tests/test_account.py
"""
import os
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User  # noqa: E402

limiter.enabled = False


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.auth = self.register('me@example.com')
        self.sent = []
        self.p = mock.patch.object(appmod, '_send_email_result',
                                   side_effect=lambda to, s, h: (self.sent.append(to) or (True, None)))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def register(self, email):
        res = self.client.post('/api/auth/register', json={
            'name': 'Me', 'email': email, 'password': 'password123'})
        return {'Authorization': f"Bearer {res.get_json()['access_token']}"}

    def me(self):
        return User.query.filter_by(id=1).first()

    # name
    def test_change_name(self):
        res = self.client.patch('/api/auth/me', json={'name': '  Sam  '}, headers=self.auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['name'], 'Sam')

    def test_blank_or_long_name_refused(self):
        self.assertEqual(self.client.patch('/api/auth/me', json={'name': ' '}, headers=self.auth).status_code, 400)
        self.assertEqual(self.client.patch('/api/auth/me', json={'name': 'x' * 101}, headers=self.auth).status_code, 400)

    # password
    def test_change_password(self):
        bad = self.client.post('/api/auth/change-password',
                               json={'current_password': 'wrong', 'new_password': 'newpassword1'}, headers=self.auth)
        self.assertEqual(bad.status_code, 401)
        short = self.client.post('/api/auth/change-password',
                                 json={'current_password': 'password123', 'new_password': 'short'}, headers=self.auth)
        self.assertEqual(short.status_code, 400)
        ok = self.client.post('/api/auth/change-password',
                              json={'current_password': 'password123', 'new_password': 'newpassword1'}, headers=self.auth)
        self.assertEqual(ok.status_code, 200)
        login = self.client.post('/api/auth/login', json={'email': 'me@example.com', 'password': 'newpassword1'})
        self.assertEqual(login.status_code, 200)
        old = self.client.post('/api/auth/login', json={'email': 'me@example.com', 'password': 'password123'})
        self.assertEqual(old.status_code, 401)

    # email
    def test_change_email_needs_password_and_resets_verification(self):
        u = self.me(); u.email_verified = True; db.session.commit()
        bad = self.client.post('/api/auth/change-email', json={'email': 'new@example.com', 'password': 'x'}, headers=self.auth)
        self.assertEqual(bad.status_code, 401)
        res = self.client.post('/api/auth/change-email',
                               json={'email': ' New@Example.com ', 'password': 'password123'}, headers=self.auth)
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['user']['email'], 'new@example.com')
        self.assertFalse(body['user']['email_verified'])
        self.assertTrue(body['verification_sent'])
        self.assertEqual(self.sent[-1], 'new@example.com')

    def test_change_email_rejects_taken_or_invalid(self):
        self.register('other@example.com')
        taken = self.client.post('/api/auth/change-email',
                                 json={'email': 'other@example.com', 'password': 'password123'}, headers=self.auth)
        self.assertEqual(taken.status_code, 409)
        invalid = self.client.post('/api/auth/change-email',
                                   json={'email': 'not-an-email', 'password': 'password123'}, headers=self.auth)
        self.assertEqual(invalid.status_code, 400)

    # billing
    def test_billing_portal(self):
        with mock.patch.object(appmod.stripe, 'api_key', None):
            self.assertEqual(self.client.post('/api/stripe/billing-portal', headers=self.auth).status_code, 503)
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'):
            self.assertEqual(self.client.post('/api/stripe/billing-portal', headers=self.auth).status_code, 404)
            u = self.me(); u.stripe_customer_id = 'cus_1'; db.session.commit()
            fake = mock.Mock(url='https://billing.stripe.com/session/abc')
            with mock.patch.object(appmod.stripe.billing_portal.Session, 'create', return_value=fake) as create:
                res = self.client.post('/api/stripe/billing-portal', headers=self.auth)
            self.assertEqual(res.get_json()['url'], 'https://billing.stripe.com/session/abc')
            self.assertEqual(create.call_args.kwargs['customer'], 'cus_1')


if __name__ == '__main__':
    unittest.main()
