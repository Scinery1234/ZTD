"""
Calendar OAuth redirect addresses and the health report. Without FRONTEND_URL
the redirect used to be http://localhost:5001/..., which Google and Microsoft
reject; now it's this server's own public address (or BACKEND_URL).

    python -m pytest tests/test_calendar_redirects.py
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
RAILWAY = {'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'web-production-x.up.railway.app'}


class CalendarRedirectTests(unittest.TestCase):
    def setUp(self):
        # These test settings and redirects, not the beta: let everyone in.
        _beta = mock.patch.object(appmod, '_calendar_beta_allowed', return_value=True)
        _beta.start()
        self.addCleanup(_beta.stop)
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'C', 'email': 'cal@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}", **RAILWAY}
        u = User.query.filter_by(email='cal@example.com').first()
        u.tier = 'premium'
        db.session.commit()
        for k in ('FRONTEND_URL', 'BACKEND_URL'):
            os.environ.pop(k, None)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_google_redirect_uses_this_servers_public_https_address(self):
        with mock.patch.dict(os.environ, {'GOOGLE_CLIENT_ID': 'gid', 'GOOGLE_CLIENT_SECRET': 'gsec'}):
            res = self.client.post('/api/calendar/auth/google', headers=self.auth)
        url = res.get_json()['url']
        self.assertIn('redirect_uri=https%3A%2F%2Fweb-production-x.up.railway.app%2Fapi%2Fcalendar%2Fcallback%2Fgoogle', url)
        self.assertNotIn('localhost', url)

    def test_backend_url_overrides(self):
        with mock.patch.dict(os.environ, {'GOOGLE_CLIENT_ID': 'gid', 'GOOGLE_CLIENT_SECRET': 'gsec',
                                          'BACKEND_URL': 'https://api.madehappen.com/',
                                          'FRONTEND_URL': 'https://madehappen.com'}):
            url = self.client.post('/api/calendar/auth/google', headers=self.auth).get_json()['url']
        self.assertIn('api.madehappen.com%2Fapi%2Fcalendar%2Fcallback%2Fgoogle', url)

    def test_missing_keys_named(self):
        res = self.client.post('/api/calendar/auth/microsoft', headers=self.auth)
        self.assertEqual(res.status_code, 503)
        self.assertIn('MICROSOFT_CLIENT_ID', res.get_json()['error'])

    def test_health_lists_redirect_uris_and_settings(self):
        with mock.patch.dict(os.environ, {'MICROSOFT_CLIENT_ID': 'mid', 'MICROSOFT_CLIENT_SECRET': 'msec'}):
            cal = self.client.get('/api/health', headers=RAILWAY).get_json()['calendar']
        self.assertFalse(cal['google']['client_id_set'])
        self.assertTrue(cal['microsoft']['client_secret_set'])
        self.assertEqual(cal['microsoft']['redirect_uri_to_register'],
                         'https://web-production-x.up.railway.app/api/calendar/callback/microsoft')
        self.assertNotIn('msec', str(cal))

    def test_provider_error_is_recorded_and_user_sent_back(self):
        res = self.client.get('/api/calendar/callback/google?error=redirect_uri_mismatch', headers=RAILWAY)
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers['Location'].startswith('https://web-production-x.up.railway.app/app#calendar-connected?error=1'))
        cal = self.client.get('/api/health', headers=RAILWAY).get_json()['calendar']
        self.assertEqual(cal['last_error'], 'redirect_uri_mismatch')
        self.assertEqual(cal['last_error_provider'], 'google')

    def test_email_links_no_longer_localhost(self):
        h = self.client.get('/api/health', headers=RAILWAY).get_json()['email']
        self.assertEqual(h['links_go_to'], 'https://web-production-x.up.railway.app')
        self.assertFalse(h['links_point_to_localhost'])


if __name__ == '__main__':
    unittest.main()
