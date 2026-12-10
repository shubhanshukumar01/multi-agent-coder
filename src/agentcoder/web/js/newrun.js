// "What should we build?": upload a BRD and start a run.

import { api } from "./api.js";
import { clear, h, icon, segmented, toast } from "./dom.js";
import { agentList, providerOrder, store } from "./store.js";

const INTERFACES = [
  ["none", "Command line"],
  ["streamlit", "Streamlit app"],
  ["gradio", "Gradio app"],
  ["fastapi", "Web app + API"],
];

const STEP_TEXT = {
  supervisor: "Understands the BRD and plans",
  code_search: "Finds the right context",
  coder: "Writes the code",
  tester: "Runs the tests",
  reviewer: "Checks bugs & security",
  human: "Answers & approves",
};

const ACCEPT = ".md,.markdown,.txt,.rst,.pdf,.docx,.html,.htm";

export function renderNewRun(main) {
  const settings = store.settings;
  const s = {
    mode: "upload", file: null, text: "", ui: "streamlit", name: "", notes: "", seed: "", advanced: false,
    provider: settings.default_model.provider, model: settings.default_model.model, samples: [], busy: false,
  };
  const root = h("div", { class: "newrun" });
  main.append(root);
  let datalist;
  const unsubscribe = store.on((what) => {
    if (what === "settings" && !s.busy) {
      s.provider = store.settings.default_model.provider;
      s.model = store.settings.default_model.model;
      render();
    }
  });

  api.samples().then((samples) => { s.samples = samples; render(); }).catch(() => {});

  async function loadModels() {
    if (!datalist) return;
    let ids = store.settings.providers[s.provider]?.models || [];
    if (s.provider === "ollama") {
      try {
        const result = await api.ollamaModels();
        ids = result.models.filter((m) => m.chat).map((m) => m.id);
      } catch { /* the settings panel shows connection problems */ }
    }
    clear(datalist).append(...ids.map((id) => h("option", { value: id })));
  }

  function chooseFile(file) {
    if (!file) return;
    s.file = file;
    render();
  }

  function inputArea() {
    if (s.mode === "paste") {
      return h("textarea", {
        class: "textarea", rows: 10, value: s.text, style: { minHeight: "200px" },
        placeholder: "Paste the requirements: background, goals, functional requirements, users…",
        oninput: (e) => { s.text = e.target.value; },
      });
    }
    if (s.file) {
      return h("div", { class: "file-chosen" },
        h("div", { class: "ic" }, icon("doc")),
        h("div", { class: "grow" }, h("div", { style: { fontWeight: "600" } }, s.file.name),
          h("div", { class: "hint" }, `${Math.max(1, Math.round(s.file.size / 1024))} KB · ready`)),
        h("button", { class: "icon-btn", title: "Remove", onclick: () => { s.file = null; render(); } }, icon("x")));
    }
    const picker = h("input", { type: "file", accept: ACCEPT, style: { display: "none" }, onchange: (e) => chooseFile(e.target.files[0]) });
    const zone = h("div", { class: "dropzone", onclick: () => picker.click() },
      h("div", { class: "big" }, icon("upload", "i-lg")),
      h("div", { class: "t" }, "Drop your BRD here"),
      h("div", { class: "d" }, "or click to choose · PDF, Word, Markdown or text"),
      picker);
    zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("over"));
    zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); chooseFile(e.dataTransfer.files[0]); });
    return zone;
  }

  async function start(button) {
    if (s.mode === "upload" && !s.file) return toast("Choose a BRD file first", { type: "error" });
    if (s.mode === "paste" && s.text.trim().length < 20) return toast("Paste the BRD text first", { type: "error" });
    if (!s.model) return toast("Choose a model first", { type: "error" });
    const form = new FormData();
    if (s.mode === "upload") form.append("brd", s.file);
    else form.append("brd_text", s.text);
    for (const [key, value] of Object.entries({ project_name: s.name, ui: s.ui, notes: s.notes, provider: s.provider, model: s.model, seed_path: s.seed })) {
      form.append(key, value || "");
    }
    s.busy = true;
    button.disabled = true;
    button.replaceChildren(h("span", { class: "spinner" }), "Checking the model…");
    try {
      if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
      const run = await api.createRun(form);
      store.navigate(`#/run/${run.id}`);
    } catch (error) {
      toast(error.message, {
        type: "error", timeout: 9000,
        action: /settings|install|key/i.test(error.message) ? { label: "Open Settings", onClick: () => store.openSettings() } : null,
      });
      button.disabled = false;
      button.replaceChildren("Start building", icon("sparkles", "i-sm"));
    } finally {
      s.busy = false;
    }
  }

  function render() {
    const providers = store.settings.providers;
    datalist = h("datalist", { id: "newrun-models" });
    const providerSelect = h("select", {
      class: "select", style: { width: "200px" }, value: s.provider,
      onchange: (e) => {
        s.provider = e.target.value;
        const def = store.settings.default_model;
        s.model = s.provider === def.provider ? def.model : (providers[s.provider].models?.[0] || "");
        modelInput.value = s.model;
        loadModels();
      },
    }, providerOrder(store.settings).map((name) => {
      const p = providers[name];
      const missing = p.needs_key && !p.has_key ? " (add key)" : "";
      return h("option", { value: name }, `${p.label}${missing}`);
    }));
    const modelInput = h("input", {
      class: "input mono grow", list: "newrun-models", value: s.model, placeholder: "Model",
      oninput: (e) => { s.model = e.target.value.trim(); },
    });
    const startButton = h("button", { class: "btn btn-primary btn-lg", onclick: (e) => start(e.currentTarget) }, "Start building", icon("sparkles", "i-sm"));

    clear(root).append(
      h("h1", { class: "hero-title" }, "What should we build?"),
      h("p", { class: "hero-sub" },
        "Upload a Business Requirements Document. A team of AI agents will plan, write, test and review a working Python tool, and only ask you when a decision is truly yours."),
      h("div", { class: "card" },
        h("div", { class: "row" },
          segmented([["upload", "Upload file"], ["paste", "Paste text"]], s.mode, (v) => { s.mode = v; render(); }),
          h("span", { class: "spacer" })),
        inputArea(),
        s.samples.length ? h("div", { class: "samples" }, "Try a sample:", s.samples.map((sample) =>
          h("button", {
            class: "chip", type: "button",
            onclick: () => { s.mode = "upload"; s.file = new File([sample.text], sample.filename, { type: "text/markdown" }); render(); },
          }, sample.title))) : null,
        h("div", { class: "grid-2" },
          h("div", { class: "field" }, h("label", null, "Project name ", h("span", { class: "muted" }, "(optional)")),
            h("input", { class: "input", value: s.name, placeholder: "Taken from the BRD if empty", oninput: (e) => { s.name = e.target.value; } })),
          h("div", { class: "field" }, h("label", null, "Interface for your tool"),
            h("select", { class: "select", value: s.ui, onchange: (e) => { s.ui = e.target.value; } },
              INTERFACES.map(([value, label]) => h("option", { value }, label))))),
        h("div", { class: "field" }, h("label", null, "Notes for the agents ", h("span", { class: "muted" }, "(optional)")),
          h("textarea", { class: "textarea", rows: 2, value: s.notes, style: { minHeight: "64px" },
            placeholder: "Constraints or preferences the BRD doesn't mention", oninput: (e) => { s.notes = e.target.value; } })),
        h("div", { class: "field" }, h("label", null, "Model for this run"),
          h("div", { class: "row" }, providerSelect, modelInput, datalist,
            h("button", { class: "btn btn-ghost btn-sm", onclick: () => store.openSettings() }, icon("gear", "i-sm"), "Settings"))),
        h("div", null,
          h("button", { class: "disclosure", onclick: () => { s.advanced = !s.advanced; render(); } },
            icon("chevron", "i-sm"), s.advanced ? "Hide advanced" : "Advanced: extend existing code"),
          s.advanced ? h("div", { class: "field", style: { marginTop: "10px" } },
            h("label", null, "Existing project folder"),
            h("input", { class: "input mono", value: s.seed, placeholder: "C:\\path\\to\\project (copied into the workspace; the original is never modified)",
              oninput: (e) => { s.seed = e.target.value; } })) : null),
        h("div", { class: "footer-row" },
          h("div", { class: "note" }, icon("lock", "i-sm"), "Runs on your machine. Nothing is merged without your approval."),
          h("span", { class: "spacer" }),
          startButton)),
      h("div", { class: "how" }, agentList().map((agent) =>
        h("div", { class: "step" },
          h("div", { class: `ic bg-${agent.color} c-${agent.color}` }, icon(agent.icon)),
          h("div", { class: "t" }, agent.title),
          h("div", { class: "d" }, STEP_TEXT[agent.name] || agent.description || "")))),
    );
    loadModels();
  }

  render();
  return { destroy: unsubscribe };
}
