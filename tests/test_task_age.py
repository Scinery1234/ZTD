"""
The assistant and the coaches see when each task was added, so they can ask
whether an old one still matters. The date must survive everything that rebuilds
a task: undoing a delete, restoring a finished task, a repeating task coming back.

    python -m pytest tests/test_task_age.py
"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')
os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-ant-test')

from backend.app import (app, db, limiter, User, Task, DoneTask, Hat, ChatUndo,  # noqa: E402
                         check_task_limit, CalendarBusy)
from backend import ai_chat, coaching  # noqa: E402

limiter.enabled = False


class TaskAgeTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'T', 'email': 'age@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='age@example.com').first()
        self.added = datetime.utcnow().replace(microsecond=0) - timedelta(days=40)
        self.chat = ai_chat.TaskChatService(db, Task, Hat, ChatUndo, check_task_limit,
                                            CalendarBusy=CalendarBusy)
        self.coach = coaching.CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def add(self, desc='Renew passport', **kw):
        t = Task(user_id=self.user.id, description=desc, created_at=self.added, **kw)
        db.session.add(t)
        db.session.commit()
        return t.id

    def test_assistant_sees_the_age_in_its_prompt_and_when_it_looks_tasks_up(self):
        self.add()
        prompt = str(self.chat._system_prompt(self.user, [], None))
        self.assertRegex(prompt, r'Renew passport[^\n]*added 6 weeks ago')
        self.assertIn('TASK AGE', prompt)
        row = self.chat._list_tasks(self.user.id, {})['content']['tasks'][0]
        self.assertIn(self.added.strftime('%b'), row['added'])

    def test_every_coach_sees_the_age(self):
        self.add(due=datetime.utcnow().strftime('%Y-%m-%d'))
        for coach_id, coach in coaching.COACHES.items():
            with self.subTest(coach_id):
                prompt = str(self.coach._system_prompt(self.user, coach, coach_id))
                self.assertIn('TASK AGE', prompt)
                if 'Renew passport' in prompt:
                    self.assertRegex(prompt, r'Renew passport[^\n]*added ')

    def test_a_task_without_a_date_does_not_break_the_prompt(self):
        tid = self.add()
        db.session.execute(db.text('UPDATE task SET created_at = NULL WHERE id = :i'), {'i': tid})
        db.session.commit()
        self.assertIn('Renew passport', str(self.chat._system_prompt(self.user, [], None)))

    def test_app_gets_the_date(self):
        self.add()
        task = self.client.get('/api/tasks', headers=self.auth).get_json()[0]
        self.assertEqual(task['created_at'], self.added.isoformat())

    def test_undoing_a_delete_keeps_it(self):
        hat = Hat(user_id=self.user.id, name='Gone soon')
        db.session.add(hat)
        db.session.commit()
        tid, undo = self.add(hat_id=hat.id), []
        self.chat._delete_tasks(self.user.id, {'ids': [tid]}, undo, [])
        db.session.delete(hat)                 # the hat is deleted before the undo
        db.session.commit()
        for op in reversed(undo):
            self.chat._apply_inverse(self.user.id, op)
        db.session.commit()
        task = Task.query.one()
        self.assertEqual(task.created_at, self.added)
        self.assertIsNone(task.hat_id)

    def test_restoring_a_finished_task_keeps_it(self):
        self.client.post(f'/api/tasks/{self.add()}/done', headers=self.auth)
        done = DoneTask.query.one()
        res = self.client.post(f'/api/tasks/done/{done.id}/restore', headers=self.auth)
        self.assertLess(res.status_code, 300, res.data)
        self.assertEqual(Task.query.one().created_at, self.added)

    def test_a_repeating_task_keeps_it(self):
        self.client.post(f"/api/tasks/{self.add('Water plants', recurring='weekly')}/done", headers=self.auth)
        self.assertEqual(Task.query.one().created_at, self.added)


if __name__ == '__main__':
    unittest.main()
