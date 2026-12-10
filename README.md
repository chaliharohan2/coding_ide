# Maintenance Studio (POC)

An IDE where a **business user with no technical background** talks to a **local model that is
tuned to one application**. They describe a problem or a change in everyday words; the assistant
edits the code, tests the app, and the change shows up straight away in the live preview. Every
change can be undone with one click.

The model does not need to be good at everything, only at *this* app. That comes from a
**knowledge pack** that lives with the app and grows as the team works:

```
taskapp/.agent/
  PROJECT_GUIDE.md   written by the developers: what the app does, files, data model, coding style
  learnings.md       grows over time: rules the assistant saves itself (<remember>) or the team teaches it
  smoke_test.py      API test the assistant's changes must pass
  ui_smoke.py        browser click-through test the changes must pass
```

## Quick start

```bash
pip install -r requirements.txt
```

```bash
python -m playwright install chromium     # optional: enables the browser checks
```

Point it at your vLLM. It reads `VLLM_SERVER_URL`, `VLLM_SERVER_API_KEY` and `MODEL_NAME` from the
environment, or copy `.env.example` to `.env` and set the `LLM_*` values there.

```bash
python run.py
```

Open http://127.0.0.1:8080. The IDE starts the task tracker itself (port 5001) and shows it on the left.

To try it without a model, use the scripted demo model. It only understands a few requests, such as
"make the header green" or "rename the app to 'Team Board'":

```bash
LLM_PROVIDER=mock python run.py
```

Run the tests:

```bash
python -m pytest -q tests
```

## What's in the POC

| Piece | Where | Notes |
|---|---|---|
| Target app: task tracker | `taskapp/` | FastAPI + plain HTML/CSS/JS + JSON file. Deliberately small. |
| IDE server | `ide/server.py` | Chat endpoint (streamed), files, history/undo, knowledge pack, preview proxy |
| Agent loop | `ide/agent.py` | Prompt = guide + learnings + whole source code; text protocol; edit → check → fix loop |
| Model client | `ide/llm.py` | Any OpenAI-compatible server. Text only. Handles Qwen3 `<think>` / `reasoning_content`. |
| Safe edits + undo | `ide/workspace.py` | SEARCH/REPLACE edits with whitespace-tolerant matching, path sandbox, change snapshots (our stand-in for git) |
| Automatic checks | `ide/checks.py` | Syntax (Python, JS, JSON) → start a **test copy** of the app on a **copy of the data** → API smoke test → in a headless browser: page-load errors, the app's UI click-through test, and a generic "click every kind of button once" check |
| UI | `ide/static/` | Chat-first. Tabs: *Your app* (live preview), *Code*, *Change history*, *What the assistant knows* |
| Fine-tuning export | `tools/export_finetune.py` | Turns logged, successful, not-undone interactions into chat-format JSONL for LoRA |

### How one request works
1. The user types (optionally after **🎯 Point at something**, which attaches the clicked element's HTML).
2. The agent sends the model: project guide + learnings + the whole source code (the app is small;
   above `INLINE_SOURCE_BUDGET` it switches to read/search on demand) + the request.
3. The model replies with actions: `<read>`, `<search>`, `<edit>` (SEARCH/REPLACE), `<write>`,
   `<check/>`, `<remember>`, `<ask>`, `<done>`. This text protocol **does not need vLLM's tool-calling
   flags**, so it works with your server as it is configured now.
4. Edits go straight to the files (no git). On `<done>` the IDE runs every check. If one fails, the
   errors go back to the model to fix (up to 3 times). If it still fails, **every file is put back**
   and the user is told nothing changed.
5. On success the live app restarts, the preview reloads, and the user gets a plain-English summary
   with **See what changed**, **Undo**, 👍 and 👎. A 👎 asks what to do differently, and that answer is saved
   as a learning.

### How it "learns with the dev"
- **Now (no training):** `learnings.md` is read before every request. The model adds rules with
  `<remember>` (e.g. "users say *banner* for the header"); the team adds rules in the Knowledge tab
  or through 👎 feedback. Developers maintain `PROJECT_GUIDE.md` and the two tests.
- **Next (training):** every interaction is logged to `.ide_history/interactions.jsonl`.
  `tools/export_finetune.py` keeps the successful, kept, non-👎 ones for LoRA fine-tuning of the
  local Qwen on this app's own history.

## What I tested (in a sandbox without access to your vLLM)
Your vLLM at `VLLM_SERVER_URL` was not reachable from the cloud sandbox: it only allows HTTPS
through its proxy, and the server is plain HTTP. So I tested with:

- **Scripted mock model + pytest (16 tests)**: edit → checks → live reload → diff → undo; a
  deliberately broken edit is caught and fixed by the model; a model that never fixes it has all
  its changes reverted; a model stuck repeating itself is stopped; a request cancelled mid-way
  (browser closed) is reverted; copied placeholders and empty replies are handled.
- **The IDE UI in a headless browser**: point at the "Add task" button → "Rename the app to 'Team
  Board'" → preview updates → diff → history → undo. No page errors.
- **A real but deliberately weak model**: Qwen2.5-Coder-3B (Q4, CPU, llama.cpp's OpenAI-compatible
  server), as a stress test for the safety net:
  - "Make the Add task button green": correct in one step (~75 s on CPU), but it hard-coded
    `green` instead of using a CSS variable as the guide asks.
  - "Add a button that removes all finished tasks": over several attempts it
    (a) broke the filter buttons, (b) added a button calling a function that doesn't exist,
    (c) copied the instruction examples literally, and (d) looped on malformed edits.
    (a) and (b) **passed the original checks**. That led to the browser UI test (`ui_smoke.py`) and the
    generic "click every button" check, which now catch both with plain-English errors the model
    can act on. (c) and (d) led to the placeholder guard, lenient edit parsing and loop detection.
    On the final attempt it still couldn't produce a working edit. The IDE stopped it, left the app
    untouched and told the user so in plain words, which is the right way to fail.

A 27B model should do much better; please test with it. Takeaway for the product: **the
checks are the real safety net** for non-technical users. Each app's tests deserve as much
investment as the model.

## Configuration
See `.env.example`. The most relevant settings:

| Variable | Default | |
|---|---|---|
| `LLM_BASE_URL` / `VLLM_SERVER_URL` | `http://127.0.0.1:8000` | `/v1` is added automatically |
| `LLM_API_KEY` / `VLLM_SERVER_API_KEY` | – | |
| `LLM_MODEL` / `MODEL_NAME` | first model listed by the server | |
| `LLM_ENABLE_THINKING` | server default | Qwen3 thinking on/off. If on, raise `LLM_MAX_TOKENS` (e.g. 8192). |
| `LLM_PROVIDER` | `openai` | `mock` = scripted demo model |
| `APP_DIR` | `taskapp` | Any app with a `.agent/` pack; set `APP_CMD` if it isn't started with uvicorn |

## Known limitations of this POC
- **No images go to the model** (your vLLM is text-only for now). See
  [`docs/VISION_LIMITATIONS.md`](docs/VISION_LIMITATIONS.md) for the affected features and how to switch them on later.
- Single user, one request at a time; chat context is kept in memory (it resets when the IDE restarts).
- Undo is per change. Undoing an older change is blocked if a newer change touched the same files.
- The model can't change `data/` (user data) or `.agent/` (tests and guide). That's deliberate.
- The IDE has no login. Run it on localhost or a trusted network only.
