"""
Calendar sync is in beta: a person asks for access, the owner is emailed a
link to grant it, and the person is emailed once they're in. Until then they
can't connect a calendar; people already connected keep working.

    python -m pytest tests/test_calendar_beta.py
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

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User, CalendarConnection  # noqa: E402

limiter.enabled = False


class CalendarBetaTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.env = mock.patch.dict(os.environ, {
            'ADMIN_EMAIL': 'owner@example.com', 'ADMIN_SECRET_KEY': 'k',
            'GOOGLE_CLIENT_ID': 'id', 'GOOGLE_CLIENT_SECRET': 'secret'})
        self.env.start()
        os.environ.pop('CALENDAR_BETA_OPEN', None)
        self.sent = []
        self.send = mock.patch.object(appmod, '_send_email',
                                      side_effect=lambda to, subj, html: self.sent.append((to, subj, html)) or True)
        self.send.start()
        self.user, self.auth = self._user('person@example.com')

    def tearDown(self):
        self.send.stop()
        self.env.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _user(self, email, tier='premium'):
        r = self.client.post('/api/auth/register', json={'name': 'Pat Doe', 'email': email, 'password': 'password123'})
        user = User.query.filter_by(email=email).first()
        user.tier = tier
        db.session.commit()
        return user, {'Authorization': f"Bearer {r.get_json()['token']}"}

    def _connect(self, auth=None):
        return self.client.post('/api/calendar/auth/google', headers=auth or self.auth)

    def _grant_link(self):
        html = next(h for to, s, h in self.sent if to == 'owner@example.com')
        return re.search(r'href="[^"]*(/api/admin/calendar-beta/approve\?token=[^"]+)"', html).group(1)

    def test_without_access_connecting_is_refused(self):
        self.assertEqual(self.client.get('/api/calendar/beta', headers=self.auth).get_json()['status'], 'none')
        r = self._connect()
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.get_json()['beta_required'])

    def test_request_emails_the_owner_once(self):
        r = self.client.post('/api/calendar/beta/request', headers=self.auth)
        self.assertEqual(r.get_json()['status'], 'requested')
        self.assertEqual(r.get_json()['email'], 'person@example.com')
        self.client.post('/api/calendar/beta/request', headers=self.auth)
        owner_mails = [m for m in self.sent if m[0] == 'owner@example.com']
        self.assertEqual(len(owner_mails), 1)
        self.assertIn('person@example.com', owner_mails[0][1])
        self.assertEqual(self._connect().status_code, 403)   # asking isn't access

    def test_grant_link_shows_a_button_then_grants_and_emails_the_person(self):
        self.client.post('/api/calendar/beta/request', headers=self.auth)
        link = self._grant_link()
        page = self.client.get(link)
        self.assertIn(b'Grant access', page.data)
        self.assertEqual(self.client.get('/api/calendar/beta', headers=self.auth).get_json()['status'],
                         'requested')     # opening the link alone grants nothing
        token = link.split('token=')[1]
        r = self.client.post('/api/admin/calendar-beta/approve', data={'token': token})
        self.assertIn(b'Access granted', r.data)
        self.assertEqual(self.client.get('/api/calendar/beta', headers=self.auth).get_json()['status'], 'granted')
        to_person = [m for m in self.sent if m[0] == 'person@example.com' and 'in' in m[1]]
        self.assertEqual(len(to_person), 1)
        self.assertIn('#calendar-sync', to_person[0][2])
        self.assertEqual(self._connect().status_code, 200)
        # A second press doesn't email them again.
        self.client.post('/api/admin/calendar-beta/approve', data={'token': token})
        self.assertEqual(len([m for m in self.sent if m[0] == 'person@example.com' and 'in' in m[1]]), 1)

    def test_bad_token_grants_nothing(self):
        r = self.client.post('/api/admin/calendar-beta/approve', data={'token': 'nope'})
        self.assertEqual(r.status_code, 400)

    def test_admin_api_lists_and_grants_by_email(self):
        self.client.post('/api/calendar/beta/request', headers=self.auth)
        self.assertEqual(self.client.get('/api/admin/calendar-beta?key=wrong').status_code, 403)
        rows = self.client.get('/api/admin/calendar-beta?key=k').get_json()
        self.assertEqual([r['email'] for r in rows], ['person@example.com'])
        r = self.client.post('/api/admin/calendar-beta/grant',
                             json={'admin_key': 'k', 'email': 'Person@Example.com'})
        self.assertTrue(r.get_json()['emailed'])
        self.assertEqual(self._connect().status_code, 200)

    def test_already_connected_people_and_the_owner_keep_access(self):
        db.session.add(CalendarConnection(user_id=self.user.id, provider='google', access_token='x'))
        db.session.commit()
        self.assertEqual(self._connect().status_code, 200)
        _, owner_auth = self._user('owner@example.com')
        self.assertEqual(self._connect(owner_auth).status_code, 200)

    def test_open_switch_ends_the_beta(self):
        os.environ['CALENDAR_BETA_OPEN'] = '1'
        self.assertEqual(self._connect().status_code, 200)


if __name__ == '__main__':
    unittest.main()
