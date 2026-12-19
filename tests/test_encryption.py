"""
Chats, memory notes and calendar tokens are encrypted in the database: the
raw rows hold only ciphertext, the app reads them back as normal, rows saved
before encryption get converted, and a key can be rotated.

    python -m pytest tests/test_encryption.py
"""
import json
import os
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from sqlalchemy import text  # noqa: E402

import backend.app as appmod  # noqa: E402
from backend import field_crypto  # noqa: E402
from backend.app import (app, db, limiter, User, ChatThread, CoachMemory,  # noqa: E402
                         CalendarConnection, append_chat_thread)

limiter.enabled = False
SECRET = 'I told the coach something private'


class EncryptionTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'DATA_ENCRYPTION_KEY': 'key-one-long-random-string'})
        self.env.start()
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.user = User(email='p@example.com', name='P', password_hash='x')
        db.session.add(self.user)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.env.stop()

    def raw(self, table, column):
        with db.engine.connect() as conn:
            return [r[0] for r in conn.execute(text(f'SELECT {column} FROM {table}'))]

    def _save_everything(self):
        append_chat_thread(self.user.id, 'cbt', [{'role': 'user', 'content': SECRET}])
        db.session.add(CoachMemory(user_id=self.user.id, content='Has a dentist phobia'))
        db.session.add(CalendarConnection(user_id=self.user.id, provider='google',
                                          access_token='ya29.access', refresh_token='1//refresh'))
        db.session.commit()

    def test_database_holds_only_ciphertext(self):
        self._save_everything()
        for table, column, plain in [('chat_thread', 'messages', SECRET),
                                     ('coach_memory', 'content', 'dentist'),
                                     ('calendar_connection', 'access_token', 'ya29'),
                                     ('calendar_connection', 'refresh_token', 'refresh')]:
            value = self.raw(table, column)[0]
            self.assertTrue(value.startswith('enc1:'), f'{table}.{column} not encrypted')
            self.assertNotIn(plain, value)

    def test_app_reads_it_back_normally(self):
        self._save_everything()
        db.session.expire_all()
        thread = ChatThread.query.filter_by(user_id=self.user.id, tool_id='cbt').first()
        self.assertEqual(thread.messages_list()[0]['content'], SECRET)
        self.assertEqual(CoachMemory.query.first().content, 'Has a dentist phobia')
        conn = CalendarConnection.query.first()
        self.assertEqual((conn.access_token, conn.refresh_token), ('ya29.access', '1//refresh'))

    def test_rows_saved_before_encryption_are_read_then_converted(self):
        with db.engine.connect() as c:
            c.execute(text("INSERT INTO chat_thread (user_id, tool_id, messages) VALUES (:u, 'cbt', :m)"),
                      {'u': self.user.id, 'm': json.dumps([{'role': 'user', 'content': SECRET}])})
            c.execute(text("INSERT INTO coach_memory (user_id, coach_id, content) VALUES (:u, '', 'old note')"),
                      {'u': self.user.id})
            c.commit()
        self.assertEqual(ChatThread.query.first().messages_list()[0]['content'], SECRET)   # still readable
        appmod._encrypt_existing_rows()
        self.assertTrue(self.raw('chat_thread', 'messages')[0].startswith('enc1:'))
        self.assertTrue(self.raw('coach_memory', 'content')[0].startswith('enc1:'))
        db.session.expire_all()
        self.assertEqual(CoachMemory.query.first().content, 'old note')

    def test_key_rotation_re_encrypts_under_the_new_key(self):
        self._save_everything()
        before = self.raw('chat_thread', 'messages')[0]
        os.environ['DATA_ENCRYPTION_KEY'] = 'key-two-new,key-one-long-random-string'
        appmod._encrypt_existing_rows()
        after = self.raw('chat_thread', 'messages')[0]
        self.assertNotEqual(before, after)
        os.environ['DATA_ENCRYPTION_KEY'] = 'key-two-new'          # old key can now go
        db.session.expire_all()
        self.assertEqual(ChatThread.query.first().messages_list()[0]['content'], SECRET)

    def test_wrong_key_fails_loudly_not_silently(self):
        self._save_everything()
        os.environ['DATA_ENCRYPTION_KEY'] = 'not-the-key'
        db.session.expire_all()
        with self.assertRaises(field_crypto.DecryptionError):
            CoachMemory.query.first().content

    def test_without_a_key_nothing_is_encrypted_and_health_says_so(self):
        os.environ.pop('DATA_ENCRYPTION_KEY')
        self._save_everything()
        self.assertEqual(self.raw('coach_memory', 'content')[0], 'Has a dentist phobia')
        health = app.test_client().get('/api/health').get_json()
        self.assertEqual(health['encryption'], {'key_set': False, 'keys': 0})

    def test_long_notes_fit(self):
        db.session.add(CoachMemory(user_id=self.user.id, content='x' * 500))
        db.session.commit()
        db.session.expire_all()
        self.assertEqual(len(CoachMemory.query.first().content), 500)


if __name__ == '__main__':
    unittest.main()


class ContentEncryptionTests(EncryptionTests):
    """Tasks, notes, goals, hats and plans are encrypted too, through the real
    API, and read back normally."""
    test_database_holds_only_ciphertext = None
    test_app_reads_it_back_normally = None
    test_rows_saved_before_encryption_are_read_then_converted = None
    test_key_rotation_re_encrypts_under_the_new_key = None
    test_wrong_key_fails_loudly_not_silently = None
    test_without_a_key_nothing_is_encrypted_and_health_says_so = None
    test_long_notes_fit = None

    def test_tasks_goals_hats_and_plans_stored_encrypted(self):
        from flask_jwt_extended import create_access_token
        from backend.app import Task, Goal, GoalMilestone, Hat, YearPlan
        auth = {'Authorization': f'Bearer {create_access_token(identity=str(self.user.id))}'}
        c = app.test_client()
        r = c.post('/api/plan', headers=auth, json={'areas': ['Therapy'], 'focuses': [{
            'area': 'Therapy', 'aspiration': 'Feel steadier', 'why': 'For my kids', 'focus': 'See my psychologist',
            'kind': 'goal', 'milestones': ['Book first session'], 'habit': 'Journal for 5 minutes',
            'frequency': 'daily', 'small': 'One line', 'obstacle': '', 'if_then': '',
            'first_step': {'text': 'Call the clinic', 'date': '2027-01-04', 'time': ''}}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        for table, column, plain in [('task', 'description', 'clinic'), ('task', 'notes', 'One line'),
                                     ('goal', 'title', 'psychologist'), ('goal', 'why', 'kids'),
                                     ('goal_milestone', 'title', 'session'), ('hat', 'name', 'Therapy'),
                                     ('year_plan', 'data', 'psychologist')]:
            values = [v for v in self.raw(table, column) if v]
            self.assertTrue(values, f'{table}.{column} empty')
            for v in values:
                self.assertTrue(v.startswith('enc1:'), f'{table}.{column} not encrypted')
                self.assertNotIn(plain, v)
        db.session.expire_all()
        tasks = c.get('/api/tasks?view_date=2027-01-04', headers=auth).get_json()
        tasks = tasks.get('tasks', tasks) if isinstance(tasks, dict) else tasks
        self.assertIn('Call the clinic', [t['description'] for t in tasks])
        self.assertEqual(Goal.query.first().title, 'See my psychologist')
        self.assertIn('Therapy', [h.name for h in Hat.query.all()])
