"""
Premium trial emails: a series that starts by itself when someone's first
Premium pass starts, one email a morning, and stops when they opt out or pay.

    python -m pytest tests/test_trial_emails.py
"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import app, db, limiter, User  # noqa: E402
from backend import trial_emails as te  # noqa: E402

limiter.enabled = False
KEY = {'X-Admin-Key': 'admin-k'}

# Times are UTC. Sydney is UTC+11 in December, so 8am Sydney = 21:00 UTC the day before.
START = datetime(2026, 12, 12, 9, 0)       # 8pm Sydney, Dec 12
PASS_END = START + timedelta(days=10)      # 8pm Sydney, Dec 22


def syd_8am(day):
    """8:05am Sydney on December `day`, as UTC."""
    return datetime(2026, 12, day - 1, 21, 5)


class NextEmailTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(te, 'PAUSES', [])   # schedule tests ignore one-off pauses
        p.start(); self.addCleanup(p.stop)

    def nxt(self, step, now, last_sent=None, tier='premium', until=PASS_END, off=False, started=START):
        return te.next_email(started_at=started, step=step, last_sent=last_sent, off=off,
                             tier=tier, premium_until=until, now_utc=now, tz='Australia/Sydney')

    def test_first_email_goes_straight_away(self):
        self.assertEqual(self.nxt(0, START), 1)

    def test_not_in_a_series(self):
        self.assertIsNone(self.nxt(0, START, started=None))
        self.assertIsNone(self.nxt(None, START))

    def test_daily_tips_at_8am(self):
        self.assertIsNone(self.nxt(1, syd_8am(13) - timedelta(minutes=10)))   # 7:55am
        self.assertEqual(self.nxt(1, syd_8am(13)), 2)
        self.assertIsNone(self.nxt(2, syd_8am(13), last_sent='2026-12-13'))   # one a day
        self.assertIsNone(self.nxt(2, syd_8am(13)))                           # day 3's tip waits
        self.assertEqual(self.nxt(2, syd_8am(14), last_sent='2026-12-13'), 3)
        self.assertEqual(self.nxt(8, syd_8am(20), last_sent='2026-12-19'), 9)

    def test_schedule_matches_a_ten_day_pass(self):
        sent, last, days = 1, '2026-12-12', {}
        for day in range(13, 25):
            n = self.nxt(sent, syd_8am(day), last_sent=last,
                         tier='premium' if day <= 22 else 'free',
                         until=PASS_END if day <= 22 else None)
            if n:
                days[n] = day
                sent, last = n, f'2026-12-{day}'
        self.assertEqual(days, {2: 13, 3: 14, 4: 15, 5: 16, 6: 17, 7: 18, 8: 19, 9: 20, 10: 22, 11: 23})

    def test_one_off_pause_shifts_tips_but_not_pass_emails(self):
        te.PAUSES.append({'date': '2026-12-20', 'started_before': datetime(2026, 12, 19, 8, 0)})
        # Started Dec 16: Dec 20's tip is held, then it goes on Dec 21.
        kiara = datetime(2026, 12, 16, 5, 24)
        until = kiara + timedelta(days=10)
        self.assertIsNone(self.nxt(4, syd_8am(20), last_sent='2026-12-19', started=kiara, until=until))
        self.assertEqual(self.nxt(4, syd_8am(21), last_sent='2026-12-20', started=kiara, until=until), 5)
        # Someone who started after the cutoff isn't paused.
        later = datetime(2026, 12, 19, 9, 0)
        self.assertEqual(self.nxt(1, syd_8am(20), last_sent='2026-12-19', started=later,
                                  until=later + timedelta(days=10)), 2)
        # A "last day" email that falls on the pause date still goes.
        self.assertEqual(self.nxt(8, syd_8am(20), last_sent='2026-12-19',
                                  until=datetime(2026, 12, 20, 12, 0)), te.LAST_DAY)

    def test_last_day_email_skips_tips_on_a_short_pass(self):
        until = START + timedelta(days=3)          # ends 8pm Dec 15
        self.assertEqual(self.nxt(1, syd_8am(13), until=until), 2)
        self.assertEqual(self.nxt(2, syd_8am(15), last_sent='2026-12-13', until=until), 10)

    def test_last_day_is_the_last_morning_before_the_pass_ends(self):
        until = datetime(2026, 12, 21, 20, 0)      # 7am Sydney Dec 22: before that morning's send
        self.assertEqual(self.nxt(9, syd_8am(21), last_sent='2026-12-20', until=until), 10)

    def test_after_the_pass(self):
        self.assertIsNone(self.nxt(10, syd_8am(22), last_sent='2026-12-21'))          # still running
        self.assertEqual(self.nxt(10, syd_8am(23), last_sent='2026-12-22', tier='free', until=None), 11)
        self.assertEqual(self.nxt(4, syd_8am(23), last_sent='2026-12-15', tier='free', until=None), 11)
        # Paid, or back on Pro: no "you're on Free" email.
        self.assertEqual(self.nxt(4, syd_8am(16), last_sent='2026-12-15', tier='premium', until=None), te.STOP)
        self.assertEqual(self.nxt(10, syd_8am(23), last_sent='2026-12-22', tier='pro', until=None), te.STOP)
        self.assertIsNone(self.nxt(11, syd_8am(24), tier='free', until=None))

    def test_off(self):
        self.assertIsNone(self.nxt(0, START, off=True))
        self.assertIsNone(self.nxt(1, syd_8am(13), off=True))

    def test_render(self):
        subject, html, text = te.render(2, 'Sam <b> Lee', 'https://x.test/u?token=a&b')
        self.assertEqual(subject, 'Empty your head')
        self.assertIn('Hi Sam,', html)
        self.assertIn('href="https://x.test/u?token=a&amp;b"', html)
        self.assertIn('Hi Sam,', text)
        self.assertIn('https://x.test/u?token=a&b', text)
        self.assertNotIn('{{', html + text)
        self.assertIn('Hi there,', te.render(1, '', 'u')[1])

    def test_all_eleven_emails_exist(self):
        self.assertEqual(sorted(te.emails()), list(range(1, 12)))
        for n in range(1, 12):
            _, html, text = te.render(n, 'Sam', 'https://x.test/u')
            self.assertIn('Stop these tips', html)
            self.assertNotIn('{{', html + text)


class TrialSeriesTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'admin-k', 'RESEND_API_KEY': 'test'})
        self.env.start()
        self.sent = []
        self.p = mock.patch.object(appmod, '_send_email_result',
                                   side_effect=lambda to, subject, html, text=None, headers=None, from_addr=None:
                                   (self.sent.append((to, subject, headers)), (True, None))[1])
        self.p.start()
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        appmod._seen_today.clear()
        appmod._last_pass_sweep[0] = 0

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.p.stop()
        self.env.stop()

    def user(self, email='sam@example.com', tier='free'):
        u = User(email=email, name='Sam Lee', password_hash='x', tier=tier)
        db.session.add(u)
        db.session.commit()
        return u

    def reload(self, u):
        db.session.expire_all()
        return User.query.get(u.id)

    def give_pass(self, email='sam@example.com'):
        return self.client.post('/api/admin/premium-pass', headers=KEY, json={'email': email, 'days': 10})

    def test_pass_starts_the_series_and_email_1_goes_once(self):
        u = self.user()
        self.assertIsNone(u.trial_started_at)
        self.give_pass()
        u = self.reload(u)
        self.assertIsNotNone(u.trial_started_at)
        self.assertEqual(u.trial_step, 0)
        self.assertEqual(appmod.send_due_trial_emails(), 1)
        self.assertEqual(self.sent[0][:2], ('sam@example.com', 'Your 10 days of Premium start now'))
        self.assertIn('/api/trial-emails/unsubscribe?token=', self.sent[0][2]['List-Unsubscribe'])
        self.assertEqual(appmod.send_due_trial_emails(), 0)       # no repeat
        self.assertEqual(self.reload(u).trial_step, 1)

    def test_extending_a_pass_does_not_restart_the_series(self):
        u = self.user()
        self.give_pass()
        appmod.send_due_trial_emails()
        started = self.reload(u).trial_started_at
        self.give_pass()                                          # +10 days
        u = self.reload(u)
        self.assertEqual((u.trial_started_at, u.trial_step), (started, 1))

    def test_people_already_on_a_pass_are_not_enrolled(self):
        u = self.user()
        u.tier, u.premium_until, u.pass_prev_tier = 'premium', datetime.utcnow() + timedelta(days=5), 'free'
        db.session.commit()
        self.give_pass()                                          # extends: no series
        self.assertIsNone(self.reload(u).trial_started_at)
        self.assertEqual(appmod.send_due_trial_emails(), 0)

    def test_permanent_premium_gets_nothing(self):
        self.user(tier='premium')
        self.assertEqual(self.give_pass().status_code, 409)
        self.assertEqual(appmod.send_due_trial_emails(), 0)

    def test_unsubscribe_link(self):
        u = self.user()
        self.give_pass()
        token = appmod._trial_unsub_url(u.id).split('token=')[1]
        r = self.client.get(f'/api/trial-emails/unsubscribe?token={token}')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.reload(u).trial_emails_off)
        self.assertEqual(appmod.send_due_trial_emails(), 0)
        self.assertEqual(self.client.get('/api/trial-emails/unsubscribe?token=bad').status_code, 400)
        self.assertEqual(self.reload(u).tier, 'premium')           # the pass itself carries on

    def test_admin_stop_and_resume(self):
        u = self.user()
        self.give_pass()
        self.assertEqual(self.client.post('/api/admin/trial-emails', json={'email': 'sam@example.com'}).status_code, 403)
        r = self.client.post('/api/admin/trial-emails', headers=KEY, json={'email': 'SAM@example.com', 'off': True})
        self.assertTrue(r.get_json()['trial_emails_off'])
        self.assertEqual(appmod.send_due_trial_emails(), 0)
        self.client.post('/api/admin/trial-emails', headers=KEY, json={'email': 'sam@example.com', 'off': False})
        self.assertEqual(appmod.send_due_trial_emails(), 1)
        users = self.client.get('/api/admin/usage', headers=KEY).get_json()['users']
        self.assertEqual(users[0]['trial_emails'], {'sent': 1, 'of': 11, 'off': False})

    def test_paying_stops_the_series(self):
        u = self.user()
        self.give_pass()
        appmod.send_due_trial_emails()
        u = self.reload(u)
        u.premium_until, u.pass_prev_tier = None, None             # what the Stripe webhook does
        u.trial_last_sent = '2000-01-01'
        db.session.commit()
        self.assertEqual(appmod.send_due_trial_emails(now_utc=(datetime.utcnow() + timedelta(days=1)).replace(hour=0)), 0)   # 11am Sydney
        self.assertEqual(self.reload(u).trial_step, te.ENDED)
        self.assertEqual(len(self.sent), 1)

    def test_whole_series_end_to_end(self):
        u = self.user()
        self.give_pass()
        appmod.send_due_trial_emails()
        now = datetime.utcnow()
        for hours in range(6, 13 * 24, 6):                        # every 6 hours for 13 days
            appmod._last_pass_sweep[0] = 0
            with mock.patch.object(appmod, 'datetime', wraps=datetime) as dt:
                dt.utcnow.return_value = now + timedelta(hours=hours)
                appmod.send_due_trial_emails(now_utc=now + timedelta(hours=hours))
        subjects = [s[1] for s in self.sent]
        self.assertEqual(len(subjects), 11, subjects)
        self.assertEqual(subjects[0], 'Your 10 days of Premium start now')
        self.assertEqual(subjects[-2:], ['Last day of Premium', "You're on happen Free"])
        self.assertEqual(self.reload(u).tier, 'free')


if __name__ == '__main__':
    unittest.main()
