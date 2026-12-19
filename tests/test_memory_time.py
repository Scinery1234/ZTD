"""
Memory and other conversations, over time — and incognito.

The bug this covers: the user had the flu, mentioned it to the Recovery Coach,
recovered, and told the coaches so "many times" — yet they kept treating the
flu as current. Two causes:

  1. Excerpts of other coaches' conversations were shown with no date at all,
     next to "today is …", so a twelve-day-old "I've got the flu" read as now.
     That old transcript was re-sent to every coach on every turn, so a
     correction made in one conversation never stuck.
  2. Memory notes carried a bare date the model had to do arithmetic on, and a
     corrected note kept the date of the stale note it replaced.

These tests pin what the model is shown. Whether it reasons well with it is a
model-behaviour question these can't settle, but without this input it had no
chance.

    python -m pytest tests/test_memory_time.py
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, 'backend'))

from backend.app import (  # noqa: E402
    app, db, limiter, User, Hat, Task, ChatUndo, ChatThread, CoachMemory,
    append_chat_thread, check_task_limit, migrate_db,
)

limiter.enabled = False

import ai_chat  # noqa: E402
import coaching  # noqa: E402
import memory_notes  # noqa: E402
import scheduling  # noqa: E402
import thread_context  # noqa: E402

SYD = 'Australia/Sydney'


def final(text='Okay.'):
    return SimpleNamespace(stop_reason='end_turn',
                           content=[SimpleNamespace(type='text', text=text)])


def tool_call(name, args):
    return SimpleNamespace(stop_reason='tool_use', content=[
        SimpleNamespace(type='tool_use', name=name, input=args, id='toolu_1')])


class FakeMessages:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0) if self.script else final()


class FakeClient:
    def __init__(self, script=None):
        self.messages = FakeMessages(script)
        self.beta = type('Beta', (), {'messages': self.messages})()  # client.beta.messages


# ── wording ──────────────────────────────────────────────────────────────────
class AgeWordingTests(unittest.TestCase):
    NOW = datetime(2026, 12, 5, 1, 0)   # noon Saturday 5 Dec in Sydney

    def test_same_local_day_is_today(self):
        self.assertEqual(scheduling.age_phrase(self.NOW - timedelta(hours=1), SYD, self.NOW), 'today')

    def test_late_last_night_is_yesterday_not_today(self):
        """11:30pm Friday in Sydney is under 24h ago at noon Saturday, but it
        was yesterday — counting hours would get this wrong."""
        then = datetime(2026, 12, 4, 12, 30)   # 23:30 Fri in Sydney
        self.assertEqual(scheduling.age_phrase(then, SYD, self.NOW), 'yesterday')

    def test_days_weeks_months(self):
        self.assertEqual(scheduling.age_phrase(self.NOW - timedelta(days=12), SYD, self.NOW), '12 days ago')
        self.assertEqual(scheduling.age_phrase(self.NOW - timedelta(days=35), SYD, self.NOW), '5 weeks ago')
        self.assertEqual(scheduling.age_phrase(self.NOW - timedelta(days=240), SYD, self.NOW), '8 months ago')

    def test_stamp_gives_age_then_date(self):
        self.assertEqual(scheduling.stamp(self.NOW - timedelta(days=12), SYD, self.NOW),
                         '12 days ago, Mon 23 Nov')

    def test_missing_time_is_said_plainly(self):
        self.assertEqual(scheduling.age_phrase(None), 'at an unknown time')


class _DBCase(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.user = User(email='mem@example.com', name='M', password_hash='x', tier='pro')
        db.session.add(self.user)
        db.session.commit()
        db.session.add(Hat(user_id=self.user.id, name='Main Hat'))
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _old_flu_thread(self, days=12):
        t = ChatThread(user_id=self.user.id, tool_id='recovery', messages=json.dumps([
            {'role': 'assistant', 'content': 'How much is in the tank?'},
            {'role': 'user', 'content': "about a 2, I've got the flu"},
        ]))
        db.session.add(t)
        db.session.commit()
        t.updated_at = datetime.utcnow() - timedelta(days=days)
        db.session.commit()
        return t


# ── other conversations ─────────────────────────────────────────────────────
class ThreadContextTests(_DBCase):
    def test_other_conversation_says_how_old_it_is(self):
        self._old_flu_thread()
        block = thread_context.thread_context_block(ChatThread, self.user.id, 'cbt', SYD)
        self.assertIn('[Recovery Coach — last active 12 days ago', block)
        self.assertIn("I've got the flu", block)

    def test_block_tells_the_model_these_are_the_past(self):
        self._old_flu_thread()
        block = thread_context.thread_context_block(ChatThread, self.user.id, 'cbt', SYD)
        self.assertIn('These are the PAST, not the present', block)
        self.assertIn('an illness', block)
        self.assertIn('overrides these excerpts', block)

    def test_recovery_coach_has_a_human_label(self):
        self._old_flu_thread()
        block = thread_context.thread_context_block(ChatThread, self.user.id, 'cbt', SYD)
        self.assertNotIn('[recovery', block)

    def test_saved_messages_get_their_own_time(self):
        append_chat_thread(self.user.id, 'recovery', [{'role': 'user', 'content': 'hi'}])
        saved = ChatThread.query.filter_by(user_id=self.user.id, tool_id='recovery').one()
        ts = saved.messages_list()[-1]['ts']
        self.assertLess(abs((datetime.fromisoformat(ts) - datetime.utcnow()).total_seconds()), 5)

    def test_existing_ts_is_kept(self):
        append_chat_thread(self.user.id, 'cbt', [{'role': 'user', 'content': 'hi',
                                                   'ts': '2026-01-01T00:00:00'}])
        saved = ChatThread.query.filter_by(user_id=self.user.id, tool_id='cbt').one()
        self.assertEqual(saved.messages_list()[-1]['ts'], '2026-01-01T00:00:00')

    def test_message_age_shown_when_it_differs_from_the_conversation(self):
        """A conversation active today can still contain last month's message."""
        old = (datetime.utcnow() - timedelta(days=30)).isoformat()
        new = datetime.utcnow().isoformat()
        db.session.add(ChatThread(user_id=self.user.id, tool_id='recovery', messages=json.dumps([
            {'role': 'user', 'content': 'I have the flu', 'ts': old},
            {'role': 'user', 'content': 'feeling great now', 'ts': new},
        ])))
        db.session.commit()
        block = thread_context.thread_context_block(ChatThread, self.user.id, 'cbt', SYD)
        self.assertIn('weeks ago) User: I have the flu', block)
        self.assertIn('(today) User: feeling great now', block)


