# Features affected by the text-only model

The local Qwen is currently served by vLLM as a **language model only** (no vision
encoder). This POC therefore **never sends images to the model**. Everything that
does work runs on text: code, compiler output, HTTP responses, browser console
messages, and the HTML of elements the user points at.

Revisit this list once vLLM is restarted with the vision encoder enabled.

| # | Feature | Status now | Text-only workaround in the POC | What vision would add |
|---|---------|-----------|----------------------------------|-----------------------|
| 1 | **User attaches a screenshot** of a problem ("this looks wrong", error dialog, a photo of the screen) | Not built | **🎯 Point at something**: the user clicks the element in the live preview; the model gets its HTML, CSS selector and visible text. Covers most "this button / this text" cases. | Show the model the screenshot directly, including things that aren't one element (layout, spacing, overlapping) |
| 2 | **Visual check after a change**: does the result actually *look* right? | Not built | Syntax checks, API smoke test, browser console-error check and a scripted UI click-through test (`.agent/ui_smoke.py`). These catch broken behaviour, not ugly or wrong-looking results. | Model looks at a screenshot of the app after its edit and self-corrects (contrast, alignment, overflow, "is the header actually green?") |
| 3 | **Before/after screenshots** in the chat for the user to approve | Not built | The live preview reloads immediately; "See what changed" shows the code diff. | Can be done *without* a vision model (screenshots are for the human); listed here because it pairs with #2. Cheap to add next. |
| 4 | **"Make it look like this"**: build from a mockup, sketch or a competitor's screenshot | Not possible | The user describes it in words | Design-image → code |
| 5 | **Responsive / mobile layout review** | Not built | None | Model reviews screenshots at phone/tablet sizes |
| 6 | **Understanding images/charts inside the app** (e.g. "the chart is wrong") | Not possible | Point at the chart element; the model sees its data/markup only | Model reads the rendered chart |

## When vision is enabled — what to change in the code

- `ide/llm.py`: messages can carry OpenAI-style content parts
  (`{"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}`); no client change is needed beyond building such messages.
- `ide/checks.py → browser_check`: already drives a headless browser; add `page.screenshot()` and return the PNG.
- `ide/agent.py`: after a successful check, optionally send the screenshot back to the model with
  "Does this match the request? If not, fix it." (feature #2).
- `ide/static/ide.js`: add paste/drag-drop of images in the chat composer (feature #1).
- Add a config flag such as `LLM_SUPPORTS_VISION=true` so the IDE still works with text-only deployments.

## Not related to vision, but also deferred
- **Voice input ("speak to the assistant")**: the browser's built-in speech recognition in Chrome sends audio to
  Google's servers, which conflicts with keeping everything local. A local Whisper model is the right route.
