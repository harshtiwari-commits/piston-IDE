"""Output comparison modes (PRD §11.6). Backend-side only: expected outputs
never leave the server."""

from app.models.problem import (
    COMPARE_EXACT,
    COMPARE_FLOAT,
    COMPARE_IGNORE_WS,
    DEFAULT_FLOAT_TOLERANCE,
)


def _normalise(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def exact_match(expected: str, actual: str) -> bool:
    """Byte-for-byte after newline normalisation, ignoring one trailing
    final newline."""
    exp = _normalise(expected)
    act = _normalise(actual)
    if exp.endswith("\n"):
        exp = exp[:-1]
    if act.endswith("\n"):
        act = act[:-1]
    return exp == act


def ignore_ws_match(expected: str, actual: str) -> bool:
    """Token-sequence equality: any whitespace runs are insignificant."""
    return _normalise(expected).split() == _normalise(actual).split()


def float_match(expected: str, actual: str, tolerance: float = DEFAULT_FLOAT_TOLERANCE) -> bool:
    """Token-wise: numeric tokens within tolerance, others exact."""
    exp_tokens = _normalise(expected).split()
    act_tokens = _normalise(actual).split()
    if len(exp_tokens) != len(act_tokens):
        return False
    for exp_tok, act_tok in zip(exp_tokens, act_tokens):
        if exp_tok == act_tok:
            continue
        try:
            exp_val = float(exp_tok)
            act_val = float(act_tok)
        except ValueError:
            return False
        diff = abs(exp_val - act_val)
        if diff <= tolerance or diff <= tolerance * max(abs(exp_val), abs(act_val)):
            continue
        return False
    return True


def compare_outputs(
    expected: str,
    actual: str,
    mode: str = COMPARE_EXACT,
    tolerance: float | None = None,
) -> bool:
    if mode == COMPARE_EXACT:
        return exact_match(expected, actual)
    if mode == COMPARE_IGNORE_WS:
        return ignore_ws_match(expected, actual)
    if mode == COMPARE_FLOAT:
        return float_match(expected, actual, tolerance or DEFAULT_FLOAT_TOLERANCE)
    raise ValueError(f"unknown comparison mode: {mode!r}")
