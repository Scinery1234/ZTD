"""
Bugs found by calling every route with good and bad input, each one pinned.

    python -m pytest tests/test_app_sweep.py
"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import (app, db, limiter, User, Hat, Task, DoneTask, Goal, GoalMilestone,  # noqa: E402
                         PendingPlan, TimeBlock, UsageCount, VoicePlan, ChatUndo, check_task_limit,
                         parse_task_input)
from backend import ai_chat, coaching, scheduling  # noqa: E402

limiter.enabled = False
FRIDAY = datetime(2026, 12, 25, 20, 30)


class Base(unittest.TestCase):
    tier = 'premium'

    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.session.remove()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.auth, self.user = self.register('me@example.com')
        self.user.tier = self.tier
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def register(self, email):
        res = self.client.post('/api/auth/register', json={'name': 'Me', 'email': email, 'password': 'password123'})
        self.assertEqual(res.status_code, 201, res.get_json())
        return ({'Authorization': f"Bearer {res.get_json()['access_token']}"},
                User.query.filter_by(email=email).one())

    def call(self, method, path, body=None, **headers):
        return self.client.open('/api' + path, method=method, json=body,
                                headers={**self.auth, **{k.replace('_', '-'): v for k, v in headers.items()}})

    def add(self, **body):
        res = self.call('POST', '/tasks', body)
        self.assertEqual(res.status_code, 201, res.get_json())
        return res.get_json()


class TypedDates(unittest.TestCase):
    def test_a_due_date_is_ahead(self):
        for typed, day in {
            'tomorrow': '2026-12-26', 'monday': '2026-12-28', 'friday': '2026-12-25',
            'next Friday': '2027-01-01', 'next monday': '2026-12-28', '15 Jan': '2027-01-15',
            'Jan 3': '2027-01-03', 'next week': '2027-01-01', 'in 3 days': '2026-12-28',
            'tonight': '2026-12-25', 'end of the month': '2026-12-31', '2027-02-03': '2027-02-03',
        }.items():
            self.assertEqual(scheduling.parse_due(typed, FRIDAY), day, typed)

    def test_words_that_are_not_a_date(self):
        for typed in ('whenever I can', '', None, '2026-02-31', '   '):
            self.assertIsNone(scheduling.parse_due(typed, FRIDAY), typed)


class Shortcuts(unittest.TestCase):
    def test_any_order(self):
        # Adding inside a category puts "@category" last: that used to lose the
        # category and the due date both.
        want = ('Buy milk', 'home', 'urgent', 'weekly', '2026-12-26')
        for typed in ('Buy milk @home !urgent ~weekly ^tomorrow', 'Buy milk !urgent ~Weekly ^tomorrow @home',
                      'Buy milk ^tomorrow @home !Urgent ~weekly'):
            self.assertEqual(parse_task_input(typed, FRIDAY), want, typed)

    def test_what_is_not_a_shortcut_stays(self):
        self.assertEqual(parse_task_input('Email bob@example.com!')[0], 'Email bob@example.com!')
        self.assertEqual(parse_task_input('Paint ^whenever'), ('Paint ^whenever', '', '', '', None))
        self.assertEqual(parse_task_input('@home')[0], '@home')


class DeletingAnAccount(Base):
    def delete(self):
        return self.call('DELETE', '/auth/me', {'password': 'password123'})

    def fill_every_table(self):
        """One row for this person in every table that has a user_id."""
        goal = Goal(user_id=self.user.id, title='g')
        db.session.add(goal)
        db.session.commit()
        for table in db.metadata.sorted_tables:
            if 'user_id' not in table.c:
                continue
            row = {}
            for col in table.c:
                kind = str(col.type).upper()
                if col.name == 'user_id':
                    row['user_id'] = self.user.id
                elif col.name == 'goal_id':
                    row['goal_id'] = goal.id
                elif not col.nullable and not col.primary_key:
                    row[col.name] = (datetime(2026, 1, 1) if 'DATE' in kind or 'TIME' in kind
                                     else 1 if any(k in kind for k in ('INT', 'FLOAT', 'BOOL')) else 'x')
            db.session.execute(table.insert().values(**row))
        db.session.commit()

    def test_leaves_nothing_in_any_table(self):
        # usage_count, time_block and voice_topup_purchase were missing from the
        # hand-kept list. Postgres refused the delete, so nobody could leave.
        self.fill_every_table()
        db.session.add(PendingPlan(token='t', email='me@example.com', data='{}'))
        db.session.commit()
        uid = self.user.id
        self.assertEqual(self.delete().status_code, 200)
        for table in db.metadata.sorted_tables:
            if 'user_id' in table.c:
                left = db.session.execute(table.select().where(table.c.user_id == uid)).all()
                self.assertEqual(left, [], table.name)
        self.assertEqual(PendingPlan.query.count(), 0)
        self.assertIsNone(db.session.get(User, uid))

    def test_other_people_keep_theirs(self):
        _auth, other = self.register('other@example.com')
        db.session.add_all([Task(user_id=other.id, description='theirs'),
                            UsageCount(user_id=other.id, day='2026-12-25', feature='active', count=1),
                            TimeBlock(user_id=other.id, date='2026-12-25', start='09:00', end='10:00')])
        db.session.commit()
        self.fill_every_table()
        self.assertEqual(self.delete().status_code, 200)
        self.assertEqual((Task.query.count(), UsageCount.query.count(), TimeBlock.query.count()), (1, 1, 1))

    def test_stops_the_payments(self):
        self.user.stripe_subscription_id = 'sub_plan'
        db.session.add(VoicePlan(user_id=self.user.id, addon_tier='light', addon_subscription_id='sub_voice'))
        db.session.commit()
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Subscription, 'cancel') as cancel:
            self.assertEqual(self.delete().status_code, 200)
        self.assertEqual({c.args[0] for c in cancel.call_args_list}, {'sub_plan', 'sub_voice'})

    def test_nothing_is_deleted_if_the_payments_cannot_be_stopped(self):
        self.user.stripe_subscription_id = 'sub_plan'
        db.session.commit()
        down = appmod.stripe.error.APIConnectionError('down')
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Subscription, 'cancel', side_effect=down):
            self.assertEqual(self.delete().status_code, 502)
        self.assertIsNotNone(db.session.get(User, self.user.id))

    def test_a_subscription_that_already_ended_is_no_obstacle(self):
        self.user.stripe_subscription_id = 'sub_gone'
        db.session.commit()
        gone = appmod.stripe.error.InvalidRequestError('No such subscription', 'id', code='resource_missing')
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Subscription, 'cancel', side_effect=gone):
            self.assertEqual(self.delete().status_code, 200)


class ChangingPlan(Base):
    def paid(self, subscription):
        self.user.stripe_customer_id = 'cus_1'
        db.session.commit()
        session = {'id': 'cs', 'customer': 'cus_1', 'subscription': subscription,
                   'metadata': {'user_id': str(self.user.id), 'tier': 'premium'}}
        event = {'type': 'checkout.session.completed', 'data': {'object': session}}
        with mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Webhook, 'construct_event', return_value=event), \
                mock.patch.object(appmod.stripe.Subscription, 'cancel') as cancel:
            res = self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})
        self.assertEqual(res.status_code, 200)
        return cancel

    def test_the_old_subscription_stops_with_credit(self):
        self.user.tier, self.user.stripe_subscription_id = 'pro', 'sub_pro'
        self.paid('sub_premium').assert_called_once_with('sub_pro', prorate=True)
        self.assertEqual((self.user.tier, self.user.stripe_subscription_id), ('premium', 'sub_premium'))

    def test_a_first_purchase_or_a_repeated_event_cancels_nothing(self):
        self.paid('sub_premium').assert_not_called()
        self.paid('sub_premium').assert_not_called()

    def test_checkout_comes_back_to_the_app(self):
        with mock.patch.dict(os.environ, {'STRIPE_PRO_PRICE_ID': 'price', 'FRONTEND_URL': 'https://x.test'}), \
                mock.patch.object(appmod.stripe, 'api_key', 'sk_test'), \
                mock.patch.object(appmod.stripe.Customer, 'create', return_value=mock.Mock(id='cus')), \
                mock.patch.object(appmod.stripe.checkout.Session, 'create', return_value=mock.Mock(url='u')) as made:
            self.assertEqual(self.call('POST', '/stripe/create-checkout-session', {'tier': 'pro'}).status_code, 200)
        self.assertEqual(made.call_args.kwargs['success_url'], 'https://x.test/app?upgrade=success')
        self.assertEqual(made.call_args.kwargs['cancel_url'], 'https://x.test/app')


class RepeatingTasks(Base):
    LATER = '/tasks?view_date=2099-01-01'

    def test_keeps_its_notes_next_time(self):
        task = self.add(description='Water plants', recurring='weekly', notes='not the cactus', duration=45)
        self.call('POST', f"/tasks/{task['id']}/done")
        nxt, = self.call('GET', self.LATER).get_json()
        self.assertEqual((nxt['notes'], nxt['duration']), ('not the cactus', 45))

    def test_unticking_puts_back_one_task_not_two(self):
        task = self.add(description='Run', recurring='daily', duration=50, scheduled_time='07:00',
                        scheduled_date='2026-12-28')
        done = self.call('POST', f"/tasks/{task['id']}/done").get_json()
        self.assertEqual(self.call('POST', f"/tasks/done/{done['id']}/restore").status_code, 200)
        back, = self.call('GET', self.LATER).get_json()
        for field in ('description', 'duration', 'scheduled_time', 'scheduled_date', 'due', 'position'):
            self.assertEqual(back[field], task[field], field)
        self.assertEqual(DoneTask.query.count(), 0)

    def test_unticking_leaves_a_repeat_whose_day_has_come(self):
        task = self.add(description='Run', recurring='daily')
        done = self.call('POST', f"/tasks/{task['id']}/done").get_json()
        nxt = Task.query.one()
        nxt.due = '2026-01-01'
        db.session.commit()
        self.call('POST', f"/tasks/done/{done['id']}/restore")
        self.assertEqual(Task.query.count(), 2)

    def test_done_before_this_was_kept_still_restores(self):
        db.session.add(DoneTask(user_id=self.user.id, description='old', recurring='daily'))
        db.session.commit()
        self.assertEqual(self.call('POST', f'/tasks/done/{DoneTask.query.one().id}/restore').status_code, 200)

    def test_typed_with_a_capital(self):
        db.session.add(Task(user_id=self.user.id, description='x', recurring='Weekly'))   # as stored before
        db.session.commit()
        self.call('POST', f'/tasks/{Task.query.one().id}/done')
        self.assertEqual(Task.query.one().due,
                         (datetime.utcnow() + timedelta(weeks=1)).strftime('%Y-%m-%d'))

    def test_today_is_the_persons_today(self):
        # Friday 9pm UTC is Saturday morning in Sydney and still Friday in New York.
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                utc = datetime(2026, 12, 25, 21, 0)
                return tz.fromutc(utc.replace(tzinfo=tz)) if tz else utc

            @classmethod
            def utcnow(cls):
                return datetime(2026, 12, 25, 21, 0)
        self.add(description='Saturday run', recurring='weekly', due='2026-12-26')
        with mock.patch.object(appmod.scheduling, 'datetime', Clock):
            sydney = self.call('GET', '/tasks', X_Timezone='Australia/Sydney').get_json()
            new_york = self.call('GET', '/tasks', X_Timezone='America/New_York').get_json()
            unknown = self.call('GET', '/tasks', X_Timezone='Mars/Base').get_json()
            self.assertEqual([len(sydney), len(new_york), len(unknown)], [1, 0, 0])
            self.call('POST', f"/tasks/{sydney[0]['id']}/done", X_Timezone='Australia/Sydney')
        self.assertEqual(Task.query.one().due, '2027-01-02')

    def test_unticking_reopens_the_milestone_it_finished(self):
        goal = Goal(user_id=self.user.id, title='g')
        db.session.add(goal)
        db.session.flush()
        step = GoalMilestone(goal_id=goal.id, user_id=self.user.id, title='m')
        db.session.add(step)
        db.session.commit()
        task = self.add(description='x', milestone_id=step.id)
        done = self.call('POST', f"/tasks/{task['id']}/done").get_json()
        self.assertTrue(db.session.get(GoalMilestone, step.id).done)
        back = self.call('POST', f"/tasks/done/{done['id']}/restore").get_json()
        self.assertEqual(back['milestone_id'], step.id)
        self.assertFalse(db.session.get(GoalMilestone, step.id).done)


class WithEncryption(Base):
    """As in production: the same words never encrypt to the same text twice,
    so the database can't find a row by them."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'DATA_ENCRYPTION_KEY': 'a key'})
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_a_task_without_a_hat_goes_to_the_main_hat(self):
        main = next(h for h in Hat.query.all() if h.name == 'Main Hat')
        self.assertEqual(self.add(description='x')['hat_id'], main.id)

    def test_the_ai_does_not_add_the_same_task_twice(self):
        add = SimpleNamespace(type='tool_use', id='t1', name='add_tasks', input={'tasks': [
            {'description': 'Call mum', 'category': '', 'priority': '', 'recurring': '', 'due': 'next friday'}]})
        for make, args in ((lambda: ai_chat.TaskChatService(db, Task, Hat, ChatUndo, check_task_limit), (None,)),
                           (lambda: coaching.CoachingService(db, Task, Hat, check_task_limit), ('guide',))):
            Task.query.delete()
            db.session.commit()
            for _ in range(2):          # the same message sent twice: two separate turns
                service = make()
                service.client = mock.Mock()
                service.client.beta.messages.create.side_effect = service.client.messages.create.side_effect = [
                    SimpleNamespace(stop_reason='tool_use', content=[add]),
                    SimpleNamespace(stop_reason='end_turn', content=[SimpleNamespace(type='text', text='Done.')])]
                if args[0]:
                    service.run(self.user, args[0], 'add call mum', [], None)
                else:
                    service.run(self.user, None, 'add call mum', [])
            self.assertEqual(Task.query.count(), 1)
            self.assertRegex(Task.query.one().due, r'^\d{4}-\d\d-\d\d$')


