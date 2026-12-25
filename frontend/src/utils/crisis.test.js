import { detectCrisis } from './crisis';

test('catches ways of saying it that a short list misses', () => {
  ['I want to take my own life', 'I don’t want to be here any more', 'i wanna die', 'I can’t go on', 'everyone is better off without me']
    .forEach((t) => expect([t, detectCrisis(t)]).toEqual([t, true]));
});

test('leaves ordinary task talk alone', () => {
  ['run 20 kms on Sunday', 'cut myself some slack', 'I can’t go on holiday yet', 'I want to take my life back', '', null]
    .forEach((t) => expect([t, detectCrisis(t)]).toEqual([t, false]));
});
