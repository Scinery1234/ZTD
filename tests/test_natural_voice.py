"""
Natural voice (ElevenLabs): Premium only, capped per user per month, and
every refusal tells the app to fall back to the device voice. ElevenLabs is
replaced by a fake — no network calls, no charges.

    python -m pytest tests/test_natural_voice.py
"""
import os
import tempfile
import unittest
from unittest import mock

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix='.db')
os.close(_DB_FD)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET_KEY', 'test-secret')

from backend.app import (app, db, limiter, User, VoiceUsage, VoiceMinutes, VoiceTopup,  # noqa: E402
                         VoiceTopupPurchase, natural_voice, voice_minutes)
import backend.app as appmod  # noqa: E402

limiter.enabled = False

ENV = {'ELEVENLABS_API_KEY': 'test-key', 'ELEVENLABS_VOICE_ID': 'voice123',
       'VOICE_MONTHLY_CHAR_LIMIT': '100'}


class FakeUpstream:
    def __init__(self, status=200, chunks=(b'ID3', b'audio')):
        self.status_code = status
        self._chunks = chunks
        self.text = 'upstream error' if status != 200 else ''
        self.closed = False

    def iter_content(self, chunk_size=8192):
        yield from self._chunks

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, upstream):
        self.upstream = upstream
        self.calls = []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.upstream


class NaturalVoiceTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        res = self.client.post('/api/auth/register', json={
            'name': 'V', 'email': 'voice@example.com', 'password': 'password123'})
        self.auth = {'Authorization': f"Bearer {res.get_json()['access_token']}"}
        self.user = User.query.filter_by(email='voice@example.com').first()
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()

    def tearDown(self):
        natural_voice.last_error.update(status=None, code=None, message=None, hint=None, at=None)
        self.env.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def premium(self):
        self.user.tier = 'premium'
        db.session.commit()

    def speak(self, text, upstream=None):
        fake = FakeSession(upstream or FakeUpstream())
        real = natural_voice.synthesize
        with mock.patch.object(natural_voice, 'synthesize',
                               lambda t, voice=None: real(t, session=fake, voice=voice)):
            res = self.client.post('/api/voice/speak', json={'text': text}, headers=self.auth)
        return res, fake

    # ── who gets it ──
    def test_not_premium_falls_back(self):
        res, fake = self.speak('Hello there')
        self.assertEqual(res.status_code, 403)
        self.assertTrue(res.get_json()['fallback'])
        self.assertEqual(fake.calls, [])

    def test_not_configured_falls_back(self):
        self.premium()
        with mock.patch.dict(os.environ, {'ELEVENLABS_API_KEY': ''}):
            res, fake = self.speak('Hello there')
        self.assertEqual(res.status_code, 503)
        self.assertTrue(res.get_json()['fallback'])
        self.assertEqual(fake.calls, [])

    def test_requires_sign_in(self):
        self.assertEqual(self.client.post('/api/voice/speak', json={'text': 'x'}).status_code, 401)

    # ── the call itself ──
    def test_premium_gets_audio_and_usage_is_counted(self):
        self.premium()
        res, fake = self.speak('**Step 1** Hello   there')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, 'audio/mpeg')
        self.assertEqual(res.data, b'ID3audio')
        url, kw = fake.calls[0]
        self.assertIn('/text-to-speech/voice123/stream', url)
        self.assertEqual(kw['headers']['xi-api-key'], 'test-key')
        self.assertEqual(kw['json']['model_id'], 'eleven_multilingual_v2')
        self.assertEqual(kw['json']['text'], 'Step 1 Hello there')   # markdown stripped
        self.assertEqual(natural_voice.used_this_month(VoiceUsage, self.user.id),
                         len('Step 1 Hello there'))

    def test_key_never_returned_to_the_browser(self):
        self.premium()
        res, _ = self.speak('Hello')
        status = self.client.get('/api/voice/status', headers=self.auth).get_json()
        self.assertNotIn('test-key', res.get_data(as_text=True))
        self.assertNotIn('test-key', str(status))

    def test_upstream_error_is_not_charged_and_falls_back(self):
        self.premium()
        up = FakeUpstream(status=401)
        res, _ = self.speak('Hello there', upstream=up)
        self.assertEqual(res.status_code, 502)
        self.assertTrue(res.get_json()['fallback'])
        self.assertTrue(up.closed)
        self.assertEqual(natural_voice.used_this_month(VoiceUsage, self.user.id), 0)

    def test_network_failure_falls_back(self):
        self.premium()
        def boom(_t, voice=None):
            raise ConnectionError('down')
        with mock.patch.object(natural_voice, 'synthesize', boom):
            res = self.client.post('/api/voice/speak', json={'text': 'Hi'}, headers=self.auth)
        self.assertEqual(res.status_code, 502)
        self.assertTrue(res.get_json()['fallback'])

    # ── the allowance ──
    def test_allowance_resets_each_month(self):
        self.premium()
        from datetime import datetime
        natural_voice.add_usage(db, VoiceUsage, self.user.id, 100, now=datetime(2026, 11, 20))
        self.assertEqual(natural_voice.used_this_month(VoiceUsage, self.user.id,
                                                       now=datetime(2026, 11, 30)), 100)
        self.assertEqual(natural_voice.used_this_month(VoiceUsage, self.user.id,
                                                       now=datetime(2026, 12, 1)), 0)

    def test_overlong_text_refused(self):
        self.premium()
        with mock.patch.dict(os.environ, {'VOICE_MONTHLY_CHAR_LIMIT': '100000'}):
            res, fake = self.speak('x' * (natural_voice.MAX_CHARS_PER_REQUEST + 1))
        self.assertEqual(res.status_code, 413)
        self.assertEqual(fake.calls, [])

    def test_status_for_free_user(self):
        s = self.client.get('/api/voice/status', headers=self.auth).get_json()
        self.assertFalse(s['premium'])
        self.assertFalse(s['available'])
        self.assertTrue(s['configured'])

    def test_health_and_status_say_what_is_missing(self):
        with mock.patch.dict(os.environ, {'ELEVENLABS_VOICE_ID': ''}):
            h = self.client.get('/api/health').get_json()['natural_voice']
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
        self.assertTrue(h['api_key_set'])
        self.assertFalse(h['voice_id_set'])
        self.assertFalse(h['ready'])
        self.assertNotIn('test-key', str(h))
        self.assertEqual(st['missing'], ['ELEVENLABS_VOICES'])

    def test_several_voices_and_choosing_one(self):
        self.premium()
        with mock.patch.dict(os.environ, {'ELEVENLABS_VOICES': 'Calm Sam: abcdefghij1234567890, Bright Ana=ZYXWVUTSRQ0987654321',
                                          'ELEVENLABS_VOICE_ID': ''}):
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
            self.assertEqual([v['name'] for v in st['voices']], ['Calm Sam', 'Bright Ana'])
            res, fake = self.speak('Hello')                     # default = first
            self.assertIn('/abcdefghij1234567890/stream', fake.calls[0][0])
            fake2 = FakeSession(FakeUpstream())
            real = natural_voice.synthesize
            with mock.patch.object(natural_voice, 'synthesize',
                                   lambda t, voice=None: real(t, session=fake2, voice=voice)):
                self.client.post('/api/voice/speak', json={'text': 'Hi', 'voice': 'ZYXWVUTSRQ0987654321'}, headers=self.auth)
                self.client.post('/api/voice/speak', json={'text': 'Hey', 'voice': 'notOneOfOurs12345'}, headers=self.auth)
            self.assertIn('/ZYXWVUTSRQ0987654321/stream', fake2.calls[0][0])
            self.assertIn('/abcdefghij1234567890/stream', fake2.calls[1][0])   # unknown -> default

    def test_elevenlabs_refusal_is_explained(self):
        self.premium()
        up = FakeUpstream(status=402)
        up.text = '{"detail":{"status":"paid_plan_required","message":"Free users cannot use library voices via the API."}}'
        res, _ = self.speak('Hello', upstream=up)
        self.assertEqual(res.get_json()['reason'], 'paid_plan_required')
        h = self.client.get('/api/health').get_json()['natural_voice']
        self.assertEqual(h['last_error'], 'paid_plan_required')
        self.assertIn('paid', h['last_error_hint'])

    def test_health_says_where_voices_came_from(self):
        with mock.patch.dict(os.environ, {'ELEVENLABS_VOICE_ID': 'voice123abc'}):
            os.environ.pop('ELEVENLABS_VOICES', None)
            h = self.client.get('/api/health').get_json()['natural_voice']
            self.assertFalse(h['voices_setting_found'])
            self.assertEqual(h['voice_source'], 'ELEVENLABS_VOICE_ID')
            self.assertEqual(h['voices'], ['Default'])
            with mock.patch.dict(os.environ, {'ELEVENLABS_VOICES': 'Emma (Australian female): 56bWURjYFHyYyVf490Dp, Broken entry'}):
                h = self.client.get('/api/health').get_json()['natural_voice']
            self.assertTrue(h['voices_setting_found'])
            self.assertEqual(h['voice_source'], 'ELEVENLABS_VOICES')
            self.assertEqual(h['voices_entries_read'], 1)
            self.assertEqual(h['voices_entries_skipped'], ['Broken entry'])
            self.assertEqual(h['voices'], ['Emma (Australian female)'])

    def test_elevenlabs_out_of_credits_pauses_the_natural_voice(self):
        self.premium()
        with mock.patch.dict(os.environ, {'VOICE_MONTHLY_CHAR_LIMIT': '100000'}):
            up = FakeUpstream(status=401)
            up.text = '{"detail":{"status":"quota_exceeded","message":"This request exceeds your quota."}}'
            res, _ = self.speak('Hello', upstream=up)
            self.assertTrue(res.get_json()['paused'])
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
            self.assertFalse(st['available'])
            self.assertTrue(st['paused'])
            # While paused, replies don't even try ElevenLabs.
            res2, fake = self.speak('Hello again')
            self.assertEqual(res2.status_code, 503)
            self.assertEqual(fake.calls, [])
            # A single-voice problem (voice not found) doesn't pause everyone.
            natural_voice.last_error.update(code='voice_not_found',
                                            at=__import__('datetime').datetime.utcnow().isoformat() + 'Z')
            self.assertFalse(natural_voice.account_paused())

    # ── voice minutes ──
    def test_minutes_are_measured_from_the_audio_sent(self):
        self.premium()
        audio = [b'x' * 8000] * 3          # 3 seconds at 64 kbit/s
        res, _ = self.speak('Hello there', upstream=FakeUpstream(chunks=audio))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 24000)   # stream fully consumed
        self.assertAlmostEqual(voice_minutes.used_seconds(VoiceMinutes, self.user.id, 'studio'), 3.0)
        row = VoiceMinutes.query.filter_by(user_id=self.user.id, kind='studio').first()
        self.assertEqual(row.characters, len('Hello there'))

    def test_weekly_studio_hour_then_topups(self):
        self.premium()
        with mock.patch.dict(os.environ, {'STUDIO_MINUTES_PER_WEEK': '1'}):
            voice_minutes.record(db, VoiceMinutes, VoiceTopup, self.user.id, 'studio', 50, 700)
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
            self.assertFalse(st['available'])                      # 10 s left < 40 s
            self.assertTrue(st['allowance_used_up'])
            res, fake = self.speak('Hi there')
            self.assertEqual(res.status_code, 402)
            self.assertEqual(fake.calls, [])
            # Buying minutes brings it back, and overflow comes out of them.
            voice_minutes.add_topup(db, VoiceTopup, VoiceTopupPurchase, self.user.id, 5, 'cs_test_1')
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
            self.assertTrue(st['available'])
            self.assertEqual(st['studio']['topup_minutes'], 5.0)
            voice_minutes.record(db, VoiceMinutes, VoiceTopup, self.user.id, 'studio', 70, 900)
            self.assertAlmostEqual(voice_minutes.topup_seconds(VoiceTopup, self.user.id), 300 - 60)

    def test_week_resets_on_monday(self):
        from datetime import datetime
        sun = datetime(2026, 12, 13, 23, 0)   # Sunday
        mon = datetime(2026, 12, 14, 0, 30)   # Monday
        voice_minutes.record(db, VoiceMinutes, VoiceTopup, self.user.id, 'studio', 600, 9000, now=sun)
        self.assertEqual(voice_minutes.used_seconds(VoiceMinutes, self.user.id, 'studio', now=sun), 600)
        self.assertEqual(voice_minutes.used_seconds(VoiceMinutes, self.user.id, 'studio', now=mon), 0)
        self.assertEqual(voice_minutes.next_week_start(sun), datetime(2026, 12, 14))

    def test_topup_checkout_and_webhook_credit_once(self):
        self.premium()
        with mock.patch.dict(os.environ, {'STRIPE_VOICE_TOPUP_PRICE_ID': 'price_voice', 'VOICE_TOPUP_MINUTES': '60'}), \
                mock.patch.object(appmod.stripe, 'api_key', 'sk_test'):
            u = db.session.get(User, self.user.id); u.stripe_customer_id = 'cus_1'; db.session.commit()
            fake = mock.Mock(url='https://checkout.stripe.com/c/abc')
            with mock.patch.object(appmod.stripe.checkout.Session, 'create', return_value=fake) as create:
                res = self.client.post('/api/voice/topup/checkout', headers=self.auth)
            self.assertEqual(res.get_json()['url'], 'https://checkout.stripe.com/c/abc')
            kw = create.call_args.kwargs
            self.assertEqual(kw['mode'], 'payment')
            self.assertEqual(kw['metadata']['kind'], 'voice_topup')
            event = {'type': 'checkout.session.completed', 'data': {'object': {
                'id': 'cs_test_9', 'payment_status': 'paid', 'customer': 'cus_1',
                'metadata': {'user_id': str(self.user.id), 'kind': 'voice_topup', 'minutes': '60'}}}}
            with mock.patch.object(appmod.stripe.Webhook, 'construct_event', return_value=event):
                for _ in range(2):   # Stripe can resend
                    self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})
            self.assertEqual(voice_minutes.topup_seconds(VoiceTopup, self.user.id), 3600)
            self.assertEqual(db.session.get(User, self.user.id).tier, 'premium')   # tier untouched

    def test_topup_open_to_everyone_but_needs_setup(self):
        # Anyone can buy minutes now; without a Stripe price it's "not set up".
        res = self.client.post('/api/voice/topup/checkout', headers=self.auth)
        self.assertEqual(res.status_code, 503)

    def test_owner_cost_report(self):
        voice_minutes.record(db, VoiceMinutes, VoiceTopup, self.user.id, 'studio', 120, 1800)
        with mock.patch.dict(os.environ, {'ADMIN_SECRET_KEY': 'adm', 'ELEVENLABS_MODEL': 'eleven_flash_v2_5'}):
            self.assertEqual(self.client.get('/api/admin/voice-report?key=no').status_code, 403)
            r = self.client.get('/api/admin/voice-report?key=adm').get_json()
        self.assertEqual(r['studio_minutes'], 2.0)
        self.assertEqual(r['characters_per_minute'], 900)
        self.assertEqual(r['credits_per_character'], 0.5)
        self.assertEqual(r['estimated_credits_per_audio_hour'], 27000)
        self.assertEqual(r['top_users'][0]['minutes'], 2.0)

    def test_account_deletion_removes_usage(self):
        self.premium()
        self.speak('Hello')
        res = self.client.delete('/api/auth/me', json={'password': 'password123'},
                                 headers=self.auth)
        self.assertIn(res.status_code, (200, 204), res.get_data(as_text=True))
        self.assertEqual(VoiceUsage.query.count(), 0)


