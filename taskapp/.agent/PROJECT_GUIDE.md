# Task Tracker — Project Guide

This guide describes the application you maintain. Read it carefully: it is
the source of truth for how this codebase is organised and how code must be
written here.

## What the app does
A small web app where a team keeps a list of tasks. Users can:
- add a task (a title),
- tick a task as done / not done,
- delete a task,
- filter the list: All / To do / Done,
- see a summary line "N of M tasks left".

## Files
| File | Purpose |
|------|---------|
| `server.py` | Python backend (FastAPI). REST API under `/api/...`, stores tasks in `data/tasks.json`, serves the frontend. |
| `static/index.html` | The page layout. One header, one `<main class="container">` holding the form, filters, list, summary and error line. |
| `static/style.css` | All styling. Colours, radius and font are CSS variables in `:root` at the top. |
| `static/app.js` | All frontend behaviour. Plain JavaScript, no framework, no build step. |
| `data/tasks.json` | The user's real data. **Never edit this file.** |

## Data model
A task is a JSON object:
```json
{"id": "a1b2c3d4", "title": "Call supplier", "done": false, "created_at": "2026-12-01T09:00:00+00:00"}
```
When you add a new field (for example `priority` or `due_date`):
1. Add it to `TaskCreate` / `TaskUpdate` in `server.py` with a **default value** so
   old clients and the smoke test keep working.
2. Set it in `create_task` and handle it in `update_task`.
3. Old tasks in `data/tasks.json` will NOT have the field. Read it with a default:
   `task.get("priority", "normal")` in Python, `task.priority ?? "normal"` in JS.
4. Show / edit it in `static/app.js` (`renderTask`) and style it in `style.css`.

## API
| Method | Path | Body | Returns |
|--------|------|------|---------|
| GET | `/api/health` | – | `{"ok": true}` |
| GET | `/api/tasks` | – | list of tasks |
| POST | `/api/tasks` | `{"title": str}` | the new task (201) |
| PATCH | `/api/tasks/{id}` | `{"title"?: str, "done"?: bool}` | the updated task |
| DELETE | `/api/tasks/{id}` | – | 204 |

## Frontend structure (`static/app.js`)
- `state` — `{tasks, filter}`. The single source of truth for the UI.
- `api(path, options)` — the only function that calls `fetch`. Throws `Error(message)` on failure.
- `loadTasks / addTask / toggleTask / deleteTask` — call the API then `render()`.
- `visibleTasks()` — applies the current filter.
- `renderTask(task)` — builds one `<li class="task">` with DOM methods.
- `render()` — rebuilds the list, the summary and the active filter button.
- `showError(err)` — shows a message in `#error` for 4 seconds.
- Event wiring is at the bottom of the file.

## Coding style — MUST follow
- **Relative URLs only** in the frontend: `api("api/tasks")`, `href="static/style.css"`.
  Never start a URL with `/`. (The app is previewed under a sub-path.)
- No new libraries, frameworks, CDNs or build tools. Plain HTML/CSS/JS and FastAPI only.
- Build DOM with `document.createElement` and `textContent`. Never put user text into `innerHTML`.
- Every user action that calls the server ends with `.catch(showError)`.
- Colours and sizes: add/change CSS variables in `:root` and use `var(--name)`; don't hard-code colours in rules.
- Python: type hints, small functions, validation errors as `HTTPException(status_code=400, detail="...")`.
- All file writes to the data file go through `save_tasks()` and happen inside `with _lock:`.
- Keep user-facing text short, friendly and in plain English.
- Keep changes minimal: change only what the request needs. Don't reformat unrelated code.

## How changes are checked
After you finish, the IDE automatically:
1. checks Python and JavaScript syntax,
2. starts a test copy of the app and runs `.agent/smoke_test.py` (create, list, update, delete a task through the API),
3. loads the page in a headless browser and reports any JavaScript errors,
4. runs `.agent/ui_smoke.py` in the browser: adds a task with the form, uses the three filters,
   ticks the task and deletes it.
If any check fails you will get the error and must fix it. The tests are written by the developers;
you cannot change them, so make the app pass them.

## Hooks used by the automatic tests — keep these working
`#new-task-title` (input; Enter submits), `#new-task-form`, `.filter[data-filter=all|active|done]` inside `#filters`,
`.task` (one per task, gets class `done` when ticked), the checkbox inside `.task`, `.task .delete`.
You may restyle or move them, but don't rename or remove them.
