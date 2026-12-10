"""A scripted stand-in for the real model (LLM_PROVIDER=mock).

It speaks the same text protocol as a real model, so the whole pipeline
(edits, checks, self-repair, undo, preview reload) can be demoed and tested
without a GPU. It only understands a handful of requests.
"""
from __future__ import annotations

import asyncio
import re
from typing import AsyncIterator

COLORS = {
    "red": "#b91c1c", "green": "#15803d", "blue": "#1d4ed8", "purple": "#6d28d9", "orange": "#c2410c",
    "teal": "#0f766e", "pink": "#be185d", "black": "#000000", "grey": "#475569", "gray": "#475569",
    "dark": "#0f172a", "navy": "#1e3a8a", "yellow": "#a16207",
}


class MockLLM:
    name = "mock (scripted demo model)"

    def __init__(self, workspace):
        self.ws = workspace

    async def stream(self, messages: list[dict]) -> AsyncIterator[tuple[str, str]]:
        text = self._reply(messages)
        for i in range(0, len(text), 24):
            await asyncio.sleep(0.01)
            yield "content", text[i:i + 24]

    async def ping(self) -> dict:
        return {"ok": True, "model": self.name, "url": "(built in)"}

    # ------------------------------------------------------------------
    def _reply(self, messages: list[dict]) -> str:
        last = messages[-1]["content"]
        request = next(m["content"] for m in reversed(messages)
                       if m["role"] == "user" and m["content"].startswith("User request:"))
        req = request.split("\n", 2)[1].lower()

        if "checks FAILED" in last and "SyntaxError" in last:
            js = self.ws.read("static/app.js")
            broken = re.search(r"^function render\(\) \{\{\n", js, re.M)
            if broken:
                return ("The check found a syntax error I introduced. Fixing it.\n"
                        "<edit path=\"static/app.js\">\n<<<<<<< SEARCH\nfunction render() {{\n=======\n"
                        "function render() {\n>>>>>>> REPLACE\n</edit>\n"
                        "<done>Done — the app was tested and everything still works.</done>")
        if last.startswith("Results of your actions") or "checks FAILED" in last:
            if "ERROR" in last:
                return "<done>I couldn't apply that change.</done>"
            return "<done>All done.</done>"

        if "break" in req and "test" in req:
            js = self.ws.read("static/app.js")
            return ("I'll make a deliberately broken edit to test the safety checks.\n"
                    "<edit path=\"static/app.js\">\n<<<<<<< SEARCH\nfunction render() {\n=======\n"
                    "function render() {{\n>>>>>>> REPLACE\n</edit>\n"
                    "<done>Test change made.</done>") if "function render() {\n" in js else "<done>Nothing to break.</done>"

        color = next((c for c in COLORS if re.search(rf"\b{c}\b", req)), None)
        if color and ("header" in req or "top" in req or "banner" in req or "colour" in req or "color" in req):
            css = self.ws.read("static/style.css")
            m = re.search(r"^\s*--color-header-bg: [^;]+;$", css, re.M)
            if m:
                line = m.group(0)
                new = re.sub(r"#[0-9a-fA-F]{3,8}", COLORS[color], line)
                return (f"I'll change the header background colour variable to {color}.\n"
                        f"<edit path=\"static/style.css\">\n<<<<<<< SEARCH\n{line}\n=======\n{new}\n"
                        f">>>>>>> REPLACE\n</edit>\n"
                        f"<remember>When users say 'the top bar' or 'banner' they mean the app header (.app-header).</remember>\n"
                        f"<done>The bar at the top of the app is now {color}.</done>")

        m = re.search(r"(?:rename|call|title)[^\"']*[\"']([^\"']+)[\"']", request, re.I)
        if m:
            new_title = m.group(1)
            html = self.ws.read("static/index.html")
            h1 = re.search(r"<h1>(.*?)</h1>", html).group(0)
            t = re.search(r"<title>(.*?)</title>", html).group(0)
            return (f"I'll update the page title and heading.\n<edit path=\"static/index.html\">\n"
                    f"<<<<<<< SEARCH\n  {t}\n=======\n  <title>{new_title}</title>\n>>>>>>> REPLACE\n"
                    f"<<<<<<< SEARCH\n    {h1}\n=======\n    <h1>{new_title}</h1>\n>>>>>>> REPLACE\n</edit>\n"
                    f"<done>The app is now called “{new_title}”. You'll see the new name at the top of the page "
                    f"and in the browser tab.</done>")

        if "how" in req and ("work" in req or "store" in req or "saved" in req):
            return ("<done>Tasks are saved in a file on the server, so they are still there after a restart. "
                    "You can add a task, tick it off when it's done, delete it, and filter to see only "
                    "to-do or finished tasks.</done>")

        return ("<ask>I'm the demo model, so I only understand a few requests, for example: "
                "“make the header green”, “rename the app to 'Team Board'”, “how does saving work?” or "
                "“break the app as a test”. Connect the real local model for anything else.</ask>")
