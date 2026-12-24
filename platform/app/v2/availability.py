"""Readiness sampling and uptime statistics for availability reporting."""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any


def probe_once(url: str, timeout: float = 10.0) -> dict[str, Any]:
    started = time.perf_counter()
    status: int | None = None
    detail: str | None = None
    ok = False
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "platform-availability-probe/1"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            response.read()
            ok = 200 <= status < 300
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        detail = str(exc.reason)
    except Exception as exc:  # network errors are availability failures
        detail = type(exc).__name__
    latency = round((time.perf_counter() - started) * 1000, 2)
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ok": ok,
        "status": status,
        "latency_ms": latency,
        "detail": detail,
    }


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * fraction))
    return round(ordered[index], 2)


def compute_report(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    failures = [record for record in records if not record.get("ok")]
    ok = total - len(failures)
    latencies = [
        float(record["latency_ms"])
        for record in records
        if isinstance(record.get("latency_ms"), (int, float))
    ]
    return {
        "samples": total,
        "ok": ok,
        "failed": len(failures),
        "uptime": round(ok / total, 6) if total else None,
        "uptime_display": f"{ok / total:.3%}" if total else "N/A",
        "sample_status": "observed" if total else "no_samples",
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "first_sample": records[0]["timestamp"] if records else None,
        "last_sample": records[-1]["timestamp"] if records else None,
        "failed_samples": failures[:50],
    }
