"""
Two-way calendar sync: reading Google Calendar / Outlook back into the app.

Google and Microsoft are faked: each test sets what the "calendar" holds and
checks what the app makes of it.

    python -m pytest tests/test_calendar_two_way.py
"""
import os
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

import backend.app as appmod  # noqa: E402
from backend.app import (app, db, limiter, User, Task, CalendarConnection,  # noqa: E402
                         CalendarBusy)
from backend import calendar_sync, scheduling  # noqa: E402

limiter.enabled = False
TZ = 'Australia/Sydney'          # +11:00 in December


def g_event(eid, start, end, **extra):
    ev = {'id': eid, 'summary': extra.pop('summary', eid), 'status': 'confirmed',
          'start': {'dateTime': start}, 'end': {'dateTime': end}}
    ev.update(extra)
    return ev


class FakeGoogle:
    """Stands in for the Google list/get calls."""

    def __init__(self):
        self.events = {}

    def list(self, conn, start_utc, end_utc):
        return list(self.events.values())

    def get(self, conn, event_id):
        if event_id not in self.events:
            raise appmod._EventGone()
        return self.events[event_id]


class CalendarCase(unittest.TestCase):
    """A premium user with Google connected, and a fake Google behind it."""

    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'T', 'email': 'two@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='two@example.com').first()
        self.user.tier = 'premium'
        db.session.add(CalendarConnection(user_id=self.user.id, provider='google',
                                          access_token='x', refresh_token='y'))
        db.session.commit()
        self.google = FakeGoogle()
        entry = appmod._CAL['google']
        self.cal_patch = mock.patch.dict(appmod._CAL, {'google': (
            entry[0], entry[1], self.google.list, self.google.get, entry[4], entry[5])})
        self.cal_patch.start()

    def tearDown(self):
        self.cal_patch.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def pull(self, start='2026-12-14', end='2026-12-14'):
        res = self.client.post('/api/calendar/pull', headers=self.auth,
                               json={'start': start, 'end': end, 'timezone': TZ})
        self.assertEqual(res.status_code, 200, res.get_json())
        return res.get_json()

    def linked_task(self, date='2026-12-14', time='10:00', duration=30, synced=True):
        t = Task(user_id=self.user.id, description='Write report', duration=duration,
                 scheduled_date=date, scheduled_time=time, gcal_event_id='ev-task')
        if synced:
            t.gcal_synced_slot = calendar_sync.slot_string(date, time, duration)
        db.session.add(t)
        db.session.commit()
        return t


