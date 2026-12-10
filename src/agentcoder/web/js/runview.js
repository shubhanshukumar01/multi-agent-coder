// Live view of one run: pipeline, shared state, activity, files, tests, review, summary.

import { api, wsUrl } from "./api.js";
import { clear, codeView, debounce, diffView, emptyState, fmt, h, icon, inline, renderMarkdown, segmented, toast } from "./dom.js";
import { openHumanSheet } from "./hitl.js";
import { PHASES, PURPOSES, STATUS, TERMINAL, agentList, agentMeta, runName, store } from "./store.js";

const TABS = [
  ["activity", "Activity"], ["plan", "Plan"], ["files", "Files"], ["tests", "Tests"],
  ["review", "Review"], ["summary", "Summary"], ["brd", "BRD"],
];
const TAB_KEYS = {
  plan: ["requirements", "plan", "clarifications"],
  tests: ["test_reports"],
  review: ["reviews"],
  summary: ["summary", "merged", "output_path"],
};

function column(...children) {
  return h("div", { style: { display: "flex", flexDirection: "column", gap: "16px" } }, children);
}

function big(value, label, cls = "") {
  return h("div", null, h("div", { class: `n ${cls}` }, String(value)), h("div", { class: "l" }, label));
}

export class RunView {
  constructor(main, id) {
    this.main = main;
    this.id = id;
    this.state = null;
    this.timeline = [];
    this.tab = "activity";
    this.live = { agent: null, purpose: "", model: "", text: "", streaming: false };
    this.selectedFile = null;
    this.fileContent = null;
    this.fileMode = "content";
    this.fileList = [];
    this.commits = [];
    this.sheet = null;
    this.dismissed = new Set();
    this.reloadFiles = debounce(() => this.loadFiles(), 400);
    this.renderTabSoon = debounce(() => this.renderTab(), 120);
  }

  mount() {
    this.root = h("div", { class: "run" }, h("div", { class: "empty" }, h("span", { class: "spinner" })));
    this.main.append(this.root);
    this.connect();
    this.timer = setInterval(() => this.renderElapsed(), 1000);
  }

  destroy() {
    this.closed = true;
    this.socket?.close();
    clearInterval(this.timer);
    this.sheet?.close();
  }

  connect() {
    const socket = (this.socket = new WebSocket(wsUrl(`/api/runs/${this.id}/ws`)));
    socket.onmessage = (event) => this.onMessage(JSON.parse(event.data));
    socket.onclose = (event) => {
      if (this.closed) return;
      if (event.code === 4404) {
        clear(this.root).append(emptyState("alert", "Run not found", "It may have been deleted."));
        return;
      }
      if (this.state && TERMINAL.has(this.state.status)) return;
      setTimeout(() => !this.closed && this.connect(), 1500);
    };
  }

  // ---------------------------------------------------------------- events
  onMessage(message) {
    if (message.type === "snapshot") {
      this.state = message.state;
      this.timeline = message.history || [];
      this.build();
      this.maybeOpenSheet();
      return;
    }
    if (!this.state) return;
    const data = message.data || {};
    switch (message.type) {
      case "state.patch":
        Object.assign(this.state, data.patch);
        this.onPatch(Object.keys(data.patch));
        break;
      case "agent.status":
        this.state.agents[message.agent] = { status: data.status, message: data.message };
        this.renderPipeline();
        break;
      case "llm.start":
        this.live = { agent: message.agent, purpose: data.purpose, model: data.model, text: "", streaming: true };
        this.renderLive();
        break;
      case "llm.delta":
        this.appendLive(data.text);
        break;
      case "llm.end":
        this.live.streaming = false;
        this.renderLive();
        this.pushTimeline(message);
        break;
      case "file.changed":
        this.pushTimeline(message);
        if (this.tab === "files") {
          this.reloadFiles();
          if (data.path === this.selectedFile) this.selectFile(data.path);
        }
        break;
      case "human.request":
        this.maybeOpenSheet();
        break;
      default:
        this.pushTimeline(message);
    }
  }

