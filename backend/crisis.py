"""Words that mean someone may be in crisis, so the support numbers show straight away.

Whole phrases only, so "live in Sydney" and "20 kms" don't trip it. When unsure, show the
numbers: a false alarm costs a moment, a miss could cost far more. Written against tidied text
(see plain): no apostrophes, "do not" as "dont", "wanna" as "want to". The app has the same
list (frontend/src/utils/crisis.js); tests/test_crisis.py checks they match.
"""
import re

PHRASES = (
    'suicide', 'suicidal', 'unalive', 'unaliving', '(?:kill|killed) myself',
    r'killing myself(?!\s+(?:at work|working|with (?:work|overtime|study)|trying|to (?:get|meet|make|finish|hit|please))\b)',
    '(?:end|ending) my (?:own )?life', '(?:take|taking) my own life',
    r'(?:take|taking) my life(?!\s+(?:back|in|into|to|forward|somewhere|seriously|admin|insurance)\b)',
    'want(?:ed|ing)? to die', 'want(?:ed)? to be dead', 'wish i (?:was|were) dead',
    'wish i (?:wasnt|werent|was not|were not) (?:alive|born)', 'wish i (?:was|were|had|d) never (?:been )?born',
    r'dont want to live(?!\s+(?:in|at|with|near|on|by|around)\b)', 'dont want to be alive',
    'dont want to be here anymore', 'dont want to exist',
    r'dont want to wake up(?!\s+(?:at|early|for|before|to|and go)\b)', 'never wake up',
    '(?:and|to|and just) not wake up',
    r'tired of (?:living(?!\s+(?:in|at|with|near|on|by|around)\b)|being alive)',
    '(?:give|giving|given) up on life', 'done with life',
    'no (?:reason|point) (?:to|in) (?:live|living|go on|going on|be alive|being alive)',
    r'no (?:reason|point) (?:living|going on)(?!\s+(?:about|with|holidays?|leave|a|an|the|to|at|in|on|by|near|until|like)\b)',
    '(?:not|isnt|aint|no longer) worth living', 'better off dead', 'better off without me',
    '(?:disappear|vanish) (?:forever|for good)', 'want it (?:all )?to (?:stop|end) (?:for good|forever)',
    'want it all to (?:stop|end)',
    r'cant go on(?!\s+(?:a|an|the|my|our|holiday|holidays|leave|maternity|camera|stage|in this (?:job|role)|at (?:work|this job)|with this (?:job|role|boss))\b)',
    'end it all', 'ending it all', r'thinking (?:about|of) ending it(?!\s+(?:with|at|by)\b)',
    r'(?:plan|planning|want|going|ready) to end it(?!\s+(?:with|by|at|there|on|early|before)\b)',
    r'ending things(?!\s+(?:with|at|by|on|there|well)\b)', 'self[- ]?harm(?:ing|ed)?',
    '(?:hurt|hurting|harm|harming|starve|starving|hang|hanging) myself', r'cut myself(?!\s+(?:off|some|a)\b)',
    r'cutting myself(?!\s+(?:off|some|a)\b)', r'been cutting(?=\s*(?:$|[.,!?;]|again\b))',
    'jump(?:ing)? off (?:a|the) (?:bridge|building|roof|balcony)',
    r'overdos(?:e|ed|ing)(?!\s+on\s+(?:coffee|caffeine|sugar|chocolate|carbs|linkedin|meetings|netflix))',
    r'(?:to|might|will|gonna|should|just) kms(?!\s+(?:away|from|each|a day|per)\b)', r'^kms(?=[.!\s]*$)',
)
_PATTERN = re.compile(r'(?:^|\b)(?:' + '|'.join(PHRASES) + r')(?:\b|$)')
_TIDY = ((r"[’‘`']", ''), (r'\s+', ' '), (r'\bdo not\b', 'dont'), (r'\bcan ?not\b', 'cant'),
         (r'\bis not\b', 'isnt'), (r'\bany more\b', 'anymore'), (r'\bwanna\b', 'want to'),
         (r'\bgonna\b', 'going to'))


def plain(text):
    text = str(text or '').lower()
    for pattern, new in _TIDY:
        text = re.sub(pattern, new, text)
    return text.strip()


def detect_crisis(text) -> bool:
    return bool(_PATTERN.search(plain(text)))
