/**
 * Station API client (PRD §5, §12). Talks to the FastAPI backend:
 *
 *   POST /api/session            station code -> token
 *   GET  /api/station            payload (public tests only)
 *   PUT  /api/drafts/{language}  autosave with revision check (409 on stale)
 *   POST /api/run | /api/submit  enqueue job (201) / idempotent replay (200)
 *   GET  /api/jobs/{id}          poll job (never creates jobs)
 *   GET  /api/submissions        this station's history
 *
 * Base URL: VITE_API_BASE_URL (default http://localhost:8080 for local dev).
 *
 * Demo mode (VITE_DEMO_MODE=1 or ?demo in the URL) replaces the network with
 * an in-memory fake so the screen can be previewed/demoed with no backend.
 * It is OFF by default and must never be enabled in production.
 */

import { loadToken } from "./storage";

export type RoundStatus = "scheduled" | "open" | "paused" | "closed";

export interface LoginResponse {
  token: string;
  station_id: string;
  station_label: string;
  team_code: string;
  round_status: RoundStatus;
}

export interface PublicTest {
  id: string;
  input: string;
  expected_output: string;
  comparison_mode: string;
}

export interface ServerDraft {
  source: string;
  revision: number;
  updated_at: string | null;
}

export interface StationPayload {
  station_id: string;
  station_label: string;
  team: { id: string; team_code: string; name: string };
  batch_id: string | null;
  round_status: RoundStatus;
  problem: {
    id: string;
    title: string;
    statement: string;
    type: string;
    points: number;
    languages: string[];
    time_limit_ms: number;
    memory_limit_bytes: number;
  };
  public_tests: PublicTest[];
  starter_code: Record<string, string>;
  drafts: Record<string, ServerDraft>;
}

export interface DraftResponse {
  language: string;
  revision: number;
  updated_at: string | null;
}

export interface TestResult {
  test_id: string;
  position: number;
  verdict: string;
  time_ms: number;
  memory_bytes: number;
}

export interface Submission {
  id: string;
  language: string;
  status: string;
  verdict: string | null;
  hidden_passed: number;
  hidden_total: number;
  public_passed: number;
  public_total: number;
  points: number;
  score: number;
  created_at: string | null;
  finished_at: string | null;
  test_results?: TestResult[];
}

export interface RunResultPayload {
  stdout: string;
  stderr: string;
  code: number | null;
  signal: string | null;
  time_ms: number;
  memory_bytes: number;
  timed_out: boolean;
  memory_limited: boolean;
  output_limited: boolean;
  compile: { code: number | null; stderr: string } | null;
}

export interface Job {
  id: string;
  kind: string; // "run" | "submit"
  status: string; // queued | running | done | failed_infra
  language: string;
  attempts: number;
  created_at: string | null;
  finished_at: string | null;
  submission?: Submission;
  result?: RunResultPayload | null;
  error?: string;
}

/** Error carrying the HTTP status and the raw FastAPI `detail` payload. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  constructor(status: number, detail: unknown, message?: string) {
    super(message ?? describeDetail(detail) ?? `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

export function describeDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    const d = detail as Record<string, unknown>;
    if (typeof d.message === "string") return d.message;
  }
  return null;
}

/** Structured detail object (409 conflict / 429 cooldown), if present. */
export function detailObject(err: unknown): Record<string, unknown> | null {
  if (err instanceof ApiError && err.detail && typeof err.detail === "object") {
    return err.detail as Record<string, unknown>;
  }
  return null;
}

const DEMO =
  import.meta.env.VITE_DEMO_MODE === "1" ||
  new URLSearchParams(window.location.search).has("demo");

export const isDemoMode = DEMO;

const API_BASE: string =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8080";

/* ------------------------------------------------------------------ */
/* Real HTTP client                                                    */
/* ------------------------------------------------------------------ */

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = loadToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, null, "Network unavailable — check the connection and retry");
  }
  const text = await resp.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!resp.ok) {
    const detail =
      body && typeof body === "object" && "detail" in (body as Record<string, unknown>)
        ? (body as Record<string, unknown>).detail
        : body;
    throw new ApiError(resp.status, detail);
  }
  return body as T;
}

