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

from backend.app import app, db, limiter, User, VoiceUsage, natural_voice  # noqa: E402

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
    def test_monthly_allowance_is_enforced(self):
        self.premium()
        res, _ = self.speak('a' * 60)
        self.assertEqual(res.status_code, 200)
        res, fake = self.speak('b' * 60)          # 120 > 100
        self.assertEqual(res.status_code, 402)
        body = res.get_json()
        self.assertTrue(body['fallback'] and body['allowance_used_up'])
        self.assertEqual(fake.calls, [])           # never reached ElevenLabs
        status = self.client.get('/api/voice/status', headers=self.auth).get_json()
        self.assertEqual(status['used'], 60)
        self.assertEqual(status['limit'], 100)
        self.assertFalse(status['available'])      # 40 left: less than a reply
        self.assertTrue(status['allowance_used_up'])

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

    def test_nearly_used_up_counts_as_used_up(self):
        self.premium()
        with mock.patch.dict(os.environ, {'VOICE_MONTHLY_CHAR_LIMIT': '50000'}):
            natural_voice.add_usage(db, VoiceUsage, self.user.id, 49_700)
            st = self.client.get('/api/voice/status', headers=self.auth).get_json()
            self.assertFalse(st['available'])
            self.assertTrue(st['allowance_used_up'])
            natural_voice.add_usage(db, VoiceUsage, self.user.id, -1_000)
            self.assertTrue(self.client.get('/api/voice/status', headers=self.auth).get_json()['available'])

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

    def test_account_deletion_removes_usage(self):
        self.premium()
        self.speak('Hello')
        res = self.client.delete('/api/auth/me', json={'password': 'password123'},
                                 headers=self.auth)
        self.assertIn(res.status_code, (200, 204), res.get_data(as_text=True))
        self.assertEqual(VoiceUsage.query.count(), 0)


if __name__ == '__main__':
    unittest.main()
