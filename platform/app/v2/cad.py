"""CAD adapter contract and execution guard.

The adapter builds an argument vector from ``PLATFORM_CAD_ARGS_JSON`` and runs
the configured executable without a shell. It never invents a PDF: execution
must produce the requested output file, otherwise the job fails. The default
is a manually uploaded PDF through ``complete-cad``.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path


class CadAdapterUnavailable(RuntimeError):
    pass


class CadExecutionError(RuntimeError):
    def __init__(self, message: str, *, returncode: int | None = None, stdout: str = "", stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@dataclass(frozen=True)
class CadAdapterStatus:
    provider: str
    available: bool
    executable: str | None
    formats: tuple[str, ...]
    timeout_seconds: float
    reason: str | None


class CadAdapter:
    provider = "unknown"
    formats: tuple[str, ...] = ("dwg", "dxf")

    def status(self) -> CadAdapterStatus:
        raise NotImplementedError

    def render_pdf(self, source: Path, output: Path) -> dict:
        raise CadAdapterUnavailable("CAD execution is not implemented")


class ManualUploadAdapter(CadAdapter):
    provider = "manual-upload"

    def status(self) -> CadAdapterStatus:
        return CadAdapterStatus(
            provider=self.provider,
            available=False,
            executable=None,
            formats=self.formats,
            timeout_seconds=0.0,
            reason="no licensed CAD executable configured; use complete-cad with an external PDF",
        )


class CoreConsoleAdapter(CadAdapter):
    provider = "autocad-core-console"

    def __init__(self, executable: str, args: list[str], timeout_seconds: float):
        self.executable = executable
        self.args = args
        self.timeout_seconds = timeout_seconds

    def status(self) -> CadAdapterStatus:
        path = Path(self.executable)
        if not path.is_file():
            reason = "configured CAD executable does not exist"
            available = False
        elif not self.args:
            reason = "PLATFORM_CAD_ARGS_JSON is empty or invalid"
            available = False
        else:
            reason = None
            available = True
        return CadAdapterStatus(
            provider=self.provider,
            available=available,
            executable=self.executable,
            formats=self.formats,
            timeout_seconds=self.timeout_seconds,
            reason=reason,
        )

    def render_pdf(self, source: Path, output: Path) -> dict:
        if not self.status().available:
            raise CadAdapterUnavailable(self.status().reason or "CAD adapter unavailable")
        values = {"source": str(source), "output": str(output)}
        command = [self.executable]
        for token in self.args:
            try:
                command.append(token.format(**values))
            except KeyError as exc:
                raise CadAdapterUnavailable(
                    f"unknown CAD argument placeholder: {exc}"
                ) from exc
        try:
            process = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadExecutionError(
                f"CAD execution timed out after {self.timeout_seconds}s"
            ) from exc
        except OSError as exc:
            raise CadExecutionError(f"CAD execution failed: {exc}") from exc
        if process.returncode != 0:
            raise CadExecutionError(
                f"CAD executable returned {process.returncode}",
                returncode=process.returncode,
                stdout=process.stdout,
                stderr=process.stderr,
            )
        if not output.is_file() or output.stat().st_size == 0:
            raise CadExecutionError(
                "CAD executable did not produce the requested PDF",
                returncode=process.returncode,
                stdout=process.stdout,
                stderr=process.stderr,
            )
        return {
            "returncode": process.returncode,
            "stdout": process.stdout[-4000:],
            "stderr": process.stderr[-4000:],
            "output_bytes": output.stat().st_size,
        }


def _args() -> list[str]:
    raw = os.getenv("PLATFORM_CAD_ARGS_JSON", "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def get_cad_adapter() -> CadAdapter:
    executable = os.getenv("PLATFORM_CAD_EXECUTABLE", "").strip()
    if executable:
        try:
            timeout = float(os.getenv("PLATFORM_CAD_TIMEOUT_SECONDS", "600"))
        except ValueError:
            timeout = 600.0
        return CoreConsoleAdapter(executable, _args(), max(1.0, timeout))
    return ManualUploadAdapter()


def cad_adapter_payload() -> dict:
    return asdict(get_cad_adapter().status())