/* ------------------------------------------------------------------ */
/* Demo backend (in-memory; only used when DEMO is on)                 */
/* ------------------------------------------------------------------ */

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
let demoSeq = 0;
const demoDrafts: Record<string, { source: string; revision: number }> = {};
const demoHistory: Submission[] = [];

const DEMO_PROBLEM: StationPayload["problem"] = {
  id: "demo-problem",
  title: "Sum of evens",
  statement:
    "Read integers from stdin (whitespace separated) and print the sum of the even ones.\n\nWrite a program in any enabled language. Your output must match exactly, up to trailing whitespace.",
  type: "programming",
  points: 100,
  languages: ["python", "cpp", "java", "c", "javascript"],
  time_limit_ms: 2000,
  memory_limit_bytes: 256 * 1024 * 1024,
};

function demoPayload(): StationPayload {
  return {
    station_id: "demo-station-01",
    station_label: "DEMO-01 / STATION-01",
    team: { id: "demo-team", team_code: "DEMO-01", name: "Demo Team" },
    batch_id: "demo-batch",
    round_status: "open",
    problem: DEMO_PROBLEM,
    public_tests: [
      { id: "demo-t1", input: "1 2 3 4", expected_output: "6", comparison_mode: "exact" },
      { id: "demo-t2", input: "7 9 11", expected_output: "0", comparison_mode: "exact" },
    ],
    starter_code: {
      python: "import sys\n\nprint(sum(int(x) for x in sys.stdin.read().split() if int(x) % 2 == 0))\n",
      cpp: '#include <bits/stdc++.h>\nusing namespace std;\nint main() {\n    long long x, s = 0;\n    while (cin >> x) if (x % 2 == 0) s += x;\n    cout << s << "\\n";\n    return 0;\n}\n',
      java: 'import java.util.Scanner;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        long s = 0;\n        while (sc.hasNextLong()) { long x = sc.nextLong(); if (x % 2 == 0) s += x; }\n        System.out.println(s);\n    }\n}\n',
      c: '#include <stdio.h>\nint main(void) {\n    long long x, s = 0;\n    while (scanf("%lld", &x) == 1) if (x % 2 == 0) s += x;\n    printf("%lld\\n", s);\n    return 0;\n}\n',
      javascript: 'const fs = require("fs");\nconst nums = fs.readFileSync(0, "utf8").trim().split(/\\s+/).filter(Boolean).map(Number);\nconsole.log(nums.filter((n) => n % 2 === 0).reduce((a, b) => a + b, 0));\n',
    },
    drafts: Object.fromEntries(
      Object.entries(demoDrafts).map(([lang, d]) => [
        lang,
        { source: d.source, revision: d.revision, updated_at: new Date().toISOString() },
      ]),
    ),
  };
}