  onPatch(keys) {
    const k = new Set(keys);
    const any = (...names) => names.some((n) => k.has(n));
    if (any("status", "phase", "requirements", "merged", "finished_at", "error")) this.renderHeader();
    if (any("human_requests", "status", "error")) { this.renderBanner(); this.syncSheet(); }
    if (any("agents", "human_requests", "approval", "merged", "status")) this.renderPipeline();
    this.renderStats();
    if (any("summary", "files_changed", "test_reports", "reviews")) this.renderTabs();
    if ((TAB_KEYS[this.tab] || []).some((name) => k.has(name))) this.renderTabSoon();
    if (this.tab === "files" && k.has("files_changed")) this.reloadFiles();
  }

  // ---------------------------------------------------------------- layout
  build() {
    this.$header = h("div", { class: "run-header" });
    this.$banner = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
    this.$pipeline = h("div", { class: "card pipeline" });
    this.$stats = h("div", { class: "stats" });
    this.$tabs = h("div", { class: "tabs-row" });
    this.$body = h("div");
    clear(this.root).append(this.$header, this.$banner, this.$pipeline, this.$stats, this.$tabs, this.$body);
    this.renderHeader();
    this.renderBanner();
    this.renderPipeline();
    this.renderStats();
    this.renderTabs();
    this.renderTab();
  }

  renderHeader() {
    const s = this.state;
    const [label, color] = STATUS[s.status] || [s.status, "gray"];
    const active = !TERMINAL.has(s.status);
    this.$elapsed = h("span", { class: "elapsed", title: "Elapsed" });
    const phase = active && s.phase && PHASES[s.phase] && s.status !== "waiting_human" ? ` · ${PHASES[s.phase]}` : "";
    clear(this.$header).append(
      h("div", { class: "grow" },
        h("h1", { class: "run-title" }, runName(s)),
        h("div", { class: "run-sub" }, icon("doc", "i-sm"), s.brd_filename, h("span", null, "·"), s.model_label,
          h("span", null, "·"), `started ${fmt.ago(s.created_at)}`)),
      h("div", { class: "run-actions" },
        h("span", { class: `pill ${color}` }, h("span", { class: `dot ${color} ${active ? "pulse" : ""}` }), label + phase),
        this.$elapsed,
        active ? h("button", { class: "btn btn-secondary btn-sm", onclick: () => this.cancel() }, icon("stop", "i-sm"), "Stop") : null,
        s.merged ? h("a", { class: "btn btn-primary btn-sm", href: `/api/runs/${this.id}/download` }, icon("download", "i-sm"), "Download") : null,
        !active ? h("button", { class: "icon-btn", title: "Delete this run", onclick: () => this.remove() }, icon("trash")) : null));
    this.renderElapsed();
  }

  renderElapsed() {
    if (!this.$elapsed || !this.state) return;
    const s = this.state;
    const end = s.finished_at || (TERMINAL.has(s.status) ? s.updated_at : Date.now() / 1000);
    this.$elapsed.textContent = fmt.duration(end - s.created_at);
  }

  renderBanner() {
    const s = this.state;
    clear(this.$banner);
    const pending = s.human_requests.filter((r) => r.status === "pending");
    if (pending.length && !this.sheet) {
      const request = pending[0];
      this.$banner.append(h("div", { class: "attention" },
        h("div", { class: "sheet-icon" }, icon("message")),
        h("div", { class: "grow" }, h("div", { class: "t" }, request.title),
          h("div", { class: "d" }, `${agentMeta(request.agent).title} is waiting for your input. The agents pause until you respond.`)),
        h("button", { class: "btn btn-primary", onclick: () => this.openSheet(request) }, "Respond")));
    }
    if ((s.status === "failed" || s.status === "interrupted") && s.error) {
      this.$banner.append(h("div", { class: "error-banner" }, icon("alert"),
        h("div", null, h("div", { style: { fontWeight: "600" } }, s.status === "failed" ? "The run stopped" : "Interrupted"),
          h("div", { class: "small" }, s.error))));
    }
  }

