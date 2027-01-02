# Coding Relay — Station frontend

React + TypeScript + Monaco station screen. Participants sign in
with their station code, read the problem + sample tests, write code in one
of the problem's enabled languages, and Run/Submit against the backend.

Behaviour implemented:

- Station-code sign-in; identity comes from the token, never the URL
- Language picker limited to the problem's enabled languages; one draft per
  language (server-side) plus a namespaced localStorage copy per station
- Autosave 2 s after typing stops, with Saving… / Saved ✓ / Save failed /
  Offline states; failed saves retry automatically and on reconnect
- Stale-save conflict (second tab) detected by revision: local text is kept,
  server version shown, explicit reload/overwrite choice — never a silent
  clobber
- Run with custom stdin: output, errors, and compile errors shown verbatim
  (truncated for display); Run creates no submission/score
- Submit saves first, then judges: verdict, hidden passed/total, sample
  passed/total, score, per-test verdict chips
- One active job per station and the 15 s submit cooldown reflected in the
  UI (including server 429 countdowns)
- Submission history for this station
- Round-state awareness: scheduled/paused/closed banners; Run/Submit
  disabled unless the round is open; editor read-only when closed
- Changeover: token revocation (HTTP 401) clears all local drafts and shows
  the signed-out screen (PRD §3.3)
- Idempotent Run/Submit: every attempt carries a client-generated
  `request_key`; network failures keep the same key for retry, so a retry
  never creates a duplicate job

Language rules: C `main.c`,
C++ `main.cpp`, Python `main.py`, JavaScript `main.js`, and Java as
`public class Main` in `Main.java`. The per-language "Reading input" hints document the stdin patterns for participants.

## Run locally against the backend

Prerequisite: backend running (from `../`, dev default SQLite + fake runner
is fine) with CORS allowing this origin. The frontend dev server uses port
3000, which matches the backend's default `ALLOWED_ORIGINS`.

```bash
# terminal 1: backend (repo root)
python -m uvicorn app.main:app --port 8080

# terminal 2: station frontend
npm install
npm run dev          # http://localhost:3000
```

Seed a demo event + station codes with `python -m scripts.seed_demo`
(from the backend folder), open the round via the admin API, then sign in
on the station screen with a printed station code.

Configuration (`.env` files are read by Vite at build/dev start):

| Variable | Default | Meaning |
|---|---|---|
| `VITE_API_BASE_URL` | `http://localhost:8080` | Backend origin. In production set this to the Render URL. |
| `VITE_DEMO_MODE` | unset (off) | `1` = in-memory demo backend (no network). **Never enable in production.** |

## Preview without a backend (demo mode)

```bash
npm install
npm run dev:demo     # or: npm run dev
```

Any station code signs in. The demo mimics drafts (including revision
conflicts), Run, Submit verdicts, history, and the cooldown.

## Build / deploy

```bash
npm run build        # static output in dist/
```

Deploy `dist/` to Vercel (root directory: `station-frontend/`), set
`VITE_API_BASE_URL` to the backend's public origin at build time, and add
the Vercel origin to the backend's `ALLOWED_ORIGINS` environment variable
on Render (comma-separated if several frontends).
