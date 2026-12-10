"""Smoke test for the Task Tracker.

Run against a running instance:  APP_URL=http://127.0.0.1:5002 python smoke_test.py
Exits 0 on success, 1 with a readable message on failure.
Uses only the Python standard library.
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("APP_URL", "http://127.0.0.1:5002").rstrip("/")


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            raw = res.read().decode()
            return res.status, (json.loads(raw) if raw and "json" in res.headers.get("Content-Type", "") else raw)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def check(cond: bool, msg: str) -> None:
    if not cond:
        print("SMOKE TEST FAILED:", msg)
        sys.exit(1)
    print("ok -", msg)


status, body = call("GET", "/")
check(status == 200 and "<html" in str(body).lower(), "home page loads")

status, body = call("GET", "/api/tasks")
check(status == 200 and isinstance(body, list), "GET /api/tasks returns a list")
before = len(body)

status, task = call("POST", "/api/tasks", {"title": "Smoke test task"})
check(status in (200, 201) and isinstance(task, dict) and task.get("title") == "Smoke test task",
      f"POST /api/tasks creates a task (got {status}: {task})")
tid = task["id"]

status, body = call("GET", "/api/tasks")
check(len(body) == before + 1, "new task appears in the list")

status, upd = call("PATCH", f"/api/tasks/{tid}", {"done": True})
check(status == 200 and upd.get("done") is True, f"PATCH marks task done (got {status}: {upd})")

status, _ = call("POST", "/api/tasks", {"title": "   "})
check(status == 400, "empty title is rejected with 400")

status, _ = call("DELETE", f"/api/tasks/{tid}")
check(status in (200, 204), "DELETE removes the task")

status, body = call("GET", "/api/tasks")
check(len(body) == before, "task is gone after delete")

print("ALL SMOKE TESTS PASSED")
