"""
Plan your year (/plan): defaults, AI drafts (faked), and saving a plan into
hats, goals, the habit and the first step.

    python -m pytest tests/test_year_plan.py
"""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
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


class PlanStatsTests(PlanRouteTests):
    """Counts for the admin funnel: no content, works signed out."""
    def test_events_counted_and_shown_in_admin(self):
        from backend.app import PlanStat
        anon = app.test_client()
        self.assertEqual(anon.post('/api/plan/event', json={'event': 'view'}).status_code, 200)
        for e in ('start', 'step:areas', 'step:areas', 'finish'):
            self.client.post('/api/plan/event', headers=self.auth, json={'event': e})
        self.assertEqual(self.client.post('/api/plan/event', headers=self.auth,
                                          json={'event': 'my secret goal'}).status_code, 400)
        self.assertEqual(PlanStat.query.filter_by(event='view', user_id=0).first().count, 1)
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'k'}):
            d = self.client.get('/api/admin/usage', headers={'X-Admin-Key': 'k'}).get_json()
        steps = {f['event']: f for f in d['plan']['funnel']}
        self.assertEqual(steps['view']['total'], 1)
        self.assertEqual(steps['step:areas']['total'], 2)
        self.assertEqual(steps['step:areas']['people'], 1)     # same person twice
        self.assertEqual(d['plan']['started'], 1)
        self.assertEqual(steps['finish']['people'], 1)

    def test_who_used_it_name_and_how_far(self):
        from backend.app import PlanRun
        anon = app.test_client()
        for e in ('start', 'step:areas', 'step:aspiration', 'step:areas', 'emailed'):
            anon.post('/api/plan/event', json={'event': e, 'run': 'abc12345xyz', 'name': '  Sam  '})
        anon.post('/api/plan/event', json={'event': 'start', 'run': 'BAD id!', 'name': 'x'})
        anon.post('/api/plan/event', json={'event': 'start', 'run': 'old00000run', 'name': 'Old'})
        old = PlanRun.query.filter_by(run_id='old00000run').first()
        old.updated_at = old.started_at = datetime.utcnow() - timedelta(days=61)
        db.session.commit()
        anon.post('/api/plan/event', json={'event': 'view'})             # no run: counts only
        anon.post('/api/plan/event', json={'event': 'step:habit', 'run': 'abc12345xyz'})
        self.assertIsNone(PlanRun.query.filter_by(run_id='old00000run').first())   # 60 days
        self.assertEqual(PlanRun.query.count(), 1)
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'k'}):
            d = self.client.get('/api/admin/usage', headers={'X-Admin-Key': 'k'}).get_json()
        r = d['plan']['runs'][0]
        self.assertEqual(r['name'], 'Sam')
        self.assertEqual(r['furthest'], 'Habit')                  # furthest, not latest
        self.assertTrue(r['emailed'])
        self.assertFalse(r['signed_in'])

    def test_deleting_account_removes_their_counts(self):
        from backend.app import PlanStat
        self.client.post('/api/plan/event', headers=self.auth, json={'event': 'start', 'run': 'mine0000run', 'name': 'Me'})
        self.client.delete('/api/auth/me', headers=self.auth, json={'password': 'password123'})
        self.assertEqual(PlanStat.query.filter(PlanStat.user_id != 0).count(), 0)
        from backend.app import PlanRun
        self.assertEqual(PlanRun.query.count(), 0)

    # Don't re-run the parent's tests here.
    test_get_gives_defaults_and_obstacles = None
    test_save_builds_everything = None
    test_existing_hat_reused_not_duplicated = None
    test_full_hat_keeps_tasks_and_says_why = None
    test_needs_a_focus = None
    test_ai_routes_without_a_key_degrade_gracefully = None
    test_account_deletion_removes_plan = None


class NoAccountTests(PlanRouteTests):
    """Doing the activity without an account, getting it by email, and
    setting it up in happen later from the email's link."""
    test_get_gives_defaults_and_obstacles = None
    test_save_builds_everything = None
    test_existing_hat_reused_not_duplicated = None
    test_full_hat_keeps_tasks_and_says_why = None
    test_needs_a_focus = None
    test_ai_routes_without_a_key_degrade_gracefully = None
    test_account_deletion_removes_plan = None

    def setUp(self):
        super().setUp()
        self.sent = []
        self.p = mock.patch.object(appmod, '_send_email_result',
                                   side_effect=lambda to, subj, html: (self.sent.append((to, subj, html)) or (True, None)))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_signed_out_get_and_ai_work(self):
        anon = app.test_client()
        d = anon.get('/api/plan').get_json()
        self.assertFalse(d['signed_in'])
        self.assertEqual(d['hats'], [])
        fake = FakeClient({'ideas': [{'focus': 'Walk', 'kind': 'intention', 'milestones': []}]})
        with mock.patch.object(appmod, '_plan_ai_client', return_value=fake):
            r = anon.post('/api/plan/focus-ideas', json={'area': 'Health', 'aspiration': 'strong'})
        self.assertEqual(r.get_json()['ideas'][0]['focus'], 'Walk')

    def test_signed_in_get_has_first_name(self):
        self.assertEqual(self.client.get('/api/plan', headers=self.auth).get_json()['first_name'], 'P')

    def test_email_then_claim_after_signup(self):
        from backend.app import PendingPlan
        anon = app.test_client()
        body = {**self.plan(), 'name': 'Sam Lee', 'email': 'Sam@Example.com'}
        body['focuses'][0]['focus'] = 'Walk <b>3</b> times'
        r = anon.post('/api/plan/email', json=body)
        self.assertEqual(r.status_code, 200, r.get_json())
        token = r.get_json()['claim_token']
        to, subject, html = self.sent[-1]
        self.assertEqual(to, 'sam@example.com')
        self.assertIn('plan', subject.lower())
        self.assertIn('Here’s your plan, Sam.', html)
        self.assertIn('Walk &lt;b&gt;3&lt;/b&gt; times', html)      # what they typed is escaped
        self.assertIn(f'/plan?claim={token}', html)
        self.assertEqual(PendingPlan.query.count(), 1)
        # Later: they sign up and open the link.
        res = app.test_client().post('/api/auth/register', json={
            'name': 'Sam', 'email': 'sam@example.com', 'password': 'password123'})
        auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        c = self.client.post('/api/plan/claim', headers=auth, json={'token': token}).get_json()
        self.assertEqual(c['created']['goals'], ['Walk <b>3</b> times'])
        sam = User.query.filter_by(email='sam@example.com').first()
        self.assertEqual(Goal.query.filter_by(user_id=sam.id).count(), 1)
        again = self.client.post('/api/plan/claim', headers=auth, json={'token': token})
        self.assertEqual(again.status_code, 409)                      # only once

    def test_bad_email_and_limits(self):
        anon = app.test_client()
        self.assertEqual(anon.post('/api/plan/email', json={**self.plan(), 'email': 'nope'}).status_code, 400)
        for _ in range(3):
            self.assertEqual(anon.post('/api/plan/email', json={**self.plan(), 'email': 'a@b.co'}).status_code, 200)
        self.assertEqual(anon.post('/api/plan/email', json={**self.plan(), 'email': 'a@b.co'}).status_code, 429)

    def test_unknown_claim_token(self):
        self.assertEqual(self.client.post('/api/plan/claim', headers=self.auth,
                                          json={'token': 'nope'}).status_code, 404)


if __name__ == '__main__':
    unittest.main()
