// Settings drawer: model provider and keys, installed Ollama models (+ install), per-agent models,
// human-in-the-loop and quality-gate options. Saved to <data_dir>/settings.json and secrets.json.

import { api, pullOllamaModel } from "./api.js";
import { clear, fmt, h, icon, segmented, toast } from "./dom.js";
import { agentList, providerOrder, sameModel, store } from "./store.js";

const POPULAR_OLLAMA = ["qwen2.5-coder:7b", "qwen3:8b", "llama3.1:8b", "deepseek-coder-v2:16b", "codellama:13b"];
const SEVERITIES = ["blocker", "major", "minor", "info"];
const MODEL_NAME = /^[A-Za-z0-9][\w.\-/:]*$/;

let open = false;

function toggle(checked, onChange) {
  const input = h("input", { type: "checkbox" });
  input.checked = !!checked;
  input.addEventListener("change", () => onChange(input.checked));
  return h("label", { class: "switch" }, input, h("span"));
}

function settingRow(title, detail, control) {
  return h("div", { class: "setting-row" },
    h("div", { class: "txt" }, h("div", { class: "t" }, title), detail ? h("div", { class: "d" }, detail) : null),
    control);
}

function numberInput(value, { min = 0, max = 100000, width = "90px" }, onChange) {
  const input = h("input", { class: "input", type: "number", min, max, value: String(value), style: { width } });
  input.addEventListener("change", () => {
    const n = Math.max(min, Math.min(max, parseInt(input.value, 10) || 0));
    input.value = String(n);
    onChange(n);
  });
  return input;
}

function section(title, ...children) {
  return h("div", null, h("div", { class: "section-title" }, title), children);
}

function pullLabel(status = "") {
  if (status.startsWith("pulling ") && status !== "pulling manifest") return "Downloading";
  return status ? status[0].toUpperCase() + status.slice(1) : "Starting…";
}

