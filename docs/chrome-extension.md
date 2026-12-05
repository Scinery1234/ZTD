# MadeHappen Chrome extension — design

## Why an extension

MadeHappen's promise is *making the thing happen*, and most of the moments where that slips happen in the
browser: an email that turns into a task, an article that stirs something up, the tenth tab opened instead
of starting. The web app needs a context switch to reach. The extension puts the three things people reach
for most — **capture, focus, and a coach** — one click or one keystroke away, without leaving the page.

It is a companion, not a second app: everything goes through the existing API and account, so tasks,
goals and coach threads stay in sync with web and iOS.

## Principles

1. **One click to capture, zero to remember.** Capture must be faster than "I'll remember it".
2. **Same brain everywhere.** No local-only data; the coaches continue the same threads they keep in the app.
3. **Private by default.** The extension sees a page only when the user right-clicks it. No browsing history, no content scripts in v1.
4. **Safety travels with the coaches.** Crisis support and the "AI coaching, not therapy" line are always on screen in the coach view.
5. **Calm.** No nagging badges or pop-ups the user didn't ask for. Every nudge is opt-in.

## Surfaces

### 1. Toolbar popup — quick capture (`Alt+Shift+M`)
- Input focused on open; the app's quick-add syntax (`@category !urgent ~weekly`, commas for several).
- Today-first list (urgent → today → due/overdue → the rest), tick to complete, ▶ to focus.
- Running focus session shown as a banner with a Stop button.
- Buttons to open the side panel and the full app.

### 2. Side panel — coaches + today (`Alt+Shift+K`)
- Coach picker with all seven coaches from `backend/coaching.py`; remembers the last one used.
- Loads the server-side thread (`GET /api/chat/thread/<coach_id>`) and sends turns to `POST /api/coach`,
  so a conversation started on the laptop continues on the phone. Tasks a coach adds are announced inline.
- Today tab: the same list as the popup with more room.
- Memory tab: the coaches' shared memory notes (`/api/coach/memory`) with add, edit, delete and forget-everything.
  Notes the user writes or edits are stored as source `user`, shown as "You", and the coaches' prompt tells them
  to treat those as accurate and not to rewrite or delete them unasked.
- The side panel stays open while the user browses, which suits long coaching sessions better than a popup that closes on blur.

### 3. Right-click menu
- **Add to MadeHappen** (page, link or selection): the selection or page title becomes the task; URL and long
  selections go into the task's notes. Sent as a structured body so page text isn't parsed as quick-add syntax.
- **Talk this through with a coach** (selection): opens the side panel with the text pre-filled, ready for
  Reducing the Charge, Clarity Compass or whichever coach is chosen. Nothing is sent until the user presses Send.

### 4. Focus timer
- ▶ on any task starts a 25-minute session via `chrome.alarms` (survives the service worker sleeping).
- Toolbar badge counts down in minutes; a notification marks the end.
- On completion it calls `POST /api/tasks/<id>/pomodoro` — Premium-only on the server, as in the app; free users still get the timer.

### 5. Focus blocking
- The user lists sites in Options (`youtube.com` covers its subdomains). While a focus session runs, opening one
  shows `blocked.html` instead: the task, time left, **Back to it**, **I'm stuck — talk to the Action Coach**
  (opens the side panel with a prompt pre-filled), and **End the session and continue**.
- Implemented with `declarativeNetRequest` dynamic rules (`redirect` → `/blocked.html?site=…`, `main_frame` only),
  added when a session starts and removed when it ends, when the browser restarts after it ended, or when the list changes.
- Uses `declarativeNetRequestWithHostAccess`: no install-time warning, but each site needs host access, which
  Options requests when the site is added (*"Read and change your data on all youtube.com sites"*). A site whose
  access was declined stays on the list with an **Allow blocking** button and is not blocked. Removing a site gives the access back.
- Chrome applies the rules itself; the extension is never told which pages are visited.
- Limits: tabs already open on a site aren't affected until they navigate; "continue" opens the site's home page, not the exact page that was blocked.

### 6. Smart focus (opt-in)
- Off by default. Turning it on in Options shows exactly what's shared, then Chrome's `tabs` prompt
  (*"Read your browsing history"*). Turning it off removes the permission again.