  agentStatus(name) {
    const s = this.state;
    if (name === "human") {
      if (s.human_requests.some((r) => r.status === "pending")) return { cls: "waiting", msg: "Your input is needed" };
      if (s.merged) return { cls: "done", msg: "Approved & merged" };
      if (s.status === "rejected") return { cls: "error", msg: "Rejected" };
      const answered = s.human_requests.filter((r) => r.status === "answered").length;
      return { cls: answered ? "done" : "", msg: answered ? `${answered} response${answered > 1 ? "s" : ""}` : "Only when needed" };
    }
    const agent = s.agents[name];
    if (!agent) return { cls: "", msg: "Idle" };
    const cls = { running: "active", waiting: "waiting", done: "done", error: "error" }[agent.status] || "";
    return { cls, msg: agent.message || (agent.status === "skipped" ? "Skipped" : "Idle") };
  }

  renderPipeline() {
    clear(this.$pipeline);
    agentList().forEach((agent, index) => {
      const st = this.agentStatus(agent.name);
      if (index) this.$pipeline.append(h("div", { class: `connector ${st.cls === "active" ? "flow" : ""}` }));
      this.$pipeline.append(h("div", { class: `agent-node ${st.cls}`, style: { "--agent": `var(--${agent.color})` }, title: agent.description || "" },
        h("div", { class: "ring" }, icon(agent.icon),
          st.cls === "done" ? h("span", { class: "badge" }, icon("check")) : st.cls === "error" ? h("span", { class: "badge" }, icon("x")) : null),
        h("div", { class: "name" }, agent.title),
        h("div", { class: "msg" }, st.msg)));
    });
  }

  renderStats() {
    const s = this.state;
    const build = s.plan ? s.plan.tasks.filter((t) => t.kind === "build") : [];
    const done = build.filter((t) => t.status === "done").length;
    const files = new Set(s.files_changed.map((f) => f.path)).size;
    const test = s.test_reports.at(-1);
    const review = s.reviews.at(-1);
    const tokens = Object.values(s.usage).reduce((sum, u) => sum + u.input_tokens + u.output_tokens, 0);
    const items = [
      ["Phase", PHASES[s.phase] || s.phase, ""],
      ["Tasks", s.plan ? `${done} / ${build.length}` : "—", ""],
      ["Files changed", files || "—", ""],
      ["Tests", test ? (test.success ? `${test.passed} passed` : `${test.failed + test.errors} failing`) : "—", test ? (test.success ? "green" : "red") : ""],
      ["Review", review ? (review.blocking ? "Changes requested" : review.findings.length ? `${review.findings.length} note(s)` : "Approved") : "—", review ? (review.blocking ? "orange" : "green") : ""],
      ["Fix rounds", String(s.iteration), ""],
      ["Tokens", tokens ? fmt.num(tokens) : "—", ""],
    ];
    clear(this.$stats).append(...items.map(([label, value, cls]) =>
      h("div", { class: "stat" }, h("div", { class: "l" }, label), h("div", { class: `v ${cls}` }, String(value)))));
  }

  renderTabs() {
    const s = this.state;
    const counts = {
      files: new Set(s.files_changed.map((f) => f.path)).size || null,
      tests: s.test_reports.length || null,
      review: s.reviews.at(-1)?.findings.length || null,
    };
    const seg = h("div", { class: "seg" }, TABS.filter(([key]) => key !== "summary" || s.summary).map(([key, label]) =>
      h("button", { type: "button", class: this.tab === key ? "active" : "", onclick: () => { this.tab = key; this.renderTabs(); this.renderTab(); } },
        label, counts[key] ? h("span", { class: "count" }, counts[key]) : null)));
    clear(this.$tabs).append(seg);
  }

  renderTab() {
    if (!this.$body) return;
    this.$timeline = this.$liveBody = this.$tree = this.$viewer = null;
    const render = {
      activity: this.tabActivity, plan: this.tabPlan, files: this.tabFiles, tests: this.tabTests,
      review: this.tabReview, summary: this.tabSummary, brd: this.tabBrd,
    }[this.tab] || this.tabActivity;
    clear(this.$body).append(render.call(this));
  }

