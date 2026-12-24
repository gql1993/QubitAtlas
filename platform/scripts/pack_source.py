"""Build only reviewed SQ-01 source, verify a new extraction and smoke-test it offline.

From platform/: python -I -B -X utf8 scripts/pack_source.py
Requires Python 3.11 and installed runtime dependencies. No project URL is accepted.
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
DEST = ROOT / "output" / "SQ01-implementation" / "software"
LIST = "platform/scripts/source-files.txt"
ARCHIVE = "QubitAtlas-SQ01-source.zip"
MANIFEST = "SOURCE-SHA256SUMS.txt"
REPORT = "verification.json"
RABI = "platform/app/v2/rabi_reference/"
Q3 = RABI + "Half_wavelength_resonant_subharmonic_spectroscopy_data.json"
# Only these fixture bytes may be included. Public Q3 uses the exact author file.
FIXTURES = {
    Q3: "2aecfd0d05ef03e9c71413a9a61ed2c9afdab2a94c469d1ed64e3ad4db726293",
    RABI+"templates/check.csv": "861f9b05d1d5c3cc0ffba2dc3da7bc8857f4653b1e792f96b0d120b81d588b65",
    RABI+"templates/scan.csv": "10ec72791a55e6e18f2a2f9b5fc269675740e66f9c72a4253b2ed4b1b70440db",
    "design/fixtures/sq01-golden-cases.json": "741fec961aee020513620acc5ac8c8db8fc9386e1f24874bba9afd4de94f9300",
    "platform/scripts/sq01-trial-pins.json": "0dc77d7e5a7e5ce0711dc9a26a2333b0327f30b914e2ad5ca80643f0b03f5baa",
}
SPECIAL = {
    "platform/AutoCAD-Station.cmd",
    LIST, ".github/workflows/ci.yml", "platform/alembic.ini", "platform/pytest.ini",
    "platform/source-package.md", "platform/quality-evidence.md",
    RABI+".gitattributes", RABI+"README.md", RABI+"review.md", RABI+"protocol.md",
    "platform/migrations/script.py.mako", "platform/scripts/ci_local.ps1",
    "platform/scripts/rabi-inputs.md", "platform/scripts/rabi-archive.md",
    "platform/scripts/SQ01-CAD.md", "platform/scripts/STEP-probe.md",
    *("platform/requirements"+suffix+".txt" for suffix in ("", "-cad", "-dev", "-mcp", "-ocr", "-step")),
}
CODE = re.compile(
    r"platform/(?:(?:app(?:/v2(?:/rabi_reference)?)?|scripts|tests|migrations(?:/versions)?)/[A-Za-z0-9_]+\.py"
    r"|static/(?:v2/)?(?:index\.html|[A-Za-z0-9_-]+\.(?:js|css)))"
)
# Reject local profiles and common embedded credential forms without printing
# their contents. The fixed ephemeral PostgreSQL CI service is a test fixture.
SENSITIVE = re.compile(
    r"(?i)(?:[a-z]:[\\/]+users[\\/]|[/](?:home|users)/[^/\s]+/|wxid_[a-z0-9]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[a-z0-9_]{20,}|gh[pors]_[a-z0-9]{24,}"
    r"|sk-[a-z0-9_-]{24,}|AKIA[A-Z0-9]{16}|://[^\s/:@]+:[^\s/@]+@"
    r"|(?:api[_-]?key|access[_-]?token|password|token[_-]?secret)\s*=\s*['\"][a-z0-9_+/.=-]{18,}['\"])"
)


def digest(data):
    return sha256(data).hexdigest()


def plain(path, root):
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("Links and paths outside the source tree are not eligible")
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink() or getattr(parent.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked source or output location")
    if not path.is_file():
        raise ValueError("Expected a regular source file")
    return path.read_bytes()


def validate(name, raw):
    if not (name in SPECIAL or name in FIXTURES or CODE.fullmatch(name)):
        raise ValueError("Unapproved file type or location: " + name)
    if len(raw) > 3_000_000 or b"\0" in raw:
        raise ValueError("Binary or oversized input: " + name)
    text = raw.decode("utf-8-sig")
    if name in FIXTURES:
        payload = raw if name == Q3 else raw.replace(b"\r\n", b"\n")
        if digest(payload) != FIXTURES[name]:
            raise ValueError("Public/synthetic fixture digest changed: " + name)
    if name in {".github/workflows/ci.yml", "platform/scripts/postgres_rehearsal.py"}:
        text = text.replace("postgresql+psycopg:" + "//postgres:postgres@localhost:5432/postgres", "local-test")
    if SENSITIVE.search(text):
        raise ValueError("Possible embedded credential or workstation path: " + name)


def collect(root):
    listing = plain(root / LIST, root)
    names = listing.decode("utf-8-sig").splitlines()
    if len(set(n.casefold() for n in names)) != len(names) or not (SPECIAL | set(FIXTURES)) <= set(names):
        raise ValueError("Incomplete or duplicate file list")
    sources = {}
    for name in names:
        if not (name in SPECIAL or name in FIXTURES or CODE.fullmatch(name)):
            raise ValueError("Disallowed allowlist entry: " + name)
        content = listing if name == LIST else plain(root / name, root)
        validate(name, content)
        sources[name] = content
    # Discovery checks completeness only. It never adds a path to the archive.
    for area in ("app", "scripts", "tests", "migrations", "static"):
        for path in (root / "platform" / area).rglob("*"):
            name = path.relative_to(root).as_posix()
            if CODE.fullmatch(name) and name not in sources:
                raise ValueError("Review new code before adding it to source-files.txt: " + name)
    return sources


def sums(files):
    return "".join(f"{digest(raw)}  {name}\n" for name, raw in sorted(files.items())).encode("utf-8")


def archive(path, files):
    with ZipFile(path, "x") as bundle:
        for name, raw in sorted(files.items()):
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, raw, compress_type=ZIP_DEFLATED, compresslevel=9)


def extract_verified(path, files, dest):
    dest.mkdir()
    with ZipFile(path) as bundle:
        if bundle.namelist() != sorted(files):
            raise ValueError("Unexpected ZIP members")
        for name, raw in files.items():
            posix = PurePosixPath(name)
            if posix.is_absolute() or ".." in posix.parts or "\\" in name or ":" in name:
                raise ValueError("Unsafe package path")
            restored = bundle.read(name)
            if restored != raw:
                raise ValueError("Archive byte mismatch: " + name)
            target = dest.joinpath(*posix.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(restored)
            if digest(target.read_bytes()) != digest(raw):
                raise ValueError("Extraction byte mismatch: " + name)


def smoke():
    """Executed only in the isolated child, after migration of the fresh database."""
    if (ROOT != Path.cwd().parent or ROOT.name != "fresh" or not (ROOT / MANIFEST).is_file()
            or not Path("data/clean.db").is_file() or Path("data/platform_v2.sqlite3").exists()
            or os.getenv("PLATFORM_V2_DATABASE_URL") != "sqlite:///data/clean.db"
            or os.getenv("PLATFORM_V2_DATA_DIR") != "data"):
        raise RuntimeError("Only a freshly extracted rehearsal directory is permitted")
    import socket
    import threading
    import time
    from urllib.request import ProxyHandler, build_opener
    import uvicorn
    from scripts.check_v2_audit import inspect
    from app.v2.main import app
    from app.v2.seed import seed_golden_cases
    import app.v2.api as api

    if Path(api.__file__).resolve().parent != Path.cwd() / "app" / "v2":
        raise RuntimeError("API was imported outside the freshly extracted tree")
    audit = inspect(Path("data/clean.db").resolve())["source"]
    if not audit["at_head"] or audit["missing_audit_triggers"]:
        raise RuntimeError("Missing migration head or audit guards")
    with app.state.sessions() as session:
        fixture = seed_golden_cases(session)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        run = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        run.start()
        try:
            until = time.monotonic() + 25
            while not server.started:
                if not run.is_alive() or time.monotonic() > until:
                    raise RuntimeError("HTTP startup failed")
                time.sleep(.05)
            opener = build_opener(ProxyHandler({}))
            endpoints = {}
            def get(path):
                with opener.open(f"http://127.0.0.1:{port}{path}", timeout=25) as response:
                    endpoints[path] = response.status
                    if response.status != 200:
                        raise RuntimeError("HTTP failure at " + path)
                    raw = response.read()
                    return json.loads(raw) if path.startswith("/v1/") else raw
            if (get("/v1/health")["status"] != "ok" or get("/v1/ready")["status"] != "ready"
                    or b"app.js" not in get("/ui/") or not get("/ui/app.js")):
                raise RuntimeError("Service or UI unavailable")
            objects = get("/v1/objects?project_id=PRJ-SQ01")["items"]
            device = get("/v1/device?project_id=PRJ-SQ01")
            coverage = get("/v1/provenance/coverage?project_id=PRJ-SQ01")
            if len(objects) != len(fixture["objects"]) or not {"design_defaults", "field_defaults"} <= set(device):
                raise RuntimeError("Fixture or workbench controls missing")
            if coverage["coverage"] is not None or coverage["simulation_runs"]["publication_coverage"] is not None:
                raise RuntimeError("Demo project reported a publication")
            print(json.dumps({"audit": audit, "endpoints": endpoints, "synthetic_objects": len(objects),
                              "empty_coverage": True, "source_import": "fresh-extraction"}))
        finally:
            server.should_exit = True
            run.join(timeout=10)
            app.state.engine.dispose()
            if run.is_alive():
                raise RuntimeError("HTTP shutdown failed")


def rehearse(platform):
    data = platform / "data"
    data.mkdir()
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "SYSTEMDRIVE", "USERPROFILE", "HOME"
    }}
    env.update(PLATFORM_DATABASE_URL="sqlite:///data/clean.db", PLATFORM_V2_DATABASE_URL="sqlite:///data/clean.db",
               PLATFORM_V2_DATA_DIR="data", PLATFORM_V2_AUTH_REQUIRED="0", MPLCONFIGDIR=str(data / "mpl"))
    python = [sys.executable, "-I", "-B", "-X", "utf8"]
    subprocess.run([*python, "-m", "alembic", "upgrade", "head"], cwd=platform, env=env,
                   check=True, timeout=120, stdin=subprocess.DEVNULL)
    child = ("import sys,os; sys.path.insert(0,os.getcwd()); "
             "from scripts.pack_source import smoke; smoke()")
    result = subprocess.run([*python, "-c", child], cwd=platform, env=env, check=True, timeout=120,
                            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    return json.loads(result.stdout.splitlines()[-1])


def main():
    sources = collect(ROOT)
    manifest = sums(sources)
    expected = {**sources, MANIFEST: manifest}
    if DEST.resolve() != DEST:
        raise ValueError("Linked output location")
    DEST.mkdir(parents=True, exist_ok=True)
    # Publish only complete and verified output. Leave previous good files in
    # place on smoke failure. Temporary files are unique to this invocation.
    with tempfile.TemporaryDirectory(prefix="sq01-clean-") as scratch:
        work = Path(scratch)
        package = work / ARCHIVE
        archive(package, expected)
        extract_verified(package, expected, work / "fresh")
        verified = rehearse(work / "fresh" / "platform")
        result = {"format": "qubitatlas-source-v1", "archive": ARCHIVE, "archive_sha256": digest(package.read_bytes()),
                  "source_files": len(sources), "source_bytes": sum(map(len, sources.values())),
                  "manifest_sha256": digest(manifest), "python": sys.version.split()[0],
                  "dependencies": "installed-interpreter; no PYTHONPATH, site-user, or dependency installation",
                  "smoke_only": True, "verified": verified}
        outputs = {ARCHIVE: package.read_bytes(), MANIFEST: manifest, REPORT: (
            json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)+"\n").encode("utf-8")}
        outputs["SHA256SUMS.txt"] = sums(outputs)
        with tempfile.TemporaryDirectory(prefix=".building-", dir=DEST) as staging:
            for name, raw in outputs.items():
                (Path(staging) / name).write_bytes(raw)
            for name in outputs:
                (Path(staging) / name).replace(DEST / name)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