class TwoWayTests(CalendarCase):
    # ── reading meetings ──────────────────────────────────────────────────
    def test_meetings_come_back_as_busy_time_in_local_time(self):
        self.google.events = {
            'm1': g_event('m1', '2026-12-13T22:00:00Z', '2026-12-13T23:00:00Z',
                          summary='Standup'),                          # 09:00 Sydney
            'free': g_event('free', '2026-12-14T01:00:00Z', '2026-12-14T02:00:00Z',
                            transparency='transparent'),
            'allday': {'id': 'allday', 'status': 'confirmed',
                       'start': {'date': '2026-12-14'}, 'end': {'date': '2026-12-15'}},
            'declined': g_event('declined', '2026-12-14T03:00:00Z', '2026-12-14T04:00:00Z',
                                attendees=[{'self': True, 'responseStatus': 'declined'}]),
        }
        data = self.pull()
        self.assertEqual(data['events'], [{'provider': 'google', 'id': 'm1', 'date': '2026-12-14',
                                           'start': '09:00', 'end': '10:00', 'title': 'Standup',
                                           'editable': False, 'has_guests': False,
                                           'recurring': False}])
        self.assertEqual(data['tasks'], [])

    def test_the_apps_own_events_are_not_shown_as_meetings(self):
        self.linked_task()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T10:00:00+11:00',
                                                 '2026-12-14T10:30:00+11:00')}
        self.assertEqual(self.pull()['events'], [])

    def test_a_late_meeting_is_split_at_midnight(self):
        self.google.events = {'late': g_event('late', '2026-12-14T23:00:00+11:00',
                                              '2026-12-15T01:00:00+11:00')}
        events = self.pull('2026-12-14', '2026-12-15')['events']
        self.assertEqual([(e['date'], e['start'], e['end']) for e in events],
                         [('2026-12-14', '23:00', '24:00'), ('2026-12-15', '00:00', '01:00')])

    def test_each_pull_replaces_the_cache_for_its_days(self):
        self.google.events = {'m1': g_event('m1', '2026-12-14T09:00:00+11:00',
                                            '2026-12-14T10:00:00+11:00')}
        self.pull()
        self.google.events = {}
        self.assertEqual(self.pull()['events'], [])
        self.assertEqual(CalendarBusy.query.count(), 0)

    # ── changes made in the calendar flow back ─────────────────────────────
    def test_moving_the_event_in_the_calendar_moves_the_task(self):
        t = self.linked_task()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T14:00:00+11:00',
                                                 '2026-12-14T15:00:00+11:00')}
        data = self.pull()
        self.assertEqual(len(data['tasks']), 1)
        t = db.session.get(Task, t.id)
        self.assertEqual((t.scheduled_date, t.scheduled_time, t.duration),
                         ('2026-12-14', '14:00', 60))
        self.assertEqual(t.gcal_synced_slot, '2026-12-14 14:00/60')

    def test_moving_it_to_another_day_outside_the_window_is_found(self):
        t = self.linked_task()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-20T09:00:00+11:00',
                                                 '2026-12-20T09:30:00+11:00')}
        self.google.list = lambda *a: []          # not in this window's listing
        appmod._CAL['google'] = (*appmod._CAL['google'][:2], self.google.list,
                                 *appmod._CAL['google'][3:])
        self.pull()
        self.assertEqual(db.session.get(Task, t.id).scheduled_date, '2026-12-20')

    def test_an_unpushed_app_edit_is_not_undone(self):
        t = self.linked_task()                     # synced at 10:00
        t.scheduled_time = '16:00'                 # moved in the app, not pushed
        db.session.commit()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T10:00:00+11:00',
                                                 '2026-12-14T10:30:00+11:00')}
        self.assertEqual(self.pull()['tasks'], [])
        self.assertEqual(db.session.get(Task, t.id).scheduled_time, '16:00')

    def test_deleting_the_event_unschedules_the_task_but_keeps_it(self):
        t = self.linked_task()
        self.google.events = {}
        self.pull()
        t = db.session.get(Task, t.id)
        self.assertIsNotNone(t)
        self.assertIsNone(t.scheduled_time)
        self.assertIsNone(t.gcal_event_id)

    def test_older_links_get_a_baseline_and_nothing_moves(self):
        t = self.linked_task(synced=False)
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T12:00:00+11:00',
                                                 '2026-12-14T12:30:00+11:00')}
        self.assertEqual(self.pull()['tasks'], [])
        t = db.session.get(Task, t.id)
        self.assertEqual(t.scheduled_time, '10:00')
        self.assertEqual(t.gcal_synced_slot, '2026-12-14 12:00/30')

    def test_a_read_error_never_unschedules_anything(self):
        t = self.linked_task()

        def broken(*a):
            raise RuntimeError('token revoked')
        appmod._CAL['google'] = (*appmod._CAL['google'][:2], broken, broken,
                                 *appmod._CAL['google'][4:])
        data = self.pull()
        self.assertEqual(data['errors'][0]['provider'], 'google')
        self.assertEqual(db.session.get(Task, t.id).scheduled_time, '10:00')

    # ── pushing respects calendar edits ────────────────────────────────────
    def test_push_takes_a_calendar_move_instead_of_overwriting_it(self):
        t = self.linked_task()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T14:00:00+11:00',
                                                 '2026-12-14T14:30:00+11:00')}
        pushed = []
        with mock.patch.object(appmod, '_google_push',
                               side_effect=lambda task, conn, tz: pushed.append(task.scheduled_time) or 'ev-task'):
            res = self.client.post('/api/calendar/push', headers=self.auth, json={'timezone': TZ})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(pushed, ['14:00'])
        self.assertEqual(db.session.get(Task, t.id).gcal_synced_slot, '2026-12-14 14:00/30')

    def test_push_records_the_synced_slot(self):
        t = Task(user_id=self.user.id, description='New', duration=45,
                 scheduled_date='2026-12-14', scheduled_time='08:00')
        db.session.add(t)
        db.session.commit()
        with mock.patch.object(appmod, '_google_push', return_value='new-ev'):
            self.client.post('/api/calendar/push', headers=self.auth, json={'timezone': TZ})
        t = db.session.get(Task, t.id)
        self.assertEqual((t.gcal_event_id, t.gcal_synced_slot), ('new-ev', '2026-12-14 08:00/45'))

    # ── access and housekeeping ────────────────────────────────────────────
    def test_premium_only_and_range_checked(self):
        res = self.client.post('/api/calendar/pull', headers=self.auth,
                               json={'start': '2026-12-01', 'end': '2027-02-01', 'timezone': TZ})
        self.assertEqual(res.status_code, 400)
        self.user.tier = 'pro'
        db.session.commit()
        res = self.client.post('/api/calendar/pull', headers=self.auth,
                               json={'start': '2026-12-14', 'end': '2026-12-14'})
        self.assertEqual(res.status_code, 403)

    def test_disconnect_forgets_the_calendar(self):
        self.google.events = {'m1': g_event('m1', '2026-12-14T09:00:00+11:00',
                                            '2026-12-14T10:00:00+11:00')}
        self.pull()
        self.assertEqual(CalendarBusy.query.count(), 1)
        self.client.delete('/api/calendar/disconnect/google', headers=self.auth)
        self.assertEqual(CalendarBusy.query.count(), 0)

    def test_the_ai_sees_meetings_as_clashes(self):
        self.google.events = {'m1': g_event('m1', '2026-12-14T09:00:00+11:00',
                                            '2026-12-14T10:00:00+11:00', summary='Dentist')}
        self.pull()
        clash = scheduling.find_clash(Task, self.user.id, '2026-12-14', '09:30', 30,
                                      busy_model=CalendarBusy)
        # Meeting names stay private from the AI unless the user opts in.
        self.assertEqual(clash.description, 'an event on your calendar')
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'ai_sees_titles': True})
        clash = scheduling.find_clash(Task, self.user.id, '2026-12-14', '09:30', 30,
                                      busy_model=CalendarBusy)
        self.assertEqual(clash.description, 'Dentist (on your calendar)')
        self.assertEqual(scheduling.clash_info(clash)['conflict_time'], '09:00–10:00')
        self.assertIsNone(scheduling.find_clash(Task, self.user.id, '2026-12-14', '10:00', 30,
                                                busy_model=CalendarBusy))