- During a focus session, once the user has stayed ~45 s on a page, the extension sends the task (by id, so the
  server adds the task's notes), the **hostname** and the **page title** to `POST /api/focus/relevance`.
  Never the full URL or page content; nothing outside sessions; the server stores and logs nothing about the page.
- The backend (`backend/focus.py`) asks Claude for `relevant / unrelated / unsure` plus a one-line reason, using
  structured JSON output at low effort. The prompt tells it to be generous and that the page title is untrusted data.
  A refusal, bad output or outage comes back as `unsure`, and the extension stays quiet.
- Only `unrelated` leads to a nudge: a notification *"Is this part of '<task>'?"* with **Yes, it's for this task**
  (the site is remembered for that task and never questioned again) and **No — back to it** (goes back, counts a
  drift; the end-of-session notification celebrates coming back). At most one nudge per site per session.
- Costs are bounded: verdicts are remembered per task + site + title, the block list, sites the user said yes to and
  `madehappen.app` are never sent, and there are at most 20 checks per session. Route limit 60/min, 600/day.
- Tab-switch bursts (8 switches in 2 minutes) offer the Action Coach, at most every 10 minutes. No AI call.
- Model: `claude-opus-5-5` by default; set `FOCUS_MODEL` (for example to a Haiku model) to trade quality for speed and cost.

### 7. Options
- Account (signed-in email and tier, sign out), server address for self-hosted/dev, block list, plain-language privacy note.

## Architecture

```
popup / side panel / options ──┐
                               ├─ lib/api.js ── fetch ──► https://madehappen.app/api  (existing Flask API)
background service worker ─────┘        │
  context menus · alarms · commands     └─ chrome.storage.local: apiBase, JWT, user, focus, lastCoach
                                           chrome.storage.session: text handed to the side panel
```

- **No build step.** Plain ES modules; the extension is reviewable as source, which also helps Web Store review.
- **Auth:** email + password → `POST /api/auth/login` → JWT in `chrome.storage.local`. A 401/422 clears it and shows sign-in.
- **CORS:** with a host permission for the API origin, Chrome exempts extension requests from CORS, so the
  backend's `FRONTEND_URL` allow-list does not need a `chrome-extension://` entry.
- **Permissions:** `storage, sidePanel, contextMenus, alarms, notifications, activeTab, declarativeNetRequestWithHostAccess`
  + host `madehappen.app`. Optional, requested at runtime: `tabs` (smart focus), block-list sites and custom servers.

## Backend changes

v1 needs none. Smart focus adds `POST /api/focus/relevance` (`backend/focus.py`, tests in `tests/test_focus.py`).
Worth doing before or soon after launch:

| Change | Why |
|---|---|
| Long-lived refresh token or an extension-specific token | JWTs from `/auth/login` expire after 30 days, so users are asked to sign in again monthly |
| Sign-in with Google (via `chrome.identity`) | Fewer passwords typed into a popup |
| `GET /api/coach/openers` | Show each coach's real opening line instead of a generic greeting |
| A `source_url` column on tasks | Show "captured from" links in the app rather than putting the URL in notes |

## Roadmap

**v1 — built (this branch):** popup capture, side-panel coaches, context menu, focus timer with site blocking, opt-in smart focus, options.

**v1.1**
- Goals strip in the side panel (`/api/goals`), linking captured tasks to a milestone.
- Hat switcher (`/api/hats`) so capture lands in the right hat.
- Omnibox keyword: type `mh Call Sam !today` in the address bar.

**v2 — opt-in nudges** (each off by default)
- *Scheduled blocking:* block the list during set hours, not only during focus sessions.
- *Daily check-in:* a notification at a chosen time opening the side panel on Today Wins / the guide.
- *Calendar awareness:* show the next time-boxed block from `/api/blocks` in the popup.

## Risks and open questions

- **Smart focus and the Web Store.** Sending browsing activity (site + title) to a server falls under the Chrome
  Web Store User Data policy: it needs the in-product disclosure and consent (built), a matching section in the
  privacy policy (to write), and the "Limited Use" certification in the listing.
- **Smart focus cost.** Each uncached check is one Claude call. Consider making it a Pro/Premium feature
  (the route currently allows every signed-in user).

- **Web Store review for mental-health features.** The listing must say it is AI coaching, not therapy, link
  the privacy policy, and keep crisis resources visible. Crisis numbers are Australian today; international users need region-aware lists.
- **Token storage.** `chrome.storage.local` is not readable by web pages but is on disk unencrypted, like the app's `localStorage`. Shorter-lived tokens plus refresh would reduce exposure.
- **Free-tier limits.** Quick-add hits the 10-task limit for free users; the extension shows the server's message — an upgrade link would convert better.
- **AI latency.** Coach turns can take a while; streaming responses would make the side panel feel much faster.
