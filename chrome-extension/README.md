# MadeHappen for Chrome

A Manifest V3 extension that puts MadeHappen next to whatever you're browsing.
It uses the same account, tasks and coach conversations as the web and iOS apps.
Design and roadmap: [`docs/chrome-extension.md`](../docs/chrome-extension.md).

## What it does

| Surface | What you get |
|---|---|
| **Toolbar popup** (`Alt+Shift+M`) | Quick-add with the app's syntax (`Call Sam @work !today ~weekly`, commas for several), today-first task list, tick to complete, ▶ to start a 25-min focus session |
| **Side panel** (`Alt+Shift+K`) | All 7 coaches (MadeHappen Coach, Action, Exec Function, CBT, Reducing the Charge, Clarity Compass, Recovery), continuing the same server-side threads as the app; Today tab |
| **Memory tab** (side panel) | See everything the coaches remember about you, add notes, edit or delete any note, or forget everything. Same notes as the web app's 🧠 Memory panel; notes you write or edit are marked "You" and coaches treat them as accurate |
| **Right-click menu** | *Add to MadeHappen* on a page, link or selection (title/selection becomes the task, the URL goes in its notes). *Talk this through with a coach* on a selection opens the side panel with it pre-filled |
| **Focus timer** | Countdown on the toolbar badge, notification at the end, pomodoro logged on the task (Premium, the same rule as the app) |
| **Smart focus** (opt-in) | During a session, after ~45 s on a page an AI judges unrelated to the task, a notification asks *"Is this part of 'Write proposal'?"* — **Yes** remembers the site for that task, **No — back to it** goes back and counts the drift. Lots of tab switching offers the Action Coach. Never blocks |
| **Focus blocking** | Sites listed in Options (e.g. `youtube.com`, subdomains included) open a "you're focusing" page during a session instead: back to it, talk to the Action Coach, or end the session and continue |
| **Safety** | The crisis-keyword check from the original makeHappen app shows support lines in the chat; the "not therapy" note stays visible |

## Try it locally

1. Open `chrome://extensions`, turn on **Developer mode**.
2. **Load unpacked** → choose this `chrome-extension/` folder.
3. Click the toolbar icon and sign in with your MadeHappen account.

To use a local backend, open the extension's **Options**, set the API address to
`http://localhost:5000/api` (or whatever port) and accept the permission prompt.

## How it talks to the server

- Plain `fetch` to the existing Flask API (`/api/auth/login`, `/api/tasks`, `/api/coach`, `/api/chat/thread/<id>`, …) with the JWT in `chrome.storage.local`.
- Because the extension holds a host permission for `https://madehappen.app/*`, Chrome exempts its requests from CORS — **no backend change is needed**.
- Context-menu captures use the structured `description` + `notes` body, so commas, `@` and `!` in page text aren't parsed as quick-add syntax.

## Permissions (and why)

`storage` (session + settings) · `sidePanel` · `contextMenus` · `alarms` (focus timer) · `notifications` (timer done / task added) · `activeTab` (page title and URL, only when you right-click) · `declarativeNetRequestWithHostAccess` (focus blocking) · host `madehappen.app`.

Optional, asked for at runtime: `tabs` when the user turns on smart focus (Chrome's warning: *"Read your browsing history"*); access to each site the user adds to the block list (Chrome asks *"Read and change your data on all youtube.com sites"*), and to a custom server address. Blocking is done by Chrome's own rule engine. Without smart focus the extension never sees which pages you open; with it, only the site name and title of the active tab during a session go to `POST /api/focus/relevance`, and nothing is stored server-side. No content scripts, and nothing extra is asked for at install.

## Files

```
manifest.json      MV3 manifest, commands, permissions
background.js      service worker: context menus, focus timer, shortcuts
popup.html/.js     quick capture + today list
sidepanel.html/.js coaches + today
options.html/.js   account, server address, block list, privacy note
blocked.html/.js   the page shown instead of a blocked site
lib/api.js         API client, coach list, crisis check
lib/sites.js       block-list helpers
lib/smart.js       smart focus: dwell timer, relevance check, nudges, tab-switch bursts
lib/ui.js/.css     shared UI (login, task list, focus banner, crisis card)
icons/             rendered from frontend/public/favicon.svg
```

## Publishing to the Chrome Web Store

Zip the folder contents (`cd chrome-extension && zip -r ../madehappen-chrome.zip .`) and upload in the
[Developer Dashboard](https://chrome.google.com/webstore/devconsole). The listing needs the privacy policy URL
(`https://madehappen.app/privacy.html`) and a justification for each permission above.