# ── memory notes ─────────────────────────────────────────────────────────────
class MemoryNoteTests(_DBCase):
    def _note(self, text, days_ago):
        n = CoachMemory(user_id=self.user.id, coach_id='recovery', content=text,
                        created_at=datetime.utcnow() - timedelta(days=days_ago))
        db.session.add(n)
        db.session.commit()
        return n

    def test_note_shows_its_age(self):
        self._note('User has the flu.', 12)
        snap = memory_notes.memory_snapshot(CoachMemory, self.user.id, SYD)
        self.assertIn('saved 12 days ago', snap)
        self.assertIn('Recovery Coach', snap)

    def test_updating_a_note_records_when(self):
        """A corrected note must not keep the date of the stale one it replaced."""
        n = self._note('User has the flu.', 20)
        res = memory_notes.handle_memory_tool(
            db, CoachMemory, self.user, 'cbt', 'memory_update',
            {'id': n.id, 'content': 'User has recovered from the flu.'})
        self.assertEqual(res['content']['updated_id'], n.id)
        fresh = db.session.get(CoachMemory, n.id)
        self.assertIsNotNone(fresh.updated_at)
        snap = memory_notes.memory_snapshot(CoachMemory, self.user.id, SYD)
        self.assertIn('saved 3 weeks ago', snap)
        self.assertIn('updated today', snap)
        self.assertIn('recovered from the flu', snap)

    def test_guidance_covers_things_that_pass(self):
        g = memory_notes.MEMORY_GUIDANCE
        for phrase in ('TIME AND RELEVANCE', 'illness', 'beats anything older',
                       "I don't have the flu", 'save a short dated note'):
            self.assertIn(phrase, g)

    def test_api_returns_updated_at(self):
        n = self._note('x', 1)
        self.assertIn('updated_at', n.to_dict())