class PreferenceTests(CalendarCase):
    """What syncs, per connected calendar."""

    def set_prefs(self, **changes):
        res = self.client.put('/api/calendar/prefs/google', headers=self.auth, json=changes)
        return res

    def push(self):
        sent = []

        def fake_push(task, conn, tz):
            sent.append(appmod.calendar_prefs.event_title(conn.prefs_dict(), task))
            return task.gcal_event_id or f'ev-{task.id}'
        with mock.patch.object(appmod, '_google_push', side_effect=fake_push), \
                mock.patch.object(appmod, '_google_delete_id', return_value=None):
            res = self.client.post('/api/calendar/push', headers=self.auth, json={'timezone': TZ})
        return sent, res.get_json()

    def add_task(self, desc, hat_id=None):
        t = Task(user_id=self.user.id, description=desc, hat_id=hat_id,
                 scheduled_date='2026-12-14', scheduled_time='08:00')
        db.session.add(t)
        db.session.commit()
        return t

    def test_defaults_match_the_old_behaviour(self):
        conns = self.client.get('/api/calendar/connections', headers=self.auth).get_json()
        self.assertEqual(conns[0]['prefs'], appmod.calendar_prefs.DEFAULTS)

    def test_bad_settings_are_refused(self):
        self.assertEqual(self.set_prefs(send_tasks='yes').status_code, 400)
        self.assertEqual(self.set_prefs(colour='red').status_code, 400)
        self.assertEqual(self.set_prefs(event_titles='secret').status_code, 400)
        self.assertEqual(self.set_prefs(hat_ids=[99999]).status_code, 400)   # not their hat
        self.assertEqual(self.client.put('/api/calendar/prefs/microsoft', headers=self.auth,
                                         json={}).status_code, 404)

    def test_busy_titles_hide_task_names(self):
        self.add_task('Therapy appointment')
        self.assertEqual(self.set_prefs(event_titles='busy').status_code, 200)
        sent, _ = self.push()
        self.assertEqual(sent, ['Busy'])

    def test_only_chosen_hats_are_sent_and_others_taken_back(self):
        from backend.app import Hat
        work = Hat(user_id=self.user.id, name='Work')
        home = Hat(user_id=self.user.id, name='Home')
        db.session.add_all([work, home])
        db.session.commit()
        self.add_task('Budget review', work.id)
        old = self.add_task('Groceries', home.id)
        old.gcal_event_id = 'ev-old'          # sent before the filter was set
        db.session.commit()
        self.google.events = {'ev-old': g_event('ev-old', '2026-12-14T08:00:00+11:00',
                                                '2026-12-14T08:30:00+11:00')}
        self.assertEqual(self.set_prefs(hat_ids=[work.id]).status_code, 200)
        sent, result = self.push()
        self.assertEqual(sent, ['Budget review'])
        self.assertEqual(result['removed'], 1)
        self.assertIsNone(db.session.get(Task, old.id).gcal_event_id)

    def test_sending_off_sends_nothing(self):
        self.add_task('Anything')
        self.set_prefs(send_tasks=False)
        sent, _ = self.push()
        self.assertEqual(sent, [])

    def test_not_reading_meetings_shows_and_keeps_none(self):
        self.google.events = {'m1': g_event('m1', '2026-12-14T09:00:00+11:00',
                                            '2026-12-14T10:00:00+11:00')}
        self.pull()
        self.assertEqual(CalendarBusy.query.count(), 1)
        self.set_prefs(read_meetings=False)
        self.assertEqual(CalendarBusy.query.count(), 0)     # forgotten on save
        self.assertEqual(self.pull()['events'], [])
        self.assertEqual(CalendarBusy.query.count(), 0)

    def test_not_following_changes_keeps_the_apps_copy(self):
        t = self.linked_task()
        self.google.events = {'ev-task': g_event('ev-task', '2026-12-14T14:00:00+11:00',
                                                 '2026-12-14T15:00:00+11:00')}
        self.set_prefs(follow_changes=False)
        self.assertEqual(self.pull()['tasks'], [])
        self.assertEqual(db.session.get(Task, t.id).scheduled_time, '10:00')
        self.google.events = {}                              # even deleting it
        self.pull()
        self.assertEqual(db.session.get(Task, t.id).scheduled_time, '10:00')


