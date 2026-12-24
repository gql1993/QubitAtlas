"""Readiness sampling and uptime report calculations."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.v2.availability import compute_report, probe_once


def _server(status: int) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')

        def log_message(self, *args):
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_probe_once_records_success_and_failure():
    healthy = _server(200)
    try:
        record = probe_once(
            f"http://127.0.0.1:{healthy.server_port}/v1/ready"
        )
    finally:
        healthy.shutdown()
        healthy.server_close()
    assert record["ok"] is True
    assert record["status"] == 200
    assert record["latency_ms"] >= 0
    assert record["timestamp"]

    degraded = _server(503)
    try:
        failed = probe_once(
            f"http://127.0.0.1:{degraded.server_port}/v1/ready"
        )
    finally:
        degraded.shutdown()
        degraded.server_close()
    assert failed["ok"] is False
    assert failed["status"] == 503


def test_compute_report_uptime_and_latency():
    records = [
        {"ok": True, "latency_ms": 10.0, "timestamp": "2026-12-12T00:00:00Z"},
        {"ok": False, "latency_ms": 20.0, "timestamp": "2026-12-12T00:01:00Z"},
        {"ok": True, "latency_ms": 30.0, "timestamp": "2026-12-12T00:02:00Z"},
    ]
    report = compute_report(records)
    assert report["samples"] == 3
    assert report["ok"] == 2
    assert report["failed"] == 1
    assert report["uptime"] == round(2 / 3, 6)
    assert report["latency_p50_ms"] == 20.0
    assert report["latency_p95_ms"] == 30.0
    assert report["first_sample"] == "2026-12-12T00:00:00Z"
    assert report["last_sample"] == "2026-12-12T00:02:00Z"
    assert len(report["failed_samples"]) == 1

    empty = compute_report([])
    assert empty["samples"] == 0
    assert empty["uptime"] is None
    assert empty["uptime_display"] == "N/A"
    assert empty["sample_status"] == "no_samples"
    assert empty["latency_p50_ms"] is None
    assert compute_report([records[1]])["uptime"] == 0.0
