# Coding Relay — Backend

FastAPI backend implementing the changes (see `.../docs/plan.md`):
station sign-in, per-language drafts with conflict detection, a durable
job queue judged by self-hosted **Piston**, per-team/batch rounds with changeover, automatic scoring and CSV exports.

Production shape: Backend + PostgreSQL run on **Render**,
the station/admin frontends run on **Vercel**, and Piston runs on a
**runner PC** (Docker Desktop + WSL 2) behind a Cloudflare Tunnel.
Locally everything also runs on SQLite with a fake runner for early testing.

## Quick start (local dev, fake runner)

```powershell
# Windows PowerShell (or bash on macOS/Linux)
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows;  source .venv/bin/activate elsewhere
pip install -r requirements-dev.txt
Copy-Item .env.example .env          # set ADMIN_PASSWORD + AUTH_SECRET
python -m app.main                   # http://localhost:8080/docs
```

Station/runner behaviour with `RUNNER_MODE=fake` is deterministic and
**never executes real code** — submissions are judged by canned marker
behaviours (`__COMPILE_ERROR__`, `__TIMEOUT__`, `__MEMORY_LIMIT__`,
`__RUNTIME_ERROR__` in the source; otherwise empty stdout). Use it for
UI/API development only.

Seed a demo event (prints station codes):

```bash
python -m scripts.seed_demo
```

Run the tests:

```bash
python -m pytest -q
```

Local Postgres instead of SQLite: `docker compose up` (set
`ADMIN_PASSWORD`/`AUTH_SECRET` in your shell first), or point
`DATABASE_URL=postgresql+asyncpg://...` at any Postgres.

## Coding to the final plan

| Plan area | Code |
|---|---|
| Data model (§12) | `app/models/` — events, batches, teams, stations, problems, starter code, tests, drafts, **jobs**, submissions, test results |
| Station API (§5, §13) | `app/routers/station.py`, `app/services/station.py` |
| Admin API (§6, §13) | `app/routers/admin.py`, `app/services/admin.py` (rounds §3.4, changeover §3.3) |
| Judging pipeline (§11) | `app/services/jobs.py`, `app/worker.py` |
| Runner interface | `app/judge/runner.py` — `PistonRunner` (prod) / `FakeRunner` (dev) behind one interface |
| Verdict mapping (§11.5) | `app/judge/verdicts.py` |
| Comparison modes (§11.6) | `app/judge/compare.py` (`exact`, `ignore_extra_whitespace`, `float_tolerance`) |
| Scoring & tie-break (§7) | `app/judge/scoring.py`, `app/services/scores.py` (+ CSV exports) |
| Runner-PC auth proxy (§14.2) | `app/runner_proxy.py`, deployed by `runner/docker-compose.yml` |
| Auth (§14) | `app/core/security.py` — admin token, station tokens with session-epoch revocation, salted station-code hashes, failure-based login limiter |

### Long-term compatibility notes

- **Runner swap is one env var.** `RUNNER_MODE=piston` + `PISTON_BASE_URL`
  + `PISTON_SECRET` switches from fake to the tunnelled Piston; nothing
  else changes. Pin exact language versions (`PISTON_VERSION_*`) after the
  Phase-1 freeze on the runner PC (plan Appendix A) — `*` is dev-only.
- **Jobs are durable.** Enqueue writes the job row first; the worker
  claims oldest-due jobs with a lease, retries infrastructure failures
  with backoff, and never scores them as failed code. A backend restart
  resumes queued work.
- **Schema bootstrap** uses `create_all` for the event build. Introduce
  Alembic migrations before any post-freeze schema change.
- **Single-instance assumptions (fine for one event):** the in-memory
  login limiter and one worker process. The claim query is written to be
  safe under multiple claimers, but run one worker for the event.
- **Hidden tests never leave Render:** station payloads include public
  tests only; Piston receives only source + stdin (never expected
  outputs); hidden actual outputs are not persisted for display.

## API summary

Station (token from `POST /api/session`): `GET /api/station`,
`PUT /api/drafts/{language}` (revision-checked, 409 on stale),
`POST /api/run`, `POST /api/submit` (idempotent via `request_key`,
409 while a job is active, 429 during the 15 s cooldown),
`GET /api/jobs/{id}`, `GET /api/submissions`.

Admin (token from `POST /api/admin/login`): events → batches → teams →
stations (station code returned once; `reset-code` reissues + revokes),
problems/starter/test CRUD, per-team and per-batch round control
(`open|pause|close`), `end-batch` (sign-out), `changeover` status,
`seat-next` (blocked while the queue is non-empty), scoreboard + CSV
exports, `overview`, and `runner-health`. `GET /api/healthz` is public.

## Runner PC (Windows + Piston)

See `runner/docker-compose.yml`. In short: Docker Desktop (WSL 2 backend)
on a dedicated Windows PC; Piston privileged with networking for student
code disabled and explicit server ceilings (plan §10.1); port 2000 is
**never published** — requests flow Render → Cloudflare Tunnel → auth
proxy (shared secret, execute/runtimes allowlist only) → Piston on the
Docker-internal network. Language packages live in a named volume.
**Phase 1 on the actual PC is still required** before the event: install
the five language packages, run the probe programs (compile error,
infinite loop, memory hog, fork bomb, output flood, no-network,
unauthenticated-refused), record the empirical verdict mapping and the
frozen versions/digest (plan Appendix A), and rehearse a full reboot.

## Not in this repo (separate Phase 4/5/6 work)

- Station screen (React + Monaco) and admin dashboard UI — built against
  these APIs and deployed to Vercel.
- Render/Vercel production deployment and the 12-hour load/soak rehearsal
  (plan Phase 7) on the actual runner PC.
