"""
Verifying an email signs the person in the first time only, so a link opened
in another browser (e.g. the phone's default browser) lands in the app. Later
clicks of the same link, which works for 24 hours, get no session.

    python -m pytest tests/test_verify_signs_in.py
"""
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter  # noqa: E402

limiter.enabled = False


class VerifySignsInTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        os.environ.pop('RESEND_API_KEY', None)
        self.client.post('/api/auth/register', json={
            'name': 'E', 'email': 'person@example.com', 'password': 'password123'})
        self.token = appmod._make_signed_token('person@example.com', 'email-verify')

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_first_verification_returns_a_working_session(self):
        res = self.client.get(f'/api/auth/verify-email?token={self.token}')
        body = res.get_json()
        self.assertEqual(res.status_code, 200)
        self.assertFalse(body['already_verified'])
        self.assertTrue(body['token'])
        self.assertEqual(body['user']['email'], 'person@example.com')
        me = self.client.get('/api/auth/me', headers={'Authorization': f"Bearer {body['token']}"})
        self.assertEqual(me.status_code, 200)

    def test_later_clicks_get_no_session(self):
        self.client.get(f'/api/auth/verify-email?token={self.token}')
        body = self.client.get(f'/api/auth/verify-email?token={self.token}').get_json()
        self.assertTrue(body['already_verified'])
        self.assertNotIn('token', body)
        self.assertNotIn('access_token', body)


if __name__ == '__main__':
    unittest.main()
