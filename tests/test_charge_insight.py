"""
Tests for the CURBy-chosen insights in the "Reducing the Charge" coach
(backend/charge_insight.py) and their hook into CoachingService.

No network and no API key: CURBy verification runs on two real pulses saved
in tests/fixtures, and Haiku is a scripted fake client.

    python -m pytest tests/test_charge_insight.py
"""
import json
import os
import tempfile
import unittest
from types import SimpleNamespace

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ['DATABASE_URL'] = f'sqlite:///{_DB_PATH}'
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import (  # noqa: E402
    app, db, User, Hat, Task, ChatUndo, ChargeInsight, check_task_limit,
)
from backend import charge_insight as ci  # noqa: E402
from backend.coaching import CoachingService  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')


def load(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return json.load(f)


# ---- scripted fake Anthropic client ----
def json_response(payload, stop_reason='end_turn'):
    return SimpleNamespace(stop_reason=stop_reason,
                           content=[SimpleNamespace(type='text', text=json.dumps(payload))])


def text_response(text='Okay.'):
    return SimpleNamespace(stop_reason='end_turn',
                           content=[SimpleNamespace(type='text', text=text)])


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kwargs):
        kwargs = dict(kwargs)
        kwargs['messages'] = list(kwargs.get('messages') or [])
        self.calls.append(kwargs)
        return self.script.pop(0) if self.script else text_response()


class FakeClient:
    def __init__(self, script=()):
        self.messages = FakeMessages(script)


CANDIDATES = ['One.', 'Two.', 'Three.', 'Four.']


def analysis(path='emotion_and_why', why='not wanting the wrong house',
             new=True, candidates=CANDIDATES):
    return json_response({'path': path, 'emotion': 'worry', 'why': why,
                          'qualities': 'wobbly jelly', 'new_understanding': new,
                          'candidates': list(candidates)})


def signal(value):
    return json_response({'signal': value})


HISTORY = [
    {'role': 'assistant', 'content': 'How would you rate the charge?'},
    {'role': 'user', 'content': '7'},
    {'role': 'assistant', 'content': 'Could part of the worry be hurrying?'},
]


# ------------------------------------------------------------- CURBy ----
class CurbyTests(unittest.TestCase):
    def test_real_pulse_verifies_against_its_precommitment(self):
        self.assertTrue(ci.verify_pulse(load('curby_latest.json'), load('curby_prev.json')))

    def test_tampered_salt_fails(self):
        latest = load('curby_latest.json')
        salt = latest['data']['content']['payload']['salt']['/']
        salt['bytes'] = ('A' if salt['bytes'][0] != 'A' else 'B') + salt['bytes'][1:]
        self.assertFalse(ci.verify_pulse(latest, load('curby_prev.json')))

    def test_wrong_previous_pulse_fails(self):
        latest = load('curby_latest.json')
        self.assertFalse(ci.verify_pulse(latest, latest))

    def test_randomness_is_the_512_bit_cid_digest(self):
        digest = ci.cid_digest(load('curby_latest.json')['cid']['/'])
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest.hex()[:16], '66fa781b264d7b59')

    def test_falls_back_to_urandom_when_curby_unreachable(self):
        original = ci.fetch_curby
        ci.fetch_curby = lambda: None
        try:
            seed, source, pulse = ci.random_seed()
        finally:
            ci.fetch_curby = original
        self.assertEqual((source, pulse, len(seed)), ('urandom', None, 64))


class PickTests(unittest.TestCase):
    def test_in_range_and_deterministic(self):
        for n in (1, 2, 3, 4, 7):
            a = ci.pick_index(n, b'seed', 123)
            self.assertTrue(0 <= a < n)
            self.assertEqual(a, ci.pick_index(n, b'seed', 123))

    def test_arrival_time_changes_the_pick(self):
        picks = {ci.pick_index(4, b'same seed', t) for t in range(200)}
        self.assertEqual(picks, {0, 1, 2, 3})

    def test_roughly_even(self):
        counts = [0] * 4
        for t in range(4000):
            counts[ci.pick_index(4, b'x', t)] += 1
        self.assertTrue(all(800 < c < 1200 for c in counts), counts)