  // ---------------------------------------------------------------- activity
  tabActivity() {
    this.$timeline = h("div", { class: "timeline" });
    const items = this.timeline.map((event) => this.timelineItem(event)).filter(Boolean);
    if (items.length) this.$timeline.append(...items);
    else this.$timeline.append(h("div", { class: "empty" }, h("span", { class: "spinner" }), h("div", { class: "small", style: { marginTop: "8px" } }, "Waiting for the agents to start…")));
    this.$liveHead = h("div", { class: "live-head" });
    this.$liveBody = h("pre", { class: "live-body" });
    this.renderLive();
    requestAnimationFrame(() => { if (this.$timeline) this.$timeline.scrollTop = this.$timeline.scrollHeight; });
    return h("div", { class: "activity" },
      h("div", { class: "card" }, this.$timeline),
      h("div", { class: "card live" }, this.$liveHead, this.$liveBody));
  }

  timelineItem(event) {
    const d = event.data || {};
    const agent = agentMeta(event.agent);
    const avatar = () => h("div", { class: `av bg-${agent.color} c-${agent.color}` }, icon(agent.icon));
    const full = (message, level = "") => h("div", { class: `tl ${level}` }, avatar(),
      h("div", { class: "body" },
        h("div", { class: "head" }, h("span", { class: "who" }, agent.title), h("span", { class: "time" }, fmt.clock(event.ts))),
        h("div", { class: "msg" }, message)));
    const compact = (...children) => h("div", { class: "tl compact" }, h("div", { class: "msg" }, children));
    switch (event.type) {
      case "agent.log":
        if (d.level === "muted") return compact(icon("git", "i-sm"), d.message);
        return full(d.message, d.level === "info" ? "" : d.level);
      case "file.changed":
        return compact(icon("doc", "i-sm"), d.action,
          h("span", { class: "file-link", onclick: () => this.openFile(d.path) }, d.path),
          d.additions ? h("span", { class: "add" }, `+${d.additions}`) : null,
          d.deletions ? h("span", { class: "del" }, `−${d.deletions}`) : null);
      case "llm.end":
        return d.ok === false
          ? compact(icon("alert", "i-sm"), h("span", { class: "del" }, d.error))
          : compact(icon("cpu", "i-sm"), `${PURPOSES[d.purpose] || d.purpose} · ${d.model} · ${fmt.num((d.input_tokens || 0) + (d.output_tokens || 0))} tokens · ${d.seconds}s`);
      case "run.status":
        if (d.status === "completed") return full("Run completed", "success");
        if (d.status === "failed") return full("Run failed", "error");
        if (d.status === "cancelled") return full("Run stopped", "warn");
        if (d.status === "rejected") return full("Work rejected", "warn");
        return null;
      default:
        return null;
    }
  }

  pushTimeline(event) {
    this.timeline.push(event);
    if (!this.$timeline) return;
    const el = this.timelineItem(event);
    if (!el) return;
    const t = this.$timeline;
    const nearBottom = t.scrollHeight - t.scrollTop - t.clientHeight < 120;
    t.querySelector(".empty")?.remove();
    t.append(el);
    if (nearBottom) t.scrollTop = t.scrollHeight;
  }

  renderLive() {
    if (!this.$liveBody) return;
    const live = this.live;
    const agent = agentMeta(live.agent);
    clear(this.$liveHead).append(
      h("div", { class: `av bg-${agent.color} c-${agent.color}`, style: { width: "30px", height: "30px", borderRadius: "9px", display: "grid", placeItems: "center" } },
        icon(live.agent ? agent.icon : "terminal", "i-sm")),
      h("div", { class: "grow" },
        h("div", { class: "t" }, live.agent ? `${agent.title} · ${PURPOSES[live.purpose] || live.purpose}` : "Live output"),
        h("div", { class: "d" }, live.agent ? live.model : "What the agents write, as they write it")),
      live.streaming ? h("span", { class: "pill blue" }, h("span", { class: "dot blue pulse" }), "Live") : null);
    this.$liveBody.textContent = live.text || (live.agent ? "" : "Nothing yet.");
    this.$cursor = null;
    if (live.streaming) {
      this.$cursor = h("span", { class: "cursor" });
      this.$liveBody.append(this.$cursor);
    }
    this.$liveBody.scrollTop = this.$liveBody.scrollHeight;
  }