export async function openSettings() {
  if (open) return;
  open = true;
  let settings;
  try {
    settings = await api.settings();
  } catch (error) {
    open = false;
    toast(error.message, { type: "error" });
    return;
  }

  // ---------------------------------------------------------------- draft state
  const providers = settings.providers;
  const names = providerOrder(settings);
  const s = {
    selected: settings.default_model.provider in providers ? settings.default_model.provider : names[0],
    modelBy: {},
    keys: {},
    removals: new Set(),
    baseUrls: {},
    remoteModels: {},
    test: null,
    ollama: { loading: false, models: null, error: null, base: "" },
    pull: null,
    pullName: "",
    agentModels: JSON.parse(JSON.stringify(settings.agent_models || {})),
    workflow: { ...settings.workflow },
    hitl: { ...settings.hitl },
    testing: { ...settings.testing },
    review: { ...settings.review, block_on: [...settings.review.block_on] },
  };
  for (const name of names) {
    const p = providers[name];
    s.modelBy[name] = name === settings.default_model.provider ? settings.default_model.model : (p.models[0] || "");
    s.baseUrls[name] = p.base_url && p.base_url !== p.default_base_url ? p.base_url : "";
  }
  const initialBaseUrls = { ...s.baseUrls };
  const pullRefs = {};

  // ---------------------------------------------------------------- shell
  const backdrop = h("div", { class: "drawer-backdrop", onclick: () => close() });
  const body = h("div", { class: "drawer-body" });
  const saveButton = h("button", { class: "btn btn-primary", onclick: () => save() }, "Save");
  const drawer = h("aside", { class: "drawer", role: "dialog", "aria-label": "Settings" },
    h("div", { class: "drawer-head" }, h("h2", null, "Settings"),
      h("button", { class: "icon-btn", title: "Close", onclick: () => close() }, icon("x"))),
    body,
    h("div", { class: "drawer-foot" },
      h("button", { class: "btn btn-secondary", onclick: () => close() }, "Cancel"), saveButton));
  const overlays = document.getElementById("overlays");
  overlays.append(backdrop, drawer);
  const onKey = (event) => { if (event.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);

  function close() {
    if (!open) return;
    open = false;
    document.removeEventListener("keydown", onKey);
    backdrop.remove();
    drawer.remove();
  }

  // ---------------------------------------------------------------- provider grid & panel
  const $grid = h("div", { class: "provider-grid" });
  const $panel = h("div", { class: "card card-pad", style: { display: "flex", flexDirection: "column", gap: "14px", marginTop: "10px" } });

  function providerStatus(name) {
    const p = providers[name];
    if (p.type === "ollama") {
      const count = s.ollama.models?.filter((m) => m.chat).length;
      return [s.ollama.error ? "red" : "green", s.ollama.models ? `Local · ${count} model${count === 1 ? "" : "s"}` : "Local"];
    }
    if (p.type === "mock") return ["gray", "Offline demo"];
    if (s.keys[name]) return ["blue", "Key added"];
    if (p.has_key && !s.removals.has(name)) return ["green", p.key_source === "environment" ? "Key from env" : "Key saved"];
    return p.needs_key ? ["orange", "Add API key"] : ["gray", "No key needed"];
  }

  function renderGrid() {
    clear($grid).append(...names.map((name) => {
      const p = providers[name];
      const [color, status] = providerStatus(name);
      return h("button", {
        type: "button", class: `provider ${name === s.selected ? "active" : ""}`,
        onclick: () => {
          if (s.selected === name) return;
          s.selected = name;
          s.test = null;
          renderGrid();
          renderPanel();
          if (p.type === "ollama" && !s.ollama.models && !s.ollama.loading) loadOllama();
        },
      },
      h("span", { class: "check" }, icon("check")),
      h("div", { class: "pn" }, p.label || name),
      h("div", { class: "ps" }, h("span", { class: `dot ${color}` }), status));
    }));
  }

  function renderPanel() {
    if (!open) return;
    const name = s.selected;
    const p = providers[name];
    clear($panel);
    if (p.type === "ollama") ollamaPanel(name, p);
    else if (p.type === "mock") mockPanel(name, p);
    else cloudPanel(name, p);
    $panel.append(testRow(name, p));
  }

  // ---------------------------------------------------------------- Ollama
  async function loadOllama() {
    s.ollama.loading = true;
    renderPanel();
    try {
      const result = await api.ollamaModels(s.baseUrls.ollama || "");
      s.ollama.models = result.models;
      s.ollama.base = result.base_url;
      s.ollama.error = result.ok ? null : result.error;
      const chat = result.models.filter((m) => m.chat);
      if (chat.length && !chat.some((m) => sameModel(m.id, s.modelBy.ollama)) && !s.modelBy.ollama) s.modelBy.ollama = chat[0].id;
    } catch (error) {
      s.ollama.models = [];
      s.ollama.error = error.message;
    }
    s.ollama.loading = false;
    renderGrid();
    renderPanel();
  }

  function ollamaPanel(name, p) {
    const url = h("input", { class: "input mono grow", placeholder: p.default_base_url || "http://localhost:11434", value: s.baseUrls[name] });
    url.addEventListener("change", () => { s.baseUrls[name] = url.value.trim(); loadOllama(); });
    $panel.append(h("div", { class: "field" }, h("label", null, "Ollama server"),
      h("div", { class: "row", style: { gap: "8px" } }, url,
        h("button", { class: "icon-btn", title: "Refresh the model list", onclick: () => loadOllama() }, icon("refresh")))));

    const o = s.ollama;
    const head = h("div", { class: "row" }, h("label", { class: "label grow" }, "Installed models"));
    if (o.loading) head.append(h("span", { class: "spinner" }));
    $panel.append(head);
    if (o.error) {
      $panel.append(h("div", { class: "warn-box" }, h("div", { class: "t" }, "Can't reach Ollama"),
        h("div", null, o.error), h("div", { class: "small", style: { marginTop: "6px" } },
          "Start the Ollama app (or run ", h("code", null, "ollama serve"), "), then refresh. Get it from ollama.com.")));
    } else if (o.models && !o.models.length) {
      $panel.append(h("div", { class: "muted small" }, "No models installed yet. Install one below."));
    } else if (o.models) {
      $panel.append(h("div", { class: "model-list" }, o.models.map((m) => {
        const active = m.chat && sameModel(m.id, s.modelBy[name]);
        const meta = [m.parameter_size, m.quantization, fmt.bytes(m.size)].filter(Boolean).join(" · ");
        return h("div", {
          class: `model-row ${active ? "active" : ""} ${m.chat ? "" : "disabled"}`,
          title: m.chat ? "" : "Embedding model: it can't write code",
          onclick: () => { if (!m.chat) return; s.modelBy[name] = m.id; s.test = null; renderPanel(); },
        },
        h("span", { class: "radio" }),
        h("div", { class: "grow" }, h("div", { class: "mn" }, m.id), meta ? h("div", { class: "md" }, meta) : null),
        (m.capabilities || []).includes("thinking") ? h("span", { class: "tag" }, "reasoning") : null,
        (m.capabilities || []).includes("tools") ? h("span", { class: "tag" }, "tools") : null,
        m.chat ? null : h("span", { class: "tag" }, "embedding"));
      })));
      const chosen = s.modelBy[name];
      if (chosen && !o.models.some((m) => sameModel(m.id, chosen))) {
        $panel.append(h("div", { class: "warn-box" }, h("span", { class: "mono" }, chosen), " isn't installed. Pick an installed model or install it below."));
      }
    }

    // Install a model by name.
    const input = h("input", { class: "input mono grow", placeholder: "Model name, e.g. qwen2.5-coder:7b", value: s.pullName });
    input.addEventListener("input", () => { s.pullName = input.value; });
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") install(input.value); });
    const busy = !!s.pull?.busy;
    $panel.append(h("div", { class: "field" },
      h("label", null, "Install a model"),
      h("div", { class: "row", style: { gap: "8px" } }, input,
        h("button", { class: "btn btn-primary", disabled: busy, onclick: () => install(input.value) }, icon("download", "i-sm"), busy ? "Installing…" : "Install")),
      h("div", { class: "row wrap", style: { gap: "6px" } },
        h("span", { class: "hint" }, "Popular:"),
        POPULAR_OLLAMA.map((model) => h("button", {
          type: "button", class: "chip", onclick: () => { s.pullName = model; input.value = model; input.focus(); },
        }, model))),
      h("div", { class: "hint" }, "Any name from ollama.com/library works. Downloads are a few GB; the 7–8B models run well on 16 GB of RAM.")));

    if (s.pull) {
      pullRefs.status = h("span", { class: "grow" });
      pullRefs.bytes = h("span", { class: "muted" });
      pullRefs.bar = h("div");
      pullRefs.progress = h("div", { class: "progress" }, pullRefs.bar);
      const box = h("div", { style: { display: "flex", flexDirection: "column", gap: "8px", padding: "12px 14px", borderRadius: "12px", background: "var(--sunken)" } },
        h("div", { class: "row small" }, h("span", { class: "mono", style: { fontWeight: "600" } }, s.pull.model), pullRefs.status, pullRefs.bytes),
        pullRefs.progress);
      if (s.pull.error) {
        pullRefs.progress.style.display = "none";
        const unknown = /does not exist|not found|manifest unknown/i.test(s.pull.error);
        box.append(h("div", { class: "result-line bad" }, icon("alert", "i-sm"), s.pull.error));
        if (unknown) box.append(h("div", { class: "hint" }, "Check the exact name and tag on ollama.com/library, for example qwen2.5-coder:7b."));
      }
      $panel.append(box);
      updatePull();
    }
  }

  function updatePull() {
    const pull = s.pull;
    if (!pull || !pullRefs.bar) return;
    pullRefs.status.textContent = pull.error ? " · failed" : ` · ${pullLabel(pull.status)}`;
    pullRefs.bytes.textContent = pull.total ? `${fmt.bytes(pull.completed)} of ${fmt.bytes(pull.total)}` : "";
    const pct = pull.total ? Math.min(100, (pull.completed / pull.total) * 100) : 0;
    pullRefs.progress.classList.toggle("indeterminate", pull.busy && !pull.total);
    pullRefs.bar.style.width = `${pull.error ? 0 : pct}%`;
  }

  async function install(raw) {
    const model = (raw || "").trim();
    if (!model) { toast("Type a model name first, e.g. qwen2.5-coder:7b"); return; }
    if (!MODEL_NAME.test(model)) { toast("That doesn't look like an Ollama model name.", { type: "error" }); return; }
    if (s.pull?.busy) return;
    s.pull = { model, status: "", completed: 0, total: 0, busy: true, error: null };
    renderPanel();
    try {
      await pullOllamaModel(model, s.baseUrls.ollama || "", (progress) => {
        s.pull.status = progress.status || s.pull.status;
        if (progress.total) {
          s.pull.total = progress.total;
          s.pull.completed = progress.completed || 0;
        } else if (!progress.status?.startsWith("pulling ")) {
          s.pull.total = 0;
        }
        updatePull();
      });
      toast(`${model} is installed`, { type: "success" });
      s.pull = null;
      s.pullName = "";
      s.modelBy.ollama = model;
      if (open) await loadOllama();
    } catch (error) {
      s.pull.busy = false;
      s.pull.error = error.message;
      if (open) renderPanel();
      else toast(`Installing ${model} failed: ${error.message}`, { type: "error" });
    }
  }

  // ---------------------------------------------------------------- cloud providers
  function cloudPanel(name, p) {
    const source = { settings: "saved here", config: "from your config file", environment: "from the environment" }[p.key_source] || "";
    const keyInput = h("input", {
      class: "input mono grow", type: "password", autocomplete: "off", spellcheck: "false",
      placeholder: p.has_key && !s.removals.has(name) ? `Saved key ${p.key_hint} (${source}). Paste a new one to replace it.` : "Paste your API key",
      value: s.keys[name] || "",
    });
    keyInput.addEventListener("input", () => {
      s.keys[name] = keyInput.value.trim();
      if (s.keys[name]) s.removals.delete(name);
      renderGrid();
    });
    const canRemove = p.has_key && p.key_source === "settings" && !s.removals.has(name);
    $panel.append(h("div", { class: "field" },
      h("label", null, p.needs_key ? "API key" : "API key (optional)"),
      h("div", { class: "row", style: { gap: "8px" } }, keyInput,
        canRemove ? h("button", { class: "btn btn-danger btn-sm", onclick: () => { s.removals.add(name); s.keys[name] = ""; renderGrid(); renderPanel(); } }, "Remove") : null),
      s.removals.has(name) ? h("div", { class: "hint" }, "The saved key will be removed when you save.") : null,
      p.key_source === "environment" && !s.keys[name] ? h("div", { class: "hint" }, "Using the key from an environment variable. A key saved here takes priority.") : null,
      h("div", { class: "hint" }, icon("lock", "i-sm"), " Keys are stored on this machine only, in secrets.json in the data folder, and never sent to the browser again.")));

    const listId = `models-${name}`;
    const options = s.remoteModels[name] || p.models.map((id) => ({ id }));
    const datalist = h("datalist", { id: listId }, options.map((m) => h("option", { value: m.id }, m.name || null)));
    const modelInput = h("input", { class: "input mono grow", list: listId, placeholder: p.models[0] || "model id", value: s.modelBy[name] });
    modelInput.addEventListener("input", () => { s.modelBy[name] = modelInput.value.trim(); s.test = null; });
    const loadButton = h("button", { class: "btn btn-ghost btn-sm" }, icon("refresh", "i-sm"), "Load list");
    loadButton.addEventListener("click", async () => {
      loadButton.disabled = true;
      try {
        const result = await api.models(name, { api_key: s.keys[name] || null, base_url: s.baseUrls[name] || null });
        s.remoteModels[name] = result.models;
        if (result.error) toast(result.error, { type: "error" });
        else toast(`${result.models.length} models available`, { type: "success", timeout: 2000 });
        renderPanel();
      } catch (error) {
        toast(error.message, { type: "error" });
        loadButton.disabled = false;
      }
    });
    $panel.append(h("div", { class: "field" },
      h("label", null, "Model"),
      h("div", { class: "row", style: { gap: "8px" } }, modelInput, loadButton),
      datalist,
      h("div", { class: "row wrap", style: { gap: "6px" } }, p.models.slice(0, 6).map((id) => h("button", {
        type: "button", class: `chip ${id === s.modelBy[name] ? "active" : ""}`,
        onclick: () => { s.modelBy[name] = id; s.test = null; renderPanel(); },
      }, id)))));

    const url = h("input", { class: "input mono", placeholder: p.default_base_url || "https://…/v1", value: s.baseUrls[name] });
    url.addEventListener("input", () => { s.baseUrls[name] = url.value.trim(); });
    const advanced = h("details", { open: !!s.baseUrls[name] || p.type === "openai_compatible" },
      h("summary", { class: "label", style: { cursor: "pointer" } }, "Advanced"),
      h("div", { class: "field", style: { marginTop: "10px" } }, h("label", null, "Base URL"), url,
        h("div", { class: "hint" }, "For a company gateway, proxy or Azure-style endpoint. Leave empty for the default.")));
    $panel.append(advanced);
  }

  function mockPanel(name) {
    s.modelBy[name] = s.modelBy[name] || "demo";
    $panel.append(h("div", { class: "row", style: { alignItems: "flex-start" } },
      h("div", { class: "sheet-icon", style: { flex: "none" } }, icon("sparkles")),
      h("div", { class: "prose" },
        h("p", { style: { margin: "0 0 6px" } }, h("strong", null, "Demo mode"), " runs a scripted, offline agent team. No API key, GPU or internet needed."),
        h("p", { class: "muted small", style: { margin: "0" } },
          "It always builds the same small sample tool, including one failing test that the agents fix. Use it to see the whole flow, then pick a real model."))));
  }

  // ---------------------------------------------------------------- connection test
  function testRow(name, p) {
    const button = h("button", { class: "btn btn-secondary btn-sm", disabled: !!s.test?.busy }, icon("bolt", "i-sm"), s.test?.busy ? "Testing…" : "Test connection");
    button.addEventListener("click", async () => {
      const model = s.modelBy[name];
      if (!model) { toast("Choose a model first", { type: "error" }); return; }
      s.test = { busy: true };
      renderPanel();
      try {
        const result = await api.testProvider({ provider: name, model, api_key: s.keys[name] || null, base_url: s.baseUrls[name] || null });
        s.test = result;
      } catch (error) {
        s.test = { ok: false, error: error.message };
      }
      if (open && s.selected === name) renderPanel();
    });
    const t = s.test;
    const result = t && !t.busy
      ? h("div", { class: `result-line ${t.ok ? "ok" : "bad"}` }, icon(t.ok ? "check" : "alert", "i-sm"),
        t.ok ? `${s.modelBy[name]} replied in ${t.seconds}s` : t.error)
      : h("div", { class: "hint" }, {
        ollama: "The first call loads the model into memory and can take a minute.",
        mock: "Runs instantly. No network or key needed.",
      }[p.type] || (p.needs_key ? "Sends one tiny request with the key above." : "Sends one tiny request to the endpoint."));
    return h("div", { class: "row", style: { paddingTop: "4px", borderTop: "1px solid var(--hairline)", paddingBlockStart: "14px" } },
      button, h("div", { class: "grow" }, result));
  }

  // ---------------------------------------------------------------- per-agent models
  function agentModelsCard() {
    const card = h("div", { class: "card card-pad" },
      h("div", { class: "hint", style: { marginBottom: "6px" } }, "Optional. Give an agent its own model, for example a strong model for the Coder and a small local one for Search. Default uses the model above."));
    for (const agent of agentList().filter((a) => a.name !== "human")) {
      const current = s.agentModels[agent.name] || {};
      const select = h("select", { class: "select" },
        h("option", { value: "" }, "Default"),
        names.map((n) => h("option", { value: n, selected: current.provider === n }, providers[n].label || n)));
      const input = h("input", { class: "input mono", placeholder: current.provider ? "model id" : "—", value: current.model || "", disabled: !current.provider });
      select.addEventListener("change", () => {
        if (!select.value) { delete s.agentModels[agent.name]; input.value = ""; input.disabled = true; input.placeholder = "—"; return; }
        s.agentModels[agent.name] = { ...(s.agentModels[agent.name] || {}), provider: select.value, model: input.value.trim() || s.modelBy[select.value] || "" };
        input.value = s.agentModels[agent.name].model;
        input.disabled = false;
        input.placeholder = "model id";
      });
      input.addEventListener("input", () => { if (s.agentModels[agent.name]) s.agentModels[agent.name].model = input.value.trim(); });
      card.append(h("div", { class: "agent-model-row" },
        h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: `c-${agent.color}` }, icon(agent.icon, "i-sm")), h("span", { class: "small", style: { fontWeight: "500" } }, agent.title)),
        select, input));
    }
    return card;
  }

  // ---------------------------------------------------------------- workflow & gates
  function workflowCard() {
    return h("div", { class: "card card-pad", style: { paddingTop: "6px", paddingBottom: "6px" } },
      settingRow("Ask me questions", "Only when needed: the Supervisor asks only if the BRD leaves a decision open.",
        segmented([["auto", "When needed"], ["always", "Always confirm"], ["never", "Never"]], s.hitl.mode, (mode) => { s.hitl.mode = mode; })),
      settingRow("Approve the plan", "Pause after planning so you can review the tasks.",
        toggle(s.workflow.require_plan_approval, (v) => { s.workflow.require_plan_approval = v; })),
      settingRow("Approve before merging", "Recommended. You review the changes, tests and review before anything is merged.",
        toggle(s.workflow.require_merge_approval, (v) => { s.workflow.require_merge_approval = v; })),
      settingRow("Fix rounds", "How many times the Coder may fix failing tests or review findings.",
        numberInput(s.workflow.max_fix_iterations, { min: 0, max: 10, width: "72px" }, (n) => { s.workflow.max_fix_iterations = n; })));
  }

  function gatesCard() {
    const chips = h("div", { class: "row wrap", style: { gap: "6px" } });
    const renderChips = () => clear(chips).append(...SEVERITIES.map((sev) => h("button", {
      type: "button", class: `chip ${s.review.block_on.includes(sev) ? "active" : ""}`,
      onclick: () => {
        const list = s.review.block_on;
        s.review.block_on = list.includes(sev) ? list.filter((x) => x !== sev) : [...list, sev];
        renderChips();
      },
    }, sev)));
    renderChips();
    return h("div", { class: "card card-pad", style: { paddingTop: "6px", paddingBottom: "6px" } },
      settingRow("Run tests", "The Tester writes tests if the project has none, then runs pytest.",
        toggle(s.testing.enabled, (v) => { s.testing.enabled = v; })),
      settingRow("Isolated environment", "Install the project's requirements into its own virtualenv.",
        toggle(s.testing.isolation === "venv", (v) => { s.testing.isolation = v ? "venv" : "current"; })),
      settingRow("Install requirements", "pip install -r requirements.txt before testing.",
        toggle(s.testing.install_requirements, (v) => { s.testing.install_requirements = v; })),
      settingRow("Test timeout", "Seconds before a test run is stopped.",
        numberInput(s.testing.timeout_seconds, { min: 30, max: 7200 }, (n) => { s.testing.timeout_seconds = n; })),
      settingRow("Code review", "Bugs, security and style.",
        toggle(s.review.enabled, (v) => { s.review.enabled = v; })),
      settingRow("AI review", "Ask the model to review the code.",
        toggle(s.review.llm_review, (v) => { s.review.llm_review = v; })),
      settingRow("Static checks", "Security patterns, hard-coded secrets and ruff.",
        toggle(s.review.static_checks && s.review.ruff, (v) => { s.review.static_checks = v; s.review.ruff = v; })),
      h("div", { class: "setting-row", style: { flexDirection: "column", alignItems: "stretch", gap: "8px" } },
        h("div", { class: "txt" }, h("div", { class: "t" }, "Send back for fixes on"),
          h("div", { class: "d" }, "Findings of these severities block the merge until the Coder fixes them.")),
        chips));
  }

  function storageCard() {
    const paths = settings.paths || {};
    const line = (label, value) => value ? h("div", { class: "field" }, h("label", null, label),
      h("div", { class: "path-box" }, icon("folder", "i-sm"), h("span", { title: value }, value))) : null;
    return h("div", { class: "card card-pad", style: { display: "flex", flexDirection: "column", gap: "12px" } },
      line("Delivered projects", paths.output_dir),
      line("Runs, settings and keys", paths.data_dir),
      line("Config file", paths.config_file),
      h("div", { class: "hint" }, "Developers: everything here can also be set in agentcoder.yaml. See docs/CONFIGURATION.md."));
  }

  // ---------------------------------------------------------------- save
  async function save() {
    const selected = s.selected;
    const model = (s.modelBy[selected] || "").trim();
    if (!model) { toast("Choose a model for the selected provider.", { type: "error" }); return; }
    const patch = {
      default_model: { provider: selected, model },
      providers: {},
      agent_models: {},
      workflow: {
        require_plan_approval: s.workflow.require_plan_approval,
        require_merge_approval: s.workflow.require_merge_approval,
        max_fix_iterations: s.workflow.max_fix_iterations,
      },
      hitl: { mode: s.hitl.mode },
      testing: {
        enabled: s.testing.enabled, isolation: s.testing.isolation,
        install_requirements: s.testing.install_requirements, timeout_seconds: s.testing.timeout_seconds,
      },
      review: {
        enabled: s.review.enabled, llm_review: s.review.llm_review, static_checks: s.review.static_checks,
        ruff: s.review.ruff, block_on: s.review.block_on,
      },
    };
    for (const name of names) {
      const change = {};
      if (s.keys[name]) change.api_key = s.keys[name];
      else if (s.removals.has(name)) change.api_key = "";
      if (s.baseUrls[name] !== initialBaseUrls[name]) change.base_url = s.baseUrls[name] || null;
      if (Object.keys(change).length) patch.providers[name] = change;
    }
    for (const [agent, choice] of Object.entries(s.agentModels)) {
      if (choice.provider && choice.model) patch.agent_models[agent] = { provider: choice.provider, model: choice.model };
    }
    for (const agent of Object.keys(settings.agent_models || {})) {
      if (!(agent in patch.agent_models)) patch.agent_models[agent] = null;
    }
    saveButton.disabled = true;
    try {
      store.settings = await api.saveSettings(patch);
      store.emit("settings");
      toast("Settings saved", { type: "success", timeout: 2000 });
      close();
    } catch (error) {
      toast(error.message, { type: "error" });
      saveButton.disabled = false;
    }
  }

  // ---------------------------------------------------------------- first render
  body.append(
    section("Model", $grid, $panel),
    section("Per-agent models", agentModelsCard()),
    section("Human in the loop", workflowCard()),
    section("Quality gates", gatesCard()),
    section("Storage", storageCard()));
  renderGrid();
  renderPanel();
  if (providers[s.selected]?.type === "ollama" || providers.ollama) loadOllama();
}
