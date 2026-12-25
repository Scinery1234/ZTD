"""
Each visitor has their own sign-up and sign-in limits, and guesses at one
account are counted wherever they come from.

    python -m pytest tests/test_rate_limits.py
"""
import os
import tempfile
import unittest
import uuid

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import app, db, limiter  # noqa: E402
from backend.emails import verify_html  # noqa: E402


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.was_enabled = limiter.enabled
        limiter.enabled = True
        limiter.reset()
        self.client = app.test_client()
        with app.app_context():
            db.create_all()

    def tearDown(self):
        limiter.reset()
        limiter.enabled = self.was_enabled

    def sign_up(self, ip):
        return self.client.post('/api/auth/register', headers={'X-Real-IP': ip}, json={
            'email': f'{uuid.uuid4().hex}@example.com', 'password': 'long-enough', 'name': 'Test'})

    def guess(self, ip, email):
        return self.client.post('/api/auth/login', headers={'X-Real-IP': ip},
                                json={'email': email, 'password': 'wrong'})

    def test_one_visitor_reaching_the_limit_does_not_stop_another(self):
        self.assertEqual([self.sign_up('203.0.113.1').status_code for _ in range(6)], [201] * 5 + [429])
        self.assertEqual(self.sign_up('203.0.113.2').status_code, 201)

    def test_the_limit_answers_in_plain_words(self):
        for _ in range(5):
            self.sign_up('203.0.113.3')
        r = self.sign_up('203.0.113.3')
        self.assertEqual(r.status_code, 429)
        self.assertIn('too many tries', r.get_json()['error'])

    def test_guesses_at_one_account_are_counted_across_addresses(self):
        codes = [self.guess(f'203.0.113.{i}', 'Someone@Example.com ' if i % 2 else 'someone@example.com').status_code
                 for i in range(20, 31)]
        self.assertEqual(codes, [401] * 10 + [429])
        self.assertEqual(self.guess('203.0.113.40', 'other@example.com').status_code, 401)


class VerifyEmailTests(unittest.TestCase):
    def test_the_email_does_not_say_the_account_is_waiting(self):
        html = verify_html('Sam', 'https://example.com/v', 'https://example.com')
        self.assertNotIn('activate', html)
        self.assertIn('ready to use', html)


if __name__ == '__main__':
    unittest.main()
