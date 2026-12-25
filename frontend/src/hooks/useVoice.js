import { useState, useEffect, useRef, useCallback } from 'react';
import { api } from '../api';

/*
 * useVoice — browser-native voice mode for the AI hub.
 *
 * Text-to-speech (read coach/assistant replies aloud) with a choice of system
 * voices, plus optional speech-to-text dictation. Everything runs client-side
 * through the Web Speech API, so there's no backend, API key, or extra cost —
 * and it works the same in the app and the standalone coaching prototype.
 *
 * Preferences (on/off, chosen voice, rate) persist in localStorage so a user's
 * voice setup follows them across every coach and every session.
 *
 * Premium users can switch on a "natural voice" (ElevenLabs, via our server).
 * The device voice is always the fallback: if the natural voice is off, not
 * set up, out of this month's allowance, or fails, the reply is still read.
 */

const ENABLED_KEY = 'mh_ai_voice_on';
const URI_KEY = 'mh_ai_voice_uri';
const RATE_KEY = 'mh_ai_voice_rate';
const NATURAL_KEY = 'mh_ai_voice_natural';
const NATURAL_VOICE_KEY = 'mh_ai_natural_voice';   // chosen ElevenLabs voice id

// Audio already fetched this session, by text, so replaying a reply costs
// nothing. Small and in-memory: object URLs are freed as entries drop out.
const CLIP_CACHE_MAX = 20;
// Dictation stops after this long with no speech — long enough to pause and
// think mid-sentence without being cut off.
const LISTEN_SILENCE_MS = 8000;
const clipCache = new Map();
function cacheClip(text, url) {
  clipCache.set(text, url);
  while (clipCache.size > CLIP_CACHE_MAX) {
    const [oldest, oldUrl] = clipCache.entries().next().value;
    clipCache.delete(oldest);
    try { URL.revokeObjectURL(oldUrl); } catch { /* ignore */ }
  }
}

const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
const SpeechRec = typeof window !== 'undefined'
  ? (window.SpeechRecognition || window.webkitSpeechRecognition)
  : null;

/*
 * The app's one voice. Shared by every screen that uses the hook, because the
 * microphone on one has to be able to silence a reply another one started:
 * switching coach while a reply was on its way used to leave that reply being
 * read by a screen that was gone, with nothing able to stop it.
 *
 * token  bumps on every start and stop; work begun under an older one gives up
 * audio  the <audio> playing a natural-voice clip
 * mic    the dictation in progress, if any: nothing is read aloud during it
 */
const player = { token: 0, audio: null, mic: null, speaking: false, watchers: new Set() };

function setSpeaking(on) {
  if (player.speaking === on) return;
  player.speaking = on;
  player.watchers.forEach((fn) => fn(on));
}

function silence() {
  player.token += 1;
  const a = player.audio;
  player.audio = null;
  if (a) { try { a.pause(); a.muted = true; } catch { /* ignore */ } }
  if (synth) synth.cancel();
  setSpeaking(false);
}

// Strip markdown bold and emoji/symbols so speech sounds natural.
function speakable(text) {
  return (text || '')
    .replace(/\*\*/g, '')
    .replace(/[\u{1F000}-\u{1FAFF}\u{2190}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, '')
    .replace(/\s+/g, ' ')
    .trim();
}

// Can this browser play MP3 while it's still downloading (Media Source)?
// Chrome, Edge and Firefox can; where not, we wait for the whole clip.
function canStreamMp3() {
  try {
    return typeof window !== 'undefined' && !!window.MediaSource
      && window.MediaSource.isTypeSupported('audio/mpeg')
      && typeof ReadableStream !== 'undefined';
  } catch { return false; }
}

/* Feed a fetch Response into a MediaSource so playback starts with the first
   bytes. Resolves with the full clip as a Blob (for free replays) once done. */
function streamIntoAudio(response, audio) {
  return new Promise((resolve, reject) => {
    const ms = new window.MediaSource();
    const msUrl = URL.createObjectURL(ms);
    audio.src = msUrl;
    ms.addEventListener('sourceopen', async () => {
      const chunks = [];
      try {
        const sb = ms.addSourceBuffer('audio/mpeg');
        const appendChunk = (chunk) => new Promise((ok, fail) => {
          sb.addEventListener('updateend', ok, { once: true });
          sb.addEventListener('error', fail, { once: true });
          sb.appendBuffer(chunk);
        });
        const reader = response.body.getReader();
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (value && value.byteLength) {
            chunks.push(value);
            await appendChunk(value);
          }
        }
        if (ms.readyState === 'open') ms.endOfStream();
        resolve(new Blob(chunks, { type: 'audio/mpeg' }));
      } catch (err) {
        reject(err);
      } finally {
        setTimeout(() => { try { URL.revokeObjectURL(msUrl); } catch { /* ignore */ } }, 60000);
      }
    }, { once: true });
  });
}