  appendLive(text) {
    this.live.text += text;
    if (this.live.text.length > 150000) this.live.text = this.live.text.slice(-120000);
    const body = this.$liveBody;
    if (!body) return;
    const nearBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
    const node = document.createTextNode(text);
    if (this.$cursor && this.$cursor.parentNode === body) body.insertBefore(node, this.$cursor);
    else body.append(node);
    if (nearBottom) body.scrollTop = body.scrollHeight;
  }

  // ---------------------------------------------------------------- plan
  tabPlan() {
    const s = this.state;
    const r = s.requirements;
    if (!r) return emptyState("sparkles", "The Supervisor is reading your BRD", "Requirements, decisions and the plan appear here.");
    const list = (title, items) => items?.length
      ? [h("div", { class: "label", style: { marginTop: "12px" } }, title), h("ul", { class: "list" }, items.map((x) => h("li", null, inline(String(x)))))]
      : null;
    const requirements = h("div", { class: "card card-pad" },
      h("h3", { class: "card-title" }, icon("doc"), "Requirements"),
      h("div", { class: "prose" }, inline(r.summary || "")),
      list("Functional", r.functional), list("Non-functional", r.non_functional), list("Inputs", r.inputs), list("Outputs", r.outputs));
    const decisions = h("div", { class: "card card-pad" },
      h("h3", { class: "card-title" }, icon("message"), "Decisions"),
      s.clarifications.length
        ? s.clarifications.map((c) => h("div", { class: "qa" }, h("div", { class: "q" }, c.question), h("div", { class: "a" }, c.answer)))
        : h("div", { class: "muted small" }, "No questions were needed. The agents worked from the BRD."),
      list("Assumptions", r.assumptions));
    const plan = s.plan;
    const planCard = h("div", { class: "card card-pad" },
      h("h3", { class: "card-title" }, icon("box"), "Implementation plan", plan ? h("span", { class: "tag mono" }, plan.package_name) : null),
      plan
        ? [plan.architecture ? h("div", { class: "prose", style: { marginBottom: "4px" } }, plan.architecture) : null, plan.tasks.map((t) => this.taskRow(t))]
        : h("div", { class: "muted row" }, h("span", { class: "spinner" }), "Planning…"));
    return column(h("div", { class: "grid-2" }, requirements, decisions), planCard);
  }

