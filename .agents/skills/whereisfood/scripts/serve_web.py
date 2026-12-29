#!/usr/bin/env python3
"""Self-bootstrapping launcher for the local Dianping-style WhereIsFood website."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def ensure_environment() -> Path:
    script_dir = Path(__file__).resolve().parent
    setup_sh = script_dir / "setup.sh"
    runtime_dir = Path(os.environ.get("WHEREISFOOD_HOME", Path.home() / ".whereisfood")).expanduser()
    venv_python = runtime_dir / "venv" / "bin" / "python"
    stamp_file = runtime_dir / ".env_ready"

    if not venv_python.exists() or not stamp_file.exists():
        subprocess.run(["bash", str(setup_sh)], check=True)

    return venv_python


def main() -> int:
    venv_python = ensure_environment()
    cmd = [str(venv_python), "-m", "whereisfood.cli", "serve", *sys.argv[1:]]
    proc = subprocess.run(cmd)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
