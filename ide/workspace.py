"""Safe access to the application's files, edit application and undo history."""
from __future__ import annotations

import difflib
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import config

TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".json", ".md", ".txt", ".toml", ".yaml", ".yml"}
IGNORED_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
# The agent may read these but never write them.
READ_ONLY_PREFIXES = (".agent/", "data/")


class WorkspaceError(Exception):
    """An error the model should see and recover from."""


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()

    # ---------- paths ----------
    def resolve(self, rel: str) -> Path:
        rel = (rel or "").strip().strip("`'\"")
        if rel.startswith("./"):
            rel = rel[2:]
        if not rel:
            raise WorkspaceError("A file path is required.")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise WorkspaceError(f"Path '{rel}' is outside the project.")
        return p

    def rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.root).as_posix()

    def check_writable(self, rel: str) -> Path:
        p = self.resolve(rel)
        r = self.rel(p)
        if r.startswith(READ_ONLY_PREFIXES):
            raise WorkspaceError(
                f"'{r}' is protected and cannot be changed by the assistant "
                "(user data and the knowledge pack are read-only)."
            )
        if p.suffix not in TEXT_SUFFIXES:
            raise WorkspaceError(f"Only text source files can be written ({', '.join(sorted(TEXT_SUFFIXES))}).")
        return p

    # ---------- listing / reading ----------
    def list_files(self) -> list[str]:
        out = []
        for p in sorted(self.root.rglob("*")):
            if any(part in IGNORED_DIRS for part in p.relative_to(self.root).parts):
                continue
            if p.is_file() and p.suffix in TEXT_SUFFIXES and not p.name.endswith(".tmp"):
                out.append(self.rel(p))
        return out

    def source_files(self) -> list[str]:
        """Files the model works on (excludes knowledge pack and user data)."""
        return [f for f in self.list_files() if not f.startswith(READ_ONLY_PREFIXES)]

    def read(self, rel: str) -> str:
        p = self.resolve(rel)
        if not p.is_file():
            raise WorkspaceError(f"File '{rel}' does not exist. Existing files: {', '.join(self.source_files())}")
        return p.read_text(encoding="utf-8")

    def exists(self, rel: str) -> bool:
        try:
            return self.resolve(rel).is_file()
        except WorkspaceError:
            return False

    def search(self, pattern: str, max_hits: int = 40) -> str:
        try:
            rx = re.compile(pattern, re.IGNORECASE)
        except re.error:
            rx = re.compile(re.escape(pattern), re.IGNORECASE)
        hits = []
        for f in self.source_files():
            for i, line in enumerate(self.read(f).splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f}:{i}: {line.strip()[:160]}")
                    if len(hits) >= max_hits:
                        return "\n".join(hits) + "\n(more results truncated)"
        return "\n".join(hits) or "No matches."

    # ---------- writing ----------
    def write(self, rel: str, content: str, change: "Change | None" = None) -> None:
        p = self.check_writable(rel)
        if change is not None:
            change.remember_original(self.rel(p), p.read_text(encoding="utf-8") if p.exists() else None)
        p.parent.mkdir(parents=True, exist_ok=True)
        if content and not content.endswith("\n"):
            content += "\n"
        p.write_text(content, encoding="utf-8")

    def apply_search_replace(self, rel: str, blocks: list[tuple[str, str]], change: "Change | None" = None) -> str:
        """Apply SEARCH/REPLACE blocks to a file. All-or-nothing. Returns new content."""
        p = self.check_writable(rel)
        if not p.exists():
            raise WorkspaceError(f"File '{rel}' does not exist. Use <write> to create a new file.")
        text = p.read_text(encoding="utf-8")
        for n, (search, replace) in enumerate(blocks, 1):
            text = _replace_once(text, search, replace, rel, n)
        self.write(rel, text, change)
        return text


