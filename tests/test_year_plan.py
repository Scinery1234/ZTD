"""
Plan your year (/plan): defaults, AI drafts (faked), and saving a plan into
hats, goals, the habit and the first step.

    python -m pytest tests/test_year_plan.py
"""
import json
import os
import tempfile
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import (app, db, limiter, User, Hat, Goal, GoalMilestone, Task,  # noqa: E402
                         YearPlan, RoutineReminder)
from backend import year_plan  # noqa: E402

limiter.enabled = False


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason='end_turn',
                               content=[SimpleNamespace(type='text', text=json.dumps(self.payload))])


class HelperTests(unittest.TestCase):
    def test_plan_year_and_first_step(self):
        self.assertEqual(year_plan.plan_year(date(2026, 12, 19)), 2027)
        self.assertEqual(year_plan.plan_year(date(2027, 3, 1)), 2027)
        self.assertEqual(year_plan.default_first_step_date(date(2026, 12, 19)), '2027-01-04')  # first Monday
        self.assertEqual(year_plan.default_first_step_date(date(2027, 3, 1)), '2027-03-02')

    def test_clean_plan_trims_and_caps(self):
        p = year_plan.clean_plan({'areas': ['Health', 'health', 'Home'], 'focuses': [
            {'area': 'Health', 'focus': 'Walk 3 times a week', 'kind': 'intention',
             'milestones': ['x'], 'first_step': {'date': '2027-01-04', 'time': 'bad'}},
            {'area': '', 'focus': 'no area'}] + [{'area': 'Rest', 'focus': f'f{i}'} for i in range(5)]})
        self.assertEqual(p['areas'][:2], ['Health', 'Home'])
        self.assertIn('Rest', p['areas'])
        self.assertEqual(len(p['focuses']), 3)
        self.assertEqual(p['focuses'][0]['milestones'], [])      # intentions have none
        self.assertEqual(p['focuses'][0]['first_step']['time'], '')

    def test_focus_ideas_use_sonnet_low_effort_structured(self):
        client = FakeClient({'ideas': [{'focus': 'Walk 3 times a week', 'kind': 'goal',
                                        'milestones': ['Walk 5 km by June', 'A 10 km walk by December']}]})
        ideas = year_plan.focus_ideas(client, 'Health', 'I feel strong', 'for my kids', 2027)
        self.assertEqual(ideas[0]['focus'], 'Walk 3 times a week')
        kw = client.calls[0]
        self.assertEqual(kw['model'], 'claude-sonnet-5-5')
        self.assertEqual(kw['output_config']['effort'], 'low')
        self.assertEqual(kw['output_config']['format']['type'], 'json_schema')
        self.assertIn('I feel strong', kw['messages'][0]['content'])

    def test_habit_help_only_flags_big_when_they_wrote_one(self):
        client = FakeClient({'too_big': True, 'note': 'x', 'ideas': [{'habit': 'a', 'small': 'b'}]})
        self.assertFalse(year_plan.habit_help(client, 'Walk', 'Strong', '')['too_big'])
        self.assertTrue(year_plan.habit_help(client, 'Walk', 'Strong', 'gym 2 hours daily')['too_big'])


class PlanRouteTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'P', 'email': 'plan@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='plan@example.com').first()
        self.user.tier = 'premium'
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def plan(self, **over):
        f = {'area': 'Health', 'aspiration': 'I feel strong and have energy for my kids',
             'why': 'I want to keep up with them', 'focus': 'Walk 3 times a week', 'kind': 'goal',
             'milestones': ['Walk 5 km by June', '10 km walk by December'],
             'habit': 'After breakfast, a 10-minute walk', 'frequency': 'daily',
             'small': 'Walk to the letterbox', 'obstacle': 'dropoff',
             'if_then': 'If I miss two days, I restart small.',
             'first_step': {'text': 'Find my walking shoes', 'date': '2027-01-04', 'time': '08:00'}}
        f.update(over)
        return {'areas': ['Health', 'Home'], 'focuses': [f], 'morning_reminder': True,
                'timezone': 'Australia/Brisbane'}

    def test_get_gives_defaults_and_obstacles(self):
        d = self.client.get('/api/plan', headers=self.auth).get_json()
        self.assertIn('dropoff', d['obstacles'])
        self.assertIsNone(d['saved'])
        self.assertEqual(d['max_goals_per_hat'], 3)

    def test_save_builds_everything(self):
        res = self.client.post('/api/plan', headers=self.auth, json=self.plan())
        self.assertEqual(res.status_code, 200, res.get_json())
        uid = self.user.id
        health = Hat.query.filter_by(user_id=uid, name='Health').first()
        self.assertIsNotNone(Hat.query.filter_by(user_id=uid, name='Home').first())
        goal = Goal.query.filter_by(user_id=uid, title='Walk 3 times a week').first()
        self.assertEqual(goal.hat_id, health.id)
        self.assertIn('energy for my kids', goal.why)
        self.assertEqual(goal.checkin_every_days, 7)
        self.assertEqual(GoalMilestone.query.filter_by(goal_id=goal.id).count(), 2)
        habit = Task.query.filter_by(user_id=uid, description='After breakfast, a 10-minute walk').first()
        self.assertEqual(habit.recurring, 'daily')
        self.assertIn('Walk to the letterbox', habit.notes)
        self.assertIn('restart small', habit.notes)
        step = Task.query.filter_by(user_id=uid, description='Find my walking shoes').first()
        self.assertEqual((step.scheduled_date, step.scheduled_time), ('2027-01-04', '08:00'))
        self.assertIsNotNone(step.milestone_id)
        self.assertTrue(RoutineReminder.query.filter_by(user_id=uid).first().morning_on)
        saved = self.client.get('/api/plan', headers=self.auth).get_json()['saved']
        self.assertEqual(saved['focuses'][0]['focus'], 'Walk 3 times a week')

    def test_existing_hat_reused_not_duplicated(self):
        db.session.add(Hat(user_id=self.user.id, name='health'))
        db.session.commit()
        self.client.post('/api/plan', headers=self.auth, json=self.plan())
        self.assertEqual(Hat.query.filter(Hat.user_id == self.user.id,
                                          db.func.lower(Hat.name) == 'health').count(), 1)

    def test_full_hat_keeps_tasks_and_says_why(self):
        h = Hat(user_id=self.user.id, name='Health')
        db.session.add(h); db.session.commit()
        for i in range(3):
            db.session.add(Goal(user_id=self.user.id, hat_id=h.id, title=f'g{i}'))
        db.session.commit()
        d = self.client.post('/api/plan', headers=self.auth, json=self.plan()).get_json()
        self.assertEqual(d['created']['goals'], [])
        self.assertTrue(any('already has 3 active goals' in n for n in d['notes']))
        self.assertEqual(len(d['created']['tasks']), 2)

    def test_needs_a_focus(self):
        res = self.client.post('/api/plan', headers=self.auth, json={'areas': ['Health'], 'focuses': []})
        self.assertEqual(res.status_code, 400)

    def test_ai_routes_without_a_key_degrade_gracefully(self):
        with mock.patch.object(appmod, '_plan_ai_client', return_value=None):
            d = self.client.post('/api/plan/focus-ideas', headers=self.auth, json={'area': 'Health'}).get_json()
            self.assertTrue(d['unavailable'])
        fake = FakeClient({'ideas': [{'focus': 'Walk', 'kind': 'intention', 'milestones': []}]})
        with mock.patch.object(appmod, '_plan_ai_client', return_value=fake):
            d = self.client.post('/api/plan/focus-ideas', headers=self.auth,
                                 json={'area': 'Health', 'aspiration': 'strong'}).get_json()
            self.assertEqual(d['ideas'][0]['focus'], 'Walk')

    def test_account_deletion_removes_plan(self):
        self.client.post('/api/plan', headers=self.auth, json=self.plan())
        self.client.delete('/api/auth/me', headers=self.auth, json={'password': 'password123'})
        self.assertEqual(YearPlan.query.count(), 0)


if __name__ == '__main__':
    unittest.main()