const demoApi = {
  async login(code: string): Promise<LoginResponse> {
    await sleep(300);
    if (!code.trim()) throw new ApiError(401, "Invalid station code");
    return {
      token: "demo-token",
      station_id: "demo-station-01",
      station_label: "DEMO-01 / STATION-01",
      team_code: "DEMO-01",
      round_status: "open",
    };
  },
  async getStation(): Promise<StationPayload> {
    await sleep(200);
    return demoPayload();
  },
  async putDraft(language: string, source: string, revision: number): Promise<DraftResponse> {
    await sleep(250);
    const cur = demoDrafts[language];
    const curRev = cur ? cur.revision : 0;
    if (revision !== curRev) {
      throw new ApiError(409, {
        message: "draft conflict: saved by another tab",
        server_revision: curRev,
        server_source: cur ? cur.source : "",
      });
    }
    demoDrafts[language] = { source, revision: curRev + 1 };
    return { language, revision: curRev + 1, updated_at: new Date().toISOString() };
  },
  async run(language: string, source: string, stdin: string): Promise<Job> {
    await sleep(700);
    const compiled = ["c", "cpp", "java"].includes(language);
    const compileError = compiled && source.includes("__COMPILE_ERROR__");
    return {
      id: `demo-job-${++demoSeq}`,
      kind: "run",
      status: "done",
      language,
      attempts: 1,
      created_at: new Date().toISOString(),
      finished_at: new Date().toISOString(),
      result: {
        stdout: compileError ? "" : `Demo run output\n--- stdin received ---\n${stdin || "(empty)"}\n`,
        stderr: compileError ? "demo: compile error (source contains __COMPILE_ERROR__)" : "",
        code: compileError ? 1 : 0,
        signal: null,
        time_ms: 42,
        memory_bytes: 2048,
        timed_out: false,
        memory_limited: false,
        output_limited: false,
        compile: compiled
          ? { code: compileError ? 1 : 0, stderr: compileError ? "demo compile stderr" : "" }
          : null,
      },
    };
  },
  async submit(language: string, source: string): Promise<Job> {
    await sleep(900);
    const wrong = source.length === 0 || source.includes("__WRONG__");
    const submission: Submission = {
      id: `demo-sub-${++demoSeq}`,
      language,
      status: "done",
      verdict: wrong ? "Wrong Answer" : "Accepted",
      hidden_passed: wrong ? 0 : 2,
      hidden_total: 2,
      public_passed: wrong ? 0 : 2,
      public_total: 2,
      points: DEMO_PROBLEM.points,
      score: wrong ? 0 : DEMO_PROBLEM.points,
      created_at: new Date().toISOString(),
      finished_at: new Date().toISOString(),
      test_results: [
        { test_id: "d1", position: 1, verdict: "Accepted", time_ms: 10, memory_bytes: 1024 },
        { test_id: "d2", position: 2, verdict: wrong ? "Wrong Answer" : "Accepted", time_ms: 12, memory_bytes: 1024 },
        { test_id: "d3", position: 3, verdict: wrong ? "Wrong Answer" : "Accepted", time_ms: 11, memory_bytes: 1024 },
        { test_id: "d4", position: 4, verdict: wrong ? "Wrong Answer" : "Accepted", time_ms: 9, memory_bytes: 1024 },
      ],
    };
    demoHistory.unshift(submission);
    return {
      id: `demo-job-${++demoSeq}`,
      kind: "submit",
      status: "done",
      language,
      attempts: 1,
      created_at: submission.created_at,
      finished_at: submission.finished_at,
      submission,
    };
  },
  async getJob(_id: string): Promise<Job> {
    // Demo jobs complete synchronously in run/submit above.
    throw new ApiError(404, "job not found");
  },
  async submissions(): Promise<Submission[]> {
    await sleep(150);
    return [...demoHistory];
  },
};

/* ------------------------------------------------------------------ */
/* Public API (real or demo)                                           */
/* ------------------------------------------------------------------ */

export const api = {
  login(stationCode: string): Promise<LoginResponse> {
    if (DEMO) return demoApi.login(stationCode);
    return request<LoginResponse>("/api/session", {
      method: "POST",
      body: JSON.stringify({ station_code: stationCode }),
    });
  },
  getStation(): Promise<StationPayload> {
    if (DEMO) return demoApi.getStation();
    return request<StationPayload>("/api/station");
  },
  putDraft(language: string, source: string, revision: number): Promise<DraftResponse> {
    if (DEMO) return demoApi.putDraft(language, source, revision);
    return request<DraftResponse>(`/api/drafts/${encodeURIComponent(language)}`, {
      method: "PUT",
      body: JSON.stringify({ source, revision }),
    });
  },
  run(args: {
    language: string;
    source: string;
    stdin: string;
    requestKey: string;
  }): Promise<Job> {
    if (DEMO) return demoApi.run(args.language, args.source, args.stdin);
    return request<Job>("/api/run", {
      method: "POST",
      body: JSON.stringify({
        language: args.language,
        source: args.source,
        stdin: args.stdin,
        request_key: args.requestKey,
      }),
    });
  },
  submit(args: {
    language: string;
    source: string;
    requestKey: string;
  }): Promise<Job> {
    if (DEMO) return demoApi.submit(args.language, args.source);
    return request<Job>("/api/submit", {
      method: "POST",
      body: JSON.stringify({
        language: args.language,
        source: args.source,
        request_key: args.requestKey,
      }),
    });
  },
  getJob(jobId: string): Promise<Job> {
    if (DEMO) return demoApi.getJob(jobId);
    return request<Job>(`/api/jobs/${encodeURIComponent(jobId)}`);
  },
  submissions(): Promise<Submission[]> {
    if (DEMO) return demoApi.submissions();
    return request<Submission[]>("/api/submissions");
  },
};
