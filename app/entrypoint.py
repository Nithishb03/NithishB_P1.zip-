"""PID-1 supervisor that forwards shutdown signals and lets test hooks SIGKILL Uvicorn."""
from __future__ import annotations
import signal
import subprocess
import sys


def main() -> None:
    child=subprocess.Popen([
        "uvicorn","app.main:app","--host","0.0.0.0","--port","8000"
    ])

    def forward(signum, _frame):
        if child.poll() is None:
            child.send_signal(signum)

    signal.signal(signal.SIGTERM,forward)
    signal.signal(signal.SIGINT,forward)
    code=child.wait()
    if code < 0:
        code=128+(-code)
    raise SystemExit(code)


if __name__=="__main__":
    main()
