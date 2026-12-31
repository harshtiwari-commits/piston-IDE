# Coding Relay — Final Plan

---

## 0. Locked decisions (read this first)

These decisions were confirmed by the organiser and override earlier drafts:

| # | Decision | Locked choice |
|---|---|---|
| D1 | Code runner | **Self-hosted Piston** (API). The public Piston API MUST NOT be used. |
| D2 | Runner operating system | **Windows PC** running Piston via **Docker Desktop with the WSL 2 backend**. WSL 2 is treated as invisible plumbing: organisers use Docker/PowerShell on Windows; no Linux administration during the event. |
| D3 | Runner hardware tier | **16 GB RAM, 8 physical cores** class PC (see §9.2 for the corrected sizing). |
| D4 | Event format | **Plan-2 batches:** 2 teams (6 stations) play at a time; batches run back-to-back; each batch gets its own equal-difficulty question set; rounds are per-team with batch-wide actions. |
| D5 | App hosting | **Vercel** (frontend) + **Render** (FastAPI backend and PostgreSQL). Runner PC reached from Render through a Cloudflare Tunnel at a fixed authenticated address. |
| D6 | Languages | Exactly five: **C, C++, Python, Java, JavaScript.** |

---

## 1. The game

Coding Relay is a team coding event. Three participants work on three problems at three computers, then rotate on the organiser's signal and continue the code they find there. **The station owns the problem and its code.**

### 1.1 Format

- A team has exactly **3 participants** and **3 stations**.
- Each station has **one problem, fixed for the round**.
- All three stations of a team are worked on **at the same time**.
- A station is named by team and number, e.g. `TEAM-01 / STATION-02`.
- Teams play in **batches of 2 teams (6 stations)**. The next batch starts after the current batch is closed and the changeover (§3.3) completes.
- **Each batch gets its own question set, of equal difficulty**, to limit leaks between batches.
- The full event runs back-to-back for **up to 12 hours** (exact team count, round length, and changeover minutes to be recorded in Appendix B; the organiser MUST check the schedule fits in 12 hours).

### 1.2 How a round runs

1. Organisers register each team, assign its batch, and set its three stations and problems.
2. Each station loads its problem and any starter code.
3. The organiser opens the round for the batch (or per team) and participants start coding.
4. The organiser announces a rotation. Participants **physically move** to another station. Rotation state is not managed by the machine; it is done entirely physically.
5. The incoming participant continues the code of their teammate. Nothing resets.
6. Steps 4–5 repeat until the organiser closes that team's round.
7. **Changeover:** the old batch is signed out, local browser drafts are cleared, the job queue is verified empty, then the next batch is seated (§3.3).

The software does not schedule, detect, or record rotation, and never knows who is typing.

### 1.3 Problem types

| Type | Participant does | Judged on |
|---|---|---|
| Full programming | Writes a complete program that reads input and prints output | Test case results |
| Debugging | Fixes faulty starter code | Program behaviour on test cases, not which lines changed |

### 1.4 Playing rules

- Languages: **C, C++, Python, Java, JavaScript**.
- The participant may switch language. **Each language keeps its own draft.**
- A debugging problem may be locked to one language, stated in its configuration.
- **Run** executes the code on the participant's own input and gives no score.
- **Submit** saves first, then judges the code against official tests and is scored.
- Verdicts: Accepted, Wrong Answer, Compile Error, Runtime Error, Time Limit Exceeded, Resource Limit Exceeded.
- Hidden test inputs and expected outputs are **never shown**. A few public (sample) test inputs are provided with their outputs shown.

---

## 2. Goals, scope, and users

### 2.1 Product goal

Let **6 stations write, run, and submit code at once, for up to 12 hours of back-to-back batches**, without losing a draft or leaking a hidden test — using a Windows runner PC (16 GB / 6–8-core class) behind a fixed authenticated tunnel address, with the app hosted on Vercel/Render.

### 2.2 Users

| User | Needs |
|---|---|
| Participant (at a station) | Read the problem, edit code, run, submit, see the verdict |
| Organiser | Set up events, batches, teams, stations, problems, and tests; open, pause, and close rounds per team or per batch; see progress, queue/runner health, and scores; export results |

### 2.3 In scope

Station screen; organiser dashboard; station sign-in with per-station codes; autosave and recovery; automatic judging via self-hosted Piston; DB-backed job queue; score table/leaderboard; CSV export; Windows runner-PC deployment with Cloudflare Tunnel; backups and rehearsal scripts.

### 2.4 Out of scope

Participant accounts; rotation tracking or timers; plagiarism detection; public registration; third-party execution services (including the public Piston API and hosted Piston-compatible APIs); a custom sandbox; running Piston natively on Windows without a Linux VM (impossible — see §0); Windows containers.

---

## 3. Event operations requirements

### 3.1 Scheduling (organiser-owned, software-supported)

- The organiser MUST record in Appendix B: event date, total number of teams, batch count, round length, changeover minutes, and first-quarter start time; arithmetic MUST show the day fits in 12 hours including changeovers and a contingency buffer.
- The admin dashboard MUST display, for every batch: teams seated, round state per team, schedule position, and whether the queue is empty.

### 3.2 Leak prevention between batches

