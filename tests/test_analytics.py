"""
Analytics shows "active days" — a running total a missed day can't reset —
instead of a streak.

    python -m pytest tests/test_analytics.py
"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import app, db, limiter, User, DoneTask  # noqa: E402

limiter.enabled = False


class ActiveDaysTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'A', 'email': 'an@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='an@example.com').first()
        self.user.tier = 'premium'
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _done(self, days_ago, n=1):
        for _ in range(n):
            db.session.add(DoneTask(user_id=self.user.id, description='x',
                                    completed_at=datetime.utcnow() - timedelta(days=days_ago)))
        db.session.commit()

    def test_active_days_survive_a_missed_day(self):
        # Done today, two things yesterday, nothing the day before, then once more.
        self._done(0)
        self._done(1, n=2)
        self._done(3)
        self._done(45)   # outside the 30-day window
        data = self.client.get('/api/analytics', headers=self.auth).get_json()
        self.assertEqual(data['active_days_30'], 3)
        self.assertEqual(data['streak'], 2)   # kept for older app versions

    def test_no_activity_is_zero_not_an_error(self):
        data = self.client.get('/api/analytics', headers=self.auth).get_json()
        self.assertEqual(data['active_days_30'], 0)


if __name__ == '__main__':
    unittest.main()
