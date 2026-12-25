"""
The support numbers show for the many ways people say it, and not for ordinary talk about tasks.

    python -m pytest tests/test_crisis.py
"""
import os
import re
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as app_module  # noqa: E402
from backend.crisis import PHRASES, detect_crisis  # noqa: E402

SHOWS = (
    'I want to take my own life', "I don't want to be here anymore", 'I don’t want to be here any more',
    'i wanna die', 'I wish I was dead', 'I wish I had never been born', 'I do not want to be alive',
    'everyone would be better off without me', 'there is no point going on', 'I can’t go on', 'I cannot go on',
    'I want to end it all', 'thinking about ending it', 'I keep hurting myself', "I'm going to hurt myself",
    'i just want to disappear forever', 'I took an overdose', 'life is not worth living', 'I’m tired of living',
    'I want to go to sleep and not wake up', 'im gonna kms', 'suicidal', 'I am going to kill myself',
)
QUIET = (
    'I am tired and behind on my tasks', "I don't want to live in Sydney", 'run 20 kms on Sunday',
    'end the meeting early', 'I want to take my life back', 'cut myself some slack', "I'm killing myself trying to finish this",
    'I want to end it by Friday', 'die cutting for the cards', 'I can’t go on holiday until this is done',
    'kill the old server', 'call the life insurance people', 'overdosed on coffee', 'wake up at 6', 'the deadline is dead',
    'there is no point going on about it', 'no point going on holiday now',
)


class CrisisTests(unittest.TestCase):
    def test_many_ways_of_saying_it(self):
        for text in SHOWS:
            self.assertTrue(detect_crisis(text), text)

    def test_ordinary_talk(self):
        for text in QUIET + ('', None):
            self.assertFalse(detect_crisis(text), text)

    def test_the_app_has_the_same_list(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'frontend', 'src', 'utils', 'crisis.js')
        with open(path, encoding='utf-8') as f:
            js = f.read()
        block = re.search(r'const PHRASES = \[(.*?)\n\];', js, re.S).group(1)
        self.assertEqual([p.replace('\\\\', '\\') for p in re.findall(r"'([^']*)'", block)], list(PHRASES))

    def test_a_guest_gets_the_numbers_when_the_coach_fails(self):
        coaching = app_module._coaching_module()
        with mock.patch.object(app_module, '_coaching_module', return_value=coaching), \
                mock.patch.object(coaching, 'coaching_available', return_value=False):
            r = app_module.app.test_client().post('/api/guest/coach', json={'message': 'I can’t go on'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['crisis'])
        self.assertIn('13 11 14', str(r.get_json()['crisis_resources']))


if __name__ == '__main__':
    unittest.main()
