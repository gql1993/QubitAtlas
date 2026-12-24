"""Cross-platform local CI runner.

    python scripts/ci_local.py
    python scripts/ci_local.py --skip-e2e
    python scripts/ci_local.py --postgres

Runs the same checks as the GitHub workflow where the workstation allows:
pytest, JavaScript syntax, workflow YAML, browser E2E and (optionally) the
portable PostgreSQL rehearsal. Missing optional tools are reported and skipped.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = PLATFORM_DIR.parent
E2E_SCRIPTS = (
    "e2e_ui_smoke.py", "e2e_spectroscopy.py", "e2e_design.py", "e2e_field.py",
    "e2e_field_review.py", "e2e_studies.py", "e2e_rabi_archive.py", "e2e_retirement.py",
)


def _run(
    name: str,
    argv: list[str],
    *,
    optional: bool = False,
) -> bool:
    print(f"\n==> {name}")
    print("    " + " ".join(argv))
    result = subprocess.run(argv, cwd=PLATFORM_DIR)
    if result.returncode == 0:
        print(f"<== {name}: passed")
        return True
    if optional:
        print(f"<== {name}: skipped/failed (optional)")
        return True
    print(f"<== {name}: FAILED ({result.returncode})")
    return False


def _check_yaml() -> bool:
    path = REPO_DIR / ".github" / "workflows" / "ci.yml"
    try:
        import yaml
    except ImportError:
        print("\n==> CI YAML: PyYAML not installed, skipped")
        return True
    print("\n==> CI YAML")
    yaml.safe_load(path.read_text(encoding="utf-8"))
    print("<== CI YAML: passed")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-e2e", action="store_true")
    parser.add_argument("--postgres", action="store_true")
    parser.add_argument("--skip-node", action="store_true")
    args = parser.parse_args(argv)

    results: list[tuple[str, bool]] = []
    results.append(
        ("pytest", _run("pytest", [sys.executable, "-m", "pytest", "-q"]))
    )

    if not args.skip_node and shutil.which("node"):
        results.append(
            (
                "node --check",
                _run(
                    "node --check",
                    ["node", "--check", "static/v2/app.js"],
                ),
            )
        )
    else:
        print("\n==> node --check: node not available, skipped")

    results.append(("CI YAML", _check_yaml()))

    if args.skip_e2e:
        print("\n==> browser E2E: skipped")
    else:
        for script in E2E_SCRIPTS:
            name = f"browser E2E {script}"
            results.append((name, _run(name, [sys.executable, "-X", "utf8", "scripts/" + script])))

    if args.postgres:
        results.append(
            (
                "PostgreSQL rehearsal",
                _run(
                    "PostgreSQL rehearsal",
                    [sys.executable, "scripts/postgres_local.py", "rehearsal"],
                ),
            )
        )

    print("\n==> summary")
    failed = False
    for name, passed in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
        failed = failed or not passed
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
