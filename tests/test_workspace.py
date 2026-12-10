import pytest

from ide.agent import parse_actions, parse_edit_blocks, strip_fences, strip_think
from ide.workspace import Change, History, Workspace, WorkspaceError


def test_parse_actions_mixed():
    text = '''I'll look first.
<read path="static/app.js"/>
<search pattern='render'/>
<edit path="static/style.css">
<<<<<<< SEARCH
a
=======
b
>>>>>>> REPLACE
</edit>
<check/>
<remember>Use variables</remember>
<done>Changed it.</done>'''
    kinds = [a.kind for a in parse_actions(text)]
    assert kinds == ["read", "search", "edit", "check", "remember", "done"]
    edit = parse_actions(text)[2]
    assert edit.arg == "static/style.css"
    assert parse_edit_blocks(edit.body) == [("a", "b")]


def test_edit_blocks_empty_replace_and_multiple():
    body = "<<<<<<< SEARCH\nx\ny\n=======\n>>>>>>> REPLACE\n<<<<<<< SEARCH\nz\n=======\nw\n>>>>>>> REPLACE"
    assert parse_edit_blocks(body) == [("x\ny", ""), ("z", "w")]


def test_strip_think_and_fences():
    assert strip_think("<think>hmm</think>\n<done>x</done>") == "<done>x</done>"
    assert strip_think("reasoning...</think>answer") == "answer"
    assert strip_fences("```js\nconst a = 1;\n```") == "const a = 1;"


def test_search_replace_exact_and_fuzzy(app_copy):
    ws = Workspace(app_copy)
    ws.apply_search_replace("static/style.css", [("  --color-primary: #2563eb;", "  --color-primary: #15803d;")])
    assert "--color-primary: #15803d;" in ws.read("static/style.css")
    # wrong indentation from the model is tolerated and re-indented
    ws.apply_search_replace("server.py", [('return {"ok": True}', 'return {"ok": True, "v": 2}')])
    assert '    return {"ok": True, "v": 2}' in ws.read("server.py")


def test_search_replace_errors(app_copy):
    ws = Workspace(app_copy)
    with pytest.raises(WorkspaceError, match="not found"):
        ws.apply_search_replace("static/app.js", [("this text is not there", "x")])
    with pytest.raises(WorkspaceError, match="times|places"):
        ws.apply_search_replace("static/app.js", [("render();", "x")])


def test_protected_paths(app_copy):
    ws = Workspace(app_copy)
    for bad in ("data/tasks.json", ".agent/learnings.md", "../outside.py"):
        with pytest.raises(WorkspaceError):
            ws.write(bad, "x")


def test_history_undo(app_copy, tmp_path):
    ws = Workspace(app_copy)
    hist = History(ws, tmp_path / "hist")
    before = ws.read("static/index.html")
    c = Change(request="test")
    ws.write("static/index.html", "changed", c)
    ws.write("static/new.js", "new", c)
    c.status = "applied"
    hist.save(c)
    assert hist.diff(c)[0]["diff"]
    hist.undo(c.id)
    assert ws.read("static/index.html") == before
    assert not ws.exists("static/new.js")
    with pytest.raises(WorkspaceError):
        hist.undo(c.id)
