import pytest

from app.judge.compare import compare_outputs, exact_match, float_match, ignore_ws_match
from app.judge.runner import FakeRunner, PistonRunner, RunnerRequest, RunnerResult, StageResult


def test_exact_ignores_single_trailing_newline():
    assert exact_match("3\n", "3")
    assert exact_match("a b", "a b\n")
    assert not exact_match("a b", "ab")
    assert not exact_match("a  b", "a b")


def test_ignore_ws():
    assert ignore_ws_match("1  2\n3", "1 2 3\n")
    assert not ignore_ws_match("1 2", "1 3")


def test_float_tolerance():
    assert float_match("1.0 2.5", "1.0000001 2.5")
    assert float_match("1000000.0", "1000000.5")  # relative tolerance
    assert not float_match("1.0", "1.1")
    assert not float_match("1.0 x", "1.0 y")
    assert not float_match("1.0 2.0", "1.0")


def test_compare_dispatch():
    assert compare_outputs("x", "x", "exact")
    assert compare_outputs("x  y", "x y", "ignore_extra_whitespace")
    assert compare_outputs("0.5", "0.50000001", "float_tolerance")
    with pytest.raises(ValueError):
        compare_outputs("x", "x", "bogus")


async def test_fake_runner_markers():
    runner = FakeRunner()
    req = RunnerRequest(language="python", version="*", filename="main.py",
                        source="__COMPILE_ERROR__")
    res = await runner.execute(req)
    assert res.compile is not None and res.compile.code == 1


def test_piston_parse_timeout_and_resource():
    req = RunnerRequest(language="python", version="*", filename="main.py", source="x",
                        run_memory_limit=1000)
    res = PistonRunner.parse_response(
        {"run": {"stdout": "", "code": None, "signal": "SIGXCPU", "status": "TO"}}, req)
    assert res.timed_out
    res2 = PistonRunner.parse_response(
        {"run": {"stdout": "", "code": None, "signal": "SIGKILL", "memory": 1000}}, req)
    assert res2.memory_limited
    res3 = PistonRunner.parse_response(
        {"run": {"stdout": "ok", "code": 0, "signal": None}}, req)
    assert res3.run.stdout == "ok" and not res3.timed_out
