"""Browser smoke test for the Task Tracker, run by the IDE after every change.

The IDE calls run(page, url) with a Playwright page already showing the app
(test instance with a copy of the data). Raise AssertionError with a plain
message when something is broken. Uses the ids/classes listed in
PROJECT_GUIDE.md under "Hooks used by the automatic tests".
"""
import re

from playwright.sync_api import expect

NAME = "UI smoke task 7731"


def run(page, url: str) -> None:
    tasks = page.locator(".task", has_text=NAME)

    # add a task with the form
    page.fill("#new-task-title", NAME)
    page.press("#new-task-title", "Enter")
    expect(tasks, "Adding a task with the form doesn't show it in the list").to_have_count(1, timeout=3000)

    # filters
    page.click(".filter[data-filter=done]")
    expect(tasks, "The 'Done' filter still shows an unfinished task").to_have_count(0, timeout=3000)
    page.click(".filter[data-filter=active]")
    expect(tasks, "The 'To do' filter doesn't show an unfinished task").to_have_count(1, timeout=3000)
    page.click(".filter[data-filter=all]")
    expect(tasks, "The 'All' filter doesn't show the task").to_have_count(1, timeout=3000)

    # tick it off
    tasks.locator("input[type=checkbox]").check()
    expect(tasks, "Ticking a task doesn't mark it as done").to_have_class(re.compile(r"\bdone\b"), timeout=3000)
    page.click(".filter[data-filter=active]")
    expect(tasks, "A finished task still shows under 'To do'").to_have_count(0, timeout=3000)
    page.click(".filter[data-filter=all]")

    # delete it
    tasks.locator(".delete").click()
    expect(tasks, "Deleting a task doesn't remove it").to_have_count(0, timeout=3000)
