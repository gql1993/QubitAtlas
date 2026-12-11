"""Minimal independent worker skeleton for the V0.2 job API.

The worker polls queued jobs through HTTP, claims them and dispatches:

* ``simulation`` -> calls the built-in simulation execution endpoint;
* ``cad_pdf``    -> marks the job blocked because no licensed CAD adapter is
  configured in this development environment. A real CAD worker should upload
  the produced PDF through ``POST /v1/jobs/{id}/complete-cad`` instead.

Run from ``platform/`` after starting ``app.v2.main``:

    python scripts/worker_v2.py --once
    python scripts/worker_v2.py --interval 5

Environment:
    PLATFORM_V2_API_URL      default http://127.0.0.1:8766
    PLATFORM_V2_WORKER_TOKEN optional bearer token
"""

from __future__ import annotations

import argparse
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_URL = os.getenv("PLATFORM_V2_API_URL", "http://127.0.0.1:8766").rstrip("/")
TOKEN = os.getenv("PLATFORM_V2_WORKER_TOKEN", "").strip()


def _request(method: str, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    request = Request(
        f"{API_URL}{path}", data=data, headers=headers, method=method
    )
    with urlopen(request, timeout=30) as response:
        payload = response.read().decode("utf-8")
        return json.loads(payload) if payload else {}


def _process(job: dict) -> None:
    job_id = job["id"]
    job_type = job["type"]
    _request("POST", f"/v1/jobs/{job_id}/claim")
    if job_type == "simulation":
        _request("POST", f"/v1/jobs/{job_id}/execute-simulation")
        print(f"simulation job completed: {job_id}")
    elif job_type == "cad_pdf":
        _request(
            "POST",
            f"/v1/jobs/{job_id}/block",
            {
                "error_code": "CAD_WORKER_NOT_CONFIGURED",
                "error_message": "no licensed CAD adapter on this worker",
            },
        )
        print(f"CAD job blocked for manual execution: {job_id}")
    else:
        _request(
            "POST",
            f"/v1/jobs/{job_id}/block",
            {
                "error_code": "UNSUPPORTED_JOB_TYPE",
                "error_message": job_type,
            },
        )
        print(f"unsupported job blocked: {job_id} ({job_type})")


def run_once() -> int:
    jobs = _request("GET", "/v1/jobs?status=queued").get("items", [])
    for job in jobs:
        try:
            _process(job)
        except HTTPError as exc:
            print(f"job {job.get('id')} failed with HTTP {exc.code}")
        except URLError as exc:
            print(f"API unavailable: {exc.reason}")
            return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="process one polling round")
    parser.add_argument("--interval", type=float, default=5.0, help="poll interval seconds")
    args = parser.parse_args()

    if args.once:
        raise SystemExit(run_once())
    while True:
        run_once()
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    main()
