// Entry point: sidebar, routing and the global live feed.

import { api, wsUrl } from "./api.js";
import { clear, fmt, h, icon, toast } from "./dom.js";
import { renderNewRun } from "./newrun.js";
import { RunView } from "./runview.js";
import { openSettings } from "./settings.js";
import { STATUS, modelLabel, store } from "./store.js";

let view = null;

store.openSettings = openSettings;
store.navigate = (hash) => {
  if (location.hash === hash) route();
  else location.hash = hash;
};

function currentRunId() {
  return location.hash.match(/^#\/run\/([\w-]+)/)?.[1] || null;
}

function route() {
  view?.destroy?.();
  const main = document.getElementById("main");
  clear(main);
  main.scrollTop = 0;
  const id = currentRunId();
  if (id) {
    view = new RunView(main, id);
    view.mount();
  } else {
    view = renderNewRun(main);
  }
  renderSidebar();
}

function runItem(run, active) {
  const [label, color] = STATUS[run.status] || [run.status, "gray"];
  const live = run.status === "running" || run.status === "waiting_human";
  return h("a", { class: `run-item ${active ? "active" : ""}`, href: `#/run/${run.id}` },
    h("span", { class: `dot ${run.pending_human ? "orange" : color} ${live ? "pulse" : ""}` }),
    h("div", { class: "meta" },
      h("div", { class: "name" }, run.name),
      h("div", { class: "sub" }, `${run.pending_human ? "Needs your input" : label} · ${fmt.ago(run.created_at)}`)),
    run.pending_human ? h("span", { class: "badge-needs" }, "You") : null);
}

function renderSidebar() {
  const sidebar = document.getElementById("sidebar");
  const current = currentRunId();
  clear(sidebar).append(
    h("div", { class: "brand" },
      h("div", { class: "brand-mark" }, icon("code")),
      h("div", null, h("div", { class: "brand-name" }, "Multi-Agent Coder"), h("div", { class: "brand-sub" }, "From BRD to working tool"))),
    h("button", { class: "btn btn-primary btn-block", onclick: () => store.navigate("#/new") }, icon("plus", "i-sm"), "New project"),
    h("div", { class: "sidebar-label" }, "Projects"),
    h("nav", { class: "run-list" },
      store.runs.length ? store.runs.map((run) => runItem(run, run.id === current)) : h("div", { class: "empty-sm" }, "No projects yet.")),
    h("div", { class: "sidebar-footer" },
      h("button", { class: "model-pill", title: "Change the model", onclick: () => store.openSettings() },
        icon("cpu", "i-sm"),
        h("div", { style: { minWidth: "0" } }, h("div", { class: "t" }, "Default model"), h("div", { class: "v" }, modelLabel()))),
      h("button", { class: "icon-btn", title: "Settings", onclick: () => store.openSettings() }, icon("gear"))));
}

function upsertRun(run) {
  const index = store.runs.findIndex((r) => r.id === run.id);
  if (index >= 0) store.runs[index] = run;
  else store.runs.unshift(run);
  store.runs.sort((a, b) => b.created_at - a.created_at);
}

function updateTitle() {
  const pending = store.runs.filter((r) => r.pending_human).length;
  document.title = pending ? `(${pending}) Input needed · Multi-Agent Coder` : "Multi-Agent Coder";
}

function notifyHuman(message) {
  const run = message.data.run;
  const request = message.data.request || {};
  const elsewhere = currentRunId() !== message.run_id;
  if (elsewhere) {
    toast(`${run.name}: ${request.title || "your input is needed"}`, {
      type: "attention", timeout: 10000,
      action: { label: "Open", onClick: () => store.navigate(`#/run/${message.run_id}`) },
    });
  }
  if ("Notification" in window && Notification.permission === "granted" && (document.hidden || elsewhere)) {
    try {
      const note = new Notification("Your input is needed", { body: `${run.name}: ${request.title || ""}` });
      note.onclick = () => { window.focus(); store.navigate(`#/run/${message.run_id}`); };
    } catch { /* notifications are optional */ }
  }
}

function connectGlobal() {
  const socket = new WebSocket(wsUrl("/api/ws"));
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "runs") store.runs = message.runs;
    else if (message.type === "run.summary" || message.type === "run.created") upsertRun(message.data.run);
    else if (message.type === "run.deleted") store.runs = store.runs.filter((r) => r.id !== message.run_id);
    else if (message.type === "human.request") { upsertRun(message.data.run); notifyHuman(message); }
    renderSidebar();
    updateTitle();
  };
  socket.onclose = () => setTimeout(connectGlobal, 2000);
}

async function boot() {
  try {
    const [settings, agents, runs] = await Promise.all([api.settings(), api.agents(), api.runs()]);
    Object.assign(store, { settings, agents, runs });
  } catch (error) {
    document.getElementById("main").append(
      h("div", { class: "empty", style: { marginTop: "20vh" } }, icon("alert"),
        h("div", { class: "t" }, "Can't reach the Multi-Agent Coder server"), h("div", null, error.message)));
    return;
  }
  store.on((what) => { if (what === "settings") renderSidebar(); });
  window.addEventListener("hashchange", route);
  connectGlobal();
  route();
  updateTitle();
  setInterval(renderSidebar, 30000);
}

boot();
