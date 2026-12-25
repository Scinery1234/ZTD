"""
Deleting a hat keeps what was filed under it. It used to fail on the live
database whenever a goal was in the hat, because the goal still pointed at it.
SQLite only refuses that with foreign keys switched on, so they are on here.

    python -m pytest tests/test_hats.py
"""
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import (app, db, limiter, User, Task, DoneTask, Hat, Goal,  # noqa: E402
                         CalendarConnection)
from backend import calendar_prefs  # noqa: E402

limiter.enabled = False


class DeleteHatTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.auth, self.user = self.register('hats@example.com')
        self.hat = Hat(user_id=self.user.id, name='Side gig')
        self.other = Hat(user_id=self.user.id, name='Home')
        db.session.add_all([self.hat, self.other])
        db.session.commit()
        self.hat_id = self.hat.id

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def register(self, email):
        res = self.client.post('/api/auth/register', json={
            'name': 'H', 'email': email, 'password': 'password123'})
        return ({'Authorization': f"Bearer {res.get_json()['access_token']}"},
                User.query.filter_by(email=email).first())

    def delete(self, auth=None):
        db.session.commit()
        if db.engine.dialect.name == 'sqlite':
            db.session.execute(db.text('PRAGMA foreign_keys = ON'))
        try:
            return self.client.delete(f'/api/hats/{self.hat_id}', headers=auth or self.auth).status_code
        finally:
            db.session.rollback()
            if db.engine.dialect.name == 'sqlite':
                db.session.execute(db.text('PRAGMA foreign_keys = OFF'))

    def test_everything_in_it_is_kept_without_a_hat(self):
        for model, kw in ((Task, {'description': 'Report'}), (DoneTask, {'description': 'Invoice'}),
                          (Goal, {'title': 'Get promoted'})):
            db.session.add(model(user_id=self.user.id, hat_id=self.hat_id, **kw))
        db.session.add(Task(user_id=self.user.id, hat_id=self.other.id, description='Dishes'))
        self.assertEqual(self.delete(), 200)
        self.assertIsNone(db.session.get(Hat, self.hat_id))
        self.assertIsNone(Task.query.filter_by(description='Report').one().hat_id)
        self.assertIsNone(DoneTask.query.one().hat_id)
        self.assertIsNone(Goal.query.one().hat_id)
        self.assertEqual(Task.query.filter_by(description='Dishes').one().hat_id, self.other.id)

    def calendar_hats(self, chosen):
        conn = CalendarConnection(user_id=self.user.id, provider='google', access_token='x',
                                  prefs=calendar_prefs.dump({**calendar_prefs.load(None), 'hat_ids': chosen}))
        db.session.add(conn)
        self.assertEqual(self.delete(), 200)
        return CalendarConnection.query.one().prefs_dict()['hat_ids']

    def test_calendar_forgets_the_hat(self):
        self.assertEqual(self.calendar_hats([self.hat_id, self.other.id]), [self.other.id])

    def test_calendar_limited_to_only_this_hat_does_not_become_every_hat(self):
        self.assertEqual(self.calendar_hats([self.hat_id]), [])

    def test_calendar_with_every_hat_stays_that_way(self):
        self.assertIsNone(self.calendar_hats(None))

    def test_someone_elses_hat_cannot_be_deleted(self):
        auth, _ = self.register('other@example.com')
        self.assertEqual(self.delete(auth), 404)
        self.assertIsNotNone(db.session.get(Hat, self.hat_id))


if __name__ == '__main__':
    unittest.main()
