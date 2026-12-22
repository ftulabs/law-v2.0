"""Start the dashboard against the local demo database, without touching `.env`.

`DATABASE_URL` set in this process wins over `.env`, so the everyday database
(`outputs/veritrade.db`) is never opened. Sign-in stays ON, because the point of the demo is
to show the researcher and the administrator interfaces; the account details are in
`outputs/demo/ACCOUNTS.txt` (gitignored, like the database).

    python tools/run_demo.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "outputs" / "demo" / "veritrade_demo.db"
PORT = "8611"


def main() -> None:
    if not DB.exists():
        sys.exit(f"Demo database not found: {DB}")
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{DB.as_posix()}", AUTH_ENABLED="true")
    cmd = [sys.executable, "-m", "streamlit", "run", "frontend/app.py",
           "--server.port", PORT, "--server.headless", "true"]
    try:
        sys.exit(subprocess.call(cmd, cwd=ROOT, env=env))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
