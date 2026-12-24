"""Create/check the isolated local OCR environment. No CAD input is used.

From platform/:
    python -X utf8 scripts/prepare_ocr.py
    python -X utf8 scripts/prepare_ocr.py --wheelhouse PATH
    python -X utf8 scripts/prepare_ocr.py --check

For offline installation, first use an internet-connected machine of the
same architecture and Python version:
    python -m pip download --only-binary=:all: -r requirements-ocr.txt -d PATH
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.v2 import draft_ocr as ocr


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--wheelhouse", type=Path, help="只从本机 wheel 目录安装")
    group.add_argument("--check", action="store_true", help="只加载和验证本机引擎，不安装依赖")
    args = parser.parse_args(argv)
    if not args.check:
        if args.wheelhouse and not args.wheelhouse.is_dir():
            parser.error("未找到离线 wheel 目录")
        if not ocr._PYTHON.is_file():
            venv.EnvBuilder(with_pip=True).create(ocr._ENV)
        command = [str(ocr._PYTHON), "-I", "-X", "utf8", "-m", "pip", "install",
                   "--disable-pip-version-check", "--only-binary=:all:", "-r", str(ROOT / "requirements-ocr.txt")]
        if args.wheelhouse:
            command.extend(["--no-index", "--find-links", str(args.wheelhouse.resolve())])
        subprocess.run(command, check=True)
    if not ocr.capabilities()["available"]:
        print(ocr._HINT, file=sys.stderr)
        return 1
    try:
        result = ocr._run(b"", check=True)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"RapidOCR {result['version']} · ONNX Runtime {result['runtime']} · CPU")
    print(f"已加载并核对 {len(result['models'])} 份本地模型。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