class SuddenUnderstandingTests(unittest.TestCase):
    def test_yes_like_phrases(self):
        for msg in ('yes 100%', 'Exactly', "that's it", 'yeah'):
            self.assertTrue(ci.looks_like_sudden_understanding(HISTORY, msg), msg)

    def test_rating_drop_of_two(self):
        self.assertTrue(ci.looks_like_sudden_understanding(HISTORY, "its reduced to a 4"))
        self.assertFalse(ci.looks_like_sudden_understanding(HISTORY, '6.5'))

    def test_ordinary_message(self):
        self.assertFalse(ci.looks_like_sudden_understanding(HISTORY, 'it feels like jelly'))


# ------------------------------------------------------------ engine ----
class EngineTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.create_all()
        self.user = User(email='ci@example.com', name='C', password_hash='x', tier='pro')
        db.session.add(self.user)
        db.session.commit()
        self.store = ci.DbStore(db, ChargeInsight)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def engine(self, script, seed=(b'fixed', 'curby', 1646889)):
        return ci.ChargeInsights(FakeClient(script), self.store,
                                 seed_source=lambda: seed, clock_ns=lambda: 42)

    def test_refresh_stores_candidates_encrypted_row(self):
        eng = self.engine([analysis()])
        eng.refresh_after_turn(self.user.id, HISTORY, 'not the wrong house', 'reply')
        state = self.store.get(self.user.id)
        self.assertEqual(state['candidates'], CANDIDATES)
        self.assertEqual(state['why'], 'not wanting the wrong house')
        # Haiku was asked for JSON at low effort.
        call = eng.client.messages.calls[0]
        self.assertEqual(call['model'], 'claude-haiku-5-5')
        self.assertEqual(call['output_config']['effort'], 'low')

    def test_understood_delivers_one_and_deletes_all(self):
        eng = self.engine([analysis(), signal('understood')])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        chosen = eng.for_turn(self.user.id, HISTORY, 'yes 100%')
        self.assertEqual(chosen, CANDIDATES[ci.pick_index(4, b'fixed', 42)])
        state = self.store.get(self.user.id)
        self.assertEqual(state['candidates'], [])
        self.assertEqual(state['delivered_whys'], ['not wanting the wrong house'])

    def test_pushback_discards(self):
        eng = self.engine([analysis(), signal('not_understood')])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        self.assertIsNone(eng.for_turn(self.user.id, HISTORY, "that's basic"))
        self.assertEqual(self.store.get(self.user.id)['candidates'], [])

    def test_neutral_keeps_waiting(self):
        eng = self.engine([analysis(), signal('neutral')])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        self.assertIsNone(eng.for_turn(self.user.id, HISTORY, 'it feels like jelly'))
        self.assertEqual(self.store.get(self.user.id)['candidates'], CANDIDATES)

    def test_nothing_waiting_and_ordinary_message_costs_no_call(self):
        eng = self.engine([])
        self.assertIsNone(eng.for_turn(self.user.id, HISTORY, 'my solar plexus'))
        self.assertEqual(eng.client.messages.calls, [])

    def test_sudden_understanding_generates_on_the_spot(self):
        eng = self.engine([analysis(), signal('understood')])
        chosen = eng.for_turn(self.user.id, HISTORY, 'its reduced to a 4')
        self.assertIn(chosen, CANDIDATES)
        self.assertEqual(len(eng.client.messages.calls), 2)

    def test_no_new_understanding_means_no_candidates(self):
        eng = self.engine([analysis(new=False)])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        self.assertEqual(self.store.get(self.user.id)['candidates'], [])

    def test_already_delivered_reasons_are_passed_to_the_analysis(self):
        eng = self.engine([analysis(), signal('understood'), analysis(new=False)])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        eng.for_turn(self.user.id, HISTORY, 'yes')
        eng.refresh_after_turn(self.user.id, HISTORY, 'y', 'reply')
        self.assertIn('not wanting the wrong house', eng.client.messages.calls[2]['system'])

    def test_refresh_is_dropped_if_a_delivery_happened_meanwhile(self):
        eng = self.engine([analysis()])
        start = self.store.get(self.user.id)
        self.store.put(self.user.id, dict(start, delivered_whys=['x']))   # a delivery
        self.assertFalse(self.store.put(self.user.id, dict(start, candidates=['late']),
                                        expect_rev=start['rev']))

    def test_stale_candidates_expire(self):
        eng = self.engine([analysis()])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        state = self.store.get(self.user.id)
        state['created'] = '2000-01-01T00:00:00'
        self.store.put(self.user.id, state)
        self.assertIsNone(eng.for_turn(self.user.id, HISTORY, 'hmm'))

    def test_refusal_from_haiku_means_no_insight(self):
        eng = self.engine([json_response({}, stop_reason='refusal')])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply')
        self.assertEqual(self.store.get(self.user.id)['candidates'], [])

    def test_incognito_stays_in_memory(self):
        eng = self.engine([analysis(), signal('understood')])
        eng.refresh_after_turn(self.user.id, HISTORY, 'x', 'reply', incognito=True)
        self.assertIsNone(ChargeInsight.query.filter_by(user_id=self.user.id).first())
        self.assertIn(eng.for_turn(self.user.id, HISTORY, 'yes', incognito=True), CANDIDATES)


