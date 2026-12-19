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
