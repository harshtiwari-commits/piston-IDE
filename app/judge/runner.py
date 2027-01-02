"""Code-runner interface.

The backend talks to exactly one runner interface (PRD §11, §18 risk table).
Two implementations:

* ``PistonRunner`` — the real self-hosted Piston (behind the auth proxy +
  Cloudflare Tunnel) used in production.
* ``FakeRunner`` — deterministic in-process runner for development and
  tests. Marker comments in the source (``__COMPILE_ERROR__`` etc.) select
  canned behaviours; tests may inject a custom handler. NEVER use the fake
  runner for a real event.
"""

from dataclasses import dataclass, field
from typing import Callable

import httpx

from app.core.config import Settings

# Our language key -> (Piston language name, main filename sent to Piston)
LANGUAGE_META: dict[str, tuple[str, str]] = {
    "c": ("c", "main.c"),
    "cpp": ("c++", "main.cpp"),
    "python": ("python", "main.py"),
    "java": ("java", "Main.java"),
    "javascript": ("javascript", "main.js"),
}


class RunnerUnavailable(Exception):
    """Infrastructure failure: the runner could not be reached or errored.

    This is never a code verdict — jobs stay queued and are retried
    (PRD §11.4).
    """


@dataclass
class RunnerRequest:
    language: str
    version: str
    filename: str
    source: str
    stdin: str = ""
    run_timeout_ms: int = 2000
    run_cpu_time_ms: int | None = None
    compile_timeout_ms: int = 10000
    compile_cpu_time_ms: int | None = None
    run_memory_limit: int | None = None  # bytes
    compile_memory_limit: int | None = None  # bytes


@dataclass
class StageResult:
    code: int | None = None
    signal: str | None = None
    stdout: str = ""
    stderr: str = ""
    time_ms: int | None = None
    memory_bytes: int | None = None
    status: str | None = None  # e.g. TO / OL / EL / RE / SG / XX when present


@dataclass
class RunnerResult:
    run: StageResult = field(default_factory=StageResult)
    compile: StageResult | None = None
    timed_out: bool = False
    memory_limited: bool = False
    output_limited: bool = False


class BaseRunner:
    async def execute(self, request: RunnerRequest) -> RunnerResult:
        raise NotImplementedError

    async def health(self) -> dict:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Fake runner (dev/tests)
# ---------------------------------------------------------------------------
class FakeRunner(BaseRunner):
    """Deterministic runner driven by markers in the source, or by a custom
    ``handler(request) -> RunnerResult`` callable (used in tests)."""

    def __init__(self, handler: Callable[[RunnerRequest], RunnerResult] | None = None):
        self.handler = handler

    async def execute(self, request: RunnerRequest) -> RunnerResult:
        if self.handler is not None:
            return self.handler(request)
        src = request.source
        if "__COMPILE_ERROR__" in src:
            return RunnerResult(
                compile=StageResult(code=1, stderr="fake compile error"),
                run=StageResult(code=None),
            )
        if "__TIMEOUT__" in src:
            return RunnerResult(
                run=StageResult(code=None, signal="SIGXCPU", time_ms=request.run_timeout_ms),
                timed_out=True,
            )
        if "__MEMORY_LIMIT__" in src:
            return RunnerResult(
                run=StageResult(code=None, signal="SIGKILL", memory_bytes=request.run_memory_limit),
                memory_limited=True,
            )
        if "__RUNTIME_ERROR__" in src:
            return RunnerResult(
                run=StageResult(code=1, stderr="fake runtime error\n")
            )
        if "__OUTPUT_FLOOD__" in src:
            return RunnerResult(
                run=StageResult(code=0, stdout="x" * 65536),
                output_limited=True,
            )
        # Default: succeed with empty output.
        return RunnerResult(run=StageResult(code=0, stdout="", time_ms=1))

    async def health(self) -> dict:
        return {"mode": "fake", "reachable": True, "detail": "fake runner (dev only)"}


# ---------------------------------------------------------------------------
# Piston runner (production)
# ---------------------------------------------------------------------------
_TIMEOUT_SIGNALS = {"SIGXCPU", "SIGALRM"}
_MEMORY_SIGNALS = {"SIGKILL", "SIGSEGV", "SIGABRT"}


def _stage_from_dict(data: dict | None) -> StageResult | None:
    if not data:
        return None
    return StageResult(
        code=data.get("code"),
        signal=data.get("signal"),
        stdout=data.get("stdout") or "",
        stderr=data.get("stderr") or "",
        time_ms=data.get("time") or data.get("cpu_time"),
        memory_bytes=data.get("memory"),
        status=data.get("status"),
    )


