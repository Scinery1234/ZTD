"""
Email via Resend: failures are reported honestly, explained in the logs and
/api/health, and never leak addresses. Resend is mocked — nothing is sent.

    python -m pytest tests/test_email_sending.py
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
from backend.app import app, db, limiter  # noqa: E402

limiter.enabled = False
DOMAIN_ERR = ('The madehappen.com domain is not verified. Please, add and verify '
              'your domain on https://resend.com/domains')


class EmailTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        appmod._last_email_error.update(message=None, at=None)
        self.sent = []
        self.fail_with = None

        def fake_send(params):
            if self.fail_with:
                raise Exception(self.fail_with)
            self.sent.append(params)
            return {'id': 'x'}
        self.p = mock.patch.object(appmod.resend.Emails, 'send', side_effect=fake_send)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def register(self):
        res = self.client.post('/api/auth/register', json={
            'name': 'E', 'email': 'person@example.com', 'password': 'password123'})
        return {'Authorization': f"Bearer {res.get_json()['access_token']}"}

    def test_sends_from_the_default_or_configured_address(self):
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'k'}, clear=False):
            os.environ.pop('RESEND_FROM_EMAIL', None)
            self.register()
            self.assertEqual(self.sent[-1]['from'], 'happen <noreply@madehappen.com>')
            with mock.patch.dict(os.environ, {'RESEND_FROM_EMAIL': 'happen <hi@example.org>'}):
                self.client.post('/api/auth/forgot-password', json={'email': 'person@example.com'})
            self.assertEqual(self.sent[-1]['from'], 'happen <hi@example.org>')
            self.assertIn('Reset', self.sent[-1]['subject'])

    def test_resend_verification_is_honest_when_sending_fails(self):
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'k'}):
            auth = self.register()
            self.fail_with = DOMAIN_ERR
            res = self.client.post('/api/auth/resend-verification', headers=auth)
        self.assertEqual(res.status_code, 502)
        self.assertIn("couldn't send", res.get_json()['error'])

    def test_resend_verification_without_key(self):
        os.environ.pop('RESEND_API_KEY', None)
        auth = self.register()
        res = self.client.post('/api/auth/resend-verification', headers=auth)
        self.assertEqual(res.status_code, 503)

    def test_resend_verification_success(self):
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'k'}):
            auth = self.register()
            res = self.client.post('/api/auth/resend-verification', headers=auth)
        self.assertEqual(res.status_code, 200)

    def test_health_explains_the_failure_without_leaking(self):
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'secret-key-123'}):
            self.fail_with = ('You can only send testing emails to your own email '
                              'address (owner@private.com).')
            self.register()
            h = self.client.get('/api/health').get_json()['email']
        self.assertTrue(h['api_key_set'])
        self.assertIn('[email]', h['last_error'])
        self.assertNotIn('owner@private.com', str(h))
        self.assertNotIn('secret-key-123', str(h))
        self.assertIn('test mode', h['last_error_hint'])
        self.assertEqual(h['from_domain'], 'madehappen.com')

    def test_hint_for_unverified_domain(self):
        self.assertIn('resend.com/domains', appmod._email_hint(DOMAIN_ERR))

    def test_admin_test_email(self):
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'k', 'ADMIN_SECRET_KEY': 'adm'}):
            bad = self.client.post('/api/admin/test-email', json={'admin_key': 'no', 'to': 'a@b.co'})
            self.assertEqual(bad.status_code, 403)
            ok = self.client.post('/api/admin/test-email', json={'admin_key': 'adm', 'to': 'a@b.co'})
            self.assertTrue(ok.get_json()['sent'])
            self.fail_with = DOMAIN_ERR
            fail = self.client.post('/api/admin/test-email', json={'admin_key': 'adm', 'to': 'a@b.co'})
        self.assertEqual(fail.status_code, 502)
        body = fail.get_json()
        self.assertFalse(body['sent'])
        self.assertIn('not verified', body['error'])
        self.assertIn('resend.com/domains', body['hint'])


if __name__ == '__main__':
    unittest.main()
