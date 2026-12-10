// Human-in-the-loop sheets: shown only when an agent genuinely needs a person.

import { clear, h, icon, renderMarkdown, toast } from "./dom.js";
import { agentMeta } from "./store.js";

function mini(value, label) {
  return h("div", null, h("div", { class: "n" }, value), h("div", { class: "l" }, label));
}

function questionsBody(request, submit) {
  const answers = {};
  const blocks = request.questions.map((question) => {
    const chips = [];
    const input = h("input", {
      class: "input", placeholder: question.options.length ? "Or type your own answer" : "Your answer",
      oninput: (e) => { answers[question.id] = e.target.value; chips.forEach((c) => c.classList.remove("active")); },
    });
    for (const option of question.options) {
      const chip = h("button", { class: "chip", type: "button" }, option);
      chip.addEventListener("click", () => {
        answers[question.id] = option;
        input.value = "";
        chips.forEach((c) => c.classList.toggle("active", c === chip));
      });
      chips.push(chip);
    }
    return h("div", { class: "question" },
      h("div", { class: "q" }, question.question),
      question.why ? h("div", { class: "why" }, question.why) : null,
      chips.length ? h("div", { class: "row wrap", style: { gap: "8px" } }, chips) : null,
      input);
  });
  const comment = h("textarea", { class: "textarea", rows: 2, style: { minHeight: "60px" }, placeholder: "Anything else the team should know? (optional)" });
  const body = h("div", { class: "sheet-body" }, blocks, h("div", { class: "field" }, h("label", null, "Additional context"), comment));
  const go = h("button", { class: "btn btn-primary", onclick: () => submit({ answers, comment: comment.value }, go) }, "Continue");
  const decide = h("button", { class: "btn btn-secondary", onclick: () => submit({ answers: {}, delegate: true, comment: comment.value }, decide) }, "Let the agents decide");
  return [body, h("div", { class: "sheet-foot" }, h("span", { class: "hint" }, "Blank answers are decided by the agents."), h("span", { class: "spacer" }), decide, go)];
}

function confirmBody(request, submit) {
  const d = request.details || {};
  const comment = h("textarea", { class: "textarea", rows: 3, placeholder: "Anything missing or wrong? (optional)" });
  const body = h("div", { class: "sheet-body" },
    d.summary ? h("div", { class: "prose" }, d.summary) : null,
    d.functional?.length ? h("div", { class: "field" }, h("label", null, "Requirements"), h("ul", { class: "list" }, d.functional.map((r) => h("li", null, r)))) : null,
    d.assumptions?.length ? h("div", { class: "field" }, h("label", null, "Assumptions"), h("ul", { class: "list" }, d.assumptions.map((r) => h("li", null, r)))) : null,
    h("div", { class: "field" }, h("label", null, "Your notes"), comment));
  const go = h("button", { class: "btn btn-primary", onclick: () => submit({ decision: "approve", comment: comment.value }, go) }, "Looks right, continue");
  return [body, h("div", { class: "sheet-foot" }, h("span", { class: "spacer" }), go)];
}

function decisionFoot(submit, comment, approveLabel, approveIcon) {
  let armed = false;
  const reject = h("button", { class: "btn btn-danger" }, "Reject");
  reject.addEventListener("click", () => {
    if (!armed) { armed = true; reject.textContent = "Click again to reject"; return; }
    submit({ decision: "reject", comment: comment.value }, reject);
  });
  const changes = h("button", {
    class: "btn btn-secondary",
    onclick: () => {
      if (!comment.value.trim()) {
        comment.focus();
        comment.style.borderColor = "var(--red-dot)";
        toast("Describe what should change", { type: "error" });
        return;
      }
      submit({ decision: "changes", comment: comment.value }, changes);
    },
  }, "Request changes");
  const approve = h("button", { class: "btn btn-primary", onclick: () => submit({ decision: "approve", comment: comment.value }, approve) },
    approveIcon ? icon(approveIcon, "i-sm") : null, approveLabel);
  return h("div", { class: "sheet-foot" }, reject, h("span", { class: "spacer" }), changes, approve);
}

function planBody(request, submit) {
  const plan = request.details?.plan || {};
  const comment = h("textarea", { class: "textarea", rows: 2, placeholder: "What should the Supervisor change? (needed to request changes)" });
  const body = h("div", { class: "sheet-body" },
    plan.architecture ? h("div", { class: "prose" }, plan.architecture) : null,
    h("div", null, (plan.tasks || []).map((task) =>
      h("div", { class: "task" }, h("div", { class: "st" }, icon("dot")),
        h("div", { class: "grow" },
          h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "tag mono" }, task.id), h("span", { class: "tt" }, task.title)),
          task.description ? h("div", { class: "td" }, task.description) : null,
          task.files?.length ? h("div", { class: "files" }, task.files.map((f) => h("span", { class: "tag mono" }, f))) : null)))),
    h("div", { class: "field" }, h("label", null, "Your feedback"), comment));
  return [body, decisionFoot(submit, comment, "Approve plan", "check")];
}

