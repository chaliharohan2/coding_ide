// Maintenance Studio frontend. Plain JS, no build step.
const $ = (sel) => document.querySelector(sel);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}

// ------------------------------------------------------------------ tabs
let currentTab = "app";
$("#tabs").addEventListener("click", (e) => {
  const tab = e.target.dataset.tab;
  if (tab) showTab(tab);
});
function showTab(tab) {
  currentTab = tab;
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tab}`));
  if (tab === "code") loadFiles();
  if (tab === "history") loadHistory();
  if (tab === "knowledge") loadKnowledge();
}

// ------------------------------------------------------------------ status
async function refreshStatus() {
  try {
    const s = await api("/api/status");
    const mp = $("#model-pill");
    mp.className = "pill " + (s.model.ok ? "ok" : "bad");
    mp.textContent = s.model.ok ? `Model: ${s.model.model}` : "Model: not reachable";
    mp.title = s.model.ok ? s.model.url : `${s.model.url}\n${s.model.error}`;
    const ap = $("#app-pill");
    ap.className = "pill " + (s.app.running ? "ok" : "bad");
    ap.textContent = s.app.running ? "App: running" : "App: stopped";
  } catch (_) { /* IDE restarting */ }
}
refreshStatus();
setInterval(refreshStatus, 10000);

// ------------------------------------------------------------------ preview + pointing
const preview = $("#preview");
function reloadPreview() { preview.src = "/preview/?t=" + Date.now(); }
$("#btn-reload").addEventListener("click", reloadPreview);

let pointed = null;
let pointing = false;
let hovered = null;

function cssPath(node) {
  const parts = [];
  while (node && node.nodeType === 1 && node.tagName !== "HTML" && parts.length < 5) {
    let s = node.tagName.toLowerCase();
    if (node.id) { parts.unshift(`${s}#${node.id}`); break; }
    const cls = [...node.classList].filter((c) => c !== "__ide_hover").slice(0, 2);
    if (cls.length) s += "." + cls.join(".");
    parts.unshift(s);
    node = node.parentElement;
  }
  return parts.join(" > ");
}

function setPointing(on) {
  pointing = on;
  $("#btn-point").classList.toggle("active", on);
  $("#point-hint").hidden = !on;
  const doc = preview.contentDocument;
  if (!doc) return;
  if (on && !doc.getElementById("__ide_style")) {
    const st = doc.createElement("style");
    st.id = "__ide_style";
    st.textContent = ".__ide_hover{outline:3px solid #4f46e5!important;outline-offset:2px;cursor:crosshair!important}";
    doc.head.append(st);
  }
  if (!on && hovered) { hovered.classList.remove("__ide_hover"); hovered = null; }
}

