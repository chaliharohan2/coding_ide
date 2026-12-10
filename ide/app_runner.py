"""Starts, stops and restarts the application being maintained."""
from __future__ import annotations

import collections
import os
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from . import config


class AppProcess:
    def __init__(self, app_dir: Path, port: int, data_file: Path | None = None, name: str = "app"):
        self.app_dir = app_dir
        self.port = port
        self.data_file = data_file
        self.name = name
        self.proc: subprocess.Popen | None = None
        self.logs: collections.deque[str] = collections.deque(maxlen=300)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self.stop()
        if _port_in_use(self.port):
            self.logs.clear()
            self.logs.append(f"ERROR: port {self.port} is already used by another program "
                             f"(is another copy of the IDE or the app still running?)")
            return
        cmd = config.APP_CMD.format(python=shlex.quote(sys.executable), port=self.port)
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
        if self.data_file:
            env["TASKAPP_DATA_FILE"] = str(self.data_file)
        self.logs.clear()
        self.proc = subprocess.Popen(
            shlex.split(cmd), cwd=self.app_dir, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout
        for line in proc.stdout:
            self.logs.append(line.rstrip())

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait_healthy(self, timeout: float = 20) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.running():
                return False
            for path in ("/api/health", "/"):
                try:
                    with urllib.request.urlopen(self.url + path, timeout=2) as r:
                        if r.status < 500:
                            return True
                except Exception:
                    pass
            time.sleep(0.3)
        return False

    def restart(self) -> bool:
        self.start()
        return self.wait_healthy()

    def tail(self, n: int = 40) -> str:
        return "\n".join(list(self.logs)[-n:])


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0