class AutoSyncTests(CalendarCase):
    """Syncing on its own as tasks change, and only the kinds of change the
    user picked."""

    def auto(self, **body):
        self.pushed, self.deleted = [], []

        def fake_push(task, conn, tz):
            self.pushed.append(task.description)
            return task.gcal_event_id or f'ev-{task.id}'
        with mock.patch.object(appmod, '_google_push', side_effect=fake_push), \
                mock.patch.object(appmod, '_google_delete_id',
                                  side_effect=lambda conn, eid: self.deleted.append(eid)):
            res = self.client.post('/api/calendar/auto', headers=self.auth,
                                   json={'timezone': TZ, **body})
        self.assertEqual(res.status_code, 200, res.get_json())
        return res.get_json()

    def task(self, desc='Plan launch', scheduled=True, event=None):
        t = Task(user_id=self.user.id, description=desc, duration=30,
                 scheduled_date='2026-12-14' if scheduled else None,
                 scheduled_time='09:00' if scheduled else None, gcal_event_id=event)
        db.session.add(t)
        db.session.commit()
        return t

    def test_new_task_on_the_timebox_is_sent(self):
        t = self.task()
        data = self.auto(add=[t.id])
        self.assertEqual(self.pushed, ['Plan launch'])
        self.assertEqual(data['tasks'][0]['gcal_event_id'], f'ev-{t.id}')

    def test_only_the_chosen_kinds_sync(self):
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'auto_sync_on': ['remove']})
        t = self.task()
        self.auto(add=[t.id], change=[t.id])
        self.assertEqual(self.pushed, [])

    def test_auto_sync_off_sends_nothing(self):
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'auto_sync': False})
        t = self.task(event='ev-1')
        t.scheduled_time = None
        db.session.commit()
        self.auto(add=[self.task('Other').id], remove=[t.id])
        self.assertEqual((self.pushed, self.deleted), ([], []))

    def test_taking_a_task_off_the_timebox_removes_its_event(self):
        t = self.task(scheduled=False, event='ev-off')
        self.auto(remove=[t.id])
        self.assertEqual(self.deleted, ['ev-off'])
        self.assertIsNone(db.session.get(Task, t.id).gcal_event_id)

    def test_a_change_does_not_get_undone_by_the_calendars_old_copy(self):
        t = self.task(event='ev-x')
        t.gcal_synced_slot = '2026-12-14 08:00/30'        # the calendar has it at 8
        db.session.commit()
        self.google.events = {'ev-x': g_event('ev-x', '2026-12-14T08:00:00+11:00',
                                              '2026-12-14T08:30:00+11:00')}
        self.auto(change=[t.id])
        self.assertEqual(db.session.get(Task, t.id).scheduled_time, '09:00')
        self.assertEqual(self.pushed, ['Plan launch'])

    def test_deleting_a_task_anywhere_cleans_up_its_event(self):
        t = self.task(event='ev-gone')
        res = self.client.delete(f'/api/tasks/{t.id}', headers=self.auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(appmod.CalendarOrphan.query.count(), 1)
        self.auto()
        self.assertEqual(self.deleted, ['ev-gone'])
        self.assertEqual(appmod.CalendarOrphan.query.count(), 0)

    def test_completing_a_task_keeps_its_event(self):
        t = self.task(event='ev-done')
        res = self.client.post(f'/api/tasks/{t.id}/done', headers=self.auth)
        self.assertEqual(res.status_code, 200, res.get_json())
        self.assertEqual(appmod.CalendarOrphan.query.count(), 0)

    def test_deleted_task_events_wait_if_removals_are_not_automatic(self):
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'auto_sync_on': ['add', 'change']})
        t = self.task(event='ev-later')
        self.client.delete(f'/api/tasks/{t.id}', headers=self.auth)
        self.auto()
        self.assertEqual(self.deleted, [])
        # ...and the manual Sync button tidies it up.
        with mock.patch.object(appmod, '_google_delete_id',
                               side_effect=lambda conn, eid: self.deleted.append(eid)):
            data = self.client.post('/api/calendar/push', headers=self.auth,
                                    json={'timezone': TZ}).get_json()
        self.assertEqual((self.deleted, data['removed']), (['ev-later'], 1))

    def test_bad_auto_settings_refused(self):
        res = self.client.put('/api/calendar/prefs/google', headers=self.auth,
                              json={'auto_sync_on': ['everything']})
        self.assertEqual(res.status_code, 400)