function attachPointerHandlers() {
  const doc = preview.contentDocument;
  if (!doc) return;
  doc.addEventListener("mouseover", (e) => {
    if (!pointing) return;
    if (hovered) hovered.classList.remove("__ide_hover");
    hovered = e.target;
    hovered.classList.add("__ide_hover");
  }, true);
  doc.addEventListener("click", (e) => {
    if (!pointing) return;
    e.preventDefault();
    e.stopPropagation();
    const t = e.target;
    t.classList.remove("__ide_hover");
    pointed = {
      selector: cssPath(t),
      html: t.outerHTML.slice(0, 1500),
      text: (t.innerText || t.value || "").trim().slice(0, 200),
    };
    const label = pointed.text ? `“${pointed.text.slice(0, 40)}”` : pointed.selector;
    $("#pointed-label").textContent = `Pointing at ${t.tagName.toLowerCase()} ${label}`;
    $("#pointed").hidden = false;
    setPointing(false);
    $("#input").focus();
  }, true);
  doc.addEventListener("keydown", (e) => { if (e.key === "Escape") setPointing(false); });
}
preview.addEventListener("load", () => { attachPointerHandlers(); if (pointing) setPointing(true); });
$("#btn-point").addEventListener("click", () => { showTab("app"); setPointing(!pointing); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") setPointing(false); });
$("#pointed-clear").addEventListener("click", () => { pointed = null; $("#pointed").hidden = true; });

// ------------------------------------------------------------------ chat
const messages = $("#messages");
let busy = false;

function scrollDown() { messages.scrollTop = messages.scrollHeight; }

$("#suggestions").addEventListener("click", (e) => {
  if (e.target.tagName === "BUTTON") { $("#input").value = e.target.textContent; send(); }
});
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
$("#btn-new-chat").addEventListener("click", async () => {
  await api("/api/chat/reset", { method: "POST" });
  messages.querySelectorAll(".msg-user, .msg-bot").forEach((m) => m.remove());
  $("#welcome").hidden = false;
});

const STEP_ICONS = { read: "📄", search: "🔎", warn: "↻", edit: "✏️", learn: "💡" };

async function send() {
  const text = $("#input").value.trim();
  if (!text || busy) return;
  busy = true;
  $("#send").disabled = true;
  $("#welcome").hidden = true;
  $("#input").value = "";

  const u = el("div", "msg-user", text);
  if (pointed) u.append(el("span", "ctx", `📍 ${$("#pointed-label").textContent}`));
  messages.append(u);

  const bot = el("div", "msg-bot");
  const steps = el("ul", "steps");
  const statusLine = el("div", "status-line", "Thinking");
  const raw = el("details", "raw");
  raw.append(el("summary", null, "Show the assistant's working"));
  const rawPre = el("pre");
  raw.append(rawPre);
  bot.append(steps, statusLine);
  messages.append(bot);
  scrollDown();

  const addStep = (icon, txt, cls) => { const li = el("li", cls, `${icon} ${txt}`); steps.append(li); scrollDown(); };
  const body = { message: text, pointed };
  pointed = null;
  $("#pointed").hidden = true;

  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!res.ok) throw new Error((await res.json()).detail || "Request failed");
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    let thinking = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        if (!chunk.startsWith("data:")) continue;
        handle(JSON.parse(chunk.slice(5)));
      }
    }
    function handle(ev) {
      switch (ev.type) {
        case "status": statusLine.textContent = ev.text.replace(/…$/, ""); break;
        case "reasoning": thinking += ev.text; break;
        case "token":
          rawPre.textContent += ev.text;
          if (!raw.isConnected) bot.append(raw);
          break;
        case "turn_end":
          if (thinking) { rawPre.textContent = `(thinking)\n${thinking}\n\n` + rawPre.textContent; thinking = ""; }
          rawPre.textContent += "\n────────\n";
          break;
        case "step": addStep(STEP_ICONS[ev.icon] || "•", ev.text, ev.icon === "warn" ? "bad" : ""); break;
        case "file_changed": addStep("✏️", ev.text); break;
        case "checks":
          ev.results.forEach((r) => addStep(r.ok ? "✓" : "✗", r.name, r.ok ? "ok" : "bad"));
          if (!ev.ok) addStep("↻", "Something broke — fixing it", "bad");
          break;
        case "remember": bot.insertBefore(el("div", "learned", `💡 Learned: ${ev.text}`), statusLine); break;
        case "final": showFinal(bot, statusLine, ev); break;
        case "error":
          statusLine.remove();
          bot.append(el("div", "final failed", ev.text));
          break;
        case "end": statusLine.remove(); break;
      }
      scrollDown();
    }
  } catch (err) {
    statusLine.remove();
    bot.append(el("div", "final failed", err.message));
  } finally {
    busy = false;
    $("#send").disabled = false;
    if (raw.isConnected) bot.append(raw); // keep "working" at the bottom
    scrollDown();
  }
}

function showFinal(bot, statusLine, ev) {
  statusLine.remove();
  bot.append(el("div", `final ${ev.kind}`, ev.text));
  if (ev.reload) {
    reloadPreview();
    if (currentTab === "code") loadFiles(ev.files);
  }
  if (!ev.change_id || ev.kind === "failed") return;
  const actions = el("div", "msg-actions");
  const see = el("button", "btn", "See what changed");
  see.onclick = () => openDiff(ev.change_id);
  const undo = el("button", "btn", "↶ Undo this change");
  undo.onclick = async () => {
    try {
      await api(`/api/history/${ev.change_id}/undo`, { method: "POST" });
      undo.textContent = "Undone"; undo.disabled = true;
      reloadPreview();
    } catch (e) { alert(e.message); }
  };
  const up = el("button", "btn", "👍");
  const down = el("button", "btn", "👎");
  up.title = "This was right"; down.title = "This wasn't what I wanted";
  up.onclick = () => sendFeedback(ev.change_id, "up", up, down);
  down.onclick = () => sendFeedback(ev.change_id, "down", down, up);
  actions.append(see, undo, up, down);
  bot.append(actions);
}

async function sendFeedback(id, value, btn, other) {
  let comment = null;
  if (value === "down") {
    comment = prompt("What should the assistant do differently next time? (optional — it will remember this)");
  }
  await api(`/api/history/${id}/feedback`, { method: "POST", body: JSON.stringify({ value, comment }) });
  btn.classList.add("active"); other.classList.remove("active");
}

// ------------------------------------------------------------------ diffs / modal
function renderDiff(text) {
  const box = el("div", "diff");
  text.split("\n").forEach((line) => {
    let cls = "";
    if (line.startsWith("+++") || line.startsWith("---")) cls = "hunk";
    else if (line.startsWith("+")) cls = "add";
    else if (line.startsWith("-")) cls = "del";
    else if (line.startsWith("@@")) cls = "hunk";
    box.append(el("div", cls, line || " "));
  });
  return box;
}

async function openDiff(id) {
  const d = await api(`/api/history/${id}`);
  $("#modal-title").textContent = d.request;
  const body = $("#modal-body");
  body.innerHTML = "";
  if (d.summary) body.append(el("p", null, d.summary));
  d.diffs.forEach((f) => {
    body.append(el("strong", null, f.path + (f.new ? " (new file)" : "")));
    body.append(f.diff ? renderDiff(f.diff) : el("p", "muted", "No difference (already undone)."));
  });
  $("#modal").hidden = false;
}
$("#modal-close").addEventListener("click", () => { $("#modal").hidden = true; });
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") $("#modal").hidden = true; });

