"""Mapping runner results to verdicts (PRD §11.5, §7.4)."""

from app.judge.compare import compare_outputs
from app.judge.runner import RunnerRequest, RunnerResult
from app.models.problem import COMPARE_EXACT, DEFAULT_FLOAT_TOLERANCE
from app.models.work import (
    VERDICT_ACCEPTED,
    VERDICT_COMPILE,
    VERDICT_RESOURCE,
    VERDICT_RUNTIME,
    VERDICT_TLE,
    VERDICT_WRONG,
)

# Overall-verdict precedence when a submission has mixed failures (§7.4).
_FAILURE_PRECEDENCE = [VERDICT_RESOURCE, VERDICT_TLE, VERDICT_RUNTIME, VERDICT_WRONG]


def map_test_verdict(
    result: RunnerResult,
    expected_output: str,
    comparison_mode: str = COMPARE_EXACT,
    float_tolerance: float | None = None,
    request: RunnerRequest | None = None,
) -> tuple[str, str, str]:
    """Return (verdict, actual_stdout, detail) for one executed test."""
    # Compile stage failed?
    compile_stage = result.compile
    if compile_stage is not None and (
        compile_stage.code not in (None, 0) or compile_stage.signal is not None
    ):
        detail = (compile_stage.stderr or compile_stage.stdout or "compile error").strip()
        return VERDICT_COMPILE, "", detail[:4000]

    run = result.run
    stdout = run.stdout or ""
    stderr = (run.stderr or "").strip()

    # Memory evidence cross-check (signalled kill at the memory limit).
    memory_limited = result.memory_limited
    if not memory_limited and request is not None and run.memory_bytes is not None:
        if request.run_memory_limit and run.memory_bytes >= request.run_memory_limit:
            memory_limited = True

    if result.timed_out:
        return VERDICT_TLE, stdout, "time limit exceeded"
    if memory_limited or result.output_limited:
        return VERDICT_RESOURCE, stdout, "resource limit exceeded"
    if run.code not in (0, None) or run.signal is not None:
        return VERDICT_RUNTIME, stdout, (stderr or f"exit/signal: {run.code}/{run.signal}")[:4000]

    if compare_outputs(
        expected_output,
        stdout,
        comparison_mode,
        float_tolerance if float_tolerance is not None else DEFAULT_FLOAT_TOLERANCE,
    ):
        return VERDICT_ACCEPTED, stdout, ""
    return VERDICT_WRONG, stdout, stderr[:4000]


def overall_verdict(per_test_verdicts: list[str]) -> str:
    """Overall submission verdict (PRD §7.4)."""
    if VERDICT_COMPILE in per_test_verdicts:
        return VERDICT_COMPILE
    if per_test_verdicts and all(v == VERDICT_ACCEPTED for v in per_test_verdicts):
        return VERDICT_ACCEPTED
    for verdict in _FAILURE_PRECEDENCE:
        if verdict in per_test_verdicts:
            return verdict
    return VERDICT_WRONG
