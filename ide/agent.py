"""The maintenance agent.

The model talks to the IDE with a small text protocol (XML-like tags, with
aider-style SEARCH/REPLACE blocks for edits). It does not rely on the
server's native tool-calling support, so it works with any OpenAI-compatible
endpoint, including a vLLM started without --enable-auto-tool-choice.

Flow for one user request:
  1. build the prompt: project guide + learnings + file list + source code
  2. loop: model replies with actions -> IDE executes them -> results go back
  3. on <done>, the IDE runs the automatic checks; failures go back to the
     model to fix (up to MAX_FIX_ATTEMPTS), after that the change is reverted
  4. on success the live app is restarted and the preview reloads
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import AsyncIterator

from . import checks, config
from .app_runner import AppProcess
from .llm import LLM, LLMError
from .workspace import Change, History, Workspace, WorkspaceError

# ---------------------------------------------------------------- protocol

ACTION_RE = re.compile(
    r"<(?P<simple>read|search)\s+(?:path|pattern)\s*=\s*(?P<q>[\"'])(?P<arg>.*?)(?P=q)\s*/?>(?:\s*</(?P=simple)>)?"
    r"|<(?P<block>edit|write)\s+path\s*=\s*[\"'](?P<path>[^\"']+)[\"']\s*>(?P<body>.*?)</(?P=block)\s*>"
    r"|<(?P<check>check)\s*/?>(?:\s*</check>)?"
    r"|<(?P<textual>remember|ask|done)>(?P<text>.*?)</(?P=textual)\s*>",
    re.S,
)
SR_RE = re.compile(
    r"<{5,9}[ \t]*(?:SEARCH)?[ \t]*\n(?P<search>.*?)\n?={5,9}[ \t]*\n(?P<replace>.*?)\n?>{5,9}\s*REPLACE",
    re.S,
)
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


@dataclass
class Action:
    kind: str  # read | search | edit | write | check | remember | ask | done
    arg: str = ""
    body: str = ""


def strip_think(text: str) -> str:
    text = THINK_RE.sub("", text)
    if "</think>" in text:  # opening tag was in the prompt template
        text = text.split("</think>", 1)[1]
    return text.strip()


def parse_actions(text: str) -> list[Action]:
    actions = []
    for m in ACTION_RE.finditer(text):
        if m.group("simple"):
            actions.append(Action(m.group("simple"), m.group("arg")))
        elif m.group("block"):
            actions.append(Action(m.group("block"), m.group("path").strip(), m.group("body")))
        elif m.group("check"):
            actions.append(Action("check"))
        else:
            actions.append(Action(m.group("textual"), body=m.group("text").strip()))
    return actions


def parse_edit_blocks(body: str) -> list[tuple[str, str]]:
    return [(m.group("search"), m.group("replace")) for m in SR_RE.finditer(body)]


def strip_fences(body: str) -> str:
    """Remove a ```lang ... ``` wrapper the model may put around a whole file."""
    b = body.strip("\n")
    m = re.match(r"^\s*```[\w.+-]*\s*\n(.*)\n\s*```\s*$", b, re.S)
    return m.group(1) if m else b


LANG = {".py": "python", ".js": "javascript", ".html": "html", ".css": "css", ".json": "json", ".md": "markdown"}


def fence(rel: str, content: str) -> str:
    ext = "." + rel.rsplit(".", 1)[-1] if "." in rel else ""
    return f"```{LANG.get(ext, '')}\n{content.rstrip()}\n```"


PROTOCOL = """\
# How you work
You work in steps. In each reply write ONE short sentence saying what you will do, then the actions,
using exactly these tags (do not put them inside ``` code fences).
FILE, NEW_FILE, TEXT and the (...) parts are placeholders: replace them with real values.

<read path="FILE"/>
    Show the current content of a file.
<search pattern="TEXT"/>
    Search all source files. Returns matching lines.
<edit path="FILE">
<<<<<<< SEARCH
(exact lines currently in the file)
=======
(the new lines)
>>>>>>> REPLACE
</edit>
    Change part of a file. Put several SEARCH/REPLACE blocks in one <edit> to change several places.
<write path="NEW_FILE">
(the complete file content)
</write>
    Create a new file (or completely rewrite a very small one). Only when the request needs a new file.
<check/>
    Run the automatic checks now (syntax, smoke test, browser errors).
<remember>(one short rule)</remember>
    Save a lesson for future requests: when the user corrects you, states a preference,
    or you discover something non-obvious about this codebase.
<ask>(question)</ask>
    Ask the user ONE simple question when the request is genuinely unclear. Ask BEFORE editing.
<done>(summary)</done>
    Finish. The summary is read by a NON-technical business user: 1-3 short, friendly sentences
    about what changed in the app. No code, no file names, no jargon.

# Rules
- SEARCH text must be copied character-for-character from the current file (same indentation)
  and must match exactly one place. Keep each SEARCH block small: just enough lines to be unique.
- After your actions you will receive their results. Never invent results.
- When you are confident, you may do all edits and <done> in the same reply. The IDE runs the
  checks when you say <done>; if a check fails you get the errors and must fix them.
- If the user only asks a question about the app, answer it inside <done>...</done> without editing.
- Follow the project guide's coding style and keep changes minimal.
- Never edit files under data/ or .agent/.
"""


def build_system_prompt(ws: Workspace) -> str:
    guide_p = ws.root / ".agent" / "PROJECT_GUIDE.md"
    learn_p = ws.root / ".agent" / "learnings.md"
    guide = guide_p.read_text(encoding="utf-8") if guide_p.exists() else "(no project guide yet)"
    learnings = learn_p.read_text(encoding="utf-8") if learn_p.exists() else "(none yet)"

    files = ws.source_files()
    parts = [
        "You are the maintenance assistant for ONE specific application, described below. "
        "Business users (not programmers) ask you to fix problems or change the app in everyday words. "
        "You turn that into careful, minimal, working code changes, and explain the result in plain language.",
        "# Project guide\n" + guide,
        "# Learnings from previous work (follow these)\n" + learnings,
        "# Files\n" + "\n".join(f"- {f}" for f in files),
    ]
    sources = [(f, ws.read(f)) for f in files]
    if sum(len(c) for _, c in sources) <= config.INLINE_SOURCE_BUDGET:
        code = "\n\n".join(f"### {f}\n{fence(f, c)}" for f, c in sources)
        parts.append(
            "# Current source code (as it was at the start of this request; "
            "after you edit a file, <read> it again if you need its latest content)\n\n" + code
        )
    else:
        parts.append("# Source code\nThe code is too large to include here. Use <read> and <search>.")
    parts.append(PROTOCOL)
    return "\n\n".join(parts)


def user_message(request: str, pointed: dict | None) -> str:
    msg = f"User request:\n{request.strip()}"
    if pointed:
        msg += (
            "\n\nThe user pointed at this element on the page (CSS selector: "
            f"`{pointed.get('selector', '?')}`):\n```html\n{pointed.get('html', '')[:1500]}\n```"
        )
        if pointed.get("text"):
            msg += f"\nIts visible text: {pointed['text'][:300]!r}"
    return msg


PLACEHOLDER_ARGS = {"FILE", "NEW_FILE", "TEXT"}


def _is_placeholder(a: Action) -> bool:
    body = a.body.strip()
    return a.arg in PLACEHOLDER_ARGS or (body.startswith("(") and body.endswith(")") and
                                          body[1:-1] in ("the complete file content", "one short rule",
                                                         "question", "summary"))


# ---------------------------------------------------------------- the agent

class Agent:
    def __init__(self, ws: Workspace, history: History, llm: LLM, live_app: AppProcess):
        self.ws = ws
        self.history = history
        self.llm = llm
        self.live_app = live_app
        self.conversation: list[dict] = []  # condensed earlier turns: request + outcome
        self.lock = asyncio.Lock()

    # -- helpers ---------------------------------------------------------
    def add_learning(self, text: str, source: str = "assistant") -> None:
        p = self.ws.root / ".agent" / "learnings.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        existing = p.read_text(encoding="utf-8") if p.exists() else "# Learnings\n"
        line = " ".join(text.split())
        if line and line not in existing:
            if not existing.endswith("\n"):
                existing += "\n"
            p.write_text(existing + f"- {line}\n", encoding="utf-8")

    def _log_interaction(self, change: Change, messages: list[dict], outcome: str) -> None:
        """Every interaction is kept: this is the raw material for fine-tuning later."""
        path = self.history.dir.parent / "interactions.jsonl"
        rec = {"change_id": change.id, "time": time.time(), "outcome": outcome,
               "model": getattr(self.llm, "name", "?"), "messages": messages}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    async def _run_checks(self) -> tuple[checks.CheckReport, str]:
        return await asyncio.to_thread(checks.run_all, self.ws)

    # -- main loop --------------------------------------------------------
    async def run(self, request: str, pointed: dict | None = None) -> AsyncIterator[dict]:
        change = Change(request=request)
        messages = [{"role": "system", "content": build_system_prompt(self.ws)}]
        messages += self.conversation[-8:]
        messages.append({"role": "user", "content": user_message(request, pointed)})
        fix_attempts = 0
        repeats = 0
        last_reply = None
        outcome = "unfinished"

        try:
            for step in range(config.MAX_STEPS):
                yield {"type": "status", "text": "Thinking…" if step == 0 else "Working…"}
                raw = ""
                async for kind, delta in self.llm.stream(messages):
                    if kind == "reasoning":
                        yield {"type": "reasoning", "text": delta}
                    else:
                        raw += delta
                        yield {"type": "token", "text": delta}
                yield {"type": "turn_end"}
                reply = strip_think(raw)
                repeats = repeats + 1 if reply == last_reply else 0
                last_reply = reply
                if repeats >= 2:  # the model is stuck in a loop: stop wasting the user's time
                    break
                messages.append({"role": "assistant", "content": reply})
                actions = parse_actions(reply)

                if not actions:
                    if not reply:
                        messages.append({"role": "user", "content": "Your reply was empty. Please answer the request."})
                        continue
                    if change.originals:
                        messages.append({"role": "user", "content":
                                         "I found no action tags in your reply. If the work is finished, reply "
                                         "with <done>summary</done>; otherwise continue with actions."})
                        continue
                    # a plain conversational answer
                    outcome = "answer"
                    yield {"type": "final", "kind": "answer", "text": reply}
                    self._remember_turn(request, reply)
                    return

                results: list[str] = []
                finished = None
                for a in actions:
                    ok, result, event = await self._execute(a, change)
                    if event:
                        yield event
                    if a.kind in ("done", "ask"):
                        finished = a
                        break
                    results.append(result)
                    if not ok:
                        results.append("Stopped here: the remaining actions in your reply were NOT executed. "
                                       "Fix the problem above and continue.")
                        break

                if finished is not None:
                    # -- the model wants to finish: validate first
                    if change.originals:
                        yield {"type": "status", "text": "Checking the app still works…"}
                        report, _ = await self._run_checks()
                        yield {"type": "checks", "ok": report.ok, "results": report.to_list()}
                        if not report.ok:
                            fix_attempts += 1
                            if fix_attempts > config.MAX_FIX_ATTEMPTS:
                                self.history.revert_files(change)
                                change.status = "failed"
                                self.history.save(change)
                                outcome = "failed"
                                yield {"type": "final", "kind": "failed", "change_id": change.id,
                                       "text": "Sorry, I couldn't make this change without breaking something, "
                                               "so I've put everything back the way it was. Nothing in the app "
                                               "has changed. You could try describing it differently, or ask "
                                               "your developer to take a look."}
                                return
                            results.append("The automatic checks FAILED, so the change is not finished:\n"
                                           + report.for_model()
                                           + "\nFix the cause, then finish again with <done>.")
                            messages.append({"role": "user", "content": "\n\n".join(results)})
                            continue
                        await asyncio.to_thread(self.live_app.restart)
                        change.status = "applied"
                    change.summary = finished.body
                    if change.originals:
                        self.history.save(change)
                    outcome = finished.kind
                    yield {"type": "final", "kind": finished.kind, "text": finished.body,
                           "change_id": change.id if change.originals else None,
                           "files": sorted(change.originals), "reload": bool(change.originals)}
                    self._remember_turn(request, finished.body)
                    return

                messages.append({"role": "user", "content": "Results of your actions:\n\n" + "\n\n".join(results)})

            # ran out of steps, or the model got stuck repeating itself
            outcome = "stuck" if repeats >= 2 else "out_of_steps"
            if change.originals:
                self.history.revert_files(change)
                change.status = "failed"
                self.history.save(change)
            yield {"type": "final", "kind": "failed", "change_id": change.id if change.originals else None,
                   "text": "Sorry, I couldn't work out how to do this, so I've left the app exactly as it was. "
                           "Try breaking the request into smaller pieces, or describe it differently."}
        except LLMError as e:
            outcome = "llm_error"
            yield {"type": "error", "text": f"I can't reach the AI model right now. ({e}) The app was left unchanged."}
        except Exception as e:
            outcome = "crash"
            yield {"type": "error", "text": f"Something went wrong in the IDE: {e!r}. The app was left unchanged."}
            raise
        finally:
            # Never leave the app half-edited: covers errors, crashes and the user closing the
            # page mid-request (which cancels this generator without an Exception).
            if change.status == "in_progress" and change.originals:
                self.history.revert_files(change)
                if outcome == "unfinished":
                    outcome = "cancelled"
            self._log_interaction(change, messages, outcome)

    def _remember_turn(self, request: str, answer: str) -> None:
        self.conversation += [
            {"role": "user", "content": f"(Earlier request) {request}"},
            {"role": "assistant", "content": f"<done>{answer}</done>"},
        ]

    async def _execute(self, a: Action, change: Change) -> tuple[bool, str, dict | None]:
        """Returns (ok, result text for the model, event for the UI)."""
        if _is_placeholder(a):
            return False, ("ERROR: that action still contains the placeholder from the instructions "
                           "(FILE / NEW_FILE / TEXT / '(...)'). Use real file names and real content."), None
        try:
            if a.kind == "read":
                content = self.ws.read(a.arg)
                rel = self.ws.rel(self.ws.resolve(a.arg))
                return True, f"Content of {rel}:\n{fence(rel, content)}", {"type": "step", "icon": "read", "text": f"Reading {rel}"}
            if a.kind == "search":
                return True, f"Search results for {a.arg!r}:\n{self.ws.search(a.arg)}", \
                    {"type": "step", "icon": "search", "text": f"Searching for “{a.arg}”"}
            if a.kind == "edit":
                blocks = parse_edit_blocks(a.body)
                if not blocks:
                    raise WorkspaceError(f"No valid SEARCH/REPLACE blocks found in <edit path=\"{a.arg}\">. "
                                         "Use the exact <<<<<<< SEARCH / ======= / >>>>>>> REPLACE markers.")
                self.ws.apply_search_replace(a.arg, blocks, change)
                rel = self.ws.rel(self.ws.resolve(a.arg))
                return True, f"OK: applied {len(blocks)} edit(s) to {rel}.", \
                    {"type": "file_changed", "path": rel, "text": f"Editing {rel}"}
            if a.kind == "write":
                existed = self.ws.exists(a.arg)
                self.ws.write(a.arg, strip_fences(a.body), change)
                rel = self.ws.rel(self.ws.resolve(a.arg))
                return True, f"OK: wrote {rel}.", \
                    {"type": "file_changed", "path": rel, "text": f"{'Rewriting' if existed else 'Creating'} {rel}"}
            if a.kind == "check":
                report, _ = await self._run_checks()
                return report.ok, "Check results:\n" + report.for_model(), \
                    {"type": "checks", "ok": report.ok, "results": report.to_list()}
            if a.kind == "remember":
                self.add_learning(a.body)
                return True, "OK: saved to learnings.", {"type": "remember", "text": a.body}
            if a.kind in ("done", "ask"):
                return True, "", None
        except WorkspaceError as e:
            return False, f"ERROR: {e}", {"type": "step", "icon": "warn", "text": f"Retrying: {str(e)[:120]}"}
        return False, f"ERROR: unknown action {a.kind}", None
