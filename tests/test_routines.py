"""
Daily routines: reminder settings, when reminders are due, the once-a-day
claim, the one-click unsubscribe, and the coach briefs for each routine.

    python -m pytest tests/test_routines.py
"""
import os
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User, RoutineReminder  # noqa: E402
from backend import routines, coaching  # noqa: E402

limiter.enabled = False


def settings(**kw):
    base = dict(morning_on=False, morning_time='08:00', last_morning=None,
                evening_on=False, evening_time='20:30', last_evening=None,
                tz='Australia/Sydney')
    base.update(kw)
    return SimpleNamespace(**base)


class DueTests(unittest.TestCase):
    # 2026-12-08 21:05 UTC is 08:05 on the 9th in Sydney (AEDT, UTC+11).
    NOW = datetime(2026, 12, 8, 21, 5)

    def test_morning_due_in_local_time(self):
        self.assertEqual(routines.due_kinds(settings(morning_on=True), self.NOW),
                         [('morning', '2026-12-09')])

    def test_not_due_before_time_or_when_off(self):
        self.assertEqual(routines.due_kinds(settings(morning_on=True, morning_time='09:00'), self.NOW), [])
        self.assertEqual(routines.due_kinds(settings(), self.NOW), [])

    def test_not_sent_twice_the_same_day(self):
        s = settings(morning_on=True, last_morning='2026-12-09')
        self.assertEqual(routines.due_kinds(s, self.NOW), [])

    def test_late_check_still_sends_but_not_hours_later(self):
        self.assertEqual(len(routines.due_kinds(settings(morning_on=True, morning_time='06:30'), self.NOW)), 1)
        self.assertEqual(routines.due_kinds(settings(morning_on=True, morning_time='05:00'), self.NOW), [])

    def test_bad_values(self):
        self.assertIsNone(routines.valid_time('8am'))
        self.assertIsNone(routines.valid_time('24:00'))
        self.assertEqual(routines.valid_time('07:45'), '07:45')
        self.assertIsNone(routines.valid_tz('Mars/Base'))


class RoutineRouteTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'Sam Lee', 'email': 'sam@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.sent = []
        self.p = mock.patch.object(appmod, '_send_email_result',
                                   side_effect=lambda to, s, h: (self.sent.append((to, s, h)) or (True, None)))
        self.p.start()
        self.env = mock.patch.dict(os.environ, {'RESEND_API_KEY': 'test'})
        self.env.start()
        self.sent.clear()      # drop the verification email

    def tearDown(self):
        self.env.stop()
        self.p.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def verify(self):
        u = User.query.first()
        u.email_verified = True
        db.session.commit()

    def test_defaults_then_save(self):
        res = self.client.get('/api/routine', headers=self.auth).get_json()
        self.assertFalse(res['morning_on'])
        self.assertEqual(res['morning_time'], '08:00')
        res = self.client.put('/api/routine', headers=self.auth, json={
            'morning_on': True, 'morning_time': '07:15', 'timezone': 'Australia/Sydney'})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body['morning_on'])
        self.assertEqual(body['morning_time'], '07:15')
        self.assertEqual(body['timezone'], 'Australia/Sydney')

    def test_bad_time_refused(self):
        res = self.client.put('/api/routine', headers=self.auth, json={'evening_time': '9pm'})
        self.assertEqual(res.status_code, 400)

    def test_sends_once_per_day(self):
        self.verify()
        self.client.put('/api/routine', headers=self.auth, json={
            'morning_on': True, 'morning_time': '08:00', 'timezone': 'Australia/Sydney'})
        now = datetime(2026, 12, 8, 21, 5)
        self.assertEqual(appmod.send_due_reminders(now), 1)
        self.assertEqual(appmod.send_due_reminders(now), 0)
        to, subject, html = self.sent[0]
        self.assertEqual(to, 'sam@example.com')
        self.assertIn('plan', subject.lower())
        self.assertIn('/app?routine=morning', html)
        self.assertIn('/api/routine/unsubscribe?token=', html)

    def test_unverified_email_gets_nothing(self):
        self.client.put('/api/routine', headers=self.auth, json={
            'morning_on': True, 'timezone': 'Australia/Sydney'})
        appmod.send_due_reminders(datetime(2026, 12, 8, 21, 5))
        self.assertEqual(self.sent, [])

    def test_no_email_key_sends_nothing(self):
        self.verify()
        self.client.put('/api/routine', headers=self.auth, json={
            'evening_on': True, 'timezone': 'Australia/Sydney'})
        with mock.patch.dict(os.environ, {'RESEND_API_KEY': ''}):
            self.assertEqual(appmod.send_due_reminders(datetime(2026, 12, 9, 9, 40)), 0)

    def test_unsubscribe_link_turns_both_off(self):
        self.client.put('/api/routine', headers=self.auth, json={'morning_on': True, 'evening_on': True})
        token = appmod._routine_unsub_token(User.query.first().id)
        res = self.client.get(f'/api/routine/unsubscribe?token={token}')
        self.assertEqual(res.status_code, 200)
        row = RoutineReminder.query.first()
        self.assertFalse(row.morning_on)
        self.assertFalse(row.evening_on)
        self.assertEqual(self.client.get('/api/routine/unsubscribe?token=nope').status_code, 400)

    def test_account_deletion_removes_settings(self):
        self.client.put('/api/routine', headers=self.auth, json={'morning_on': True})
        res = self.client.delete('/api/auth/me', headers=self.auth, json={'password': 'password123'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(RoutineReminder.query.count(), 0)


class RoutineBriefTests(unittest.TestCase):
    def test_briefs(self):
        self.assertIn('MORNING PLAN', coaching.routine_block('morning'))
        self.assertIn('EVENING REFLECTION', coaching.routine_block('evening'))
        self.assertIn("I'M STUCK", coaching.routine_block('stuck'))
        self.assertEqual(coaching.routine_block('bogus'), '')
        self.assertEqual(coaching.routine_block(None), '')


if __name__ == '__main__':
    unittest.main()
