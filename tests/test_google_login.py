"""
Continue with Google: start sends people to Google with a signed state;
the callback signs in an existing account or makes a verified new one;
the page swaps a short-lived code for a sign-in token.

    python -m pytest tests/test_google_login.py
"""
import json
import os
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlparse, parse_qs

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User, Hat  # noqa: E402

limiter.enabled = False
ENV = {'GOOGLE_CLIENT_ID': 'cid.apps.googleusercontent.com', 'GOOGLE_CLIENT_SECRET': 'sec',
       'FRONTEND_URL': 'https://www.madehappen.com', 'BACKEND_URL': 'https://api.madehappen.com'}


class GoogleLoginTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()
        self.mail = mock.patch.object(appmod, '_send_email', return_value=True)
        self.mail.start()
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()
        self.mail.stop()
        self.env.stop()

    def start(self, next_='/plan', src='www.google.com'):
        r = self.client.get(f'/api/auth/google/start?next={next_}&src={src}')
        self.assertEqual(r.status_code, 302)
        q = parse_qs(urlparse(r.headers['Location']).query)
        return q

    def callback(self, state, identity=('sam@example.com', 'Sam Lee')):
        with mock.patch.object(appmod, '_google_identity', return_value=identity):
            r = self.client.get(f'/api/auth/google/callback?code=abc&state={state}')
        self.assertEqual(r.status_code, 302)
        return r.headers['Location']

    def test_start_asks_google_for_name_and_email_only(self):
        q = self.start()
        self.assertEqual(q['client_id'], [ENV['GOOGLE_CLIENT_ID']])
        self.assertEqual(q['scope'], ['openid email profile'])
        self.assertEqual(q['redirect_uri'], ['https://api.madehappen.com/api/auth/google/callback'])

    def test_new_google_user_gets_verified_account_and_signs_in(self):
        q = self.start()
        loc = self.callback(q['state'][0])
        self.assertTrue(loc.startswith('https://www.madehappen.com/plan?google_code='))
        code = parse_qs(urlparse(loc).query)['google_code'][0]
        u = User.query.filter_by(email='sam@example.com').first()
        self.assertTrue(u.email_verified)
        self.assertEqual((u.name, u.signup_source), ('Sam Lee', 'google'))
        self.assertEqual(Hat.query.filter_by(user_id=u.id).count(), 1)
        r = self.client.post('/api/auth/google/exchange', json={'code': code})
        tok = r.get_json()['token']
        me = self.client.get('/api/auth/me', headers={'Authorization': f'Bearer {tok}'}).get_json()
        self.assertEqual(me['email'], 'sam@example.com')

    def test_existing_account_signs_in_and_is_verified(self):
        self.client.post('/api/auth/register', json={'name': 'Al', 'email': 'al@example.com', 'password': 'password123'})
        q = self.start(next_='/app')
        loc = self.callback(q['state'][0], ('AL@example.com', 'Al'))
        self.assertIn('/app?google_code=', loc)
        self.assertEqual(User.query.count(), 1)
        self.assertTrue(User.query.first().email_verified)

    def test_bad_or_cancelled(self):
        self.assertIn('google_error=expired', self.callback('not-a-state'))
        q = self.start()
        r = self.client.get(f"/api/auth/google/callback?error=access_denied&state={q['state'][0]}")
        self.assertIn('/plan?google_error=cancelled', r.headers['Location'])
        self.assertEqual(self.client.post('/api/auth/google/exchange', json={'code': 'x'}).status_code, 400)
        r = self.client.get('/api/auth/google/start?next=https://evil.example')
        self.assertIn('accounts.google.com', r.headers['Location'])
        st = parse_qs(urlparse(r.headers['Location']).query)['state'][0]
        self.assertIn('www.madehappen.com/app?', self.callback(st))

    def test_returns_to_a_coach_link(self):
        q = self.start(next_='/coach/clarity-compass')
        self.assertIn('www.madehappen.com/coach/clarity-compass?google_code=', self.callback(q['state'][0]))
        q = self.start(next_='/coach/../../evil')
        self.assertIn('www.madehappen.com/app?google_code=', self.callback(q['state'][0], ('b@example.com', 'B')))

    def test_not_configured(self):
        with mock.patch.dict(os.environ, {'GOOGLE_CLIENT_SECRET': ''}):
            r = self.client.get('/api/auth/google/start?next=/app')
        self.assertIn('google_error=not_configured', r.headers['Location'])


if __name__ == '__main__':
    unittest.main()