  taskRow(task) {
    const marker = task.status === "in_progress"
      ? h("span", { class: "spinner", style: { width: "11px", height: "11px", borderWidth: "1.5px" } })
      : task.status === "done" ? icon("check") : task.status === "failed" ? icon("x") : null;
    return h("div", { class: `task ${task.status}` },
      h("div", { class: "st" }, marker),
      h("div", { class: "grow" },
        h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "tag mono" }, task.id), h("span", { class: "tt" }, task.title),
          task.kind === "fix" ? h("span", { class: "tag major" }, "fix round") : null),
        task.description ? h("div", { class: "td" }, task.description.slice(0, 500)) : null,
        task.files.length ? h("div", { class: "files" }, task.files.map((f) =>
          h("span", { class: "tag mono", style: { cursor: "pointer" }, onclick: () => this.openFile(f) }, f))) : null,
        task.acceptance.length ? h("ul", { class: "list small", style: { marginTop: "6px" } }, task.acceptance.map((a) => h("li", null, inline(String(a))))) : null));
  }

  // ---------------------------------------------------------------- files
  tabFiles() {
    this.$tree = h("div", { class: "tree" }, h("div", { class: "muted small", style: { padding: "8px" } }, "Loading…"));
    this.$viewer = h("div", { class: "viewer" });
    this.loadFiles();
    this.renderViewer();
    return h("div", { class: "card files-layout" }, this.$tree, this.$viewer);
  }

  async loadFiles() {
    try {
      const result = await api.files(this.id);
      this.fileList = result.files;
      this.commits = result.commits || [];
      this.renderTree();
      if (!this.selectedFile && this.fileList.length) {
        const rank = [/\/core\.py$/, /^app\.py$/, /\.py$/, /^README\.md$/];
        const preferred = rank.map((re) => this.fileList.find((f) => re.test(f.path) && !f.path.startsWith("tests/"))).find(Boolean) || this.fileList[0];
        this.selectFile(preferred.path);
      }
    } catch (error) {
      if (this.$tree) clear(this.$tree).append(h("div", { class: "muted small", style: { padding: "8px" } }, error.message));
    }
  }

  renderTree() {
    if (!this.$tree) return;
    const changed = new Set(this.state.files_changed.map((f) => f.path));
    const groups = new Map();
    for (const file of this.fileList) {
      const i = file.path.lastIndexOf("/");
      const dir = i >= 0 ? file.path.slice(0, i) : "";
      if (!groups.has(dir)) groups.set(dir, []);
      groups.get(dir).push(file);
    }
    const dirs = [...groups.keys()].sort((a, b) => (a === "" ? -1 : b === "" ? 1 : a.localeCompare(b)));
    clear(this.$tree);
    if (!this.fileList.length) {
      this.$tree.append(h("div", { class: "muted small", style: { padding: "8px" } }, "No files yet."));
    }
    for (const dir of dirs) {
      if (dir) this.$tree.append(h("div", { class: "dir" }, icon("folder", "i-sm"), dir));
      for (const file of groups.get(dir)) {
        const name = file.path.slice(dir ? dir.length + 1 : 0);
        this.$tree.append(h("div", {
          class: `f ${file.path === this.selectedFile ? "active" : ""}`, style: { paddingLeft: dir ? "22px" : "8px" },
          onclick: () => this.selectFile(file.path),
        }, icon("doc", "i-sm"), h("span", { class: "n" }, name), changed.has(file.path) ? h("span", { class: "ch", title: "Changed by the agents" }) : null));
      }
    }
    if (this.commits.length) {
      this.$tree.append(h("div", { class: "dir", style: { marginTop: "14px" } }, icon("git", "i-sm"), "Commits"),
        ...this.commits.slice(0, 12).map((c) => h("div", { class: "f", style: { cursor: "default" }, title: c.subject },
          h("span", { class: "tag mono" }, c.sha), h("span", { class: "n small" }, c.subject))));
    }
  }

  async selectFile(path) {
    this.selectedFile = path;
    this.fileContent = null;
    this.renderTree();
    this.renderViewer();
    try {
      const result = await api.file(this.id, path);
      if (this.selectedFile === path) { this.fileContent = result; this.renderViewer(); }
    } catch (error) {
      if (this.selectedFile === path) { this.fileContent = { path, content: null, note: error.message }; this.renderViewer(); }
    }
  }

  renderViewer() {
    if (!this.$viewer) return;
    clear(this.$viewer);
    if (!this.selectedFile) {
      this.$viewer.append(h("div", { class: "empty" }, icon("doc"), h("div", { class: "t" }, "No file selected"), h("div", { class: "small" }, "Files appear as the Coder writes them.")));
      return;
    }
    const changes = this.state.files_changed.filter((c) => c.path === this.selectedFile).reverse();
    const toggle = segmented([["content", "Content"], ["changes", `Changes${changes.length ? ` · ${changes.length}` : ""}`]], this.fileMode, (mode) => { this.fileMode = mode; this.renderViewer(); });
    const copy = h("button", {
      class: "icon-btn", title: "Copy file",
      onclick: () => { navigator.clipboard?.writeText(this.fileContent?.content || ""); toast("Copied", { type: "success", timeout: 1500 }); },
    }, icon("copy"));
    this.$viewer.append(h("div", { class: "viewer-head" }, h("span", { class: "p" }, this.selectedFile), toggle, copy));
    if (this.fileMode === "changes") {
      if (!changes.length) this.$viewer.append(h("div", { class: "empty small" }, "This file was not changed in this run."));
      for (const change of changes) {
        const who = agentMeta(change.agent);
        this.$viewer.append(
          h("div", { class: "change-head" }, h("span", { class: `c-${who.color}`, style: { fontWeight: "600" } }, who.title),
            change.task_id ? h("span", { class: "tag mono" }, change.task_id) : null, change.action,
            h("span", { class: "add" }, `+${change.additions}`), h("span", { class: "del" }, `−${change.deletions}`),
            h("span", { class: "spacer" }), h("span", { class: "muted" }, fmt.clock(change.ts))),
          diffView(change.diff));
      }
      return;
    }
    if (!this.fileContent) { this.$viewer.append(h("div", { class: "empty" }, h("span", { class: "spinner" }))); return; }
    if (this.fileContent.content == null) { this.$viewer.append(h("div", { class: "empty small" }, this.fileContent.note || "Can't show this file.")); return; }
    this.$viewer.append(codeView(this.fileContent.content, this.selectedFile));
  }

  openFile(path) {
    this.tab = "files";
    this.fileMode = "content";
    this.selectedFile = path;
    this.renderTabs();
    this.renderTab();
    this.selectFile(path);
  }

  // ---------------------------------------------------------------- tests
  tabTests() {
    const reports = this.state.test_reports;
    if (!reports.length) return emptyState("flask", "No test runs yet", "The Tester runs the suite once the Coder finishes the planned tasks.");
    const last = reports.at(-1);
    const head = h("div", { class: "card card-pad" },
      h("div", { class: "row" },
        h("h3", { class: "card-title", style: { margin: "0" } }, icon("flask"), last.success ? "All tests passing" : "Tests failing"),
        h("span", { class: "spacer" }),
        h("span", { class: `pill ${last.success ? "green" : "red"}` }, `Run ${reports.length}`)),
      h("div", { class: "big-stats", style: { marginTop: "18px" } },
        big(last.passed, "Passed", "c-green"), big(last.failed, "Failed", last.failed ? "c-red" : ""),
        big(last.errors, "Errors", last.errors ? "c-red" : ""), big(last.skipped, "Skipped"), big(`${last.duration}s`, "Duration")),
      last.note ? h("div", { class: "warn-box", style: { marginTop: "14px" } }, last.note) : null,
      last.failures.map((f) => h("details", { class: "failure" },
        h("summary", null, h("span", { class: `tag ${f.kind === "error" ? "blocker" : "major"}` }, f.kind), h("span", { class: "mono small grow" }, f.test)),
        f.message ? h("div", { style: { padding: "0 14px 10px", fontSize: "13px" } }, f.message) : null,
        f.details ? h("pre", null, f.details) : null)),
      last.output ? h("details", { class: "failure" }, h("summary", null, icon("terminal", "i-sm"), "Full output"), h("pre", null, last.output)) : null);
    const history = reports.length > 1 ? h("div", { class: "card card-pad" },
      h("h3", { class: "card-title" }, icon("clock"), "History"),
      reports.map((r, i) => h("div", { class: "history-row" },
        h("span", { class: `dot ${r.success ? "green" : "red"}` }), h("span", { style: { fontWeight: "500" } }, `Run ${i + 1}`),
        h("span", { class: "muted" }, r.iteration ? `after fix round ${r.iteration}` : "first run"),
        h("span", { class: "spacer" }), `${r.passed} passed · ${r.failed + r.errors} failing`,
        h("span", { class: "muted" }, fmt.clock(r.ts))))) : null;
    return column(head, history);
  }

  // ---------------------------------------------------------------- review
  tabReview() {
    const reviews = this.state.reviews;
    if (!reviews.length) return emptyState("shield", "No review yet", "The Reviewer checks bugs, security and style after the tests pass.");
    const r = reviews.at(-1);
    const counts = ["blocker", "major", "minor", "info"].map((sev) => [sev, r.findings.filter((f) => f.severity === sev).length]).filter(([, n]) => n);
    const sourceLabel = { llm: "AI review", ruff: "ruff", static: "static check" };
    return column(h("div", { class: "card card-pad" },
      h("div", { class: "row" },
        h("h3", { class: "card-title", style: { margin: "0" } }, icon("shield"), "Code review"),
        h("span", { class: "spacer" }),
        h("span", { class: `pill ${r.blocking ? "orange" : "green"}` }, r.blocking ? "Changes requested" : "Approved")),
      r.summary ? h("p", { class: "prose" }, r.summary) : null,
      counts.length ? h("div", { class: "row wrap", style: { gap: "6px", margin: "4px 0 6px" } }, counts.map(([sev, n]) => h("span", { class: `tag ${sev}` }, `${n} ${sev}`))) : null,
      r.findings.length ? r.findings.map((f) => h("div", { class: "finding" },
        h("span", { class: `tag ${f.severity}`, style: { flex: "none" } }, f.severity),
        h("div", { class: "grow" },
          h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "tag" }, f.category),
            f.file ? h("span", { class: "loc", onclick: () => this.openFile(f.file) }, `${f.file}${f.line ? `:${f.line}` : ""}`) : null,
            h("span", { class: "spacer" }), h("span", { class: "muted small" }, sourceLabel[f.source] || f.source)),
          h("div", { class: "m" }, f.message),
          f.suggestion ? h("div", { class: "s" }, f.suggestion) : null)))
        : h("div", { class: "muted", style: { padding: "8px 0" } }, "No issues found.")),
      reviews.length > 1 ? h("div", { class: "card card-pad" }, h("h3", { class: "card-title" }, icon("clock"), "Earlier reviews"),
        reviews.slice(0, -1).map((rev, i) => h("div", { class: "history-row" },
          h("span", { class: `dot ${rev.blocking ? "orange" : "green"}` }), `Review ${i + 1}`,
          h("span", { class: "muted grow" }, rev.summary), `${rev.findings.length} finding(s)`))) : null);
  }

  // ---------------------------------------------------------------- summary & BRD
  tabSummary() {
    const s = this.state;
    const copyPath = () => { navigator.clipboard?.writeText(s.output_path); toast("Path copied", { type: "success", timeout: 1500 }); };
    return column(
      s.merged ? h("div", { class: "card card-pad" },
        h("div", { class: "success-hero" },
          h("div", { class: "ic" }, icon("check", "i-lg")),
          h("div", { class: "grow" },
            h("div", { style: { font: "600 18px/1.3 var(--font-display)" } }, "Merged and delivered"),
            h("div", { class: "muted" }, "You approved the work and it was merged into main.")),
          h("a", { class: "btn btn-primary", href: `/api/runs/${this.id}/download` }, icon("download", "i-sm"), "Download .zip")),
        h("div", { class: "path-box", style: { marginTop: "16px" } }, icon("folder", "i-sm"), h("span", null, s.output_path),
          h("button", { class: "icon-btn", style: { width: "26px", height: "26px" }, title: "Copy path", onclick: copyPath }, icon("copy", "i-sm")))) : null,
      h("div", { class: "card card-pad" }, renderMarkdown(s.summary || "The summary will appear here when the work is done.")));
  }

  tabBrd() {
    return h("div", { class: "card card-pad" },
      h("h3", { class: "card-title" }, icon("doc"), this.state.brd_filename),
      h("pre", { class: "brd-text" }, this.state.brd_text));
  }

  // ---------------------------------------------------------------- human in the loop
  maybeOpenSheet() {
    if (this.sheet || !this.state) return;
    const pending = this.state.human_requests.find((r) => r.status === "pending" && !this.dismissed.has(r.id));
    if (pending) this.openSheet(pending);
  }

  openSheet(request) {
    if (this.sheet) return;
    this.sheet = openHumanSheet(request, {
      onSubmit: (response) => api.respond(this.id, request.id, response),
      onDismiss: () => this.dismissed.add(request.id),
      onClosed: () => { this.sheet = null; this.renderBanner(); },
    });
    this.renderBanner();
  }

  syncSheet() {
    if (!this.sheet) { this.maybeOpenSheet(); return; }
    const request = this.state.human_requests.find((r) => r.id === this.sheet.requestId);
    if (!request || request.status !== "pending") this.sheet.close();
  }

  // ---------------------------------------------------------------- actions
  async cancel() {
    try {
      await api.cancelRun(this.id);
      toast("Run stopped");
    } catch (error) {
      toast(error.message, { type: "error" });
    }
  }

  async remove() {
    if (!confirm(`Delete "${runName(this.state)}" and its workspace? Exported projects in the output folder are kept.`)) return;
    try {
      await api.deleteRun(this.id);
      store.navigate("#/new");
    } catch (error) {
      toast(error.message, { type: "error" });
    }
  }
}
