"""
Subtasks are found by id, so every row needs its own. Lists saved with repeated
ids (from the AI tools) used to tick two rows at once and redraw themselves when
one was deleted.

    python -m pytest tests/test_subtasks.py
"""
import json
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')
os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-ant-test')

from backend.app import (app, db, limiter, User, Task, DoneTask, Hat, ChatUndo,  # noqa: E402
                         check_task_limit, CalendarBusy)
from backend import ai_chat, subtasks  # noqa: E402

limiter.enabled = False

DAMAGED = [{'id': 'st-ai-1', 'text': 'Book venue', 'done': False},
           {'id': 'st-ai-2', 'text': 'Invite list', 'done': False},
           {'id': 'st-ai-1', 'text': 'Order cake', 'done': True},
           {'id': 'st-ai-2', 'text': 'Playlist', 'done': False}]


def ids(items):
    return [s['id'] for s in items]


class NormalizeTests(unittest.TestCase):
    def test_repeated_ids_are_separated_and_nothing_else_changes(self):
        out = subtasks.normalize(DAMAGED)
        self.assertEqual(len(set(ids(out))), 4)
        self.assertEqual([(s['text'], s['done']) for s in out],
                         [(s['text'], s['done']) for s in DAMAGED])

    def test_same_list_gives_the_same_ids_every_time(self):
        raw = json.dumps(DAMAGED + ['plain text', {'text': 'no id'}])
        self.assertEqual(subtasks.normalize(raw), subtasks.normalize(raw))

    def test_already_clean_list_is_unchanged(self):
        once = subtasks.normalize(DAMAGED)
        self.assertEqual(subtasks.normalize(once), once)

    def test_a_made_up_id_never_collides_with_a_real_one(self):
        out = subtasks.normalize([{'id': 'a', 'text': '1'}, {'id': 'a-2', 'text': '2'},
                                  {'id': 'a', 'text': '3'}, {'id': 'a-2', 'text': '4'}])
        self.assertEqual(len(set(ids(out))), 4)

    def test_odd_input(self):
        for raw in (None, '', 'not json', 5, [], '[]', [None, '  ', {'id': 'x', 'text': ''}]):
            self.assertEqual(subtasks.normalize(raw), [], raw)
        self.assertEqual([s['text'] for s in subtasks.normalize({'0': {'text': 'old'}})], ['old'])

    def test_new_ids_differ(self):
        self.assertEqual(len({subtasks.new_id() for _ in range(500)}), 500)


class SubtaskApiTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'S', 'email': 'subtasks@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='subtasks@example.com').first()
        self.svc = ai_chat.TaskChatService(db, Task, Hat, ChatUndo, check_task_limit,
                                           CalendarBusy=CalendarBusy)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def add(self, items, **kw):
        t = Task(user_id=self.user.id, description='Plan party', subtasks=json.dumps(items), **kw)
        db.session.add(t)
        db.session.commit()
        return t.id

    def shown(self, tid):
        tasks = self.client.get('/api/tasks', headers=self.auth).get_json()
        return next(t for t in tasks if t['id'] == tid)['subtasks']

    def save(self, tid, items):
        res = self.client.put(f'/api/tasks/{tid}', json={'subtasks': items}, headers=self.auth)
        self.assertEqual(res.status_code, 200)
        return res.get_json()['subtasks']

    def test_tick_and_delete_touch_one_row_of_a_damaged_list(self):
        tid = self.add(DAMAGED)
        rows = self.shown(tid)
        # exactly what the app does: match by id
        ticked = self.save(tid, [{**s, 'done': True} if s['id'] == rows[0]['id'] else s for s in rows])
        self.assertEqual([s['done'] for s in ticked], [True, False, True, False])
        left = self.save(tid, [s for s in ticked if s['id'] != rows[1]['id']])
        self.assertEqual([s['text'] for s in left], ['Book venue', 'Order cake', 'Playlist'])
        self.assertEqual(self.shown(tid), left)

    def test_an_old_tab_cannot_save_repeated_ids_or_blank_rows(self):
        saved = self.save(self.add([]), DAMAGED + [{'id': 'x', 'text': '   '}])
        self.assertEqual(len(saved), 4)
        self.assertEqual(len(set(ids(saved))), 4)

    def test_ai_added_subtasks_get_ids_of_their_own(self):
        tid = self.add(DAMAGED[:2])
        self.svc._manage_subtasks(self.user.id, {
            'task_id': tid, 'add': ['Candles', 'Balloons'], 'update': [], 'remove': []}, [], [])
        rows = self.shown(tid)
        self.assertEqual([s['text'] for s in rows], ['Book venue', 'Invite list', 'Candles', 'Balloons'])
        self.assertEqual(len(set(ids(rows))), 4)

    def test_repeating_task_starts_again_with_everything_unticked(self):
        tid = self.add(DAMAGED, recurring='daily')
        self.client.post(f'/api/tasks/{tid}/done', headers=self.auth)
        again = Task.query.filter_by(user_id=self.user.id).one()
        self.assertEqual([s['done'] for s in again.subtasks_list()], [False] * 4)
        self.assertEqual([s['done'] for s in DoneTask.query.one().subtasks_list()],
                         [False, False, True, False])


if __name__ == '__main__':
    unittest.main()