# ------------------------------------------------------ coach hookup ----
class FakeEngine:
    def __init__(self, insight='Rage makes sense here.'):
        self.insight = insight
        self.calls = []

    def for_turn(self, user_id, history, message, incognito=False):
        self.calls.append((user_id, message, incognito))
        return self.insight


class CoachHookTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.create_all()
        self.user = User(email='hook@example.com', name='H', password_hash='x', tier='pro')
        db.session.add(self.user)
        db.session.commit()
        db.session.add(Hat(user_id=self.user.id, name='Main Hat'))
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def service(self, engine):
        svc = CoachingService(db, Task, Hat, check_task_limit, ChatUndo=ChatUndo,
                              charge_insights=engine)
        svc.client = FakeClient([text_response('Here with you.')])
        return svc

    def test_charge_reply_gets_the_insight_as_a_one_off_system_message(self):
        engine = FakeEngine()
        svc = self.service(engine)
        out = svc.run(self.user, 'charge', 'yes 100%', HISTORY)
        sent = svc.client.messages.calls[0]['messages']
        self.assertEqual(sent[-1]['role'], 'system')
        self.assertIn('Rage makes sense here.', sent[-1]['content'])
        self.assertEqual(sent[-2]['role'], 'user')
        # The coach's own instructions are untouched.
        self.assertNotIn('Rage makes sense here.', svc.client.messages.calls[0]['system'])
        self.assertEqual(out['reply'], 'Here with you.')

    def test_no_insight_means_no_system_message(self):
        svc = self.service(FakeEngine(insight=None))
        svc.run(self.user, 'charge', 'my neck', HISTORY)
        roles = [m['role'] for m in svc.client.messages.calls[0]['messages']]
        self.assertNotIn('system', roles)

    def test_other_coaches_never_ask(self):
        engine = FakeEngine()
        svc = self.service(engine)
        svc.run(self.user, 'cbt', 'yes 100%', HISTORY)
        self.assertEqual(engine.calls, [])

    def test_crisis_skips_the_insight(self):
        engine = FakeEngine()
        svc = self.service(engine)
        out = svc.run(self.user, 'charge', 'I want to die', HISTORY)
        self.assertTrue(out['crisis'])
        self.assertEqual(engine.calls, [])

    def test_engine_failure_never_breaks_the_turn(self):
        class Broken:
            def for_turn(self, *a, **k):
                raise RuntimeError('boom')
        svc = self.service(Broken())
        out = svc.run(self.user, 'charge', 'yes', HISTORY)
        self.assertEqual(out['reply'], 'Here with you.')

    def test_incognito_flag_is_passed_through(self):
        engine = FakeEngine()
        self.service(engine).run(self.user, 'charge', 'yes', HISTORY, incognito=True)
        self.assertTrue(engine.calls[0][2])


if __name__ == '__main__':
    unittest.main()
