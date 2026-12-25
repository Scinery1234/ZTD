"""
A guest gets one coach reply before signing up. The endpoint is open, so its
limits matter as much as its answer.

    python -m pytest tests/test_guest_coach.py
"""
import os
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')
os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-ant-test')

from backend.app import app, limiter, _coaching_module  # noqa: E402


class GuestCoachTests(unittest.TestCase):
    def setUp(self):
        self.was_enabled = limiter.enabled
        limiter.enabled = False
        self.client = app.test_client()
        self.coaching = _coaching_module()

    def tearDown(self):
        limiter.enabled = self.was_enabled

    def ask(self, message, text='', error=None, ip='1.1.1.1'):
        client = mock.MagicMock()
        if error:
            client.beta.messages.create.side_effect = error
        else:
            client.beta.messages.create.return_value = NS(
                stop_reason='end_turn', content=[NS(type='text', text=text)])
        with mock.patch('backend.app._coaching_module', return_value=self.coaching), \
             mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'sk-ant-test'}), \
             mock.patch.object(self.coaching.anthropic, 'Anthropic', return_value=client):
            return self.client.post('/api/guest/coach', json={'message': message},
                                    headers={'X-Real-IP': ip})

    def test_reply_and_step_are_split(self):
        r = self.ask('I want to start a podcast', 'You have a topic already.\n\n**FIRST STEP:** List five guests')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()['reply'], 'You have a topic already.')
        self.assertEqual(r.get_json()['first_step'], 'List five guests')

    def test_crisis_shows_help_and_no_task_even_if_the_ai_is_down(self):
        for kw in ({'text': 'I hear you.\nFIRST STEP: Tidy up'}, {'error': RuntimeError('down')}):
            r = self.ask('I want to die', **kw)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()['crisis_resources'])
            self.assertEqual(r.get_json()['first_step'], '')

    def test_empty_and_long_messages_are_refused(self):
        self.assertEqual(self.ask('  ').status_code, 400)
        self.assertEqual(self.ask('x' * 601).status_code, 400)

    def test_limited_per_visitor(self):
        limiter.enabled = True
        limiter.reset()
        try:
            codes = [self.ask('hi', 'ok', ip='2.2.2.2').status_code for _ in range(6)]
            self.assertEqual(codes, [200] * 5 + [429])
            self.assertEqual(self.ask('hi', 'ok', ip='3.3.3.3').status_code, 200)
        finally:
            limiter.reset()


if __name__ == '__main__':
    unittest.main()