class BadInput(Base):
    def test_errors_are_json_the_app_can_show(self):
        for res, code in ((self.client.get('/api/nope'), 404), (self.client.put('/api/health'), 405),
                          (self.client.post('/api/auth/login', data='{bad', content_type='application/json'), 400),
                          (self.call('POST', '/tasks', ['a']), 400)):
            self.assertEqual(res.status_code, code)
            self.assertTrue(res.get_json()['error'])

    def test_too_many_sign_ins_says_so(self):
        limiter.enabled = True
        try:
            for _ in range(12):
                res = self.client.post('/api/auth/login', json={'email': 'a@b.co', 'password': 'x'})
        finally:
            limiter.enabled = False
        self.assertEqual(res.status_code, 429)
        self.assertIn('Too many tries', res.get_json()['error'])

    def test_a_crash_says_nothing_about_the_inside(self):
        with mock.patch.dict(app.config, {'PROPAGATE_EXCEPTIONS': False, 'TESTING': False}), \
                mock.patch.object(appmod, '_main_hat_id', side_effect=RuntimeError('SELECT secret')):
            res = self.call('POST', '/tasks', {'description': 'x'})
        self.assertEqual(res.status_code, 500)
        self.assertNotIn('secret', res.get_data(as_text=True))

    def test_a_task_survives_odd_values(self):
        task = self.add(description='Real', category=None, priority=None, recurring=None, duration='soon',
                        scheduled_time='99:99', scheduled_date='never', due='whenever')
        self.assertEqual((task['duration'], task['scheduled_time'], task['due']), (30, None, None))
        res = self.call('PUT', f"/tasks/{task['id']}", {'description': None, 'due': 'next friday', 'duration': 'x',
                                                       'category': 'c' * 500, 'hat_id': 'zzz'})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual((body['description'], body['duration'], len(body['category'])), ('Real', 30, 100))
        self.assertRegex(body['due'], r'^\d{4}-\d\d-\d\d$')
        kept = self.call('PUT', f"/tasks/{task['id']}", {'due': 'no idea'}).get_json()
        self.assertEqual(kept['due'], body['due'])
        self.assertIsNone(self.call('PUT', f"/tasks/{task['id']}", {'due': ''}).get_json()['due'])

    def test_nul_characters_are_dropped(self):
        self.assertEqual(self.add(description='a\x00b', notes='c\x00')['description'], 'ab')

    def test_a_comma_in_a_date_is_not_a_new_task(self):
        self.add(input='Renew passport ^Jan 5, 2028, Buy stamps')
        self.assertEqual({(t.description, t.due) for t in Task.query.all()},
                         {('Renew passport', '2028-01-05'), ('Buy stamps', None)})

    def test_hats_need_a_name(self):
        for body in ({'name': None}, {'name': '  '}, {}):
            self.assertEqual(self.call('POST', '/hats', body).status_code, 400)
        hat = Hat.query.first()
        self.assertEqual(self.call('PUT', f'/hats/{hat.id}', {'name': ''}).status_code, 400)
        res = self.call('PUT', f'/hats/{hat.id}', {'name': 'Work', 'emoji': 'x' * 99, 'color': None})
        self.assertEqual((res.get_json()['name'], res.get_json()['emoji']), ('Work', '🎩'))

    def test_registering(self):
        for body in ({'email': None, 'password': 'password123', 'name': 'x'},
                     {'email': 'not-an-email', 'password': 'password123', 'name': 'x'},
                     {'email': 'a@b.co', 'password': 12345678, 'name': 'x'},
                     {'email': 'a@b.co', 'password': 'password123', 'name': '  '},
                     {'email': 'a' * 130 + '@b.co', 'password': 'password123', 'name': 'x'}):
            self.assertEqual(self.client.post('/api/auth/register', json=body).status_code, 400, body)
        self.register("o'brien@example.com")

    def test_a_goal_cannot_come_back_past_the_limit(self):
        for i in range(4):
            db.session.add(Goal(user_id=self.user.id, title=f'g{i}', status='active' if i else 'archived'))
        db.session.commit()
        old = Goal.query.filter_by(status='archived').one()
        self.assertEqual(self.call('PUT', f'/goals/{old.id}', {'status': 'active'}).status_code, 400)
        self.assertEqual(Goal.query.filter_by(status='active').count(), 3)

    def test_dragging_one_hats_tasks_keeps_the_rest_in_order(self):
        a, b, c, d = (self.add(description=n)['id'] for n in 'abcd')
        self.call('POST', '/tasks/reorder', {'tasks': [{'id': d}, {'id': b}]})
        order = [t['id'] for t in self.call('GET', '/tasks').get_json()]
        self.assertEqual(order, [d, b, a, c])


class Secrets(Base):
    def test_a_failed_reset_email_never_logs_the_link(self):
        for reason, shown in (('refused by Resend', False), ('not_configured', True)):
            with mock.patch.object(appmod, '_send_email_result', return_value=(False, reason)), \
                    mock.patch('builtins.print') as printed, self.subTest(reason):
                self.client.post('/api/auth/forgot-password', json={'email': 'me@example.com'})
                self.assertEqual('reset-password' in json.dumps([c.args for c in printed.call_args_list]), shown)


class FreeLimit(Base):
    tier = 'free'

    def test_a_list_cannot_jump_the_limit(self):
        limit = appmod.TIERS['free']['max_tasks']
        res = self.call('POST', '/tasks', {'input': ', '.join(f't{i}' for i in range(limit + 1))})
        self.assertEqual(res.status_code, 403)
        self.assertTrue(res.get_json()['upgrade_required'])
        self.assertEqual(Task.query.count(), 0)
        self.assertEqual(self.call('POST', '/tasks', {'input': ', '.join(f't{i}' for i in range(limit))}).status_code, 201)


if __name__ == '__main__':
    unittest.main()
