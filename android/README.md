# MadeHappen for Android

The Android app is the same **Capacitor** shell as iOS (`ios/README.md`): the
React app in `frontend/` is built once and loaded into an Android WebView. Every
feature you ship on the web ships here too.

Unlike iOS, **nothing here needs a Mac**. You can build on any computer with
Android Studio, or let GitHub Actions build it for you.

---

## Layout

```
capacitor.config.json        app id (com.madehappen.app), name, Android options
package.json                 Capacitor deps + android:* scripts (repo root)
frontend/src/native.js       reminders, back button, haptics (no-ops on web)
assets/                      icon + splash sources → `npx capacitor-assets generate`
store/                       Play listing graphics (512 icon, 1024×500 feature graphic)
scripts/make_icons.py        regenerates assets/ and store/ from the favicon design
android/                     the Android Studio project (committed)
  app/build.gradle           version + release signing
  app/src/main/AndroidManifest.xml
  keystore.properties.example
.github/workflows/android.yml  CI: debug APK every run, signed .aab with secrets
```

---

## Building

### Option A: GitHub Actions (no local setup)

1. **Settings → Secrets and variables → Actions → Variables**: add
   `REACT_APP_API_URL` = your production API, ending in `/api`
   (e.g. `https://api.madehappen.com/api`).
2. **Actions → Android → Run workflow.** It also runs on every push to `main`
   that touches the app.
3. Download **madehappen-debug-apk** from the run's *Artifacts* and install it on
   an Android phone to try it (allow "install unknown apps" when asked).

With the signing secrets set (see *Signing* below), the same run also produces
**madehappen-release-aab**, which is the file you upload to Google Play. Each run
gets a higher `versionCode` (the run number), so uploads never clash.

### Option B: locally

You need **Node 24+**, **Android Studio** (it brings the SDK and Java), then:

```bash
npm install
export REACT_APP_API_URL=https://api.madehappen.com/api
npm run android:sync          # build the web app and copy it into android/
npm run android:open          # open in Android Studio → ▶ to run on a device/emulator
npm run android:bundle        # signed release .aab → android/app/build/outputs/bundle/release/
```

`build:web` refuses to run without `REACT_APP_API_URL`. Inside the app there's
no same-origin `/api`, so without it the app would launch and then fail every
request.

---

## Signing

Google Play uses **Play App Signing**: Google holds the key that signs what
users download, and you sign uploads with your own **upload key**. If you lose
the upload key, Google can reset it (it takes a few days). It's still worth
keeping it safe.

Create it once:

```bash
keytool -genkeypair -v -keystore madehappen-upload.jks -alias upload \
  -keyalg RSA -keysize 4096 -validity 10000
```

**Locally**: put the `.jks` in `android/`, copy `keystore.properties.example`
to `keystore.properties` and fill it in. Both are git-ignored.

**In GitHub Actions**: add these repository **secrets**:

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | `base64 -w0 madehappen-upload.jks` (macOS: `base64 -i madehappen-upload.jks`) |
| `ANDROID_KEYSTORE_PASSWORD` | the keystore password |
| `ANDROID_KEY_ALIAS` | `upload` |
| `ANDROID_KEY_PASSWORD` | the key password |

Back up the `.jks` and its passwords in a password manager. Never commit them.

---

## Android-specific behaviour

- **CORS.** The app's requests come from `https://localhost`. The backend
  allows it (`_NATIVE_ORIGINS` in `backend/app.py`). If you ever change
  `server.androidScheme`, update that list too.
- **Reminders** are local notifications on a "Task reminders" channel, which
  users can tune in system settings. Android 13+ asks for notification
  permission the first time there's a reminder to schedule. They use
  **inexact** alarms that still fire in Doze, so one can arrive a few minutes
  off. Exact alarms need a permission Android 14+ denies by default. Requesting
  it would also send users to system settings on every task change, so the
  manifest removes it.
- **Back button** closes an open dialog first, then goes back, then minimises
  the app. It never kills the app.
- **Edge-to-edge** (required from Android 15): Capacitor's SystemBars plugin
  keeps content clear of the status and navigation bars. The window background
  is the app's dark `#141008`, so there's no white flash on launch.
- **Backups are off** (`allowBackup="false"`). A restored login token on a new
  phone causes more confusion than it saves, and it keeps the Data Safety
  answers simple.
- **Upgrades are web-only**. The native build hides the pricing and checkout
  flow, because Play requires Google Play Billing for in-app digital
  subscriptions.
- **Voice input** uses the Web Speech API. The mic button only shows where the
  browser exposes it, and Android's WebView support is patchy, so check
  dictation on a real phone. Coach replies read aloud don't depend on it.

---

## Getting it onto Google Play

### 1. Developer account (start this first: verification takes days)

- Sign up at play.google.com/console: **US$25 one-time**, with ID verification.
- **Personal account**: before you can publish to everyone, Google requires a
  **closed test with at least 12 testers opted in for 14 days in a row**. Start
  the test as early as possible. It's the longest step.
- **Organisation account**: no testing requirement, but needs a D-U-N-S number
  for the business (free, can take a week or two).

### 2. Create the app

- App name **MadeHappen**, default language, *App*, *Free*.
- Package name is fixed forever on first upload: `com.madehappen.app`.

### 3. Store listing

- Short description (≤ 80 chars) and full description (≤ 4000).
- App icon: `store/play-icon-512.png`. Feature graphic:
  `store/play-feature-graphic-1024x500.png`.
- Phone screenshots: 2–8, at least 1080 px on the short side. Tablet
  screenshots are optional but improve placement.

### 4. App content (Policy → App content)

- **Privacy policy URL**: the live `privacy.html` page
  (`frontend/public/privacy.html`). Note: the repo's `PRIVACY.md` describes the
  old command-line app and is out of date.
- **App access**: give reviewers a test account (email + password). The app
  needs a login, and review is rejected without one.
- **Ads**: no ads.
- **Content rating**: fill in the questionnaire (productivity, no mature content).
- **Target audience**: 18+ (or 13+ if you want teens; under-13 brings Families
  policy requirements).
- **Health apps declaration**: MadeHappen is built for ADHD. Describe it as
  productivity and wellbeing support, not medical diagnosis or treatment.
- **Data Safety**: draft answers from the current privacy policy. Check them
  before submitting:

  | Data type | Collected | Shared | Why |
  |---|---|---|---|
  | Email address | Yes | No | Account management |
  | User IDs | Yes | No | Account management |
  | Other user-generated content (tasks, goals, notes, coach chats) | Yes | **Yes**: coach messages go to Anthropic; read-aloud replies to ElevenLabs | App functionality |
  | Calendar events (only if connected) | Yes | Meeting names to Anthropic only if the user switches that on | App functionality |
  | App interactions (feature usage counts) | Yes | No | Analytics, app functionality |
  | Purchase history (subscription status, from the web) | Yes | No | Account management |

  Data is encrypted in transit (HTTPS). Users can delete their account in the
  app (Account → Delete account). Play also requires a **web link for account
  deletion**: point it at a page or email address that explains how.

### 5. Release

1. **Testing → Closed testing** → create a track, add testers (an email list or
   a Google Group), upload the `.aab`, roll out.
2. Testers opt in via the link Play gives you and install from the Play Store.
3. After 14 days with 12+ testers (personal accounts), **apply for production
   access** and answer Google's short questionnaire about the test.
4. **Production** → upload (or promote) the build → review, typically a few
   days for a new app.

For each update, bump `versionName` (Actions → Run workflow → *version name*).
The `versionCode` bumps itself.
