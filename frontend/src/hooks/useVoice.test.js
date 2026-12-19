// Dictation keeps going through short pauses and when the browser ends a
// recognition session on its own; it stops after a real pause or on request.
import React from 'react';
import { act } from 'react-dom/test-utils';
import { createRoot } from 'react-dom/client';

jest.mock('../api', () => ({ api: { voiceStatus: () => Promise.resolve(null) } }));

const instances = [];
class FakeRec {
  constructor() { instances.push(this); this.started = false; }
  start() { this.started = true; }
  stop() { this.started = false; }
  abort() { this.started = false; }
  say(text, isFinal = true) {
    const result = [{ transcript: text }];
    result.isFinal = isFinal;
    this.onresult({ resultIndex: 0, results: [result] });
  }
}

let useVoice;
let cancelled = 0;
beforeAll(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  // A device voice that never finishes on its own, so "stopped" is visible.
  window.speechSynthesis = {
    getVoices: () => [], addEventListener() {}, removeEventListener() {},
    speak(u) { if (u.onstart) u.onstart(); }, cancel() { cancelled += 1; },
  };
  window.SpeechSynthesisUtterance = function U(t) { this.text = t; };
  window.webkitSpeechRecognition = FakeRec;
  ({ useVoice } = require('./useVoice'));   // after the fake is in place
});

function mount() {
  const ref = {};
  function Probe() { Object.assign(ref, useVoice()); return null; }
  const el = document.createElement('div');
  const root = createRoot(el);
  act(() => root.render(<Probe />));
  return { ref, unmount: () => act(() => root.unmount()) };
}

beforeEach(() => { instances.length = 0; jest.useFakeTimers(); });
afterEach(() => jest.useRealTimers());

test('keeps listening across browser restarts and stops after a long pause', () => {
  const { ref, unmount } = mount();
  const heard = [];
  act(() => ref.startListening((t) => heard.push(t)));
  expect(instances[0].continuous).toBe(true);
  act(() => instances[0].say('I keep thinking'));
  // The browser ends its session at a pause; we pick straight back up.
  act(() => { instances[0].onend(); jest.advanceTimersByTime(200); });
  expect(instances).toHaveLength(2);
  expect(ref.listening).toBe(true);
  act(() => { jest.advanceTimersByTime(5000); instances[1].say('that I let them down'); });
  expect(heard).toEqual(['I keep thinking', 'that I let them down']);
  expect(ref.listening).toBe(true);
  act(() => jest.advanceTimersByTime(8100));
  expect(ref.listening).toBe(false);
  unmount();
});

test('shows words in progress and drops repeated finals', () => {
  const { ref, unmount } = mount();
  const heard = [];
  act(() => ref.startListening((t) => heard.push(t)));
  act(() => instances[0].say('hello wor', false));
  expect(ref.interim).toBe('hello wor');
  act(() => instances[0].say('hello world'));
  act(() => instances[0].say('hello world again'));
  expect(heard).toEqual(['hello world', 'again']);
  act(() => ref.stopListening());
  expect(ref.listening).toBe(false);
  act(() => { instances[0].onend(); jest.advanceTimersByTime(500); });
  expect(instances).toHaveLength(1);   // a stop on purpose isn't restarted
  unmount();
});

test('gives up when the mic is not allowed', () => {
  const { ref, unmount } = mount();
  act(() => ref.startListening(() => {}));
  act(() => { instances[0].onerror({ error: 'not-allowed' }); instances[0].onend(); jest.advanceTimersByTime(500); });
  expect(ref.listening).toBe(false);
  expect(instances).toHaveLength(1);
  unmount();
});

test('reading aloud stops as soon as the person starts talking', () => {
  const { ref, unmount } = mount();
  act(() => ref.speak('Here is a long reply being read out'));
  const before = cancelled;
  act(() => ref.startListening(() => {}));     // tapping the mic
  expect(cancelled).toBeGreaterThan(before);
  // A reply that starts reading while the mic is open stops when they speak.
  act(() => ref.speak('Another reply'));
  const mid = cancelled;
  act(() => instances[instances.length - 1].say('wait', false));
  expect(cancelled).toBeGreaterThan(mid);
  act(() => ref.stopListening());
  unmount();
});
