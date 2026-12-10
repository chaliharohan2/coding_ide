"""IDE web server.

Serves the IDE page, the chat endpoint (streamed), file / history /
knowledge APIs, and a same-origin proxy to the running app at /preview/ so
the IDE can show the app and let the user point at elements in it.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import checks, config
from .agent import Agent
from .app_runner import AppProcess
from .llm import make_llm
from .workspace import Change, History, Workspace, WorkspaceError

STATIC = Path(__file__).parent / "static"

ws = Workspace(config.APP_DIR)
history = History(ws, config.HISTORY_DIR)
live_app = AppProcess(config.APP_DIR, config.APP_PORT, name="live")
llm = make_llm(ws)
agent = Agent(ws, history, llm, live_app)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(live_app.restart)
    yield
    live_app.stop()


app = FastAPI(title="Local Maintenance IDE", lifespan=lifespan)
app.mount("/ide-static", StaticFiles(directory=STATIC), name="ide-static")


def bad_request(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status() -> dict:
    return {
        "app": {"running": live_app.running(), "url": live_app.url, "dir": str(config.APP_DIR)},
        "model": await llm.ping(),
        "provider": config.LLM_PROVIDER,
        "busy": agent.lock.locked(),
    }


# ---------------------------------------------------------------- chat

class ChatBody(BaseModel):
    message: str
    pointed: dict | None = None


@app.post("/api/chat")
async def chat(body: ChatBody) -> StreamingResponse:
    if agent.lock.locked():
        raise HTTPException(status_code=409, detail="The assistant is still working on the previous request.")

    async def events():
        async with agent.lock:
            try:
                async for ev in agent.run(body.message, body.pointed):
                    yield f"data: {json.dumps(ev)}\n\n"
            except Exception as e:  # already reported by the agent; keep the stream well-formed
                yield f"data: {json.dumps({'type': 'error', 'text': repr(e)})}\n\n"
            yield "data: {\"type\": \"end\"}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/reset")
def chat_reset() -> dict:
    agent.conversation.clear()
    return {"ok": True}


# ---------------------------------------------------------------- files (developer view)

@app.get("/api/files")
def files() -> dict:
    return {"files": ws.list_files(), "read_only_prefixes": [".agent/", "data/"]}


@app.get("/api/file")
def read_file(path: str) -> dict:
    try:
        return {"path": path, "content": ws.read(path)}
    except WorkspaceError as e:
        raise bad_request(e)


class FileBody(BaseModel):
    path: str
    content: str


@app.put("/api/file")
async def write_file(body: FileBody) -> dict:
    """A developer edits a file by hand. Recorded in history so it can be undone too."""
    change = Change(request=f"Manual edit of {body.path} (developer)")
    try:
        ws.write(body.path, body.content, change)
    except WorkspaceError as e:
        raise bad_request(e)
    report, _ = await asyncio.to_thread(checks.run_all, ws)
    change.status = "applied"
    change.summary = "Edited by hand in the Code view." + ("" if report.ok else " Checks failed!")
    history.save(change)
    await asyncio.to_thread(live_app.restart)
    return {"ok": report.ok, "checks": report.to_list(), "change_id": change.id}


# ---------------------------------------------------------------- history / undo / feedback

@app.get("/api/history")
def list_history() -> dict:
    return {"changes": history.list()}


@app.get("/api/history/{change_id}")
def change_detail(change_id: str) -> dict:
    try:
        c = history.load(change_id)
    except WorkspaceError as e:
        raise bad_request(e)
    d = c.to_dict()
    d.pop("originals")
    d["diffs"] = history.diff(c)
    return d


@app.post("/api/history/{change_id}/undo")
async def undo(change_id: str) -> dict:
    if agent.lock.locked():
        raise HTTPException(status_code=409, detail="Wait until the assistant has finished.")
    try:
        c = history.undo(change_id)
    except WorkspaceError as e:
        raise bad_request(e)
    await asyncio.to_thread(live_app.restart)
    agent.conversation.append({"role": "user", "content": f"(The user undid the change: {c.request})"})
    agent.conversation.append({"role": "assistant", "content": "<done>Understood, that change was undone.</done>"})
    return {"ok": True}


class FeedbackBody(BaseModel):
    value: str  # "up" | "down"
    comment: str | None = None


@app.post("/api/history/{change_id}/feedback")
def feedback(change_id: str, body: FeedbackBody) -> dict:
    try:
        c = history.load(change_id)
    except WorkspaceError as e:
        raise bad_request(e)
    c.feedback = body.value
    history.save(c)
    if body.comment:
        agent.add_learning(body.comment, source="user")
    return {"ok": True}


# ---------------------------------------------------------------- knowledge pack

@app.get("/api/knowledge")
def get_knowledge() -> dict:
    def rd(name: str) -> str:
        p = config.APP_DIR / ".agent" / name
        return p.read_text(encoding="utf-8") if p.exists() else ""
    return {"guide": rd("PROJECT_GUIDE.md"), "learnings": rd("learnings.md")}


class KnowledgeBody(BaseModel):
    guide: str | None = None
    learnings: str | None = None


@app.put("/api/knowledge")
def put_knowledge(body: KnowledgeBody) -> dict:
    d = config.APP_DIR / ".agent"
    d.mkdir(exist_ok=True)
    if body.guide is not None:
        (d / "PROJECT_GUIDE.md").write_text(body.guide, encoding="utf-8")
    if body.learnings is not None:
        (d / "learnings.md").write_text(body.learnings, encoding="utf-8")
    return {"ok": True}


# ---------------------------------------------------------------- app control

@app.post("/api/app/restart")
async def restart_app() -> dict:
    ok = await asyncio.to_thread(live_app.restart)
    return {"ok": ok, "logs": live_app.tail()}


@app.get("/api/app/logs")
def app_logs() -> dict:
    return {"logs": live_app.tail(200)}


@app.post("/api/checks")
async def run_checks() -> dict:
    report, logs = await asyncio.to_thread(checks.run_all, ws)
    return {"ok": report.ok, "results": report.to_list()}


# ---------------------------------------------------------------- preview proxy

HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-authenticate", "host", "content-length", "content-encoding"}
_client = httpx.AsyncClient(timeout=30)


@app.api_route("/preview/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def preview(path: str, request: Request) -> Response:
    url = f"{live_app.url}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP and k.lower() != "accept-encoding"}
    try:
        r = await _client.request(request.method, url, params=request.query_params,
                                  content=await request.body(), headers=headers)
    except httpx.HTTPError:
        return Response(
            "<html><body style='font-family:sans-serif;padding:40px;color:#64748b'>"
            "<h2>The app is restarting…</h2><p>This page will refresh in a moment.</p>"
            "<script>setTimeout(()=>location.reload(),1500)</script></body></html>",
            status_code=503, media_type="text/html")
    out_headers = {k: v for k, v in r.headers.items() if k.lower() not in HOP}
    out_headers["cache-control"] = "no-store"
    return Response(r.content, status_code=r.status_code, headers=out_headers)
