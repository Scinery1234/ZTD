"""
The AI can mark tasks done (not delete them) when the user says they finished
them — like ticking them off in the app — and undo it.

    python -m pytest tests/test_complete_tasks.py
"""
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')
os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-ant-test')

import backend.app as appmod  # noqa: E402
from backend.app import (app, db, limiter, User, Task, DoneTask, Hat, ChatUndo,  # noqa: E402
                         check_task_limit, CalendarBusy)
from backend import ai_chat, coaching  # noqa: E402

limiter.enabled = False


class CompleteTasksTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.user = User(email='done@example.com', name='D', password_hash='x', tier='premium')
        db.session.add(self.user)
        db.session.commit()
        self.svc = ai_chat.TaskChatService(
            db, Task, Hat, ChatUndo, check_task_limit, CalendarBusy=CalendarBusy,
            complete_task=appmod._complete_task_by_id, uncomplete_task=appmod._uncomplete_task)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def add(self, desc, **kw):
        t = Task(user_id=self.user.id, description=desc, **kw)
        db.session.add(t)
        db.session.commit()
        return t.id

    def test_marks_done_not_deleted(self):
        tid = self.add('Pay the electricity invoice')
        undo_ops, actions = [], []
        out = self.svc._complete_tasks(self.user.id, {'ids': [tid]}, undo_ops, actions)
        self.assertEqual(out['content']['completed_count'], 1)
        self.assertIsNone(db.session.get(Task, tid))
        done = DoneTask.query.filter_by(user_id=self.user.id).all()
        self.assertEqual([d.description for d in done], ['Pay the electricity invoice'])
        self.assertEqual(actions, [{'action': 'completed', 'count': 1}])

    def test_repeating_task_comes_back_and_undo_restores(self):
        tid = self.add('Water plants', recurring='weekly')
        undo_ops, actions = [], []
        self.svc._complete_tasks(self.user.id, {'ids': [tid]}, undo_ops, actions)
        self.assertEqual(Task.query.filter_by(description='Water plants').count(), 1)  # next week's
        self.assertEqual(DoneTask.query.count(), 1)
        for op in reversed(undo_ops):
            self.svc._apply_inverse(self.user.id, op)
        db.session.commit()
        self.assertEqual(DoneTask.query.count(), 0)
        self.assertEqual(Task.query.filter_by(description='Water plants').count(), 1)

    def test_other_users_tasks_untouched(self):
        other = User(email='o@example.com', name='O', password_hash='x')
        db.session.add(other); db.session.commit()
        t = Task(user_id=other.id, description='Not yours'); db.session.add(t); db.session.commit()
        out = self.svc._complete_tasks(self.user.id, {'ids': [t.id]}, [], [])
        self.assertEqual(out['content']['completed_count'], 0)
        self.assertIsNotNone(db.session.get(Task, t.id))

    def test_tool_offered_and_prompts_say_dont_ask(self):
        self.assertIn('complete_tasks', [t['name'] for t in ai_chat.TOOLS])
        self.assertIn('complete_tasks', [t['name'] for t in coaching._TASK_EDIT_TOOLS])
        self.assertIn('DONE MEANS DONE', coaching._TASK_AWARENESS)

    def test_ticking_in_the_app_still_works(self):
        client = app.test_client()
        res = client.post('/api/auth/register', json={'name': 'A', 'email': 'a@example.com', 'password': 'password123'})
        auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        tid = client.post('/api/tasks', json={'description': 'Tick me'}, headers=auth).get_json()['id']
        res = client.post(f'/api/tasks/{tid}/done', headers=auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['description'], 'Tick me')


class LongListTests(unittest.TestCase):
    """A hat whose tasks sit past the prompt's cut-off must not look empty."""
    setUp = CompleteTasksTests.setUp
    tearDown = CompleteTasksTests.tearDown
    add = CompleteTasksTests.add

    def test_coach_sees_every_hat_and_can_list_one(self):
        work = Hat(user_id=self.user.id, name='Work'); studies = Hat(user_id=self.user.id, name='Studies')
        db.session.add_all([work, studies]); db.session.commit()
        for i in range(160):
            db.session.add(Task(user_id=self.user.id, hat_id=work.id, description=f'work {i}', position=i))
        for i in range(5):
            db.session.add(Task(user_id=self.user.id, hat_id=studies.id, description=f'study {i}', position=500 + i))
        db.session.commit()
        svc = coaching.CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo)
        snap = svc._task_snapshot(self.user.id)
        self.assertIn('Studies: 5', snap)
        self.assertIn('Work: 160', snap)
        self.assertIn('list_tasks', snap)
        rows = self.svc._list_tasks(self.user.id, {'query': '', 'category': '', 'priority': '',
                                                   'hat_id': studies.id})
        content = rows['content']
        items = content['tasks'] if isinstance(content, dict) else content
        self.assertEqual(len(items), 5)

    def test_short_list_has_no_cutoff_note(self):
        self.add('only one')
        svc = coaching.CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo)
        self.assertNotIn('only the first', svc._task_snapshot(self.user.id))


if __name__ == '__main__':
    unittest.main()
