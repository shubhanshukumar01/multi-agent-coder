// Tiny DOM helpers. All dynamic text goes through text nodes, never innerHTML.

const ICONS = {
  sparkles: '<path d="M12 3l1.8 4.7 4.7 1.8-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2 2.2.8-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  code: '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
  flask: '<path d="M9 3h6M10 3v6L4.8 18.2A2 2 0 0 0 6.5 21h11a2 2 0 0 0 1.7-2.8L14 9V3"/><path d="M7.5 14h9"/>',
  shield: '<path d="M12 3l7 3v5.5c0 4.4-3 8.1-7 9.5-4-1.4-7-5.1-7-9.5V6z"/><path d="M9 12l2 2 4-4"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5c1.2-3.6 4-5.5 7.5-5.5s6.3 1.9 7.5 5.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  alert: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9L2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  download: '<path d="M12 4v12M7 11l5 5 5-5"/><path d="M5 20h14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
  chevron: '<path d="M6 9l6 6 6-6"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  message: '<path d="M21 12a8 8 0 0 1-11.9 7L4 20l1.1-4.2A8 8 0 1 1 21 12z"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  merge: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="12" r="2.5"/><path d="M6 8.5v7M8 7.5c2 3 5 4.5 7.5 4.5"/>',
  box: '<path d="M21 8l-9-5-9 5 9 5 9-5zM3 8v8l9 5 9-5V8M12 13v8"/>',
  terminal: '<path d="M5 7l5 5-5 5M12 18h7"/>',
  bolt: '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M15 8l2 2"/>',
  git: '<circle cx="12" cy="6" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M12 8.5v7"/>',
  dot: '<circle cx="12" cy="12" r="3"/>',
};