if __name__ == '__main__':
    unittest.main()


class VoiceTrialAndAddonTests(unittest.TestCase):
    """Free trial (7 days, up to 30 min) and monthly add-ons for anyone."""
    setUp = NaturalVoiceTests.setUp
    tearDown = NaturalVoiceTests.tearDown
    speak = NaturalVoiceTests.speak

    def verify(self):
        self.user.email_verified = True
        db.session.commit()

    def status(self):
        return self.client.get('/api/voice/status', headers=self.auth).get_json()

    def test_free_user_is_offered_a_trial(self):
        st = self.status()
        self.assertFalse(st['entitled'])
        self.assertTrue(st['trial']['can_start'])
        self.assertEqual(st['trial']['minutes'], 30)
        self.assertEqual(st['trial']['days'], 7)

    def test_trial_needs_verified_email_and_runs_once(self):
        res = self.client.post('/api/voice/trial', headers=self.auth)
        self.assertEqual(res.status_code, 403)
        self.verify()
        res = self.client.post('/api/voice/trial', headers=self.auth)
        self.assertEqual(res.status_code, 200)
        st = res.get_json()
        self.assertTrue(st['available'])
        self.assertTrue(st['trial']['active'])
        self.assertFalse(st['trial']['can_start'])
        self.assertEqual(self.client.post('/api/voice/trial', headers=self.auth).status_code, 409)
        res, fake = self.speak('Hello there')
        self.assertEqual(res.status_code, 200)

    def test_trial_ends_after_its_minutes_or_days(self):
        from datetime import datetime, timedelta
        self.verify()
        self.client.post('/api/voice/trial', headers=self.auth)
        voice_minutes.record(db, VoiceMinutes, VoiceTopup, self.user.id, 'studio', 30 * 60, 9000,
                             plan=appmod._voice_plan(self.user))
        st = self.status()
        self.assertFalse(st['available'])
        self.assertFalse(st['trial']['active'])
        res, fake = self.speak('Hi')
        self.assertIn(res.status_code, (402, 403))
        self.assertEqual(fake.calls, [])
        # And a fresh trial that's 8 days old has nothing left either.
        row = appmod.VoicePlan.query.filter_by(user_id=self.user.id).first()
        row.trial_started_at = datetime.utcnow() - timedelta(days=8)
        VoiceMinutes.query.filter_by(kind='b_trial').delete()
        db.session.commit()
        self.assertFalse(self.status()['trial']['active'])

    def test_minutes_used_in_order_trial_weekly_addon_topup(self):
        from datetime import datetime
        plan = {'premium': True, 'addon': 'light', 'trial_started': datetime.utcnow()}
        uid = self.user.id
        voice_minutes.add_topup(db, VoiceTopup, VoiceTopupPurchase, uid, 10, 'cs_x')
        rec = lambda sec: voice_minutes.record(db, VoiceMinutes, VoiceTopup, uid, 'studio', sec, 0, plan=plan)
        rec(30 * 60 + 60)        # trial (30) then 1 min of Premium's week
        st = voice_minutes.studio_remaining(VoiceMinutes, VoiceTopup, uid, plan=plan)
        self.assertEqual(st['trial']['left_minutes'], 0)
        self.assertEqual(st['weekly_left_minutes'], 59)
        self.assertEqual(st['addon']['left_minutes'], 120)
        rec(59 * 60 + 120 * 60 + 5 * 60)   # rest of week, all of add-on, 5 min of top-up
        st = voice_minutes.studio_remaining(VoiceMinutes, VoiceTopup, uid, plan=plan)
        self.assertEqual(st['weekly_left_minutes'], 0)
        self.assertEqual(st['addon']['left_minutes'], 0)
        self.assertEqual(st['topup_minutes'], 5)

    def test_says_when_minutes_next_come_back(self):
        """Weekly on Monday, an add-on on the 1st, whichever is sooner; trial
        and bought minutes never refill, so there is no date to give."""
        from datetime import datetime
        wed, sun_31 = datetime(2027, 1, 27, 12), datetime(2027, 1, 31, 12)   # Monday is 1 Feb
        fri = datetime(2027, 4, 30, 12)                                     # the 1st is a Saturday
        def refills(now, **plan):
            plan = {'premium': False, 'addon': None, 'trial_started': None, **plan}
            return voice_minutes.studio_remaining(VoiceMinutes, VoiceTopup, self.user.id,
                                                  now=now, plan=plan)['refills_at']
        self.assertEqual(refills(wed, premium=True), '2027-02-01T00:00:00Z')
        self.assertEqual(refills(sun_31, premium=True), '2027-02-01T00:00:00Z')
        self.assertEqual(refills(fri, addon='light'), '2027-05-01T00:00:00Z')
        self.assertEqual(refills(fri, premium=True, addon='light'), '2027-05-01T00:00:00Z')
        self.assertIsNone(refills(wed, trial_started=wed))
        voice_minutes.add_topup(db, VoiceTopup, VoiceTopupPurchase, self.user.id, 10, 'cs_r')
        self.assertIsNone(refills(wed))

    def test_addon_checkout_webhook_and_cancel_never_touch_the_plan(self):
        env = {'STRIPE_VOICE_DAILY_PRICE_ID': 'price_daily', 'STRIPE_VOICE_LIGHT_PRICE_ID': 'price_light'}
        with mock.patch.dict(os.environ, env), mock.patch.object(appmod.stripe, 'api_key', 'sk_test'):
            u = db.session.get(User, self.user.id); u.stripe_customer_id = 'cus_1'; db.session.commit()
            fake = mock.Mock(url='https://checkout.stripe.com/c/v')
            with mock.patch.object(appmod.stripe.checkout.Session, 'create', return_value=fake) as create:
                res = self.client.post('/api/voice/addon/checkout', json={'tier': 'daily'}, headers=self.auth)
            self.assertEqual(res.get_json()['url'], 'https://checkout.stripe.com/c/v')
            kw = create.call_args.kwargs
            self.assertEqual(kw['mode'], 'subscription')
            self.assertEqual(kw['line_items'][0]['price'], 'price_daily')
            self.assertEqual(kw['subscription_data']['metadata']['kind'], 'voice_addon')

            def hook(event):
                with mock.patch.object(appmod.stripe.Webhook, 'construct_event', return_value=event):
                    return self.client.post('/api/stripe/webhook', data=b'{}', headers={'Stripe-Signature': 'x'})
            meta = {'user_id': str(self.user.id), 'kind': 'voice_addon', 'voice_tier': 'daily'}
            hook({'type': 'checkout.session.completed', 'data': {'object': {
                'id': 'cs_1', 'customer': 'cus_1', 'subscription': 'sub_voice', 'metadata': meta}}})
            u = db.session.get(User, self.user.id)
            self.assertEqual(u.tier, 'free')                 # plan untouched
            self.assertIsNone(u.stripe_subscription_id)
            st = self.status()
            self.assertTrue(st['available'])
            self.assertEqual(st['addon']['name'], 'Voice Daily')
            self.assertEqual(st['addon']['left_minutes'], 540)
            # A second add-on is refused: change it in billing instead.
            res = self.client.post('/api/voice/addon/checkout', json={'tier': 'light'}, headers=self.auth)
            self.assertEqual(res.status_code, 409)
            # Switched to Light in the billing portal.
            hook({'type': 'customer.subscription.updated', 'data': {'object': {
                'id': 'sub_voice', 'status': 'active', 'metadata': meta,
                'items': {'data': [{'price': {'id': 'price_light'}}]}}}})
            self.assertEqual(self.status()['addon']['tier'], 'light')
            # Premium user cancelling the voice add-on stays Premium.
            u.tier = 'premium'; u.stripe_subscription_id = 'sub_plan'; db.session.commit()
            hook({'type': 'customer.subscription.deleted', 'data': {'object': {
                'id': 'sub_voice', 'status': 'canceled', 'metadata': meta}}})
            u = db.session.get(User, self.user.id)
            self.assertEqual(u.tier, 'premium')
            self.assertEqual(u.stripe_subscription_id, 'sub_plan')
            self.assertIsNone(self.status()['addon'])

    def test_unknown_addon_refused(self):
        res = self.client.post('/api/voice/addon/checkout', json={'tier': 'mega'}, headers=self.auth)
        self.assertEqual(res.status_code, 400)