class MeetingEditTests(CalendarCase):
    """Changing the user's own meetings from the timebox."""

    def setUp(self):
        super().setUp()
        self.google.events = {
            'mine': g_event('mine', '2026-12-14T09:00:00+11:00', '2026-12-14T10:00:00+11:00',
                            summary='Planning', organizer={'self': True},
                            attendees=[{'email': 'a@example.com'}, {'self': True}]),
            'theirs': g_event('theirs', '2026-12-14T13:00:00+11:00', '2026-12-14T14:00:00+11:00',
                              summary='Their meeting', organizer={'email': 'boss@example.com'}),
        }
        self.patches = []
        self.patcher = mock.patch.object(
            appmod, '_google_patch',
            side_effect=lambda conn, eid, body, notify: self.patches.append((eid, body, notify)))
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        super().tearDown()

    def edit(self, event_id='mine', frm=('2026-12-14', '09:00', '10:00'),
             to=('2026-12-14', '11:00', '12:00'), **extra):
        body = {'provider': 'google', 'event_id': event_id, 'timezone': TZ,
                'from': dict(zip(('date', 'start', 'end'), frm)),
                'to': dict(zip(('date', 'start', 'end'), to)), **extra}
        return self.client.put('/api/calendar/meeting', headers=self.auth, json=body)

    def test_pull_says_which_meetings_can_be_edited(self):
        events = {e['id']: e for e in self.pull()['events']}
        self.assertTrue(events['mine']['editable'])
        self.assertTrue(events['mine']['has_guests'])
        self.assertFalse(events['theirs']['editable'])

    def test_off_by_default(self):
        self.pull()
        self.assertEqual(self.edit().status_code, 403)
        self.assertEqual(self.patches, [])

    def test_moving_a_meeting_after_opting_in(self):
        self.pull()
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'edit_meetings': True})
        res = self.edit(title='Planning (moved)', notify_guests=True)
        self.assertEqual(res.status_code, 200, res.get_json())
        eid, body, notify = self.patches[0]
        self.assertEqual(eid, 'mine')
        self.assertEqual(body['start'], {'dateTime': '2026-12-14T11:00:00', 'timeZone': TZ})
        self.assertEqual(body['summary'], 'Planning (moved)')
        self.assertTrue(notify)
        self.assertEqual(res.get_json()['event']['start'], '11:00')

    def test_someone_elses_meeting_is_refused(self):
        self.pull()
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'edit_meetings': True})
        res = self.edit('theirs', frm=('2026-12-14', '13:00', '14:00'))
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.patches, [])

    def test_a_meeting_changed_in_google_meanwhile_is_not_overwritten(self):
        self.pull()
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'edit_meetings': True})
        self.google.events['mine']['start'] = {'dateTime': '2026-12-14T09:30:00+11:00'}
        res = self.edit()
        self.assertEqual(res.status_code, 409)
        self.assertTrue(res.get_json()['stale'])
        self.assertEqual(self.patches, [])

    def test_nonsense_times_refused(self):
        self.pull()
        self.client.put('/api/calendar/prefs/google', headers=self.auth,
                        json={'edit_meetings': True})
        self.assertEqual(self.edit(to=('2026-12-14', '12:00', '11:00')).status_code, 400)
        self.assertEqual(self.edit(title='   ').status_code, 400)