class PistonRunner(BaseRunner):
    """Client for the self-hosted Piston API v2, reached through the auth
    proxy + Cloudflare Tunnel. Expected outputs are never sent here."""

    def __init__(self, settings: Settings):
        if not settings.piston_base_url:
            raise ValueError("PISTON_BASE_URL is required when RUNNER_MODE=piston")
        self.base_url = settings.piston_base_url.rstrip("/")
        self.secret = settings.piston_secret
        self.timeout = settings.piston_timeout_seconds
        self.cf_id = settings.cf_access_client_id
        self.cf_secret = settings.cf_access_client_secret

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["X-Runner-Secret"] = self.secret
        if self.cf_id and self.cf_secret:
            headers["CF-Access-Client-Id"] = self.cf_id
            headers["CF-Access-Client-Secret"] = self.cf_secret
        return headers

    @staticmethod
    def parse_response(data: dict, request: RunnerRequest) -> RunnerResult:
        """Map a Piston v2 response onto RunnerResult.

        NOTE (PRD §11.5): the pinned image's exact fields/status strings
        MUST be confirmed by Phase-1 probes; this mapping handles both the
        documented ``code``/``signal`` shape and status-style results.
        """
        compile_stage = _stage_from_dict(data.get("compile"))
        run = _stage_from_dict(data.get("run")) or StageResult()
        if run.status == "XX" or (compile_stage and compile_stage.status == "XX"):
            raise RunnerUnavailable("piston internal error (XX)")
        result = RunnerResult(run=run, compile=compile_stage)
        if run.status == "TO" or run.signal in _TIMEOUT_SIGNALS:
            result.timed_out = True
        if run.status in ("OL", "EL"):
            result.output_limited = True
        # Killed by SIGKILL (signal, or exit code 137 with no signal reported).
        # Piston reports the memory kill this way, with status RE and code 137.
        sigkill_like = run.signal in _MEMORY_SIGNALS or run.code == 137
        if sigkill_like and request.run_memory_limit and not result.timed_out:
            # Memory evidence: absent memory reading counts as limit-hit;
            # a reading near the limit also counts.
            if run.memory_bytes is None or run.memory_bytes >= int(
                request.run_memory_limit * 0.9
            ):
                result.memory_limited = True
        if run.memory_bytes is not None and request.run_memory_limit:
            if run.memory_bytes >= request.run_memory_limit:
                result.memory_limited = True
        return result

    async def execute(self, request: RunnerRequest) -> RunnerResult:
        piston_language, _ = LANGUAGE_META.get(
            request.language, (request.language, request.filename)
        )
        payload: dict = {
            "language": piston_language,
            "version": request.version,
            "files": [{"name": request.filename, "content": request.source}],
            "stdin": request.stdin,
            "compile_timeout": request.compile_timeout_ms,
            "run_timeout": request.run_timeout_ms,
        }
        if request.compile_cpu_time_ms is not None:
            payload["compile_cpu_time"] = request.compile_cpu_time_ms
        if request.run_cpu_time_ms is not None:
            payload["run_cpu_time"] = request.run_cpu_time_ms
        if request.compile_memory_limit is not None:
            payload["compile_memory_limit"] = request.compile_memory_limit
        if request.run_memory_limit is not None:
            payload["run_memory_limit"] = request.run_memory_limit
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/api/v2/execute",
                    json=payload,
                    headers=self._headers(),
                )
        except (httpx.HTTPError, TimeoutError) as exc:
            raise RunnerUnavailable(f"piston unreachable: {exc}") from exc
        if resp.status_code >= 500:
            raise RunnerUnavailable(f"piston HTTP {resp.status_code}")
        if resp.status_code >= 400:
            # A 4xx (e.g. limit above server ceiling) is a config error, not
            # participant code failure — surface as unavailable so the job
            # is not scored wrongly; operators must fix configuration.
            raise RunnerUnavailable(
                f"piston HTTP {resp.status_code}: {resp.text[:300]}"
            )
        return self.parse_response(resp.json(), request)

    async def health(self) -> dict:
        import time

        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout, 10.0)) as client:
                resp = await client.get(
                    f"{self.base_url}/api/v2/runtimes", headers=self._headers()
                )
            latency_ms = int((time.monotonic() - start) * 1000)
            if resp.status_code != 200:
                return {
                    "mode": "piston",
                    "reachable": False,
                    "detail": f"HTTP {resp.status_code}",
                    "latency_ms": latency_ms,
                }
            runtimes = resp.json()
            return {
                "mode": "piston",
                "reachable": True,
                "detail": f"{len(runtimes)} runtime(s) installed",
                "latency_ms": latency_ms,
            }
        except Exception as exc:  # health must never raise into admin UI
            return {
                "mode": "piston",
                "reachable": False,
                "detail": str(exc)[:300],
                "latency_ms": int((time.monotonic() - start) * 1000),
            }


def get_runner(settings: Settings) -> BaseRunner:
    mode = (settings.runner_mode or "fake").lower()
    if mode == "piston":
        return PistonRunner(settings)
    if mode == "fake":
        return FakeRunner()
    raise ValueError(f"unknown RUNNER_MODE: {settings.runner_mode!r}")