export function icon(name, cls = "") {
  const span = document.createElement("span");
  span.className = `i ${cls}`.trim();
  span.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.dot}</svg>`;
  return span;
}

function appendChildren(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false || child === true) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  let value;
  let hasValue = false;
  if (props) {
    for (const [key, val] of Object.entries(props)) {
      if (val == null || val === false) continue;
      if (key === "class") el.className = val;
      else if (key === "style") {
        if (typeof val === "string") el.setAttribute("style", val);
        else for (const [k, v] of Object.entries(val)) k.startsWith("--") ? el.style.setProperty(k, v) : (el.style[k] = v);
      } else if (key.startsWith("on") && typeof val === "function") el.addEventListener(key.slice(2).toLowerCase(), val);
      else if (key === "html") el.innerHTML = val; // trusted, static markup only
      else if (key === "value") { value = val; hasValue = true; }
      else if (typeof val === "boolean") { if (key in el) el[key] = val; else el.setAttribute(key, ""); }
      else el.setAttribute(key, val);
    }
  }
  appendChildren(el, children);
  if (hasValue) el.value = value;
  return el;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

export function segmented(options, value, onChange) {
  const el = h("div", { class: "seg", role: "tablist" });
  for (const [val, label] of options) {
    const button = h("button", { type: "button", class: val === value ? "active" : "" }, label);
    button.addEventListener("click", () => {
      el.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === button));
      onChange(val);
    });
    el.append(button);
  }
  return el;
}

export function toast(message, { type = "info", action = null, timeout = 4200 } = {}) {
  const root = document.getElementById("toasts");
  const glyph = { error: "alert", success: "check", attention: "message" }[type] || "info";
  const el = h("div", { class: `toast ${type}` }, icon(glyph), h("span", { style: { flex: "1" } }, message));
  if (action) {
    el.append(h("button", { type: "button", onclick: () => { action.onClick(); el.remove(); } }, action.label));
  }
  root.append(el);
  setTimeout(() => {
    el.style.transition = "opacity .3s";
    el.style.opacity = "0";
    setTimeout(() => el.remove(), 320);
  }, timeout);
}

export function emptyState(glyph, title, detail) {
  return h("div", { class: "card empty" }, icon(glyph), h("div", { class: "t" }, title), detail ? h("div", { class: "small" }, detail) : null);
}

export const fmt = {
  ago(ts) {
    const s = Date.now() / 1000 - ts;
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  },
  clock(ts) {
    return new Date(ts * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  },
  duration(sec) {
    sec = Math.max(0, Math.round(sec));
    const hours = Math.floor(sec / 3600), minutes = Math.floor((sec % 3600) / 60), seconds = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return hours ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${minutes}:${pad(seconds)}`;
  },
  num(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
    return String(n);
  },
  bytes(b) {
    if (!b) return "";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (b >= 1024 && i < units.length - 1) { b /= 1024; i++; }
    return `${b.toFixed(b >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
  },
};

// ---------------------------------------------------------------- markdown (safe subset)
export function inline(text) {
  const out = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    out.push(t.startsWith("`") ? h("code", null, t.slice(1, -1)) : h("strong", null, t.slice(2, -2)));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function renderMarkdown(source) {
  const root = h("div", { class: "prose" });
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let list = null, para = [];
  const flushPara = () => { if (para.length) { root.append(h("p", null, inline(para.join(" ")))); para = []; } };
  const flushList = () => { if (list) { root.append(list); list = null; } };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let m;
    if (/^\s*```/.test(line)) {
      flushPara(); flushList();
      const buf = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i]);
      root.append(h("pre", null, h("code", null, buf.join("\n"))));
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      flushPara(); flushList();
      root.append(h(`h${Math.min(m[1].length + 1, 4)}`, null, inline(m[2])));
    } else if ((m = line.match(/^\s*[-*]\s+(.*)/))) {
      flushPara();
      if (!list || list.tagName !== "UL") { flushList(); list = h("ul"); }
      list.append(h("li", null, inline(m[1])));
    } else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) {
      flushPara();
      if (!list || list.tagName !== "OL") { flushList(); list = h("ol"); }
      list.append(h("li", null, inline(m[1])));
    } else if (!line.trim()) {
      flushPara(); flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara(); flushList();
  return root;
}

// ---------------------------------------------------------------- code & diffs
const PY = /(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(@[A-Za-z_][\w.]*)|\b(False|None|True|and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|self)\b|\b(\d[\d_]*(?:\.\d+)?)\b/g;
const HASH = /(#[^\n]*)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')/g;

export function highlight(code, path = "") {
  const frag = document.createDocumentFragment();
  const re = path.endsWith(".py") ? PY : /\.(toml|ya?ml|cfg|ini|sh|txt|env)$/.test(path) ? HASH : null;
  if (!re) { frag.append(code); return frag; }
  re.lastIndex = 0;
  let last = 0, m;
  while ((m = re.exec(code))) {
    if (m[0].length === 0) { re.lastIndex++; continue; }
    if (m.index > last) frag.append(code.slice(last, m.index));
    const cls = m[1] ? "tok-c" : m[2] ? "tok-s" : m[3] ? "tok-d" : m[4] ? "tok-k" : "tok-n";
    frag.append(h("span", { class: cls }, m[0]));
    last = m.index + m[0].length;
  }
  if (last < code.length) frag.append(code.slice(last));
  return frag;
}

export function codeView(text, path) {
  const lines = text.split("\n");
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  const gutter = h("pre", { class: "gutter" }, lines.map((_, i) => i + 1).join("\n"));
  const src = h("pre", { class: "src" }, highlight(lines.join("\n"), path));
  return h("div", { class: "code" }, gutter, src);
}

export function diffView(text) {
  const el = h("div", { class: "diff" });
  for (const line of (text || "").split("\n")) {
    if (!line) continue;
    const cls = /^(\+\+\+|---|@@)/.test(line) ? "h" : line.startsWith("+") ? "a" : line.startsWith("-") ? "r" : "";
    el.append(h("div", { class: cls }, line));
  }
  return el;
}

export function debounce(fn, ms = 200) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}