function mergeBody(request, submit) {
  const d = request.details || {};
  const stats = d.stats || {};
  const tests = d.tests;
  const review = d.review;
  const testValue = tests ? (tests.success ? `${tests.passed} passed` : `${tests.failed + tests.errors} failing`) : "Not run";
  const reviewValue = review ? (review.blocking ? "Changes" : "Approved") : "Skipped";
  const comment = h("textarea", { class: "textarea", rows: 2, style: { minHeight: "64px" }, placeholder: "Feedback for the agents (needed to request changes)" });
  const body = h("div", { class: "sheet-body" },
    h("div", { class: "mini-stats" },
      mini(String(stats.files ?? 0), "Files changed"),
      mini(h("span", null, h("span", { class: "add" }, `+${stats.additions || 0}`), " ", h("span", { class: "del" }, `−${stats.deletions || 0}`)), "Lines"),
      mini(testValue, "Tests"),
      mini(reviewValue, "Review")),
    d.open_issues?.length ? h("div", { class: "warn-box" },
      h("div", { class: "t" }, "Some issues are still open"),
      h("div", { class: "small" }, "The agents reached the fix-round limit. Approve anyway, or request changes with guidance."),
      h("ul", { class: "list small" }, d.open_issues.map((issue) => h("li", null, issue.split("\n").slice(0, 2).join(" ").slice(0, 220))))) : null,
    stats.list?.length ? h("div", { class: "field" }, h("label", null, "Changes on agents/work"),
      h("div", { class: "file-list" }, stats.list.map((f) =>
        h("div", null, h("span", { class: "p" }, f.path), h("span", { class: "add" }, `+${f.additions}`), h("span", { class: "del" }, `−${f.deletions}`))))) : null,
    d.summary ? h("div", { class: "field" }, h("label", null, "Summary from the Supervisor"), h("div", { class: "summary-box" }, renderMarkdown(d.summary))) : null,
    h("div", { class: "field" }, h("label", null, "Your feedback"), comment));
  return [body, decisionFoot(submit, comment, "Approve & merge", "merge")];
}

function inputBody(request, submit) {
  const comment = h("textarea", { class: "textarea", rows: 4, placeholder: "Your answer" });
  const go = h("button", { class: "btn btn-primary", onclick: () => submit({ comment: comment.value }, go) }, "Send");
  return [h("div", { class: "sheet-body" }, comment), h("div", { class: "sheet-foot" }, h("span", { class: "spacer" }), go)];
}

const BUILDERS = { questions: questionsBody, confirm_requirements: confirmBody, plan_approval: planBody, merge_approval: mergeBody };

/** Opens the sheet for one human request. Returns { requestId, close }. */
export function openHumanSheet(request, { onSubmit, onDismiss, onClosed }) {
  const overlays = document.getElementById("overlays");
  const wide = request.kind === "merge_approval" || request.kind === "plan_approval";
  const sheet = h("div", { class: `sheet ${wide ? "wide" : ""}`, role: "dialog", "aria-modal": "true", "aria-label": request.title });
  const backdrop = h("div", { class: "backdrop" }, sheet);
  let busy = false;
  let closed = false;

  const close = () => {
    if (closed) return;
    closed = true;
    backdrop.remove();
    document.removeEventListener("keydown", onKey);
    onClosed?.();
  };
  const dismiss = () => { onDismiss?.(); close(); };
  const onKey = (e) => { if (e.key === "Escape") dismiss(); };
  document.addEventListener("keydown", onKey);
  backdrop.addEventListener("mousedown", (e) => { if (e.target === backdrop) dismiss(); });

  const submit = async (response, button) => {
    if (busy) return;
    busy = true;
    if (button) button.disabled = true;
    try {
      await onSubmit(response);
      close();
    } catch (error) {
      toast(error.message, { type: "error" });
      busy = false;
      if (button) button.disabled = false;
    }
  };

  const agent = agentMeta(request.agent);
  const approval = request.kind === "merge_approval";
  const head = h("div", { class: "sheet-head" },
    h("div", { class: `sheet-icon ${approval ? "green" : ""}` }, icon(approval ? "merge" : "message", "i-lg")),
    h("div", { class: "grow" },
      h("div", { class: "sheet-eyebrow" }, h("span", { class: "dot orange pulse" }), `${agent.title} needs you`),
      h("div", { class: "sheet-title" }, request.title),
      request.message ? h("div", { class: "sheet-msg" }, request.message) : null),
    h("button", { class: "icon-btn", title: "Answer later (Esc)", onclick: dismiss }, icon("x")));
  const [body, foot] = (BUILDERS[request.kind] || inputBody)(request, submit);
  clear(sheet).append(head, body, foot);
  overlays.append(backdrop);
  // Questions: focus the first answer. Approvals: no autofocus, so the summary stays in view
  // and a stray Enter can't approve a merge.
  if (!/approval|confirm/.test(request.kind)) {
    setTimeout(() => sheet.querySelector(".chip, input, textarea")?.focus({ preventScroll: true }), 60);
  }
  return { requestId: request.id, close };
}