/* Speed for an <audio> element. Both the current and the default rate: the
   browser copies defaultPlaybackRate over playbackRate whenever a source
   loads, which silently put every natural-voice clip back to 1×. Keep the
   pitch natural when sped up (iOS still uses the webkit-prefixed name). */
function applyRate(audio, rate) {
  const r = Math.min(2, Math.max(0.5, Number(rate) || 1));
  try { audio.defaultPlaybackRate = r; } catch { /* ignore */ }
  try { audio.playbackRate = r; } catch { /* ignore */ }
  try { audio.preservesPitch = true; } catch { /* ignore */ }
  try { audio.webkitPreservesPitch = true; } catch { /* ignore */ }
  try { audio.mozPreservesPitch = true; } catch { /* ignore */ }
}

function readBool(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v == null ? fallback : v === '1';
  } catch { return fallback; }
}

export function useVoice() {
  const supported = !!synth;
  const sttSupported = !!SpeechRec;

  const [voices, setVoices] = useState([]);
  const [enabled, setEnabled] = useState(() => readBool(ENABLED_KEY, false));
  const [voiceURI, setVoiceURIState] = useState(() => {
    try { return localStorage.getItem(URI_KEY) || ''; } catch { return ''; }
  });
  const [rate, setRateState] = useState(() => {
    try {
      const r = parseFloat(localStorage.getItem(RATE_KEY));
      return Number.isFinite(r) ? Math.min(2, Math.max(0.5, r)) : 1;
    } catch { return 1; }
  });
  const [speaking, setSpeakingState] = useState(player.speaking);
  const rateRef = useRef(rate);   // latest speed, for audio that loads later
  const [natural, setNaturalState] = useState(() => readBool(NATURAL_KEY, true));
  const [naturalStatus, setNaturalStatus] = useState(null); // from /voice/status
  const [naturalVoice, setNaturalVoiceState] = useState(() => {
    try { return localStorage.getItem(NATURAL_VOICE_KEY) || ''; } catch { return ''; }
  });
  const [naturalError, setNaturalError] = useState(null);  // why the last natural reply fell back
  const mounted = useRef(true);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState('');   // words heard but not yet final
  const recRef = useRef(null);

  // Voices can load asynchronously; refresh on the voiceschanged event.
  useEffect(() => {
    if (!synth) return undefined;
    const load = () => {
      const all = synth.getVoices() || [];
      const en = all.filter((v) => /^en([-_]|$)/i.test(v.lang));
      setVoices(en.length ? en : all);
    };
    load();
    if (synth.addEventListener) synth.addEventListener('voiceschanged', load);
    else synth.onvoiceschanged = load;
    return () => {
      if (synth.removeEventListener) synth.removeEventListener('voiceschanged', load);
    };
  }, []);

  useEffect(() => {
    player.watchers.add(setSpeakingState);
    setSpeakingState(player.speaking);
    return () => { player.watchers.delete(setSpeakingState); };
  }, []);

  const persist = (key, value) => { try { localStorage.setItem(key, value); } catch { /* ignore */ } };

  const setVoiceURI = useCallback((uri) => { setVoiceURIState(uri); persist(URI_KEY, uri); }, []);
  const setRate = useCallback((r) => { setRateState(r); persist(RATE_KEY, String(r)); }, []);

  // Is the natural voice offered to this user, and how many minutes are left?
  const refreshNaturalStatus = useCallback(() => {
    api.voiceStatus().then((s) => setNaturalStatus(s)).catch(() => {});
  }, []);
  useEffect(() => { refreshNaturalStatus(); }, [refreshNaturalStatus]);

  // Used up, but they come back on a known date: check again when they do, so
  // an app left open switches back to the natural voice by itself.
  const refillsAt = naturalStatus?.allowance_used_up ? naturalStatus.studio?.refills_at : null;
  useEffect(() => {
    const wait = refillsAt ? new Date(refillsAt).getTime() - Date.now() : NaN;
    if (!(wait > 0) || wait > 2 ** 31 - 10000) return undefined;   // setTimeout's limit
    const timer = setTimeout(refreshNaturalStatus, wait + 5000);
    return () => clearTimeout(timer);
  }, [refillsAt, refreshNaturalStatus]);

  // Back from buying minutes: say thanks, tidy the address bar, refresh.
  const [topupNotice, setTopupNotice] = useState('');
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const t = params.get('voice_topup');
      if (!t) return;
      setTopupNotice(t === 'success' ? 'Thanks — your extra minutes are being added.'
        : t === 'addon' ? 'Thanks — your voice add-on is being switched on.' : '');
      params.delete('voice_topup');
      const q = params.toString();
      window.history.replaceState(null, '', window.location.pathname + (q ? `?${q}` : '') + window.location.hash);
      if (t === 'success' || t === 'addon') setTimeout(refreshNaturalStatus, 2500);   // after Stripe's webhook lands
    } catch { /* ignore */ }
  }, [refreshNaturalStatus]);

  const buyMinutes = useCallback(async () => {
    const res = await api.voiceTopupCheckout();
    if (res && res.url) window.location.href = res.url;
  }, []);

  // Free trial of the natural voice: starts it and switches it on.
  const startTrial = useCallback(async () => {
    const st = await api.voiceTrialStart();
    setNaturalStatus(st);
    setNaturalState(true);
    persist(NATURAL_KEY, '1');
    setEnabled(true);              // a trial you can't hear isn't much of a trial
    persist(ENABLED_KEY, '1');
    return st;
  }, []);

  const buyAddon = useCallback(async (tier) => {
    const res = await api.voiceAddonCheckout(tier);
    if (res && res.url) window.location.href = res.url;
  }, []);

  const manageBilling = useCallback(async () => {
    const res = await api.billingPortal();
    if (res && res.url) window.location.href = res.url;
  }, []);

  // Switching voices stops whatever is playing, so the old voice doesn't
  // carry on talking over the new setting.
  const setNatural = useCallback((on) => {
    setNaturalState(on);
    persist(NATURAL_KEY, on ? '1' : '0');
    silence();
  }, []);

  const stop = silence;

  const speakDevice = useCallback((body) => {
    if (!synth) { setSpeaking(false); return; }
    synth.cancel();
    const utter = new SpeechSynthesisUtterance(body);
    const chosen = (synth.getVoices() || []).find((v) => v.voiceURI === voiceURI);
    if (chosen) { utter.voice = chosen; utter.lang = chosen.lang; }
    utter.rate = rate;
    const token = player.token;
    const current = () => token === player.token;
    // Some phones still start speech that was cancelled just before it began.
    utter.onstart = () => { if (current()) setSpeaking(true); else synth.cancel(); };
    utter.onend = () => { if (current()) setSpeaking(false); };
    utter.onerror = () => { if (current()) setSpeaking(false); };
    synth.speak(utter);
  }, [voiceURI, rate]);

  const naturalOn = !!(natural && naturalStatus && naturalStatus.available);
  const naturalVoices = (naturalStatus && Array.isArray(naturalStatus.voices)) ? naturalStatus.voices : [];
  // A saved choice that's no longer offered quietly becomes the default.
  const activeNaturalVoice = naturalVoices.some((v) => v.id === naturalVoice)
    ? naturalVoice : (naturalVoices[0] ? naturalVoices[0].id : '');
  const setNaturalVoice = useCallback((id) => {
    setNaturalVoiceState(id);
    persist(NATURAL_VOICE_KEY, id);
    silence();
  }, []);

  const speak = useCallback((text) => {
    const body = speakable(text);
    // Never talk over someone who is recording.
    if (!body || player.mic) return;
    silence();
    const { token } = player;
    if (!naturalOn) { speakDevice(body); return; }

    setSpeaking(true);   // show Stop straight away, even while the audio loads
    const makeAudio = () => {
      const audio = new Audio();
      applyRate(audio, rate);
      // Loading a source resets playbackRate to defaultPlaybackRate (and iOS
      // Safari does it again when playback starts), so set it again then.
      const reapply = () => applyRate(audio, rateRef.current);
      audio.addEventListener('loadedmetadata', reapply);
      audio.addEventListener('canplay', reapply);
      audio.addEventListener('play', reapply);
      audio.onended = () => {
        if (player.audio === audio) { player.audio = null; setSpeaking(false); }
        refreshNaturalStatus();   // minutes left, now that this clip is counted
      };
      audio.onerror = () => { if (player.audio === audio) { player.audio = null; speakDevice(body); } };
      return audio;
    };
    const start = (audio) => {
      if (token !== player.token) return;
      player.audio = audio;
      // A browser can refuse to play sound that didn't follow a tap; read it
      // with the device voice instead of staying silent.
      const p = audio.play();
      if (p && p.catch) p.catch(() => { if (player.audio === audio) { player.audio = null; speakDevice(body); } });
    };
    const refused = (res) => {
      if (res.allowance_used_up || res.paused || res.status === 403 || res.status === 503) {
        // Stop offering the natural voice for now, so replies use the chosen
        // device voice straight away instead of failing first every time.
        setNaturalStatus((s) => (s ? {
          ...s, available: false, used: res.used ?? s.used,
          studio: res.studio || s.studio,
          allowance_used_up: !!res.allowance_used_up || s.allowance_used_up,
          paused: !!res.paused,
          last_error_hint: res.hint || s.last_error_hint,
        } : s));
      } else {
        setNaturalError(res.hint || res.error || 'The natural voice couldn’t play just now.');
      }
      speakDevice(body);
    };
    const counted = () => {
      setNaturalError(null);
      setNaturalStatus((s) => (s ? { ...s, used: (s.used || 0) + body.length } : s));
    };
    const unreachable = () => {
      if (token === player.token) {
        setNaturalError('Couldn’t reach the server for the natural voice.');
        speakDevice(body);
      }
    };

    const cacheKey = `${activeNaturalVoice}|${body}`;
    const cached = clipCache.get(cacheKey);
    if (cached) { const a = makeAudio(); a.src = cached; start(a); return; }

    if (canStreamMp3()) {
      // Play from the first bytes; keep the finished clip for free replays.
      api.voiceSpeakStream(body, activeNaturalVoice).then((res) => {
        if (token !== player.token) { try { res.response?.body?.cancel(); } catch { /* ignore */ } return; }
        if (!res.response) { refused(res); return; }
        counted();
        const audio = makeAudio();
        streamIntoAudio(res.response, audio)
          .then((blob) => cacheClip(cacheKey, URL.createObjectURL(blob)))
          .catch(() => { if (player.audio === audio && audio.paused) { player.audio = null; speakDevice(body); } });
        start(audio);
      }).catch(unreachable);
      return;
    }

    api.voiceSpeak(body, activeNaturalVoice).then((res) => {
      if (token !== player.token) return;           // stopped meanwhile
      if (!res.blob) { refused(res); return; }
      const url = URL.createObjectURL(res.blob);
      cacheClip(cacheKey, url);
      counted();
      const audio = makeAudio();
      audio.src = url;
      start(audio);
    }).catch(unreachable);
  }, [naturalOn, rate, speakDevice, activeNaturalVoice, refreshNaturalStatus]);

  // Speed changes apply to a clip that's already playing.
  useEffect(() => {
    rateRef.current = rate;
    if (player.audio) applyRate(player.audio, rate);
  }, [rate]);

  const toggleEnabled = useCallback(() => {
    setEnabled((prev) => {
      const next = !prev;
      persist(ENABLED_KEY, next ? '1' : '0');
      if (!next) silence();
      return next;
    });
  }, []);

  // Speak only when the user has voice mode on (used for live replies). Reads
  // the settings as they are when the reply arrives, not when it was asked for,
  // and stays quiet if the screen that asked has been left.
  const latest = useRef({ enabled, speak });
  latest.current = { enabled, speak };
  const speakIfEnabled = useCallback((text) => {
    if (mounted.current && latest.current.enabled) latest.current.speak(text);
  }, []);

  // Dictation. Browsers stop recognising at the first short pause unless
  // asked to keep going, which cut people off mid-thought. So: run in
  // continuous mode, restart when the browser ends a session on its own, and
  // only stop after a real pause (LISTEN_SILENCE_MS with no speech), when the
  // user taps stop, or when they send.
  const listenRef = useRef(null);   // { wanted, timer, onFinal, lastFinal }

  const endListening = useCallback(() => {
    const st = listenRef.current;
    listenRef.current = null;
    if (st) clearTimeout(st.timer);
    if (player.mic === st) player.mic = null;
    try { recRef.current?.stop(); } catch { /* ignore */ }
    recRef.current = null;
    setInterim('');
    setListening(false);
  }, []);

  const startListening = useCallback((onFinal) => {
    if (!SpeechRec) return;
    const st = { wanted: true, timer: null, onFinal, lastFinal: '' };
    listenRef.current = st;
    // Barge-in: the person is about to talk, so stop reading aloud, and start
    // nothing new until they've finished (speak() checks player.mic).
    player.mic = st;
    silence();
    const armSilence = () => {
      clearTimeout(st.timer);
      st.timer = setTimeout(() => { if (listenRef.current === st) endListening(); }, LISTEN_SILENCE_MS);
    };
    const begin = () => {
      if (listenRef.current !== st) return;
      let rec;
      try {
        rec = new SpeechRec();
        rec.lang = navigator.language || 'en-US';
        rec.continuous = true;
        rec.interimResults = true;
        rec.maxAlternatives = 1;
      } catch { endListening(); return; }
      rec.onresult = (e) => {
        let live = '';
        for (let i = e.resultIndex; i < e.results.length; i += 1) {
          const r = e.results[i];
          const text = (r?.[0]?.transcript || '').trim();
          if (!text) continue;
          if (r.isFinal) {
            // Some Android builds repeat everything said so far in each
            // final result; keep only what's new.
            const fresh = st.lastFinal && text.startsWith(st.lastFinal)
              ? text.slice(st.lastFinal.length).trim() : text;
            st.lastFinal = text;
            if (fresh) st.onFinal(fresh);
          } else {
            live += `${text} `;
          }
        }
        setInterim(live.trim());
        armSilence();
      };
      rec.onerror = (e) => {
        // Permission refused or no mic: don't keep retrying.
        if (['not-allowed', 'service-not-allowed', 'audio-capture'].includes(e?.error)) endListening();
      };
      rec.onend = () => {
        // The browser ended this session (its own silence limit, a time cap,
        // or after an error). Carry on unless we've stopped on purpose.
        if (listenRef.current === st) {
          st.lastFinal = '';
          setInterim('');
          setTimeout(begin, 150);
        }
      };
      recRef.current = rec;
      try { rec.start(); } catch { endListening(); }
    };
    setListening(true);
    armSilence();
    begin();
  }, [endListening]);

  const stopListening = endListening;

  // Silence speech and dictation when the component using this unmounts.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      silence();
      const st = listenRef.current;
      if (st) clearTimeout(st.timer);
      if (st && player.mic === st) player.mic = null;
      listenRef.current = null;
      try { recRef.current?.abort?.(); } catch { /* ignore */ }
    };
  }, []);

  return {
    supported,
    sttSupported,
    voices,
    enabled,
    toggleEnabled,
    voiceURI,
    setVoiceURI,
    rate,
    setRate,
    speaking,
    stop,
    // Natural voice (Premium): status is null until loaded.
    naturalStatus,
    natural,
    setNatural,
    naturalOn,
    naturalVoices,
    naturalVoice: activeNaturalVoice,
    setNaturalVoice,
    naturalError,
    refreshNaturalStatus,
    buyMinutes,
    startTrial,
    buyAddon,
    manageBilling,
    topupNotice,
    speak,
    speakIfEnabled,
    listening,
    interim,
    startListening,
    stopListening,
  };
}
