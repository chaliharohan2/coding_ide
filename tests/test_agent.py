"""End-to-end agent runs with scripted models (no GPU needed)."""
import asyncio

from ide import config
from ide.agent import Agent
from ide.app_runner import AppProcess
from ide.mock_llm import MockLLM
from ide.workspace import History, Workspace


class ScriptedLLM:
    """Replies with the given texts in order (repeating the last one)."""
    name = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    async def stream(self, messages):
        text = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        yield "content", text


def run(agent, request):
    async def go():
        return [ev async for ev in agent.run(request)]
    return asyncio.run(go())


def make_agent(app_copy, tmp_path, llm):
    ws = Workspace(app_copy)
    live = AppProcess(app_copy, 5111)
    return Agent(ws, History(ws, tmp_path / "hist"), llm, live), ws, live


def test_mock_change_is_applied_and_checked(app_copy, tmp_path):
    agent, ws, live = make_agent(app_copy, tmp_path, None)
    agent.llm = MockLLM(ws)
    try:
        events = run(agent, "Make the header green")
    finally:
        live.stop()
    final = events[-1]
    assert final["type"] == "final" and final["kind"] == "done", events
    assert "#15803d" in ws.read("static/style.css")
    assert any(e["type"] == "checks" and e["ok"] for e in events)
    assert "top bar" in (app_copy / ".agent" / "learnings.md").read_text()


def test_broken_change_is_reverted(app_copy, tmp_path):
    broken = ('<edit path="server.py">\n<<<<<<< SEARCH\ndef health() -> dict:\n=======\n'
              'def health() -> dict\n>>>>>>> REPLACE\n</edit>\n<done>ok</done>')
    agent, ws, live = make_agent(app_copy, tmp_path, ScriptedLLM([broken] + [f"<done>fixed {i}?</done>" for i in range(6)]))
    original = ws.read("server.py")
    events = run(agent, "do something")
    final = events[-1]
    assert final["kind"] == "failed"
    assert ws.read("server.py") == original  # rolled back
    assert sum(1 for e in events if e["type"] == "checks") == config.MAX_FIX_ATTEMPTS + 1


def test_bad_search_is_reported_back_to_model(app_copy, tmp_path):
    bad = '<edit path="static/app.js">\n<<<<<<< SEARCH\nnot in file\n=======\nx\n>>>>>>> REPLACE\n</edit>'
    llm = ScriptedLLM([bad, "<done>Nothing needed changing.</done>"])
    agent, ws, live = make_agent(app_copy, tmp_path, llm)
    events = run(agent, "x")
    assert events[-1]["kind"] == "done"
    assert llm.calls == 2


def test_plain_answer(app_copy, tmp_path):
    agent, ws, live = make_agent(app_copy, tmp_path, ScriptedLLM(["Tasks are stored in a file."]))
    events = run(agent, "how are tasks stored?")
    assert events[-1] == {"type": "final", "kind": "answer", "text": "Tasks are stored in a file."}


def test_copied_placeholder_is_rejected(app_copy, tmp_path):
    copied = '<write path="NEW_FILE">\n(the complete file content)\n</write>'
    llm = ScriptedLLM([copied, "<done>ok</done>"])
    agent, ws, live = make_agent(app_copy, tmp_path, llm)
    files_before = ws.list_files()
    events = run(agent, "x")
    assert ws.list_files() == files_before
    assert llm.calls == 2 and events[-1]["kind"] == "done"


def test_search_keyword_optional():
    from ide.agent import parse_edit_blocks
    assert parse_edit_blocks("<<<<<<<\nold\n=======\nnew\n>>>>>>> REPLACE") == [("old", "new")]


def test_stuck_model_stops_early(app_copy, tmp_path):
    llm = ScriptedLLM(['<read path="server.py"/>'])  # same reply forever
    agent, ws, live = make_agent(app_copy, tmp_path, llm)
    events = run(agent, "x")
    assert events[-1]["kind"] == "failed"
    assert llm.calls == 3


def test_cancel_mid_request_reverts(app_copy, tmp_path):
    edit = ('<edit path="static/style.css">\n<<<<<<< SEARCH\n  --color-primary: #2563eb;\n=======\n'
            '  --color-primary: #000000;\n>>>>>>> REPLACE\n</edit>')
    agent, ws, live = make_agent(app_copy, tmp_path, ScriptedLLM([edit, '<read path="server.py"/>']))
    before = ws.read("static/style.css")

    async def go():
        gen = agent.run("x")
        async for ev in gen:
            if ev["type"] == "file_changed":
                assert ws.read("static/style.css") != before
                await gen.aclose()  # what happens when the browser disconnects
                break
    asyncio.run(go())
    assert ws.read("static/style.css") == before


def test_empty_reply_is_retried(app_copy, tmp_path):
    llm = ScriptedLLM(["", "<done>Tasks are kept in a file.</done>"])
    agent, ws, live = make_agent(app_copy, tmp_path, llm)
    events = run(agent, "how are tasks stored?")
    assert events[-1]["text"] == "Tasks are kept in a file." and llm.calls == 2