# ── the whole prompt, the way a coach sees it ───────────────────────────────
class PromptTests(_DBCase):
    def _coach(self, script=None):
        svc = coaching.CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo,
                                       CoachMemory=CoachMemory, ChatThread=ChatThread)
        svc.client = FakeClient(script)
        return svc

    def test_the_reported_bug_scenario(self):
        """Old Recovery chat about the flu; user now talking to the CBT coach."""
        self._old_flu_thread(days=12)
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [], tz_name=SYD)
        system = svc.client.messages.calls[-1]['system']
        self.assertIn('Recovery Coach — last active 12 days ago', system)
        self.assertIn('These are the PAST', system)
        # And the coach is told today's date and time in the same prompt.
        self.assertIn('The current date and time for the user is', system)

    def test_assistant_sees_the_same_ages(self):
        self._old_flu_thread(days=12)
        svc = ai_chat.TaskChatService(db, Task, Hat, ChatUndo, check_task_limit,
                                      CoachMemory=CoachMemory, ChatThread=ChatThread)
        svc.client = FakeClient()
        svc.run(self.user, None, 'hi', [], tz_name=SYD)
        self.assertIn('last active 12 days ago', svc.client.messages.calls[-1]['system'])


# ── incognito ────────────────────────────────────────────────────────────────
class IncognitoTests(_DBCase):
    def _coach(self, script=None):
        svc = coaching.CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo,
                                       CoachMemory=CoachMemory, ChatThread=ChatThread)
        svc.client = FakeClient(script)
        return svc

    def _tool_names(self, call):
        return {t['name'] for t in call['tools']}

    def test_no_memory_tools_offered(self):
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [], incognito=True)
        self.assertFalse(self._tool_names(svc.client.messages.calls[-1]) & memory_notes.MEMORY_TOOL_NAMES)

    def test_memory_tools_offered_normally(self):
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [])
        self.assertTrue(memory_notes.MEMORY_TOOL_NAMES <= self._tool_names(svc.client.messages.calls[-1]))

    def test_a_memory_call_is_refused_even_if_attempted(self):
        """The model can't be offered a tool it doesn't have — but if it emits
        one anyway, nothing may be written."""
        svc = self._coach([tool_call('memory_save', {'notes': ['User told me a secret.']}),
                           final()])
        svc.run(self.user, 'cbt', 'remember this', [], incognito=True)
        self.assertEqual(CoachMemory.query.count(), 0)

    def test_prompt_says_it_is_private(self):
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [], incognito=True)
        self.assertIn('INCOGNITO', svc.client.messages.calls[-1]['system'])

    def test_existing_memory_is_still_available(self):
        db.session.add(CoachMemory(user_id=self.user.id, coach_id='cbt', content='User likes walks.'))
        db.session.commit()
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [], incognito=True)
        self.assertIn('User likes walks.', svc.client.messages.calls[-1]['system'])

    def test_tasks_still_work(self):
        svc = self._coach([tool_call('save_tasks', {'tasks': [{'description': 'Walk'}]}), final()])
        svc.run(self.user, 'cbt', 'add walk', [], incognito=True)
        self.assertEqual(Task.query.filter_by(user_id=self.user.id).count(), 1)

    def test_assistant_incognito_too(self):
        svc = ai_chat.TaskChatService(db, Task, Hat, ChatUndo, check_task_limit,
                                      CoachMemory=CoachMemory, ChatThread=ChatThread)
        svc.client = FakeClient([tool_call('memory_save', {'notes': ['x']}), final()])
        svc.run(self.user, None, 'remember x', [], incognito=True)
        self.assertEqual(CoachMemory.query.count(), 0)
        self.assertFalse(self._tool_names(svc.client.messages.calls[0]) & memory_notes.MEMORY_TOOL_NAMES)

    def test_the_next_normal_turn_has_memory_back(self):
        svc = self._coach()
        svc.run(self.user, 'cbt', 'hi', [], incognito=True)
        svc.run(self.user, 'cbt', 'hi', [])
        self.assertTrue(memory_notes.MEMORY_TOOL_NAMES <= self._tool_names(svc.client.messages.calls[-1]))


