// Task Tracker frontend.
// Plain JavaScript, no frameworks. All server calls go through api().
// IMPORTANT: use RELATIVE urls ("api/tasks", not "/api/tasks") so the app
// also works inside the IDE preview.

const state = {
  tasks: [],
  filter: "all", // "all" | "active" | "done"
};

// ---------- server calls ----------

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body.detail) message = body.detail;
    } catch (_) { /* no json body */ }
    throw new Error(message);
  }
  return res.status === 204 ? null : res.json();
}

async function loadTasks() {
  state.tasks = await api("api/tasks");
  render();
}

async function addTask(title) {
  const task = await api("api/tasks", {
    method: "POST",
    body: JSON.stringify({ title }),
  });
  state.tasks.push(task);
  render();
}

async function toggleTask(task) {
  const updated = await api(`api/tasks/${task.id}`, {
    method: "PATCH",
    body: JSON.stringify({ done: !task.done }),
  });
  Object.assign(task, updated);
  render();
}

async function deleteTask(task) {
  await api(`api/tasks/${task.id}`, { method: "DELETE" });
  state.tasks = state.tasks.filter((t) => t.id !== task.id);
  render();
}

// ---------- rendering ----------

function visibleTasks() {
  if (state.filter === "active") return state.tasks.filter((t) => !t.done);
  if (state.filter === "done") return state.tasks.filter((t) => t.done);
  return state.tasks;
}

function renderTask(task) {
  const li = document.createElement("li");
  li.className = "task" + (task.done ? " done" : "");

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = task.done;
  checkbox.addEventListener("change", () => toggleTask(task).catch(showError));

  const title = document.createElement("span");
  title.className = "title";
  title.textContent = task.title;

  const del = document.createElement("button");
  del.className = "delete";
  del.title = "Delete task";
  del.textContent = "✕";
  del.addEventListener("click", () => deleteTask(task).catch(showError));

  li.append(checkbox, title, del);
  return li;
}

function render() {
  const list = document.getElementById("task-list");
  list.innerHTML = "";
  const tasks = visibleTasks();
  if (tasks.length === 0) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = "No tasks here.";
    list.append(empty);
  }
  tasks.forEach((task) => list.append(renderTask(task)));

  const remaining = state.tasks.filter((t) => !t.done).length;
  document.getElementById("summary").textContent =
    `${remaining} of ${state.tasks.length} tasks left`;

  document.querySelectorAll(".filter").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.filter === state.filter);
  });
}

function showError(err) {
  const el = document.getElementById("error");
  el.textContent = err.message;
  el.hidden = false;
  setTimeout(() => { el.hidden = true; }, 4000);
}

// ---------- wiring ----------

document.getElementById("new-task-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = document.getElementById("new-task-title");
  const title = input.value.trim();
  if (!title) return;
  input.value = "";
  addTask(title).catch(showError);
});

document.getElementById("filters").addEventListener("click", (event) => {
  const filter = event.target.dataset.filter;
  if (!filter) return;
  state.filter = filter;
  render();
});

loadTasks().catch(showError);