class OutlookParsingTests(unittest.TestCase):
    def test_graph_times_with_seven_digit_fractions(self):
        ev = {'id': 'o1', 'subject': 'Review', 'showAs': 'busy',
              'start': {'dateTime': '2026-12-13T22:00:00.0000000', 'timeZone': 'UTC'},
              'end': {'dateTime': '2026-12-13T23:30:00.0000000', 'timeZone': 'UTC'}}
        busy = calendar_sync.ms_busy(ev, calendar_sync.tz_of(TZ))
        self.assertEqual(calendar_sync.day_segments(busy),
                         [{'date': '2026-12-14', 'start': '09:00', 'end': '10:30'}])
        self.assertEqual(calendar_sync.ms_event_slot(ev, calendar_sync.tz_of(TZ)),
                         '2026-12-14 09:00/90')

    def test_free_declined_cancelled_and_all_day_are_skipped(self):
        base = {'start': {'dateTime': '2026-12-14T00:00:00', 'timeZone': 'UTC'},
                'end': {'dateTime': '2026-12-14T01:00:00', 'timeZone': 'UTC'}}
        tz = calendar_sync.tz_of(TZ)
        for extra in ({'showAs': 'free'}, {'isCancelled': True}, {'isAllDay': True},
                      {'responseStatus': {'response': 'declined'}}):
            self.assertIsNone(calendar_sync.ms_busy({**base, **extra}, tz), extra)


if __name__ == '__main__':
    unittest.main()