class IncognitoRouteTests(_DBCase):
    def setUp(self):
        super().setUp()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'R', 'email': 'inc@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.uid = User.query.filter_by(email='inc@example.com').one().id
        os.environ['ANTHROPIC_API_KEY'] = 'test-key'
        self._saved = (ai_chat.anthropic, coaching.anthropic)
        ai_chat.anthropic = SimpleNamespace(Anthropic=lambda *a, **kw: FakeClient())
        coaching.anthropic = SimpleNamespace(Anthropic=lambda *a, **kw: FakeClient())

    def tearDown(self):
        ai_chat.anthropic, coaching.anthropic = self._saved
        os.environ.pop('ANTHROPIC_API_KEY', None)
        super().tearDown()

    def _threads(self):
        return ChatThread.query.filter_by(user_id=self.uid).count()

    def test_incognito_coach_turn_is_not_saved(self):
        res = self.client.post('/api/coach', headers=self.auth,
                               json={'coach_id': 'cbt', 'message': 'private', 'incognito': True})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()['incognito'])
        self.assertEqual(self._threads(), 0)

    def test_incognito_chat_turn_is_not_saved(self):
        res = self.client.post('/api/chat', headers=self.auth,
                               json={'message': 'private', 'incognito': True})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._threads(), 0)

    def test_normal_turn_is_saved(self):
        self.client.post('/api/coach', headers=self.auth, json={'coach_id': 'cbt', 'message': 'hi'})
        self.assertEqual(self._threads(), 1)

    def test_only_a_real_true_turns_it_on(self):
        """'false' is a truthy string; it must not make a turn private by accident,
        and nothing but JSON true should either."""
        for value in ('false', 'true', 1, 'yes'):
            ChatThread.query.filter_by(user_id=self.uid).delete()
            db.session.commit()
            self.client.post('/api/coach', headers=self.auth,
                             json={'coach_id': 'cbt', 'message': 'hi', 'incognito': value})
            self.assertEqual(self._threads(), 1, f'incognito={value!r} should not apply')

    def test_incognito_never_shows_up_in_another_coach(self):
        self.client.post('/api/coach', headers=self.auth,
                         json={'coach_id': 'cbt', 'message': 'a private thing', 'incognito': True})
        block = thread_context.thread_context_block(ChatThread, self.uid, 'guide')
        self.assertNotIn('a private thing', block)


# ── production upgrade path ─────────────────────────────────────────────────
class MigrationTests(unittest.TestCase):
    def test_existing_memory_table_gains_updated_at(self):
        """Production already has coach_memory without the new column."""
        with app.app_context():
            db.session.remove()
            db.drop_all()
            from sqlalchemy import text, inspect
            with db.engine.begin() as conn:
                conn.execute(text(
                    'CREATE TABLE coach_memory (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, '
                    "coach_id VARCHAR(20) DEFAULT '', content VARCHAR(500) NOT NULL, created_at DATETIME)"))
                conn.execute(text(
                    "INSERT INTO coach_memory (user_id, coach_id, content, created_at) "
                    "VALUES (1, 'cbt', 'old note', '2026-01-01 00:00:00')"))
            migrate_db()
            cols = {c['name'] for c in inspect(db.engine).get_columns('coach_memory')}
            self.assertIn('updated_at', cols)
            row = CoachMemory.query.one()
            self.assertEqual(row.content, 'old note')
            self.assertIsNone(row.updated_at)
            db.session.remove()
            db.drop_all()


if __name__ == '__main__':
    unittest.main()
