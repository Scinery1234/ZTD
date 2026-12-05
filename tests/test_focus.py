"""
Tests for the Chrome extension's smart-focus relevance check.

They use a scripted fake Anthropic client, so they need no API key.

    python -m pytest tests/test_focus.py
"""
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ['DATABASE_URL'] = f'sqlite:///{_DB_PATH}'
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from flask_jwt_extended import create_access_token  # noqa: E402

from backend import app as app_module  # noqa: E402
from backend.app import app, db, User, Task  # noqa: E402
from backend.focus import FocusRelevanceService, clean_host  # noqa: E402


def response(text, stop_reason='end_turn'):
    return SimpleNamespace(stop_reason=stop_reason,
                           content=[SimpleNamespace(type='text', text=text)])


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class ServiceTests(unittest.TestCase):
    def test_returns_verdict_and_sends_only_host_and_title(self):
        client = FakeClient(response(json.dumps(
            {'verdict': 'unrelated', 'reason': 'Looks like a break from the proposal.'})))
        out = FocusRelevanceService(client).check(
            'Write proposal', 'https://www.youtube.com/watch?v=abc', 'Funny cats')
        self.assertEqual(out['verdict'], 'unrelated')
        prompt = client.calls[0]['messages'][0]['content']
        self.assertIn('<site>youtube.com</site>', prompt)
        self.assertNotIn('watch?v=abc', prompt)
        self.assertEqual(client.calls[0]['output_config']['format']['type'], 'json_schema')

    def test_refusal_and_bad_output_become_unsure(self):
        for r in (response('', 'refusal'), response('not json'),
                  response(json.dumps({'verdict': 'maybe', 'reason': ''}))):
            out = FocusRelevanceService(FakeClient(r)).check('Task', 'example.com', 'x')
            self.assertEqual(out['verdict'], 'unsure')

    def test_requires_task_and_site(self):
        with self.assertRaises(ValueError):
            FocusRelevanceService(FakeClient()).check('', 'example.com')
        with self.assertRaises(ValueError):
            FocusRelevanceService(FakeClient()).check('Task', '')

    def test_clean_host(self):
        self.assertEqual(clean_host('HTTPS://www.Example.com:8080/a?b#c'), 'example.com')
        self.assertEqual(clean_host('docs.google.com'), 'docs.google.com')


class RouteTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        app.config['RATELIMIT_ENABLED'] = False
        with app.app_context():
            db.drop_all()
            db.create_all()
            u = User(email='a@example.com', name='A', password_hash='x', tier='free')
            other = User(email='b@example.com', name='B', password_hash='x', tier='free')
            db.session.add_all([u, other])
            db.session.commit()
            t = Task(user_id=u.id, description='Write proposal', notes='For the Acme grant')
            t2 = Task(user_id=other.id, description='Secret task')
            db.session.add_all([t, t2])
            db.session.commit()
            self.task_id, self.other_task_id = t.id, t2.id
            self.headers = {'Authorization': f'Bearer {create_access_token(identity=str(u.id))}'}
        self.client = app.test_client()

    def post(self, body):
        return self.client.post('/api/focus/relevance', json=body, headers=self.headers)

    def test_uses_task_description_and_notes(self):
        fake = FakeClient(response(json.dumps({'verdict': 'relevant', 'reason': 'Grant research.'})))
        with mock.patch.object(app_module, '_focus_service',
                               return_value=FocusRelevanceService(fake)):
            r = self.post({'task_id': self.task_id, 'site': 'grants.gov', 'title': 'Acme grant'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json['verdict'], 'relevant')
        self.assertIn('Acme grant', fake.calls[0]['messages'][0]['content'])

    def test_other_users_task_is_not_found(self):
        with mock.patch.object(app_module, '_focus_service',
                               return_value=FocusRelevanceService(FakeClient())):
            r = self.post({'task_id': self.other_task_id, 'site': 'x.com'})
        self.assertEqual(r.status_code, 404)

    def test_unconfigured_ai_is_503(self):
        with mock.patch.object(app_module, '_focus_service', return_value=None):
            r = self.post({'task': 'Write proposal', 'site': 'x.com'})
        self.assertEqual(r.status_code, 503)
        self.assertTrue(r.json['unavailable'])

    def test_missing_site_is_400(self):
        with mock.patch.object(app_module, '_focus_service',
                               return_value=FocusRelevanceService(FakeClient())):
            r = self.post({'task': 'Write proposal'})
        self.assertEqual(r.status_code, 400)


if __name__ == '__main__':
    unittest.main()
