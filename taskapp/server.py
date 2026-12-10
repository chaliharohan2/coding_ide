"""Task Tracker backend.

A tiny FastAPI server that stores tasks in a JSON file and serves the
single-page frontend from ./static.
"""
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = Path(os.environ.get("TASKAPP_DATA_FILE", BASE_DIR / "data" / "tasks.json"))
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Task Tracker")
_lock = threading.Lock()


# ---------- storage helpers ----------

def load_tasks() -> list[dict]:
    if not DATA_FILE.exists():
        return []
    with DATA_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def save_tasks(tasks: list[dict]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(tasks, f, indent=2)
    tmp.replace(DATA_FILE)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- request models ----------

class TaskCreate(BaseModel):
    title: str


class TaskUpdate(BaseModel):
    title: str | None = None
    done: bool | None = None


# ---------- API routes ----------

@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/tasks")
def list_tasks() -> list[dict]:
    with _lock:
        return load_tasks()


@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate) -> dict:
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title cannot be empty")
    task = {
        "id": uuid.uuid4().hex[:8],
        "title": title,
        "done": False,
        "created_at": now_iso(),
    }
    with _lock:
        tasks = load_tasks()
        tasks.append(task)
        save_tasks(tasks)
    return task


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: str, body: TaskUpdate) -> dict:
    with _lock:
        tasks = load_tasks()
        for task in tasks:
            if task["id"] == task_id:
                if body.title is not None:
                    title = body.title.strip()
                    if not title:
                        raise HTTPException(status_code=400, detail="Title cannot be empty")
                    task["title"] = title
                if body.done is not None:
                    task["done"] = body.done
                save_tasks(tasks)
                return task
    raise HTTPException(status_code=404, detail="Task not found")


@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: str) -> None:
    with _lock:
        tasks = load_tasks()
        remaining = [t for t in tasks if t["id"] != task_id]
        if len(remaining) == len(tasks):
            raise HTTPException(status_code=404, detail="Task not found")
        save_tasks(remaining)


# ---------- frontend ----------

@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
