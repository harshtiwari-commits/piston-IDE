import { useEffect, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import {
  ApiError,
  api,
  detailObject,
  isDemoMode,
  type Job,
  type StationPayload,
  type Submission,
} from "./lib/api";
import { languageMeta } from "./lib/languages";
import {
  clearAllLocalDrafts,
  clearToken,
  loadLocalDraft,
  loadStationId,
  loadToken,
  saveLocalDraft,
  saveToken,
} from "./lib/storage";
import { ProblemPane } from "./components/ProblemPane";

/* ------------------------------------------------------------------ */
/* Types & helpers                                                     */
/* ------------------------------------------------------------------ */

type SaveState = "idle" | "saving" | "saved" | "failed" | "offline" | "conflict";

interface DraftState {
  source: string;
  revision: number; // last server revision this tab is based on
  dirty: boolean; // local text differs from what the server has
  saveState: SaveState;
}

interface Conflict {
  serverSource: string;
  serverRevision: number;
}

interface ActiveJob {
  id: string;
  kind: "run" | "submit";
}

const AUTOSAVE_DELAY_MS = 2000; // PRD §5.3: autosave 2s after typing stops
const POLL_INTERVAL_MS = 1800;
const SUBMIT_COOLDOWN_SECONDS = 15; // PRD §7.5

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function newRequestKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function truncate(text: string, max = 10000): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max)}\n… (truncated for display, ${text.length} chars total)`;
}

function fmtTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function fmtScore(n: number): string {
  return Number.isFinite(n) ? n.toFixed(2) : "0.00";
}

/* ------------------------------------------------------------------ */
/* App                                                                 */
/* ------------------------------------------------------------------ */

export default function App() {
  const [notice, setNotice] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [restoring, setRestoring] = useState<boolean>(() => loadToken() !== null);

  const [payload, setPayload] = useState<StationPayload | null>(null);
  const [records, setRecords] = useState<Record<string, DraftState>>({});
  const [conflicts, setConflicts] = useState<Record<string, Conflict>>({});
  const [activeLang, setActiveLang] = useState<string>("");

  const [activeJob, setActiveJob] = useState<ActiveJob | null>(null);
  const [lastRun, setLastRun] = useState<Job | null>(null);
  const [lastSubmit, setLastSubmit] = useState<Job | null>(null);
  const [history, setHistory] = useState<Submission[]>([]);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [runInput, setRunInput] = useState("");
  const [cooldownUntil, setCooldownUntil] = useState<number>(0);
  const [nowTick, setNowTick] = useState<number>(Date.now());
  const [pendingRetry, setPendingRetry] = useState<{
    kind: "run" | "submit";
    requestKey: string;
  } | null>(null);

  const recordsRef = useRef(records);
  recordsRef.current = records;
  const payloadRef = useRef(payload);
  payloadRef.current = payload;
  const runKeyRef = useRef<string | null>(null);
  const submitKeyRef = useRef<string | null>(null);
  const retryTimerRef = useRef<number | null>(null);
  const restoreAttemptedRef = useRef(false);

  const roundStatus = payload?.round_status ?? "scheduled";
  const roundOpen = roundStatus === "open";
  const readOnly = roundStatus === "closed";
  const cooldownRemaining = Math.max(
    0,
    Math.ceil((cooldownUntil - nowTick) / 1000),
  );

  /* ---------------- records helpers ---------------- */

  function updateRecord(lang: string, patch: Partial<DraftState>): void {
    setRecords((prev) => {
      const cur: DraftState = prev[lang] ?? {
        source: "",
        revision: 0,
        dirty: false,
        saveState: "idle",
      };
      return { ...prev, [lang]: { ...cur, ...patch } };
    });
  }

  function initFromPayload(p: StationPayload): void {
    const stationId = p.station_id;
    const built: Record<string, DraftState> = {};
    for (const lang of p.problem.languages) {
      const server = p.drafts[lang];
      const local = loadLocalDraft(stationId, lang);
      const meta = languageMeta(lang);
      // Recovery precedence: a newer local copy (typed during an outage)
      // wins over the server draft and is marked dirty so it autosaves.
      const localNewer =
        local !== null &&
        (!server ||
          (server.updated_at !== null &&
            new Date(local.savedAt).getTime() > new Date(server.updated_at).getTime()) ||
          (server.updated_at === null && local.source !== server.source));
      if (localNewer) {
        built[lang] = {
          source: local.source,
          revision: server?.revision ?? 0,
          dirty: true,
          saveState: "idle",
        };
      } else if (server) {
        built[lang] = {
          source: server.source,
          revision: server.revision,
          dirty: false,
          saveState: "saved",
        };
      } else {
        built[lang] = {
          source: p.starter_code[lang] ?? meta.fallbackStarter,
          revision: 0,
          dirty: false,
          saveState: "idle",
        };
      }
    }
    setRecords(built);
    setConflicts({});
    setActiveLang(p.problem.languages[0] ?? "");
  }

  /* ---------------- session handling ---------------- */

  /**
   * Changeover / revocation: token rejected (epoch bumped) or manual
   * sign-out. Clears token AND every local draft copy (PRD §3.3, §5.10),
   * then shows the signed-out (sign-in) screen.
   */
  function handleSignedOut(message?: string): void {
    clearAllLocalDrafts();
    clearToken();
    if (retryTimerRef.current !== null) {
      window.clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    setPayload(null);
    setRecords({});
    setConflicts({});
    setActiveJob(null);
    setLastRun(null);
    setLastSubmit(null);
    setHistory([]);
    setPendingRetry(null);
    setRestoring(false);
    setNotice(
      message ??
        "Your session has ended (the station was signed out at changeover). Local drafts have been cleared — sign in with the new station code.",
    );
  }

  function handlePossible401(err: unknown): boolean {
    if (err instanceof ApiError && err.status === 401) {
      handleSignedOut();
      return true;
    }
    return false;
  }

  async function loadStation(): Promise<void> {
    const p = await api.getStation();
    setPayload(p);
    setRestoring(false);
    setNotice(null);
    initFromPayload(p);
    void refreshHistory(true);
  }

  async function refreshHistory(silent = false): Promise<void> {
    try {
      const subs = await api.submissions();
      setHistory(subs);
    } catch (err) {
      if (handlePossible401(err)) return;
      if (!silent) {
        setFeedback(
          err instanceof Error ? `Could not load history: ${err.message}` : "Could not load history",
        );
      }
    }
  }

  async function handleLogin(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    const trimmed = code.trim();
    if (!trimmed || loginBusy) return;
    setLoginBusy(true);
    setLoginError(null);
    setNotice(null);
    try {
      const resp = await api.login(trimmed);
      saveToken(resp.token, resp.station_id, resp.station_label);
      await loadStation();
      setCode("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setLoginError("Invalid station code — check the code issued for this station and try again.");
      } else if (err instanceof ApiError && err.status === 429) {
        setLoginError("Too many sign-in attempts — wait a moment and try again.");
      } else {
        setLoginError(err instanceof Error ? err.message : "Sign-in failed");
      }
    } finally {
      setLoginBusy(false);
    }
  }

  // Restore an existing session on first load.
  useEffect(() => {
    if (restoreAttemptedRef.current) return;
    restoreAttemptedRef.current = true;
    if (!loadToken()) {
      setRestoring(false);
      return;
    }
    loadStation().catch((err) => {
      setRestoring(false);
      if (!handlePossible401(err)) {
        setNotice(
          "Could not reconnect to the server. Your station code sign-in is still saved — reload the page when the network is back.",
        );
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ---------------- autosave (PRD §5.3–§5.5) ---------------- */

  function scheduleRetry(lang: string): void {
    if (retryTimerRef.current !== null) return;
    retryTimerRef.current = window.setTimeout(() => {
      retryTimerRef.current = null;
      const rec = recordsRef.current[lang];
      if (rec && rec.dirty && rec.saveState !== "conflict") {
        void saveDraft(lang);
      }
    }, 5000);
  }

  async function saveDraft(
    lang: string,
    opts?: { forceRevision?: number },
  ): Promise<boolean> {
    const rec = recordsRef.current[lang];
    if (!rec || !rec.dirty) return true;
    if (roundStatus === "closed" && payloadRef.current?.round_status === "closed") {
      return false;
    }
    const snapshot = rec.source;
    const revisionToUse = opts?.forceRevision ?? rec.revision;
    updateRecord(lang, { saveState: "saving" });
    try {
      const resp = await api.putDraft(lang, snapshot, revisionToUse);
      const latest = recordsRef.current[lang];
      const stillDirty = latest ? latest.source !== snapshot : false;
      updateRecord(lang, {
        revision: resp.revision,
        dirty: stillDirty,
        saveState: stillDirty ? "idle" : "saved",
      });
      if (opts?.forceRevision !== undefined) {
        setConflicts((prev) => {
          const next = { ...prev };
          delete next[lang];
          return next;
        });
      }
      return !stillDirty;
    } catch (err) {
      if (handlePossible401(err)) return false;
      if (err instanceof ApiError && err.status === 409) {
        const detail = detailObject(err);
        const serverSource =
          detail && typeof detail.server_source === "string" ? detail.server_source : "";
        const serverRevision =
          detail && typeof detail.server_revision === "number" ? detail.server_revision : 0;
        setConflicts((prev) => ({
          ...prev,
          [lang]: { serverSource, serverRevision },
        }));
        updateRecord(lang, { saveState: "conflict", dirty: true });
        return false;
      }
      updateRecord(lang, {
        saveState: err instanceof ApiError && err.status === 0 ? "offline" : "failed",
      });
      scheduleRetry(lang);
      return false;
    }
  }

  /** Save until clean (used before Submit). False if blocked/failed. */
  async function flushDraft(lang: string): Promise<boolean> {
    for (let attempt = 0; attempt < 3; attempt++) {
      const rec = recordsRef.current[lang];
      if (!rec || !rec.dirty) return true;
      if (conflicts[lang]) return false;
      const ok = await saveDraft(lang);
      if (!ok) return false;
    }
    const rec = recordsRef.current[lang];
    return !rec || !rec.dirty;
  }

  // Debounced autosave: 2 seconds after typing stops (active language).
  const activeRec = activeLang ? records[activeLang] : undefined;
  useEffect(() => {
    if (!activeRec?.dirty || activeRec.saveState === "conflict") return;
    if (roundStatus === "closed") return;
    const t = window.setTimeout(() => {
      void saveDraft(activeLang);
    }, AUTOSAVE_DELAY_MS);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRec?.source, activeRec?.dirty, activeRec?.saveState, activeLang, roundStatus]);

  // Reconnect: flush pending drafts and refresh history.
  useEffect(() => {
    const onOnline = () => {
      const lang = activeLang;
      if (lang) void flushDraft(lang);
      void refreshHistory(true);
    };
    window.addEventListener("online", onOnline);
    return () => window.removeEventListener("online", onOnline);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLang]);

  function onEditorChange(value: string | undefined): void {
    const lang = activeLang;
    if (!lang || !payload) return;
    const source = value ?? "";
    const prevState = recordsRef.current[lang]?.saveState;
    saveLocalDraft(payload.station_id, lang, source);
    updateRecord(lang, {
      source,
      dirty: true,
      saveState: prevState === "conflict" ? "conflict" : "idle",
    });
  }

  async function switchLanguage(next: string): Promise<void> {
    if (!next || next === activeLang) return;
    const rec = recordsRef.current[activeLang];
    if (rec?.dirty && !conflicts[activeLang]) {
      void saveDraft(activeLang); // save now; switching does not wait on the network
    }
    setActiveLang(next);
    setFeedback(null);
  }

  /* ---------------- conflict actions (PRD §5.5) ---------------- */

  function reloadServerVersion(lang: string): void {
    const c = conflicts[lang];
    const stationId = payloadRef.current?.station_id ?? loadStationId() ?? "";
    if (!c || !stationId) return;
    updateRecord(lang, {
      source: c.serverSource,
      revision: c.serverRevision,
      dirty: false,
      saveState: "saved",
    });
    saveLocalDraft(stationId, lang, c.serverSource);
    setConflicts((prev) => {
      const next = { ...prev };
      delete next[lang];
      return next;
    });
  }

  async function overwriteWithMine(lang: string): Promise<void> {
    const c = conflicts[lang];
    if (!c) return;
    const ok = await saveDraft(lang, { forceRevision: c.serverRevision });
    if (ok) setFeedback(null);
  }

  /* ---------------- round-state polling (PRD §5.10) ---------------- */

  useEffect(() => {
    if (!payload) return;
    const t = window.setInterval(() => {
      api
        .getStation()
        .then((p) => setPayload(p))
        .catch((err) => {
          handlePossible401(err); // network blips are ignored here
        });
    }, 15000);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payload === null]);

  // Cooldown countdown ticker.
  useEffect(() => {
    if (cooldownUntil <= Date.now()) return;
    const t = window.setInterval(() => setNowTick(Date.now()), 500);
    return () => window.clearInterval(t);
  }, [cooldownUntil]);

  /* ---------------- jobs: run / submit / polling ---------------- */

  async function pollJob(initial: Job): Promise<Job> {
    let job = initial;
    while (job.status !== "done" && job.status !== "failed_infra") {
      await sleep(POLL_INTERVAL_MS);
      job = await api.getJob(job.id);
    }
    return job;
  }

  function applyCreateError(err: unknown, kind: "run" | "submit"): void {
    if (handlePossible401(err)) return;
    if (err instanceof ApiError && err.status === 0) {
      // Unknown whether the server created the job: retry reuses the key.
      setPendingRetry({
        kind,
        requestKey: kind === "run" ? (runKeyRef.current ?? "") : (submitKeyRef.current ?? ""),
      });
      setFeedback(
        "Network unavailable — your code is saved on this station. Reconnect and press Retry (the same submission slot is reused, so nothing is duplicated).",
      );
      return;
    }
    if (err instanceof ApiError && err.status === 429 && kind === "submit") {
      const detail = detailObject(err);
      const retryAfter =
        detail && typeof detail.retry_after_seconds === "number"
          ? detail.retry_after_seconds
          : SUBMIT_COOLDOWN_SECONDS;
      setCooldownUntil(Date.now() + retryAfter * 1000);
      setFeedback(
        `Submission cooldown — please wait ${retryAfter}s between submissions.`,
      );
      return;
    }
    if (err instanceof ApiError && err.status === 403) {
      setFeedback(err.message);
      void api
        .getStation()
        .then((p) => setPayload(p))
        .catch(() => undefined);
      return;
    }
    setFeedback(err instanceof Error ? err.message : "Request failed");
  }

  async function handleRun(retry = false): Promise<void> {
    if (!payload || activeJob || !roundOpen) return;
    const lang = activeLang;
    const rec = recordsRef.current[lang];
    if (!rec) return;
    setFeedback(null);
    if (!retry || !runKeyRef.current) runKeyRef.current = newRequestKey();
    setActiveJob({ id: "", kind: "run" });
    try {
      const created = await api.run({
        language: lang,
        source: rec.source,
        stdin: runInput,
        requestKey: runKeyRef.current,
      });
      runKeyRef.current = null;
      setPendingRetry(null);
      setActiveJob({ id: created.id, kind: "run" });
      const finished = await pollJob(created);
      setLastRun(finished);
      if (finished.status === "failed_infra") {
        setFeedback(finished.error ?? "Judging infrastructure unavailable — please try again shortly.");
      }
    } catch (err) {
      applyCreateError(err, "run");
    } finally {
      setActiveJob(null);
    }
  }

  async function handleSubmit(retry = false): Promise<void> {
    if (!payload || activeJob || !roundOpen || cooldownRemaining > 0) return;
    const lang = activeLang;
    const rec = recordsRef.current[lang];
    if (!rec) return;
    setFeedback(null);

    // Submit saves first (PRD §5.7).
    if (!retry) {
      const saved = await flushDraft(lang);
      if (!saved) {
        if (conflicts[lang] || recordsRef.current[lang]?.saveState === "conflict") {
          setFeedback("Resolve the draft conflict above before submitting — your text is kept, nothing was overwritten.");
        } else {
          setFeedback("Could not save your draft yet — your code is kept on this station. Reconnect and submit again.");
        }
        return;
      }
    }

    if (!retry || !submitKeyRef.current) submitKeyRef.current = newRequestKey();
    setActiveJob({ id: "", kind: "submit" });
    try {
      const created = await api.submit({
        language: lang,
        source: rec.source,
        requestKey: submitKeyRef.current,
      });
      submitKeyRef.current = null;
      setPendingRetry(null);
      setCooldownUntil(Date.now() + SUBMIT_COOLDOWN_SECONDS * 1000);
      setActiveJob({ id: created.id, kind: "submit" });
      const finished = await pollJob(created);
      setLastSubmit(finished);
      if (finished.status === "failed_infra") {
        setFeedback(
          finished.error ??
            "Judging is temporarily unavailable — your submission is saved and was NOT scored. Please resubmit shortly.",
        );
      }
      void refreshHistory(true);
    } catch (err) {
      applyCreateError(err, "submit");
    } finally {
      setActiveJob(null);
    }
  }

  /* ---------------- render helpers ---------------- */

  const saveLabel = ((): string => {
    if (!activeRec) return "";
    if (activeRec.saveState === "saving") return "Saving…";
    if (activeRec.saveState === "conflict") return "⚠ Save conflict";
    if (activeRec.saveState === "offline") return "Offline — saved locally, retrying";
    if (activeRec.saveState === "failed") return "Save failed — retrying";
    if (activeRec.dirty) return "Unsaved changes";
    return activeRec.revision > 0 ? "Saved ✓" : "";
  })();
  const saveClass = `save-state save-state-${activeRec?.saveState ?? "idle"}`;

  const meta = languageMeta(activeLang);

  if (!payload) {
    return (
      <div className="signin-screen">
        <div className="signin-card">
          <h1>Coding Relay</h1>
          <p>
            Station sign-in {isDemoMode && <span className="demo-tag">DEMO MODE</span>}
          </p>
          {notice && <div className="notice notice-warn">{notice}</div>}
          {restoring ? (
            <p className="muted">Reconnecting…</p>
          ) : (
            <form onSubmit={handleLogin}>
              <label htmlFor="station-code">Station code</label>
              <input
                id="station-code"
                type="password"
                autoComplete="off"
                placeholder={isDemoMode ? "any code (demo)" : "Issued by your organiser"}
                value={code}
                onChange={(e) => setCode(e.target.value)}
              />
              {loginError && <div className="notice notice-error">{loginError}</div>}
              <button type="submit" className="btn-primary" disabled={loginBusy || !code.trim()}>
                {loginBusy ? "Signing in…" : "Sign in"}
              </button>
            </form>
          )}
          <p className="muted small" style={{ marginTop: 14 }}>
            Each station signs in with its own code. Your code stays on this
            station screen — never share it with other teams.
          </p>
        </div>
      </div>
    );
  }

  const conflict = conflicts[activeLang];
  const jobActive = activeJob !== null;
  const submitVerdict = lastSubmit?.submission ?? null;
  const runResult = lastRun?.result ?? null;
  const runCompileError =
    runResult?.compile && runResult.compile.code !== null && runResult.compile.code !== 0
      ? runResult.compile
      : null;

  return (
    <div className="app-shell">
      <header className="topbar">
        <span className="station-id">{payload.station_label}</span>
        <span className="muted">{payload.team.name || payload.team.team_code}</span>
        <span className={`pill pill-${roundStatus}`}>
          {roundStatus === "open"
            ? "Round open"
            : roundStatus === "paused"
              ? "Round paused"
              : roundStatus === "closed"
                ? "Round closed"
                : "Round not started"}
        </span>
        <span className="spacer" />
        <span className={saveClass}>{saveLabel}</span>
        <button
          className="btn-ghost"
          onClick={() => handleSignedOut("You signed out of this station. Local drafts on this PC were cleared.")}
        >
          Sign out
        </button>
      </header>

      {roundStatus !== "open" && (
        <div className={`round-banner round-banner-${roundStatus}`}>
          {roundStatus === "scheduled" &&
            "Your round has not started yet — you can read the problem and draft code. Run and Submit unlock when the organiser opens the round."}
          {roundStatus === "paused" &&
            "Round paused by the organiser — keep coding, your work autosaves. Run and Submit are disabled until the round resumes."}
          {roundStatus === "closed" &&
            "Round closed — this station is now read-only pending sign-out. Make sure your last submission is in."}
        </div>
      )}

      <div className="workspace">
        <aside className="problem-scroll">
          <ProblemPane payload={payload} />
        </aside>

        <main className="center-col">
          <div className="lang-tabs">
            {payload.problem.languages.map((lang) => (
              <button
                key={lang}
                className={`lang-tab${lang === activeLang ? " lang-tab-active" : ""}`}
                onClick={() => void switchLanguage(lang)}
              >
                {languageMeta(lang).label}
                {records[lang]?.dirty && <span className="dirty-dot">●</span>}
              </button>
            ))}
          </div>

          {conflict && (
            <div className="conflict-banner" role="alert">
              <h4>⚠ Draft conflict — another tab saved over this draft</h4>
              <p>
                The server copy (revision {conflict.serverRevision}) was saved from
                elsewhere. <strong>Your text on screen is untouched</strong> and kept
                locally. Reload the server version to discard your copy, or overwrite
                the server with the text currently on screen.
              </p>
              <pre>{truncate(conflict.serverSource, 1200) || "(empty server draft)"}</pre>
              <div className="conflict-actions">
                <button onClick={() => reloadServerVersion(activeLang)}>Reload server version</button>
                <button className="btn-danger" onClick={() => void overwriteWithMine(activeLang)}>
                  Overwrite with my copy
                </button>
              </div>
            </div>
          )}

          <div className="editor-wrap">
            <Editor
              path={`${payload.station_id}-${activeLang}.${meta.extension}`}
              language={meta.monacoId}
              theme="vs-dark"
              value={activeRec?.source ?? meta.fallbackStarter}
              onChange={onEditorChange}
              options={{
                readOnly,
                minimap: { enabled: false },
                fontSize: 14,
                automaticLayout: true,
                scrollBeyondLastLine: false,
                padding: { top: 12 },
                tabSize: 4,
                insertSpaces: true,
              }}
            />
          </div>

          <details className="editor-foot">
            <summary>
              {meta.inputHintTitle}
              {activeLang === "java" && " — use public class Main in Main.java"}
              {activeLang === "javascript" && " (participant pattern)"}
            </summary>
            <div className="hint-body">
              <pre className="io-block">{meta.inputHintCode}</pre>
            </div>
          </details>
        </main>

        <aside className="right-col">
          {feedback && (
            <div className="error-box" role="alert">
              {feedback}
            </div>
          )}

          <section className="panel">
            <h3>Run (no score)</h3>
            <label className="small muted" htmlFor="run-input">
              Custom input (stdin)
            </label>
            <textarea
              id="run-input"
              rows={4}
              value={runInput}
              onChange={(e) => setRunInput(e.target.value)}
              placeholder="e.g. 1 2 3 4"
            />
            <div className="panel-actions">
              <button
                className="btn-primary"
                disabled={!roundOpen || jobActive}
                onClick={() => void handleRun(false)}
                title={!roundOpen ? "Run is disabled until the round is open" : undefined}
              >
                ▶ Run
              </button>
              {pendingRetry?.kind === "run" && (
                <button onClick={() => void handleRun(true)}>Retry run</button>
              )}
            </div>
            {activeJob?.kind === "run" && (
              <div className="job-status">Run in progress… waiting for the runner</div>
            )}

            {lastRun && lastRun.status === "failed_infra" && (
              <div className="error-box">
                Runner unavailable: {lastRun.error ?? "please try again shortly"}
              </div>
            )}
            {runResult && (
              <div className="result-output">
                {runCompileError && (
                  <div className="error-box">
                    <strong>Compile Error</strong>
                    <pre>{truncate(runCompileError.stderr || "(no compiler output)")}</pre>
                  </div>
                )}
                {runResult.stdout && (
                  <>
                    <div className="sample-io-label">Output</div>
                    <pre>{truncate(runResult.stdout)}</pre>
                  </>
                )}
                {runResult.stderr && !runCompileError && (
                  <div className="result-stderr">
                    <div className="sample-io-label">Errors</div>
                    <pre>{truncate(runResult.stderr)}</pre>
                  </div>
                )}
                <div className="result-meta">
                  exit code: {runResult.code ?? "—"}
                  {runResult.signal ? ` · signal: ${runResult.signal}` : ""}
                  {runResult.timed_out ? " · timed out" : ""}
                  {runResult.memory_limited ? " · memory limit" : ""}
                  {runResult.output_limited ? " · output limit" : ""}
                  {` · ${runResult.time_ms} ms · ${Math.round(
                    (runResult.memory_bytes ?? 0) / 1024,
                  )} KB`}
                </div>
              </div>
            )}
          </section>

          <section className="panel">
            <h3>Submit for judging</h3>
            <p className="muted small" style={{ marginTop: 0 }}>
              Saves your draft first, then judges against all tests. Best
              submission counts — unlimited tries, no penalty.
            </p>
            <div className="panel-actions">
              <button
                className="btn-submit"
                disabled={!roundOpen || jobActive || cooldownRemaining > 0}
                onClick={() => void handleSubmit(false)}
                title={!roundOpen ? "Submit is disabled until the round is open" : undefined}
              >
                ✓ Submit
              </button>
              {pendingRetry?.kind === "submit" && (
                <button onClick={() => void handleSubmit(true)}>Retry submit</button>
              )}
            </div>
            {cooldownRemaining > 0 && (
              <div className="cooldown-note">
                Submitted — next submission available in {cooldownRemaining}s
              </div>
            )}
            {activeJob?.kind === "submit" && (
              <div className="job-status">Judging… waiting for the runner</div>
            )}

            {lastSubmit && lastSubmit.status === "failed_infra" && (
              <div className="error-box">
                Judging unavailable:{" "}
                {lastSubmit.error ?? "the runner could not be reached — this submission was NOT scored."}
              </div>
            )}
            {submitVerdict && lastSubmit?.status === "done" && (
              <div>
                <div
                  className={`verdict-big ${
                    submitVerdict.verdict === "Accepted"
                      ? "verdict-accepted"
                      : submitVerdict.verdict === "Wrong Answer"
                        ? "verdict-warn"
                        : "verdict-bad"
                  }`}
                >
                  {submitVerdict.verdict ?? submitVerdict.status}
                </div>
                <div className="score-line">
                  Score <strong>{fmtScore(submitVerdict.score)}</strong> / {submitVerdict.points} pts
                  {" · "}Hidden {submitVerdict.hidden_passed}/{submitVerdict.hidden_total}
                  {" · "}Samples {submitVerdict.public_passed}/{submitVerdict.public_total}
                </div>
                {submitVerdict.test_results && submitVerdict.test_results.length > 0 && (
                  <div className="test-chips">
                    {[...submitVerdict.test_results]
                      .sort((a, b) => a.position - b.position)
                      .map((r) => (
                        <span
                          key={`${r.test_id}-${r.position}`}
                          className={`test-chip ${
                            r.verdict === "Accepted"
                              ? "test-chip-ok"
                              : r.verdict === "Skipped"
                                ? "test-chip-skip"
                                : "test-chip-bad"
                          }`}
                        >
                          #{r.position + 1} {r.verdict}
                        </span>
                      ))}
                  </div>
                )}
              </div>
            )}
          </section>

          <section className="panel">
            <h3>
              Your submissions{" "}
              <button className="btn-ghost small" onClick={() => void refreshHistory(false)}>
                Refresh
              </button>
            </h3>
            {history.length === 0 ? (
              <p className="muted small">No submissions yet.</p>
            ) : (
              <div className="history-list">
                {history.map((s) => (
                  <div key={s.id} className="history-item">
                    <div className="row1">
                      <strong
                        className={
                          s.verdict === "Accepted"
                            ? "verdict-accepted"
                            : s.verdict
                              ? "verdict-bad"
                              : undefined
                        }
                      >
                        {s.verdict ?? s.status}
                      </strong>
                      <span>{fmtScore(s.score)} pts</span>
                    </div>
                    <div className="row2">
                      {languageMeta(s.language).label} · hidden {s.hidden_passed}/{s.hidden_total}
                      {" · "}samples {s.public_passed}/{s.public_total} · {fmtTime(s.created_at)}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
