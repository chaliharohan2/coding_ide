"""Automatic checks run after every change, before the user sees "done".

No vision needed: everything here is text (compiler output, HTTP results,
browser console messages).
"""
from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .app_runner import AppProcess
from .workspace import Workspace


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class CheckReport:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append(CheckResult(name, ok, detail.strip()))
        return ok

    def for_model(self) -> str:
        lines = []
        for r in self.results:
            lines.append(f"[{'PASS' if r.ok else 'FAIL'}] {r.name}")
            if not r.ok and r.detail:
                lines.append(r.detail[-3000:])
        return "\n".join(lines)

    def to_list(self) -> list[dict]:
        return [r.__dict__ for r in self.results]


def syntax_checks(ws: Workspace, report: CheckReport) -> None:
    node = shutil.which("node")
    for rel in ws.source_files():
        p = ws.root / rel
        if p.suffix == ".py":
            try:
                py_compile.compile(str(p), doraise=True, cfile=str(Path(tempfile.gettempdir()) / "ide_pycheck.pyc"))
            except py_compile.PyCompileError as e:
                report.add(f"Python syntax: {rel}", False, str(e))
        elif p.suffix == ".js" and node:
            r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
            if r.returncode != 0:
                report.add(f"JavaScript syntax: {rel}", False, r.stderr.replace(str(ws.root) + "/", ""))
        elif p.suffix == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                report.add(f"JSON syntax: {rel}", False, str(e))
    if not report.results:
        report.add("Syntax of all files", True)


def browser_check(url: str, report: CheckReport, ui_test: Path | None = None) -> None:
    """Load the page in headless Chromium and collect JS errors. Skipped if Playwright is missing."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return
    errors: list[str] = []
    try:
        with sync_playwright() as pw:
            kwargs = {"executable_path": config.CHROMIUM_PATH} if config.CHROMIUM_PATH else {}
            browser = pw.chromium.launch(**kwargs)
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(f"Uncaught error: {e}"))
            # "Failed to load resource" duplicates the response handler below, which has the URL.
            page.on("console", lambda m: errors.append(f"console.error: {m.text}")
                    if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
            page.on("response", lambda r: errors.append(f"HTTP {r.status} for {r.url.replace(url, '')}")
                    if r.status >= 400 and not r.url.endswith("/favicon.ico") else None)
            try:
                page.goto(url + "/", wait_until="networkidle", timeout=15000)
            except Exception as e:  # noqa: BLE001 - the page itself is broken
                errors.append(f"Page did not load: {e}")
            page.wait_for_timeout(500)
            report.add("Page loads in a browser without errors", not errors, "\n".join(errors))
            if ui_test and report.ok:
                errors.clear()
                try:
                    _load_ui_test(ui_test).run(page, url)
                    ok, detail = not errors, "\n".join(errors)
                except AssertionError as e:
                    ok, detail = False, f"{e}\n" + "\n".join(errors)
                except Exception as e:  # noqa: BLE001 - e.g. a selector the test needs is gone
                    ok, detail = False, f"{type(e).__name__}: {str(e)[:800]}\n" + "\n".join(errors)
                report.add("Clicking through the app works (UI test)", ok, detail)
            if report.ok:
                problems = click_everything(page, url, errors)
                report.add("Every button can be clicked without errors", not problems, "\n".join(problems))
            browser.close()
    except Exception as e:  # browser not installed etc. -> don't block the user
        report.add("Page loads in a browser (skipped)", True, f"browser check unavailable: {e}")


def click_everything(page, url: str, errors: list[str], limit: int = 40) -> list[str]:
    """Generic safety net: click each distinct button / checkbox once and report uncaught errors.

    Runs against the test copy of the app, so deleting things is harmless. Catches
    handlers that call functions which don't exist, typos in event code, etc.
    Controls are told apart by tag + class + label, so e.g. the many identical
    delete buttons are clicked only once.
    """
    problems: list[str] = []
    seen: set[str] = set()
    page.goto(url + "/", wait_until="networkidle")
    selector = "button:visible, input[type=checkbox]:visible, input[type=radio]:visible"
    signature_js = ("els => els.map(e => [e.tagName, e.className, e.type || '', "
                    "(e.innerText || e.title || e.getAttribute('aria-label') || '').trim().slice(0, 40)].join('|'))")
    for _ in range(limit):
        sigs = page.locator(selector).evaluate_all(signature_js)
        idx = next((i for i, sig in enumerate(sigs) if sig not in seen), None)
        if idx is None:
            break
        seen.add(sigs[idx])
        label = sigs[idx].split("|")[3] or sigs[idx].split("|")[1] or sigs[idx].split("|")[0].lower()
        errors.clear()
        try:
            page.locator(selector).nth(idx).click(timeout=2000)
            page.wait_for_timeout(250)
        except Exception:  # noqa: BLE001 - element went away or is covered; not a bug in itself
            continue
        if errors:
            problems.append(f"Clicking “{label}” causes: " + "; ".join(errors))
        if not page.url.startswith(url):  # a link/button navigated away
            page.goto(url + "/", wait_until="networkidle")
    return problems


def _load_ui_test(path: Path):
    spec = importlib.util.spec_from_file_location("app_ui_smoke", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_all(ws: Workspace) -> tuple[CheckReport, str]:
    """Returns the report and the logs of the test instance."""
    report = CheckReport()
    syntax_checks(ws, report)
    if not report.ok:
        return report, ""

    with tempfile.TemporaryDirectory() as tmp:
        data_copy = Path(tmp) / "data.json"
        real_data = ws.root / "data" / "tasks.json"
        if real_data.exists():
            shutil.copy(real_data, data_copy)  # test against a copy of the real data
        inst = AppProcess(ws.root, config.CHECK_PORT, data_file=data_copy, name="check")
        try:
            inst.start()
            if not report.add("App starts", inst.wait_healthy(), inst.tail()):
                return report, inst.tail()
            smoke = ws.root / ".agent" / "smoke_test.py"
            if smoke.exists():
                r = subprocess.run([sys.executable, str(smoke)], capture_output=True, text=True, timeout=60,
                                   env=dict(os.environ, APP_URL=inst.url))
                detail = r.stdout + r.stderr
                if r.returncode != 0:
                    detail += "\n--- server log ---\n" + inst.tail(25)
                report.add("Smoke test (create / list / update / delete)", r.returncode == 0, detail)
            if config.BROWSER_CHECK:
                ui_test = ws.root / ".agent" / "ui_smoke.py"
                browser_check(inst.url, report, ui_test if ui_test.exists() else None)
            return report, inst.tail()
        finally:
            inst.stop()
