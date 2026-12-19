"""
Website counts for the admin panel: homepage visits, where visitors came
from, what they click, devices, and sign-ups by source. Counts only.

    python -m pytest tests/test_site_stats.py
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
from backend.app import app, db, limiter, User, SiteStat  # noqa: E402

limiter.enabled = False


class SiteStatsTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def ev(self, **kw):
        return self.client.post('/api/site/event', json=kw)

    def admin(self):
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'k'}):
            return self.client.get('/api/admin/usage', headers={'X-Admin-Key': 'k'}).get_json()

    def test_sources_are_tidied(self):
        n = appmod.normalize_source
        self.assertEqual(n('www.google.com.au'), 'google')
        self.assertEqual(n('l.instagram.com'), 'instagram')
        self.assertEqual(n('t.co'), 'x / twitter')
        self.assertEqual(n(''), 'direct')
        self.assertEqual(n('www.madehappen.com'), 'internal')
        self.assertEqual(n('Newsletter'), 'newsletter')
        self.assertEqual(n('<script>'), 'script')

    def test_visits_clicks_and_signups_by_source(self):
        self.ev(page='home', event='visit', src='www.google.com', device='phone')
        self.ev(page='home', event='visit', src='www.google.com', device='desktop')
        self.ev(page='home', event='visit', src='', device='desktop')
        self.ev(page='home', event='click', key='header: Sign up free', src='www.google.com')
        self.ev(page='home', event='click', key='pricing: See plans', src='direct')
        self.ev(page='plan', event='visit', src='l.instagram.com', device='phone')
        self.assertEqual(self.ev(page='evil', event='visit').status_code, 400)
        self.client.post('/api/auth/register', json={'name': 'A', 'email': 'a@x.co', 'password': 'password123',
                                                     'source': 'www.google.com'})
        self.client.post('/api/auth/register', json={'name': 'B', 'email': 'b@x.co', 'password': 'password123'})
        self.assertEqual(User.query.filter_by(email='a@x.co').first().signup_source, 'google')
        d = self.admin()
        w = d['site']
        self.assertEqual(w['home_visits'], 3)
        self.assertEqual(w['signup_clicks'], 1)
        self.assertEqual(w['signups'], 2)
        by = {r['source']: r for r in w['sources']}
        self.assertEqual((by['google']['visits'], by['google']['signup_clicks'], by['google']['signups']), (2, 1, 1))
        self.assertEqual(by['instagram']['visits'], 1)
        self.assertEqual(by['unknown']['signups'], 1)
        self.assertEqual(w['devices'], {'phone': 2, 'desktop': 2})
        self.assertEqual({c['label'] for c in w['clicks']}, {'header: Sign up free', 'pricing: See plans'})
        self.assertEqual(w['pages']['plan'], 1)
        users = {u['email']: u for u in d['users']}
        self.assertEqual(users['a@x.co']['source'], 'google')

    def test_nothing_personal_stored(self):
        self.ev(page='home', event='visit', src='www.google.com', device='phone')
        cols = {c.name for c in SiteStat.__table__.columns}
        self.assertEqual(cols, {'id', 'day', 'page', 'event', 'key', 'count'})


if __name__ == '__main__':
    unittest.main()


class ExcludeFromStatsTests(SiteStatsTests):
    """The owner's own account can be left out of every admin total."""
    test_sources_are_tidied = None
    test_visits_clicks_and_signups_by_source = None
    test_nothing_personal_stored = None

    def test_excluded_account_is_left_out_and_can_be_counted_again(self):
        from flask_jwt_extended import create_access_token
        from backend.app import UsageCount
        for e in ('me@x.co', 'them@x.co'):
            self.client.post('/api/auth/register', json={'name': e[:2], 'email': e, 'password': 'password123'})
        me = User.query.filter_by(email='me@x.co').first()
        them = User.query.filter_by(email='them@x.co').first()
        day = __import__('datetime').datetime.utcnow().strftime('%Y-%m-%d')
        for u in (me, them):
            db.session.add(UsageCount(user_id=u.id, day=day, feature='coach:cbt', count=3))
            db.session.add(UsageCount(user_id=u.id, day=day, feature='active', count=1))
        db.session.commit()
        auth = {'Authorization': f'Bearer {create_access_token(identity=str(me.id))}'}
        self.client.post('/api/plan/event', headers=auth, json={'event': 'start', 'run': 'myrun00001', 'name': 'Vik'})
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'k'}):
            r = self.client.post('/api/admin/exclude', headers={'X-Admin-Key': 'k'}, json={'email': 'ME@x.co'})
        self.assertTrue(r.get_json()['not_counted'])
        d = self.admin()
        self.assertEqual(d['summary']['users'], 1)
        self.assertEqual(d['summary']['messages'], 3)
        self.assertEqual(d['site']['signups'], 1)
        self.assertEqual([x for x in d['plan']['funnel'] if x['event'] == 'start'][0]['total'], 0)
        self.assertEqual(d['plan']['runs'], [])
        rows = {u['email']: u for u in d['users']}
        self.assertTrue(rows['me@x.co']['not_counted'])           # still listed, marked
        self.assertTrue(self.client.get('/api/auth/me', headers=auth).get_json()['no_stats'])
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'k'}):
            self.client.post('/api/admin/exclude', headers={'X-Admin-Key': 'k'}, json={'email': 'me@x.co', 'exclude': False})
        self.assertEqual(self.admin()['summary']['users'], 2)
