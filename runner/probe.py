import argparse, json, sys, time, urllib.request, urllib.error

def call(method, url, body=None, headers=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), time.time() - t0
    except Exception as e:
        return None, str(e), time.time() - t0

ap = argparse.ArgumentParser()
ap.add_argument("--base", required=True)
ap.add_argument("--secret", default=None)
ap.add_argument("--expect-unauthenticated", action="store_true")
args = ap.parse_args()

API = args.base.rstrip("/") + "/api/v2"
HDR = {"Authorization": f"Bearer {args.secret}"} if args.secret else {}
results = []

def check(n, name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, f"exception: {e}"
    results.append((n, name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {n:>2} {name}: {detail}")

def execute(lang, version, name, code, stdin="", timeout=60):
    body = {"language": lang, "version": version,
            "files": [{"name": name, "content": code}], "stdin": stdin}
    status, text, el = call("POST", f"{API}/execute", body, HDR, timeout)
    try:
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            parsed = {"raw": text}
    except Exception:
        parsed = {"raw": text}
    parsed["_http"] = status
    return parsed, el

def run_of(r):
    return r.get("run") if isinstance(r, dict) else None

def run_out(r):
    run = run_of(r) or {}
    return run.get("stdout", "") or ""

# 1. Runtimes
def c1():
    status, text, _ = call("GET", f"{API}/runtimes", headers=HDR)
    if status != 200:
        return False, f"HTTP {status}"
    langs = {r["language"] for r in json.loads(text)}
    need = {"c", "c++", "python", "java", "javascript"}
    return need <= langs, f"have {sorted(langs)}"
check(1, "runtimes installed", c1)

# 2-6. Hello in each language: exact stdout and exit code 0
HELLO = [
    (2, "python", "3.12.0", "main.py", 'print("hello")'),
    (3, "c", "10.2.0", "main.c", '#include <stdio.h>\nint main(){printf("hello\\n");return 0;}'),
    (4, "c++", "10.2.0", "main.cpp", '#include <iostream>\nint main(){std::cout<<"hello\\n";}'),
    (5, "java", "15.0.2", "Main.java", 'public class Main { public static void main(String[] a){ System.out.println("hello"); } }'),
    (6, "javascript", "20.11.1", "main.js", 'console.log("hello")'),
]
for n, lang, ver, fname, code in HELLO:
    def hello(lang=lang, ver=ver, fname=fname, code=code):
        r, _ = execute(lang, ver, fname, code)
        run = run_of(r) or {}
        out = run_out(r)
        ok = out == "hello\n" and run.get("code") == 0
        return ok, f"stdout={out!r} code={run.get('code')} http={r.get('_http')}"
    check(n, f"hello {lang}", hello)

# 7. Compile error: compile stage must fail and report something
def c7():
    r, _ = execute("c", "10.2.0", "main.c", "int main(){ return 0 }")
    comp = r.get("compile") or {}
    ok = comp.get("code") not in (0, None) and bool(comp.get("stderr") or comp.get("output"))
    return ok, f"compile code={comp.get('code')} signal={comp.get('signal')}"
check(7, "compile error detected (C)", c7)

# 8. Infinite loop: must be killed by the runner, not finish normally
def c8():
    r, el = execute("python", "3.12.0", "main.py", "while True: pass", timeout=60)
    run = run_of(r)
    if run is None:
        return False, f"no run block http={r.get('_http')} raw={str(r.get('raw', ''))[:80]!r}"
    killed = run.get("signal") is not None or run.get("status") not in (None, "OK")
    ok = killed and run.get("code") != 0 and el < 30
    return ok, f"signal={run.get('signal')} status={run.get('status')} code={run.get('code')} took {el:.1f}s"
check(8, "infinite loop stopped", c8)

# 9. Memory hog: must not print its success marker, and must end abnormally
def c9():
    r, _ = execute("python", "3.12.0", "main.py",
                   "x = bytearray(512*1024*1024)\nprint('alive')")
    run = run_of(r)
    if run is None:
        return False, f"no run block http={r.get('_http')}"
    ok = "alive" not in run_out(r) and (run.get("signal") is not None or run.get("code") != 0)
    return ok, f"stdout={run_out(r)[:40]!r} signal={run.get('signal')} status={run.get('status')} code={run.get('code')}"
check(9, "memory hog stopped", c9)

# 10. Fork bomb: execute must return a real result, and the host must still answer
def c10():
    r, _ = execute("python", "3.12.0", "main.py",
                   "import os\nwhile True:\n    os.fork()", timeout=60)
    got_result = run_of(r) is not None
    h, el = execute("python", "3.12.0", "main.py", 'print("hello")', timeout=20)
    alive = run_out(h).strip() == "hello" and el < 10
    return got_result and alive, f"bomb result={got_result} follow-up stdout={run_out(h).strip()!r} in {el:.2f}s"
check(10, "fork bomb stopped, host alive", c10)

# 11. Output flood: output must be truncated at the server cap (65536)
def c11():
    r, _ = execute("python", "3.12.0", "main.py", "print('A' * 1048576)")
    n = len(run_out(r))
    ok = 0 < n <= 65536 + 64
    return ok, f"stdout length={n}"
check(11, "output flood capped", c11)

# 12. No network from submitted code: connection must fail inside the sandbox
NET_CODE = (
    "import socket\n"
    "try:\n"
    "    socket.create_connection(('example.com', 80), timeout=5)\n"
    "    print('connected')\n"
    "except Exception as e:\n"
    "    print('blocked', type(e).__name__)\n"
)
def c12():
    r, _ = execute("python", "3.12.0", "main.py", NET_CODE, timeout=30)
    out = run_out(r)
    ok = "blocked" in out and "connected" not in out
    return ok, f"stdout={out.strip()!r}"
check(12, "no network from submitted code", c12)

# 13. Unauthenticated request through the proxy must be refused
if args.expect_unauthenticated:
    def c13():
        status, _, _ = call("GET", f"{API}/runtimes")
        return status == 401, f"no-secret HTTP {status}"
    check(13, "unauthenticated refused", c13)
else:
    print("[SKIP] 13 unauthenticated refused: run with --expect-unauthenticated through the proxy")

passed = sum(1 for _, _, ok in results if ok)
total = len(results)
print(f"\n{passed}/{total} checks passed")
sys.exit(0 if passed == total else 1)