// Words that mean someone may be in crisis: the support numbers show straight away.
// Whole phrases only, so "live in Sydney" and "20 kms" don't trip it. When unsure, show the
// numbers: a false alarm costs a moment, a miss could cost far more.
// Written against tidied text (see `plain`): no apostrophes, "do not" as "dont", "wanna" as "want to".
// The server has the same list (backend/crisis.py); tests/test_crisis.py checks they match.
const PHRASES = [
  'suicide', 'suicidal', 'unalive', 'unaliving',
  '(?:kill|killed) myself', 'killing myself(?!\\s+(?:at work|working|with (?:work|overtime|study)|trying|to (?:get|meet|make|finish|hit|please))\\b)',
  '(?:end|ending) my (?:own )?life', '(?:take|taking) my own life', '(?:take|taking) my life(?!\\s+(?:back|in|into|to|forward|somewhere|seriously|admin|insurance)\\b)',
  'want(?:ed|ing)? to die', 'want(?:ed)? to be dead', 'wish i (?:was|were) dead', 'wish i (?:wasnt|werent|was not|were not) (?:alive|born)', 'wish i (?:was|were|had|d) never (?:been )?born',
  'dont want to live(?!\\s+(?:in|at|with|near|on|by|around)\\b)', 'dont want to be alive', 'dont want to be here anymore', 'dont want to exist',
  'dont want to wake up(?!\\s+(?:at|early|for|before|to|and go)\\b)', 'never wake up', '(?:and|to|and just) not wake up',
  'tired of (?:living(?!\\s+(?:in|at|with|near|on|by|around)\\b)|being alive)', '(?:give|giving|given) up on life', 'done with life',
  'no (?:reason|point) (?:to|in) (?:live|living|go on|going on|be alive|being alive)', 'no (?:reason|point) (?:living|going on)(?!\\s+(?:about|with|holidays?|leave|a|an|the|to|at|in|on|by|near|until|like)\\b)', '(?:not|isnt|aint|no longer) worth living',
  'better off dead', 'better off without me', '(?:disappear|vanish) (?:forever|for good)', 'want it (?:all )?to (?:stop|end) (?:for good|forever)', 'want it all to (?:stop|end)',
  'cant go on(?!\\s+(?:a|an|the|my|our|holiday|holidays|leave|maternity|camera|stage|in this (?:job|role)|at (?:work|this job)|with this (?:job|role|boss))\\b)',
  'end it all', 'ending it all', 'thinking (?:about|of) ending it(?!\\s+(?:with|at|by)\\b)', '(?:plan|planning|want|going|ready) to end it(?!\\s+(?:with|by|at|there|on|early|before)\\b)', 'ending things(?!\\s+(?:with|at|by|on|there|well)\\b)',
  'self[- ]?harm(?:ing|ed)?', '(?:hurt|hurting|harm|harming|starve|starving|hang|hanging) myself', 'cut myself(?!\\s+(?:off|some|a)\\b)', 'cutting myself(?!\\s+(?:off|some|a)\\b)', 'been cutting(?=\\s*(?:$|[.,!?;]|again\\b))',
  'jump(?:ing)? off (?:a|the) (?:bridge|building|roof|balcony)',
  'overdos(?:e|ed|ing)(?!\\s+on\\s+(?:coffee|caffeine|sugar|chocolate|carbs|linkedin|meetings|netflix))',
  '(?:to|might|will|gonna|should|just) kms(?!\\s+(?:away|from|each|a day|per)\\b)', '^kms(?=[.!\\s]*$)',
];
const PATTERN = new RegExp(`(?:^|\\b)(?:${PHRASES.join('|')})(?:\\b|$)`, 'i');

const plain = (text) => String(text || '').toLowerCase().replace(/[’‘`']/g, '').replace(/\s+/g, ' ').trim()
  .replace(/\bdo not\b/g, 'dont').replace(/\bcan ?not\b/g, 'cant').replace(/\bis not\b/g, 'isnt')
  .replace(/\bany more\b/g, 'anymore').replace(/\bwanna\b/g, 'want to').replace(/\bgonna\b/g, 'going to');

export const detectCrisis = (text) => PATTERN.test(plain(text));

export const CRISIS_RESOURCES = [
  { name: 'Lifeline', number: '13 11 14', desc: '24/7 crisis support' },
  { name: 'Beyond Blue', number: '1300 22 4636', desc: 'Mental health support' },
  { name: 'Emergency', number: '000', desc: 'Immediate danger' },
  { name: '13YARN', number: '13 92 76', desc: 'Aboriginal & Torres Strait Islander' },
];