def _replace_once(text: str, search: str, replace: str, rel: str, n: int) -> str:
    if search.strip() == "":
        raise WorkspaceError(f"Edit block {n} for {rel}: SEARCH section is empty. Copy the exact lines to replace.")
    # 1) exact match
    count = text.count(search)
    if count == 1:
        return text.replace(search, replace, 1)
    if count > 1:
        raise WorkspaceError(
            f"Edit block {n} for {rel}: the SEARCH text appears {count} times. "
            "Include more surrounding lines so it matches exactly once."
        )
    # 2) line-based match ignoring trailing whitespace, then ignoring indentation
    lines = text.splitlines(keepends=True)
    s_lines = search.strip("\n").splitlines()
    for norm in (str.rstrip, str.strip):
        target = [norm(l) for l in s_lines]
        matches = [
            i for i in range(len(lines) - len(target) + 1)
            if [norm(l) for l in lines[i:i + len(target)]] == target
        ]
        if len(matches) == 1:
            i = matches[0]
            new = replace.strip("\n")
            if norm is str.strip:
                new = _reindent(new, s_lines, lines[i])
            new_lines = [l + "\n" for l in new.splitlines()] if new else []
            return "".join(lines[:i] + new_lines + lines[i + len(target):])
        if len(matches) > 1:
            raise WorkspaceError(
                f"Edit block {n} for {rel}: the SEARCH text matches {len(matches)} places. Include more context."
            )
    # 3) give the model a helpful hint
    first = s_lines[0].strip() if s_lines else ""
    near = [f"  line {i + 1}: {l.rstrip()}" for i, l in enumerate(lines) if first and first[:40] in l][:5]
    hint = ("\nLines that look similar:\n" + "\n".join(near)) if near else ""
    raise WorkspaceError(
        f"Edit block {n} for {rel}: SEARCH text not found. It must be copied exactly from the current file "
        f"(use <read path=\"{rel}\"/> to see it).{hint}"
    )


def _reindent(new: str, s_lines: list[str], first_file_line: str) -> str:
    """When the model got the indentation wrong, shift the replacement to match the file."""
    def indent(s: str) -> int:
        return len(s) - len(s.lstrip(" "))
    first_search = next((l for l in s_lines if l.strip()), "")
    delta = indent(first_file_line) - indent(first_search)
    if delta == 0:
        return new
    out = []
    for l in new.splitlines():
        if not l.strip():
            out.append(l)
        elif delta > 0:
            out.append(" " * delta + l)
        else:
            out.append(l[min(-delta, indent(l)):])
    return "\n".join(out)


def unified_diff(rel: str, before: str | None, after: str | None) -> str:
    a = (before or "").splitlines(keepends=True)
    b = (after or "").splitlines(keepends=True)
    return "".join(difflib.unified_diff(a, b, f"a/{rel}", f"b/{rel}", n=3))


# ---------- change history (our tiny replacement for git) ----------

@dataclass
class Change:
    request: str
    id: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4])
    started_at: float = field(default_factory=time.time)
    originals: dict[str, str | None] = field(default_factory=dict)  # path -> content before (None = new file)
    summary: str = ""
    status: str = "in_progress"  # in_progress | applied | reverted | failed
    feedback: str | None = None  # "up" | "down"

    def remember_original(self, rel: str, content: str | None) -> None:
        self.originals.setdefault(rel, content)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "request": self.request, "started_at": self.started_at,
            "originals": self.originals, "summary": self.summary,
            "status": self.status, "feedback": self.feedback,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Change":
        c = cls(request=d["request"])
        c.__dict__.update({k: d[k] for k in d if k in c.__dict__})
        return c


class History:
    def __init__(self, ws: Workspace, directory: Path):
        self.ws = ws
        self.dir = directory / "changes"
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, change: Change) -> None:
        (self.dir / f"{change.id}.json").write_text(json.dumps(change.to_dict(), indent=1), encoding="utf-8")

    def load(self, change_id: str) -> Change:
        p = self.dir / f"{change_id}.json"
        if not p.exists():
            raise WorkspaceError(f"Unknown change {change_id}")
        return Change.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def list(self) -> list[dict]:
        items = []
        for p in sorted(self.dir.glob("*.json"), reverse=True):
            d = json.loads(p.read_text(encoding="utf-8"))
            d["files"] = sorted(d.pop("originals").keys())
            items.append(d)
        return items

    def diff(self, change: Change) -> list[dict]:
        out = []
        for rel, before in sorted(change.originals.items()):
            p = self.ws.root / rel
            after = p.read_text(encoding="utf-8") if p.exists() else None
            out.append({"path": rel, "diff": unified_diff(rel, before, after), "new": before is None})
        return out

    def revert_files(self, change: Change) -> list[str]:
        """Put every file touched by `change` back the way it was."""
        restored = []
        for rel, before in change.originals.items():
            p = self.ws.root / rel
            if before is None:
                if p.exists():
                    p.unlink()
            else:
                p.write_text(before, encoding="utf-8")
            restored.append(rel)
        return restored

    def undo(self, change_id: str) -> Change:
        change = self.load(change_id)
        if change.status == "reverted":
            raise WorkspaceError("This change was already undone.")
        later = [c for c in self.list() if c["id"] > change.id and c["status"] == "applied"
                 and set(c["files"]) & set(change.originals)]
        if later:
            raise WorkspaceError(
                "A later change touched the same files. Undo the newer change first: "
                + ", ".join(f"\"{c['request'][:40]}\"" for c in later)
            )
        self.revert_files(change)
        change.status = "reverted"
        self.save(change)
        return change