- Each batch MUST be assigned a distinct problem set. The admin dashboard SHOULD warn if the same problem is assigned to stations in more than one batch.
- Equal difficulty across sets is an organiser responsibility; operationally, every set and every reference solution MUST be run on the runner PC before the event (§17, Phase 7).
- Waiting teams MUST be kept physically apart from running teams (venue procedure, not software).

### 3.3 Changeover (MUST be supported by software + checklist)

When a batch closes, before the next batch is seated:

1. Organiser closes both team rounds (or batch close action).
2. Admin action **“End batch & sign out stations”** invalidates those stations' session tokens (server-side session epoch, §12). Station browsers polling with a revoked token show a signed-out screen.
3. The station UI, on sign-out/revocation, **clears its local browser drafts** for that station (localStorage keys are namespaced per event/batch/station so a previous batch's local copy can never be loaded by the next).
4. Admin dashboard shows queued/running job counts; **“Seat next batch” MUST remain disabled until the queue is empty** (no queued or running jobs for the closing batch).
5. Only then are the next batch's station codes issued/activated and participants seated.

Rationale: the same physical PCs are reused all day. Server drafts belong to station identities (old batch), but local browser copies belong to the PC — step 3 is what stops yesterday's-team code appearing under the next team.

### 3.4 Round lifecycle state model

Per team: `scheduled → open ⇄ paused → closed` (closed is terminal for that round).

- **Scheduled:** stations may sign in and view the problem; Run/Submit disabled.
- **Open:** drafting/autosave, Run, and Submit enabled.
- **Paused:** drafting/autosave still enabled (code is never lost because an organiser paused), Run/Submit disabled.
- **Closed:** station is read-only pending sign-out; Run/Submit disabled; after changeover the token is revoked.
- Batch actions (open/pause/close batch) apply the transition to both teams in the batch. Per-team actions remain available for exceptions.
- Every transition records timestamps (`round_opened_at`, `round_paused_*` optional, `round_closed_at`) — `round_opened_at` is required for tie-breaking (§8).

---

## 4. Problem and test content requirements

### 4.1 Per problem (organiser configures)

- Statement (title + body; body rendered as text/markdown as supported by the station UI).
- Type: full programming or debugging.
- Points value.
- Enabled languages (subset of the five; debugging MAY be locked to one).
- Starter code **per enabled language** (required at least for debugging problems; for full-programming problems starter code is optional boilerplate).
- Time limit and memory limit (sent per-request to Piston, §12).
- Problem-set/batch assignment happens via station assignment (§7), not on the problem itself.

### 4.2 Per test case (organiser configures)

- Input, expected output.
- **Public or hidden** flag. Public tests are shown to participants with outputs; hidden test inputs/outputs MUST never leave the backend ( §16).
- Comparison mode: `exact`, `ignore_extra_whitespace`, or `float_tolerance` (§11.6).

### 4.3 Content readiness (operational MUST)

- Every problem MUST have a reference solution for each enabled language (or at least each language a participant may choose for debugging).
- Before the event, every reference solution MUST be executed against every test (public and hidden) on the actual runner PC and MUST pass; sets MUST be compared for difficulty sanity by the organisers.
- Problem limit: **at most 20 tests per problem** (each test recompiles for compiled languages; more tests blow the 60-second rehearsal target, §16).

---

## 5. Station screen requirements

1. A station signs in with **its own station code**, issued by the organiser. A station can reach only its own data; the station identity is read from the token, never from the URL.
2. Shows the problem statement, public sample tests, language picker (only the problem's enabled languages), and the Monaco editor.
3. **Autosaves 2 seconds after typing stops** and shows `Saving…`, `Saved`, or `Save failed` states.
4. Keeps **one draft per language** (server-side), plus a **local browser copy** (localStorage) for outages, namespaced per station (§3.3).
5. **Rejects a stale save** from a second tab via revision check and shows the conflict instead of overwriting (the user keeps their local text and can reload); server draft is never silently clobbered.
6. **Run** takes custom input and shows output, errors, and status (including compile errors verbatim from Piston, truncated for display). Run produces no score and no submission history entry.
7. **Submit** saves first, then judges, and shows the verdict and tests passed (hidden passed/total and overall verdict per §7.4).
8. Lists **this station's** past submissions (time, language, verdict, passed/total, score). Default: visible to participants (organiser-confirm item, §19).
9. While a job is active the Run/Submit controls MUST reflect §7.5 (one active job per station; 15-second submit cooldown) rather than failing silently.
10. Round-state awareness: if the round is paused/closed, the UI MUST say so and disable Run/Submit; if the token is revoked at changeover, the UI MUST clear local drafts and show the signed-out screen (§3.3).
11. Polling: the station polls `GET /api/jobs/{id}`; polling MUST NOT create duplicate jobs. Lost-network behaviour: typing continues into the local copy, autosave retries on reconnect, nothing is lost (Phase 4 pass test).

---

## 6. Organiser dashboard requirements

1. Password-protected (single organiser password, §16).
2. Create events, **batches**, teams, stations, and problems; issue and reset station codes.
3. Assign, per station: team, station number, and fixed problem. Warn on problem reuse across batches (§3.2).
4. Per problem: statement, type, points, enabled languages, starter code per language, time/memory limits.
5. Per test: input, expected output, public/hidden, comparison mode.
6. **Open, pause, and close rounds per team, or for a whole batch in one action.** Run and Submit work only while that team's round is open (§3.4).
7. **Changeover support:** end-batch/sign-out action, queue-empty indicators, seat-next-batch gating (§3.3).
8. Live view: station status (signed in? last seen), submission stream, queue depth and oldest queued job age, **runner health** (backend's last successful Piston `/runtimes` check via tunnel, latency, timestamp), team scores, leaderboard. Export scores (and submissions) to **CSV**.
9. A full event MUST be set up from the dashboard alone, without touching the database (import script MAY exist as a fallback if the dashboard is cut for time, §17).

---

## 7. Scoring and ranking (defaults locked for build; organiser confirms, §19)

### 7.1 Problem score

`problem_score = points × (hidden tests passed ÷ hidden tests)`

- Only **hidden** tests count toward score. Public tests are diagnostic (shown in full; their pass/fail is displayed but does not add points).
- If a problem has zero hidden tests it MUST NOT be used for scored stations (validation at setup).
- Scores MAY be fractional; store exactly (numeric) and display rounded to 2 decimals. Sorting uses exact values.

### 7.2 Best submission and team score

- Per station, the **best submission counts** (maximum problem score; first achieved kept for tie-break timing, §7.3).
- **Team score = sum of its 3 stations' best scores.**
- Unlimited submissions, **no penalty**.

### 7.3 Tie-break (elapsed, per-team start — corrected for batches)

For each station, record `best_achieved_at` = time the station **first** reached its final best score. A team's `score_reached_elapsed = max(best_achieved_at over its 3 stations) − round_opened_at` (a station with no submission contributes the round-open time, i.e. 0). Ranking: higher team score first; tie → **smaller `score_reached_elapsed` ranks higher**; still tied → earlier `round_closed_at` ranks higher; then team code (deterministic display).

### 7.4 Verdicts and overall submission verdict

Per-test verdicts: Accepted / Wrong Answer / Compile Error / Runtime Error / Time Limit Exceeded / Resource Limit Exceeded / Skipped (not run because a compile error stopped the submission).

Overall submission verdict precedence: Compile Error (if compilation failed) → otherwise Accepted iff **all** judged tests (public + hidden) passed → otherwise the highest-precedence failure present: Resource Limit Exceeded > Time Limit Exceeded > Runtime Error > Wrong Answer. The numeric score (§7.1) is computed from hidden passes regardless of the overall label, so partial credit always shows.

### 7.5 Submission pacing and concurrency guardrails

- **15-second cooldown** between a station's submissions (Run cooldown MAY be shorter; default: Run shares the one-active-job rule below, no extra cooldown).
- **One active job (run or submit) per station.** A second request while a job is queued/running is rejected with a clear “job already running” response, not queued silently.
- **Idempotency:** every Run/Submit carries a unique client-generated request key (`request_key`, unique per station). A double-click/retry with the same key MUST return the existing job, never create a second one.

### 7.6 Stopping rules (locked defaults)

- **Compile error:** stop immediately; remaining tests are Skipped. (Every test would compile-fail identically.)
- **TLE / RE / WA / resource-exceeded on a single test:** continue judging remaining tests, so partial scoring stays fair. (Organiser-confirm flag, §19; default NO stop on first TLE.)
- **Infrastructure failure** (Piston unreachable, tunnel down, HTTP 5xx/timeout from runner): do not fail the submission. The job stays queued/running with retry/backoff (§11.4) and is never scored as failed code.

---

## 8. Architecture

### 8.1 Topology

```mermaid
flowchart LR
  S["Station browsers (6)"] --> F["Vercel: React + Monaco"]
  O["Organiser browser"] --> F
  F -->|"HTTPS, CORS: Vercel origin only"| B["Render: FastAPI + worker"]
  B --> D[("Render PostgreSQL")]
  B -->|"HTTPS + Access service token + runner secret"| T["Cloudflare Tunnel (fixed hostname)"]
  T --> A["Runner PC (Windows): auth proxy"]
  A --> P["Docker (WSL 2 VM): Piston :2000 — Docker-internal only"]
```

### 8.2 Layer choices (locked)

| Layer | Choice |
|---|---|
| Frontend | React, TypeScript, Monaco on **Vercel** |
| Backend | Python, FastAPI on **Render paid plan** (always-on web service + worker process) |
| Database | **Render PostgreSQL paid plan** |
| Code execution | **Piston (API v2)**, self-hosted in Docker on the Windows runner PC via Docker Desktop + WSL 2 backend |
| Runner connection | **Cloudflare Tunnel** with a fixed hostname on an organiser domain; runner bound behind an auth proxy (§14.2) |
| Regions | Render region closest to the venue (organiser records choice, Appendix B) to minimise station↔backend latency |

### 8.3 Environments and configuration

- Dev and production MUST be separable by env vars (API base URL, database URL, runner URL + secrets, CORS origins). No secrets in the repo or in browser code.
- Required secrets: organiser password (Render env), station-code signing/session secret (server-side), runner shared secret + Cloudflare Access service-token credentials (Render env ↔ runner proxy env).
- The backend is the **only** component that knows the runner address/secret. Browsers never call Piston or the tunnel directly.

---

## 9. Runner PC and Windows platform

### 9.1 What “Piston on Windows” means here (D2)

- The runner PC is a **Windows 10 22H2+ (build 19045+) or Windows 11 23H2+ 64-bit** machine with hardware virtualisation enabled in firmware, used as a dedicated, wipeable event appliance (no personal files, standard day-to-day account, admin only for setup).
- **Docker Desktop with the WSL 2 backend** runs the Linux containers. Windows-container mode MUST NOT be used. Docker Desktop, WSL, and Docker images are frozen before the event (§9.5).
- Piston runs as the upstream privileged container (Isolate needs it), with networking for submitted code disabled. A privileged-container escape could take over this PC; it MUST hold nothing else of value, and MUST be wiped after the event (§16).
- **Fallback (documented, not planned):** if Phase 1 proves Piston/Isolate cannot run correctly under Docker Desktop/WSL 2 on the actual PC, the same pinned Piston Docker Compose runs unchanged on a native Linux PC. The backend talks to Piston only through the §11 runner interface and the tunnel, so this fallback changes nothing else in the system.

### 9.2 Windows/WSL 2 configuration requirements

- `.wslconfig` in the operator profile MUST cap the VM resources, e.g. for the event target:
  ```ini
  [wsl2]
  memory=12GB
  processors=6
  ```
  (processors/memory MUST match the actual PC and the tuned N, §11.3; record final values in Appendix A.) Apply with `wsl --shutdown` during setup only.
- **Data volumes MUST live in the Linux VM** (Docker named volumes), never as bind mounts from `C:\` (slow, permission-fragile). The only Windows-side folder is the Compose/operator directory.
- Compose project (Windows folder, e.g. `C:\coding-relay-runner`) defines: `piston` (pinned image/digest, `privileged: true`, tmpfs `/tmp:exec`, named volume for `/piston/packages`, log limits), `auth-proxy` (§14.2), and `cloudflared`. **Port 2000 MUST NOT be published to the host or LAN** in the event configuration; services communicate on the Docker-internal network. Local package management during setup is done via `docker compose exec`/CLI inside the VM, not by exposing the API.
- Line endings: files consumed inside Linux (scripts) MUST use LF; operator `.ps1` wrappers run Docker from PowerShell.
- Boot behaviour: Docker Desktop starts on login; the PC uses a dedicated auto-login event account; a startup script waits for the Docker daemon, runs `docker compose up -d`, checks Piston `/runtimes` via the proxy, and verifies tunnel health. **A full power-cycle → login → healthy-runner rehearsal MUST pass in Phase 1/7.**
- Power/updates: sleep and hibernation disabled, automatic updates paused for the event window (frozen after testing, §9.5), active-power plan, UPS for PC + router, ventilation/cooling checked, lid-close action = do nothing (if applicable).

### 9.3 Spare runner

- A **second PC set up identically** (same Windows/Docker/Piston versions, same pinned image and language packages) and load-tested is REQUIRED for a full 12-hour event go-live; switch-over = point the tunnel/proxy configuration at the spare (same fixed hostname/secret), queue resumes from PostgreSQL.
- If no spare exists, the organiser MUST record an explicit risk acceptance in Appendix B (event pauses while the single PC is repaired/reimaged from the saved Compose + volume backup, §15). There is no automatic failover in this version.

### 9.4 Freeze rule

After Phase 1 passes, the organiser MUST freeze: Windows build, WSL version, Docker Desktop version, Piston image digest, installed language package versions/selectors (§10, Appendix A), `.wslconfig` values, and tunnel/proxy config. **No upgrades after testing** until post-event.

---

## 10. Piston configuration and language freeze

### 10.1 Server ceilings (set explicitly; do not rely on defaults)

Starting ceilings below MUST be set in the runner's Piston environment and recorded (with final tuned values) in Appendix A. Per-request values (§10.2) can only go **down** from these ceilings.

| Setting (env) | Upstream default | Final Plan starting ceiling | Notes |
|---|---|---|---|
| `PISTON_RUN_TIMEOUT` / `PISTON_RUN_CPU_TIME` | 3000 ms | **5000 ms** | Ceiling only; per-problem limits are lower |
| `PISTON_COMPILE_TIMEOUT` / `PISTON_COMPILE_CPU_TIME` | 10000 ms | **15000 ms** | Java/C++ compile headroom on a 6–8-core PC |
| `PISTON_COMPILE_MEMORY_LIMIT` | −1 (unlimited) | **1 GB** | Must be finite |
| `PISTON_RUN_MEMORY_LIMIT` | −1 (unlimited) | **512 MB** (Java override 1 GB if Phase 1 shows need) | Use `PISTON_LIMIT_OVERRIDES` per language if needed |
| `PISTON_OUTPUT_MAX_SIZE` | 1024 | **65536** (64 KB) or ≥2× the largest expected output, whichever is larger | 1024 truncates legitimate output; cap still stops output floods |
| `PISTON_MAX_PROCESS_COUNT` | 64 | **64** (explicit) | Fork-bomb test in Phase 1 |
| `PISTON_MAX_OPEN_FILES` | 64 | **64** (explicit) | — |
| `PISTON_MAX_FILE_SIZE` | 10000000 | **10000000** (explicit) | — |
| `PISTON_MAX_CONCURRENT_JOBS` | 64 | **≥ backend N** (start 16) | Backend enforces the real cap N (§11.3); Piston ceiling must never be the binding constraint accidentally |
| `PISTON_DISABLE_NETWORKING` | true | **true** (explicit) | Submitted code has no network |

### 10.2 Per-request limits (sent by backend per problem/language)

- `run_timeout`/`run_cpu_time` = problem time limit (defaults by language set in admin; Java/C++ tested explicitly).
- `compile_timeout`/`compile_cpu_time` = language compile budget (starting point: 10000 ms; Java MAY use the 15000 ms ceiling).
- `run_memory_limit` = problem memory limit (starting points: 256 MB general, 512 MB Java unless Phase 1 proves otherwise).
- `compile_memory_limit` = 512 MB–1 GB by language (starting point: 1 GB ceiling from §10.1, per-request lower where safe).
- `language` + **exact pinned `version` selector** + single main `file` (name normalised per language, §10.3) + `stdin` = test input (or custom input for Run). Expected outputs are **never sent** to Piston.

### 10.3 Language freeze (Phase-1 deliverable, Appendix A)

Exact versions are **not assumed** from the public Piston instance (whose versions are old) — Phase 1 installs packages on the runner PC, records `GET /api/v2/runtimes` output, and freezes:

| Language | Piston package/name | Exact version selector (frozen) | Main filename sent by backend | File/class rules verified |
|---|---|---|---|---|
| C | _(record)_ | _(record)_ | e.g. `main.c` | stdin/stdout behaviour |
| C++ | _(record)_ | _(record)_ | e.g. `main.cpp` | as above |
| Python | _(record)_ | _(record)_ | e.g. `main.py` | as above |
| Java | _(record)_ | _(record)_ | _(record, e.g. `Main.java`)_ | public-class/file-name rule MUST be verified and starter templates MUST match |
| JavaScript | _(record)_ | _(record)_ | e.g. `main.js` | stdin reading pattern documented for participants |

The frozen versions MUST be published to participants before the event. Starter code per language MUST be valid under the frozen runtimes (tested by reference solutions, §4.3).

---

## 11. Judging pipeline

### 11.1 Submission/run flow

1. Backend authenticates the station from its token; checks team round is **open** (for Run and Submit), language enabled for the problem, source/input size limits (§14.4), 15-second submit cooldown, and **no active job** for the station.
2. Backend saves a source snapshot and creates a **job** (§12) with status `queued`, the client's `request_key`, and returns the job id. (Duplicate `request_key` returns the existing job.)
3. A backend **worker** claims queued jobs from PostgreSQL (`FOR UPDATE SKIP LOCKED` semantics; single worker instance for the event, horizontally safe claiming), marks them `running`.
4. The worker executes tests **sequentially within a submission**, with at most **N** Piston calls in flight **across all jobs** (§11.3). Each test = one Piston `POST /api/v2/execute` (source + stdin + per-request limits).
5. Backend compares outputs itself (§11.6) — expected outputs never leave the backend/Render.
6. Backend maps Piston stage results to verdicts (§11.5), stores each test result, computes the submission score snapshot (§7), and marks the job done. The station polls `GET /api/jobs/{id}` for progress/result.

### 11.2 Queue persistence

Jobs are recorded in PostgreSQL **before** any execution. A backend/Render restart MUST resume queued jobs and re-send/reclaim running jobs whose worker died (store `attempts`, `claimed_at`, heartbeat/lease timeout; reclaim after timeout). Jobs MUST survive a full backend restart — this is a Phase-2 pass condition.

### 11.3 Concurrency cap N

- N starts at **4**, is tuned by load test, and MUST NOT exceed the vCPU count allocated to the WSL VM. N is a backend setting (env/config), changed only between batches or with the queue empty.
- Tests within one submission run sequentially; fairness across stations comes from claiming oldest queued job first. No station may hold more than its one active job (§7.5), bounding head-of-line abuse.

### 11.4 Infrastructure failure and retry

- Piston unreachable, tunnel down, DNS/TLS failure, HTTP 5xx, or worker-side timeout calling Piston → job remains queued (or returns to queued), `attempts` increments with backoff (e.g. 2s/5s/15s/30s cap), after a defined ceiling (default 10 minutes) the job is marked `failed_infra` and the station is told “judging unavailable — your code is saved; resubmit later.” **Infrastructure failure MUST NEVER be recorded as Compile/Runtime/Wrong Answer and MUST NEVER reduce a score.**
- Drafts/autosave are independent of the runner: if Piston is down but Render is reachable, drafts still save.
- Runner restart rule: Piston/Docker MUST only be restarted between batches with the queue empty, except in a diagnosed hang (then affected jobs return to queued per §11.2).

### 11.5 Verdict mapping (intended; Phase 1 MUST confirm against pinned-image responses)

| Piston result (compile/run stage fields) | Verdict |
|---|---|
| Compile stage exit non-zero / stderr shows compilation failure | Compile Error (stop submission, §7.6) |
| Run stage timeout (wall or CPU limit hit) | Time Limit Exceeded |
| Run stage output-limit or process/file-limit kill (`OL`/`EL`-class results, if surfaced) | Resource Limit Exceeded |
| Memory-limit kill (signal + reported memory at limit) | Resource Limit Exceeded |
| Run stage non-zero exit / fatal signal (e.g. segfault-class `RE`/`SG`) not explained by limits above | Runtime Error |
| `XX`-class/internal error, or Piston unreachable | Infrastructure — keep queued/retry (§11.4), never a code verdict |
| Clean exit, output differs (per §11.6) | Wrong Answer |
| Clean exit, output matches | Accepted (for that test) |

Phase 1 MUST produce the empirical mapping table (probe programs: compile error, infinite loop, memory hog, fork bomb, output flood, segfault, normal WA/AC) and record which fields/signals/values the pinned image actually returns; §11.5 is then amended to match reality before Phase 2 is built.

### 11.6 Output comparison modes (backend-side, per test)

All modes first normalise line endings (`CRLF → LF`).

- **`exact`:** byte-for-byte equality after normalisation, ignoring only a single trailing final newline.
- **`ignore_extra_whitespace`:** token-sequence equality — split on any whitespace runs; token lists must be identical. (Trailing spaces, blank lines, and spacing differences are ignored.)
- **`float_tolerance`:** token-wise comparison (split on whitespace; token counts MUST match). If both tokens parse as floats, they match iff `|a−b| ≤ 1e-6` OR `|a−b| ≤ 1e-6 × max(|a|,|b|)` (per-test tolerance MAY override the 1e-6 default); otherwise tokens must match exactly.

---

## 12. Data model

PostgreSQL is the source of truth. Tables:

| Table | Holds |
|---|---|
| `events` | id, name, status |
| `batches` | id, event, number, label, status `(scheduled/active/closed)`, timestamps |
| `teams` | id, event, batch, team code (`TEAM-01`), name, **round status** `(scheduled/open/paused/closed)`, `round_opened_at`, `round_closed_at` |
| `stations` | id, team, number, problem (fixed), hashed station code, **session epoch** (token revocation, §3.3), last-seen |
| `problems` | id, title, statement, type `(programming/debugging)`, points, enabled languages, time limit, memory limit |
| `starter_code` | problem, language, source |
| `test_cases` | problem, input, expected output, public flag, comparison mode (+ optional float tolerance) |
| `drafts` | station, language, source, revision, updated time |
| `jobs` | id, station, kind `(run/submit)`, submission FK (nullable for runs), status `(queued/running/done/failed_infra)`, request key (unique per station), attempts, claimed/heartbeat times, created/finished times, custom input (runs), error detail (infra only) |
| `submissions` | id, station, language, source snapshot, overall verdict, hidden passed, hidden total, public passed/total, score, points snapshot, created/finished times |
| `test_results` | submission, test case, verdict `(…/skipped)`, time ms, memory bytes |

Notes:

- Draft `revision` implements the stale-save conflict (§5.5): a `PUT` MUST present the revision it based edits on; mismatch → HTTP 409 with the conflict surfaced to the UI.
- Submission score fields are **snapshots** at judging time (points/hidden denominators), so later organiser edits to problems/tests do not rewrite history. Editing tests of a problem with existing submissions SHOULD warn in the admin UI.
- `batches` + `jobs` are the only structural additions over Plan-2; they exist to make batch operations (§3) and queue persistence (§11.2) well-defined.

---

## 13. Backend endpoints

Station identity is always derived from the token, never the URL.

| Endpoint | Purpose |
|---|---|
| `POST /api/session` | Station sign-in with station code → token |
| `GET /api/station` | Problem, public tests, starter code, enabled languages, drafts, round state |
| `PUT /api/drafts/{language}` | Save draft with revision check |
| `POST /api/run` | Create a Run job on custom input |
| `POST /api/submit` | Create a Submit job (judged, scored) |
| `GET /api/jobs/{id}` | Poll a run/submission job (ownership enforced) |
| `GET /api/submissions` | This station's submission history |
| `GET /api/healthz` | Minimal liveness (no sensitive detail) |
| `/api/admin/...` | Organiser: events/batches/teams/stations/codes, problems/starter/tests, round & batch controls, changeover actions, live queues/scores, runner health, CSV export |

Admin round/batch actions are idempotent-safe (repeating “open” on an open round is a no-op success) and MUST enforce the §3.4 state machine server-side.

---

## 14. Security requirements

### 14.1 General

- Admin dashboard is password-protected; login is rate-limited. The organiser password and all signing secrets live only in Render env vars (production) / local `.env` (dev), never in the repo.
- Station codes are stored only as slow hashes (per-station salt, constant-time verify); codes are high-entropy, shown once at issue/reset. Station login is rate-limited per station and globally.
- Hidden test inputs/outputs, expected outputs, and runner secrets MUST NEVER be sent to browsers. Public tests are the only tests ever serialised to stations.
- CORS: only the Vercel production origin (and localhost in dev). Auth is by bearer tokens, not cookies.

### 14.2 Runner exposure (critical)

⚠️ Piston runs privileged and its API has **no built-in authentication** — including package-management endpoints that can install/remove runtimes. The tunnel address therefore MUST NOT be treated as a secret or a security boundary by itself.

- The runner is reachable **only** as: Render backend → (Cloudflare Access service token) → Cloudflare Tunnel (fixed hostname) → **auth proxy on the runner PC** → Piston on the Docker-internal network.
- The auth proxy MUST: require the shared runner secret (constant-time compare) on every request; allowlist only `POST /api/v2/execute` and `GET /api/v2/runtimes`; reject all package endpoints and everything else; never be reachable from the venue LAN.
- Piston port 2000 MUST NOT be published on the Windows host or reachable from the venue network/internet in the event configuration (§9.3).
- Submitted code networking stays disabled (§10.1); package installation/removal from outside the PC is blocked by the proxy allowlist.
- Phase-1/6 pass tests MUST include: unauthenticated tunnel call refused; wrong-secret call refused; direct LAN probe of port 2000 fails; package endpoint via tunnel refused.

### 14.3 Runner platform

- Dedicated wipeable PC, nothing else of value on it; pinned image digest; wipe after the event.
- Windows firewall: no inbound runner ports; outbound only as needed (tunnel, updates during setup).
- `cloudflared` runs as a Windows service (or container) with its token/credentials in an ACL-restricted config on that PC only.

### 14.4 Input limits (starting values, enforced server-side)

- Source code ≤ 100 KB; custom stdin ≤ 100 KB; test inputs authored by organisers ≤ 100 KB each (admin validation warning above this). Larger MAY be supported only if Phase-1/7 tests cover the memory/time impact.

---

## 15. Reliability, backup, and observability

- **Idempotency:** unique `(station, request_key)` on jobs (§7.5).
- **Queue survival:** jobs in PostgreSQL resume after backend restart (§11.2).
- **Runner down:** drafts still save; submissions show queued/retrying, never failed code (§11.4).
- **Backups:** PostgreSQL logical backup before the event and **every 10 minutes during it**, stored off the Render database (private object storage), encrypted at rest, retained at least event duration + 30 days. A backup MUST be restore-tested in Phase 7. (Render-native PITR/snapshots MAY supplement, not replace, the tested logical restore.)
- **Persistent queue across batch restarts of Piston:** language packages on a Docker named volume (§9.3); Piston `--restart unless-stopped` semantics via Compose `restart:` policy; Docker log rotation caps set (`max-size`/`max-file`) so a 12-hour day cannot fill the disk.
- **Venue connectivity:** primary broadband + second-provider hotspot; if both fail, organisers pause rounds (§3.4) — local browser drafts preserve work, server sync resumes on reconnect. Runner↔Render depends on the runner PC's internet once (tunnel), stations depend on venue internet to Render/Vercel.
- **Observable signals for organisers:** per-station last-seen, queue depth + oldest job age, runner `/runtimes` health + latency (backend-checked every ~30s, shown in admin), job infra-failure counts. Disk-full and overheating risks are mitigated by log caps, temp-file discipline, UPS, and the between-batch restart rule (§11.4); a pre-batch checklist (free disk, Docker health, tunnel health) MUST be run by the operator and is part of the changeover (§3.3).

---

## 16. Non-functional targets

| Target | Value |
|---|---|
| Simultaneous stations | 6 (locked batch size); system SHOULD remain correct if 12 are simulated in rehearsal |
| Submit completion (load) | 6 simultaneous Java submissions × 20 tests finish within **60 s** on the event PC (Phase 7); 12 simultaneous tried for headroom, result recorded |
| Soak | 12-hour synthetic load: no lost jobs, no steady growth in queue wait, VM memory, or disk |
| Autosave | 2 s after typing stops; “Saved” only after server acknowledgement |
| Draft durability | Kill network mid-typing → reconnect → nothing lost (Phase 4) |
| Station isolation | Station 1 token cannot read/write Station 2 data; closed-team Run/Submit rejected (Phase 3 tests) |
| Hidden-test secrecy | Hidden inputs/outputs absent from all station-facing responses (tested in Phase 6) |

---

## 17. Build phases and acceptance gates

Build **one phase at a time**; commit only when the phase passes. Paste with every phase: *“Build only the phase below, following the final Plan. Keep the code simple. Include tests for the pass condition and the exact commands to run them. Do not add features or services the Plan does not list. Ask before changing the data model.”*

| Phase | Build | Passes when |
|---|---|---|
| **1. Runner (Windows + Piston)** | Docker Desktop/WSL 2 setup on the actual event PC, `.wslconfig` caps, pinned Piston Compose (internal-only networking, auth proxy, Cloudflare Tunnel), limits per §10.1, language-package installs, probe/test scripts (PowerShell + API calls) | All five languages print correct output on the **actual PC**; infinite loop, memory hog, fork bomb, and output flood are stopped at the configured limits; submitted code has **no network**; unauthenticated/wrong-secret tunnel calls and package endpoints are refused; port 2000 unreachable from the venue LAN; empirical verdict-mapping table recorded (§11.5); language freeze recorded (Appendix A); **full PC power-cycle → auto-login → runner healthy** rehearsal passes |
| **2. Judge** | FastAPI worker + DB job queue, global cap N, Piston runner interface (one adapter), 3 comparison modes, verdict mapping, scoring (§7) | Known right/wrong solutions get right verdicts incl. CE short-circuit and partial credit; queued jobs survive a backend restart; infra failure leaves jobs queued, never failed-code |
| **3. Data and station API** | §12 schema, station sign-in/tokens + revocation, drafts with revision conflicts, run/submit/history, per-team rounds | Station 1 cannot reach Station 2; stale save rejected with conflict; closed/paused team cannot Run/Submit; duplicate request keys do not duplicate jobs |
| **4. Station screen** | React/Monaco screen: autosave states, local recovery copy, conflict UI, Run/Submit/polling, round-state and sign-out handling (§5) | Unplug network → type → reconnect: nothing lost; second-tab stale save shows conflict; changeover sign-out clears local drafts |
| **5. Admin** | Dashboard: events, batches, teams, stations/codes, problems/starter/tests, per-team + batch round controls, changeover gating, live queue/runner/scores, CSV export | A full event (multiple batches) can be set up and changed over without touching the database |
| **6. Deploy** | Vercel + Render (paid) + Render PostgreSQL, domain/DNS, tunnel + Access, secrets, CORS, backups job, Windows freeze (§9.5) | Hidden tests never appear in browser responses; runner unreachable without authentication from any network; backups running every 10 min |
| **7. Rehearsal** | Load + 12-hour soak scripts on the actual runner PC, full dry-run with organisers, restore drill, failover drill | 6 simultaneous Java × 20 tests < 60 s (12 tried, recorded); 12-h soak loses no job and shows no steady growth in waits/memory/disk; backup restores; internet-loss and runner-restart drills behave per §15; a full batch changeover works end-to-end |

If time is short: the dashboard MAY be cut to CSV/JSON problem import + API-only admin operations, and launch languages MAY be reduced to C, C++, Python, Java — but **no launch reduction applies to §§5 (station safety), 11–16, or Phase 1**; a smaller admin must not weaken isolation, secrecy, queue survival, or runner authentication.

> **Building without Judge0/Piston first (note):** Phases 2–5 can be developed against a fake runner adapter behind the §11 interface while the runner PC is being prepared; UI, drafts, scoring, and secrecy tests do not need real execution. This does not defer Phase 1's gate: the event MUST NOT be declared ready until Phase 1 and Phase 7 pass on the actual PC.

---

## 18. Risks and responses

| Risk | Response |
|---|---|
| Privileged-container sandbox escape takes over runner PC | Dedicated wipeable PC with nothing else of value; auth proxy + tunnel-only exposure (§14.2); pinned image; wipe after event |
| Piston/Isolate misbehaves under Docker Desktop/WSL 2 on the actual PC | Phase 1 is first and on the real hardware; documented fallback = same Compose on a native Linux PC (§9.1); backend depends only on the runner interface |
| Runner PC fails mid-event | Identically configured spare (§9.4) or recorded risk acceptance + reimage from saved Compose/volume backup; queue resumes from PostgreSQL |
| Slow judging under load | Fewer tests (≤20), tune N and per-language limits from Phase-7 data, lower per-request limits, more-PC headroom only if measured necessary |
| Venue internet fails | Second-provider hotspot; organiser pauses rounds; local drafts preserve work; jobs stay queued |
| Questions leak between batches | Own equal-difficulty set per batch, reuse warnings, waiting teams kept apart, changeover clears local state (§3) |
| Uneven question sets | All sets + reference solutions executed on the runner PC pre-event (§4.3) |
| 12-hour degradation (logs, temp files, memory creep, heat) | Log caps, disk checks per changeover, between-batch restarts only with empty queue, UPS/cooling, 12-h soak gate (Phase 7) |
| Cloud dependency (Render/Vercel/tunnel) | Paid always-on plans, closest region, health visibility in admin, backup/restore drills; accepted trade-off of D5 |
| AI-generated code the team cannot debug | One phase at a time, tests + commits per phase (§17), freeze rule (§9.5) |

---

## 19. Organiser confirmations and default resolutions

Locked defaults above already resolve most Plan-2 open items. The following remain **organiser-confirm** (change the Plan text if a different choice is made before build freeze):

- [ ] Scoring/tie-break in §7 (proposed: as written — proportional hidden-only score, best counts, elapsed-from-own-start tie-break)
- [ ] Judging stops at first TLE? **Default: No** (partial fairness, §7.6)
- [ ] Participants may see their station's past submissions? **Default: Yes** (§5.8)
- [ ] Debugging problems may switch language? **Default: No**, unless starter code exists for each enabled language (§4.1)
- [ ] Rotation frequency/direction (announced physically; not software)

**Event-day appendix to complete before setup (Appendix B):** event date, total teams/batch count, round length, changeover minutes, 12-hour arithmetic check, domain name, Render region/plan, runner PC model (CPU/RAM/SSD/Windows build), spare-PC yes/no + risk acceptance if no, venue connectivity plan.

### Appendix A — Phase-1 freeze record (fill during Phase 1, then frozen per §9.5)

- Runner PC: model / CPU / RAM / SSD / Windows build / WSL version / Docker Desktop version
- `.wslconfig`: processors / memory
- Piston image: digest / tag; Compose file location + hash
- `GET /api/v2/runtimes` output saved at: …
- Per language (§10.3 table): package, exact version selector, compiler/runtime version string, main filename, file/class rules, reference-solution pass evidence location
- Final Piston env ceilings (vs §10.1 starting values) and per-language limit overrides
- Empirical verdict-mapping probe results (§11.5)
- Measured disk usage: images / packages volume / logs after install
- Power-cycle rehearsal: date + result

### Appendix B — Event operations record (fill before setup)

- Event date / venue network plan (primary + hotspot provider)
- Teams total / batches / round minutes / changeover minutes / total-hours check
- Domain + Cloudflare tunnel hostname (secret values NOT recorded here)
- Render region + plan tier; backup storage location + retention
- Spare runner PC: yes/no; if no, signed risk acceptance
- Participant publication: frozen language versions (§10.3) published on (date/channel)

### References

- Piston (upstream): <https://github.com/engineer-man/piston> — README, `docs/configuration.md`, `docs/api-v2.md` (defaults and API fields MUST be re-verified against the pinned image in Phase 1).
- Docker Desktop on Windows (WSL 2 / Hyper-V / Docker VMM backends): <https://docs.docker.com/desktop/setup/install/windows-install/> and <https://docs.docker.com/desktop/features/vmm/>.
