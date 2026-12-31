"""Auth proxy that sits in front of Piston on the runner PC (PRD §14.2).

Run on the Docker-internal network next to Piston — Piston's port 2000 is
never published. The Cloudflare Tunnel forwards the fixed hostname here;
only the Render backend (which knows ``RUNNER_SECRET``) can execute code:

* requires header ``X-Runner-Secret`` (constant-time compare)
* allowlist: ``POST /api/v2/execute``, ``GET /api/v2/runtimes`` only
* everything else — especially ``/api/v2/packages*`` — is refused

Run with:  uvicorn app.runner_proxy:app --port 8080
Env:       RUNNER_SECRET (required), PISTON_INTERNAL_URL (default
           http://piston:2000 inside the runner Compose network)
"""

import hmac
import os

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

RUNNER_SECRET = os.environ.get("RUNNER_SECRET", "")
PISTON_INTERNAL_URL = os.environ.get("PISTON_INTERNAL_URL", "http://piston:2000").rstrip("/")

ALLOWED: set[tuple[str, str]] = {
    ("POST", "/api/v2/execute"),
    ("GET", "/api/v2/runtimes"),
}

app = FastAPI(title="coding-relay runner proxy")


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    route = (request.method, "/" + path)
    if route not in ALLOWED:
        return JSONResponse(status_code=404, content={"message": "not found"})
    given = request.headers.get("x-runner-secret", "")
    if not RUNNER_SECRET or not hmac.compare_digest(given, RUNNER_SECRET):
        return JSONResponse(status_code=401, content={"message": "unauthorized"})
    body = await request.body()
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.request(
                request.method,
                f"{PISTON_INTERNAL_URL}/{path}",
                content=body,
                headers={"Content-Type": request.headers.get("content-type", "application/json")},
            )
    except httpx.HTTPError as exc:
        return JSONResponse(status_code=502, content={"message": f"runner unreachable: {exc}"})
    return JSONResponse(status_code=resp.status_code, content=resp.json() if resp.content else {})