// ------------------------------------------------------------------ code view
let currentFile = null;
let readOnlyPrefixes = [];
async function loadFiles(flash = []) {
  const { files, read_only_prefixes } = await api("/api/files");
  readOnlyPrefixes = read_only_prefixes;
  const tree = $("#file-tree");
  tree.innerHTML = "";
  files.forEach((f) => {
    const b = el("button", (f === currentFile ? "sel " : "") + (isRO(f) ? "ro" : ""), f);
    if (flash.includes(f)) b.classList.add("flash");
    b.onclick = () => openFile(f);
    tree.append(b);
  });
  if (currentFile) openFile(currentFile);
}
const isRO = (f) => readOnlyPrefixes.some((p) => f.startsWith(p));
async function openFile(path) {
  const { content } = await api(`/api/file?path=${encodeURIComponent(path)}`);
  currentFile = path;
  $("#editor").value = content;
  $("#editor-path").textContent = path;
  $("#editor-ro").hidden = !isRO(path);
  $("#btn-save").disabled = isRO(path);
  document.querySelectorAll("#file-tree button").forEach((b) => b.classList.toggle("sel", b.textContent === path));
}
$("#editor").addEventListener("keydown", (e) => {
  if (e.key === "Tab") {
    e.preventDefault();
    const t = e.target;
    const s = t.selectionStart;
    t.value = t.value.slice(0, s) + "    " + t.value.slice(t.selectionEnd);
    t.selectionStart = t.selectionEnd = s + 4;
  }
});
$("#btn-save").addEventListener("click", async () => {
  const btn = $("#btn-save");
  btn.disabled = true; btn.textContent = "Checking…";
  try {
    const r = await api("/api/file", { method: "PUT", body: JSON.stringify({ path: currentFile, content: $("#editor").value }) });
    btn.textContent = r.ok ? "Saved ✓" : "Saved — checks failed!";
    if (!r.ok) alert(r.checks.filter((c) => !c.ok).map((c) => `${c.name}\n${c.detail}`).join("\n\n"));
    reloadPreview();
  } catch (e) { alert(e.message); btn.textContent = "Save & check"; }
  setTimeout(() => { btn.textContent = "Save & check"; btn.disabled = false; }, 2000);
});

// ------------------------------------------------------------------ history
async function loadHistory() {
  const { changes } = await api("/api/history");
  const list = $("#history-list");
  list.innerHTML = "";
  if (!changes.length) list.append(el("p", "muted", "No changes yet."));
  changes.forEach((c) => {
    const box = el("div", "change");
    const req = el("div", "req", c.request);
    req.append(el("span", `st st-${c.status}`, { applied: "live", reverted: "undone", failed: "rolled back", in_progress: "…" }[c.status] || c.status));
    if (c.feedback) req.append(el("span", "st", c.feedback === "up" ? "👍" : "👎"));
    box.append(req);
    box.append(el("div", "meta", `${new Date(c.started_at * 1000).toLocaleString()} · ${c.files.join(", ")}`));
    if (c.summary) box.append(el("div", null, c.summary));
    const actions = el("div", "actions");
    const see = el("button", "btn", "See what changed");
    see.onclick = () => openDiff(c.id);
    actions.append(see);
    if (c.status === "applied") {
      const undo = el("button", "btn", "↶ Undo");
      undo.onclick = async () => {
        try { await api(`/api/history/${c.id}/undo`, { method: "POST" }); reloadPreview(); loadHistory(); }
        catch (e) { alert(e.message); }
      };
      actions.append(undo);
    }
    box.append(actions);
    list.append(box);
  });
}
$("#btn-run-checks").addEventListener("click", async () => {
  const b = $("#btn-run-checks");
  b.disabled = true; b.textContent = "Checking…";
  try {
    const r = await api("/api/checks", { method: "POST" });
    alert(r.results.map((c) => `${c.ok ? "✓" : "✗"} ${c.name}${c.ok ? "" : "\n" + c.detail}`).join("\n"));
  } finally { b.disabled = false; b.textContent = "Run health checks"; }
});

// ------------------------------------------------------------------ knowledge
async function loadKnowledge() {
  const k = await api("/api/knowledge");
  $("#kn-guide").value = k.guide;
  $("#kn-learnings").value = k.learnings;
}
$("#btn-save-knowledge").addEventListener("click", async () => {
  await api("/api/knowledge", { method: "PUT", body: JSON.stringify({ guide: $("#kn-guide").value, learnings: $("#kn-learnings").value }) });
  $("#kn-saved").textContent = " Saved.";
  setTimeout(() => { $("#kn-saved").textContent = ""; }, 2000);
});
$("#btn-teach").addEventListener("click", async () => {
  const text = $("#teach-input").value.trim();
  if (!text) return;
  const k = await api("/api/knowledge");
  const learnings = k.learnings.replace(/\s*$/, "\n") + `- ${text}\n`;
  await api("/api/knowledge", { method: "PUT", body: JSON.stringify({ learnings }) });
  $("#teach-input").value = "";
  loadKnowledge();
});
