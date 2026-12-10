// Shared client state and vocabulary.

export const store = {
  settings: null,
  agents: [],
  runs: [],
  listeners: new Set(),
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); },
  emit(what) { for (const fn of this.listeners) fn(what); },
  openSettings: () => {},
  navigate: (hash) => { location.hash = hash; },
};

export const STATUS = {
  queued: ["Queued", "gray"],
  running: ["Running", "blue"],
  waiting_human: ["Waiting for you", "orange"],
  completed: ["Completed", "green"],
  failed: ["Failed", "red"],
  cancelled: ["Stopped", "gray"],
  rejected: ["Rejected", "gray"],
  interrupted: ["Interrupted", "gray"],
};

export const TERMINAL = new Set(["completed", "failed", "cancelled", "rejected", "interrupted"]);

export const PHASES = {
  queued: "Queued",
  analyzing: "Reading the BRD",
  clarifying: "Clarifying",
  planning: "Planning",
  plan_review: "Plan review",
  building: "Building",
  testing: "Testing",
  reviewing: "Reviewing",
  fixing: "Fixing",
  summarizing: "Summarizing",
  awaiting_approval: "Awaiting approval",
  merging: "Merging",
  completed: "Delivered",
  rejected: "Rejected",
};

export const PURPOSES = {
  "supervisor.analyze": "Analyzing the BRD",
  "supervisor.plan": "Planning",
  "supervisor.summary": "Writing the summary",
  "code_search.select": "Selecting files",
  "coder.implement": "Writing code",
  "coder.fix": "Fixing issues",
  "tester.generate": "Writing tests",
  "reviewer.review": "Reviewing code",
};

const FALLBACK_AGENTS = [
  { name: "supervisor", title: "Supervisor", icon: "sparkles", color: "indigo" },
  { name: "code_search", title: "Search", icon: "search", color: "teal" },
  { name: "coder", title: "Coder", icon: "code", color: "blue" },
  { name: "tester", title: "Tester", icon: "flask", color: "green" },
  { name: "reviewer", title: "Reviewer", icon: "shield", color: "purple" },
  { name: "human", title: "You", icon: "user", color: "orange" },
];

export function agentList() {
  return store.agents.length ? store.agents : FALLBACK_AGENTS;
}

export function agentMeta(name) {
  return agentList().find((a) => a.name === name) || {
    name, title: name ? name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : "System", icon: "sparkles", color: "gray",
  };
}

export function modelLabel(settings = store.settings) {
  if (!settings) return "";
  const choice = settings.default_model;
  const provider = settings.providers[choice.provider];
  return `${provider?.label || choice.provider} · ${choice.model || "no model"}`;
}

export function runName(state) {
  return state.options?.project_name || state.requirements?.project_name || (state.brd_filename || "Untitled").replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
}

// Providers in display order: the five built-ins, custom gateways, then the offline demo.
export function providerOrder(settings = store.settings) {
  const names = Object.keys(settings.providers);
  const preferred = ["ollama", "openai", "anthropic", "gemini", "grok"];
  return [...preferred.filter((n) => names.includes(n)), ...names.filter((n) => !preferred.includes(n) && n !== "mock"), ...(names.includes("mock") ? ["mock"] : [])];
}

export function sameModel(a, b) {
  const norm = (m) => (m || "").includes(":") ? m : `${m}:latest`;
  return norm(a) === norm(b);
}
