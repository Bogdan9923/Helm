"use strict";
// Helm, the ai-rules app: one page, hash routes, plain DOM. Stage 1: dashboard, projects, settings.
const $ = (sel, root = document) => root.querySelector(sel);
const page = $("#page");
const TOKEN_KEY = "ai-rules-token";

(function takeToken() {
  const m = location.hash.match(/token=([A-Za-z0-9_-]+)/);
  if (m) {
    try { sessionStorage.setItem(TOKEN_KEY, m[1]); } catch (e) { window.__token = m[1]; }
    history.replaceState(null, "", "#/dashboard");
  }
})();
function token() { try { return sessionStorage.getItem(TOKEN_KEY) || window.__token || ""; } catch (e) { return window.__token || ""; } }

async function api(method, path, body) {
  const opts = { method, headers: { "X-AI-Rules-Token": token() } };
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "onclick" || k === "onchange" || k === "onsubmit" || k === "oninput") e[k] = v;
    else if (k === "class") e.className = v;
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
// A little Markdown for agents' messages: ``` blocks, **bold**, `code` and line breaks. Built as DOM, never HTML.
function md(text) {
  const out = [], lines = String(text || "").split("\n");
  let code = null, para = [];
  const inline = s => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map(part =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? el("strong", {}, part.slice(2, -2)) :
      part.startsWith("`") && part.endsWith("`") && part.length > 2 ? el("code", {}, part.slice(1, -1)) : part);
  const flush = () => { if (para.length) out.push(el("p", { class: "mdp" }, para.flatMap((l, i) => i ? [el("br"), ...inline(l)] : inline(l)))); para = []; };
  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      if (code === null) { flush(); code = []; } else { out.push(el("pre", { class: "code" }, code.join("\n"))); code = null; }
    } else if (code !== null) code.push(line);
    else if (!line.trim()) flush();
    else para.push(line);
  }
  if (code !== null) out.push(el("pre", { class: "code" }, code.join("\n")));
  flush();
  return out;
}
function show(...nodes) { page.replaceChildren(...nodes.flat(Infinity).filter(n => n !== null && n !== undefined && n !== false)); }
// Layout helpers (W-50): a page's title row, a label with its field, a list heading with a count.
function pageHead(title, sub, ...actions) {
  actions = actions.flat(Infinity).filter(Boolean);
  return el("div", { class: "pagehead" }, el("div", {}, el("h1", {}, title), sub ? el("div", { class: "sub" }, sub) : null),
    actions.length ? el("div", { class: "headactions" }, actions) : null);
}
function field(text, control) { return el("div", { class: "field" }, el("label", {}, text), control); }
function heading(text, count) { return el("h2", {}, text, count !== undefined ? el("span", { class: "count" }, String(count)) : null); }
function errorBox(msg) { return el("p", { class: "error" }, msg); }
function fail(e) { page.append(errorBox(e.message || String(e))); }

// ------------------------------------------------------------------ pages

const pages = {
  async dashboard() {
    const { projects } = await api("GET", "/api/dashboard");
    const active = projects.filter(p => p.activity && (p.activity.oneshot.some(o => o.phase !== "done") ||
      p.activity.army.some(a => a.status === "running")));
    show(
      pageHead("Dashboard", active.length ? `${active.length} project${active.length > 1 ? "s" : ""} working right now` : "Nothing running right now",
        el("button", { onclick: () => go("#/projects") }, "Continue working on an older project"),
        el("button", { class: "primary", onclick: () => go("#/new") }, "Start working on a new project")),
      heading("Ongoing", active.length),
      active.length ? el("div", { class: "list" }, active.map(projectCard)) : el("p", { class: "empty" }, "Nothing running right now."),
      heading("Recent projects"),
      projects.length ? el("div", { class: "list" }, projects.slice(0, 5).map(projectCard)) : el("p", { class: "empty" }, "No projects yet."));
  },

  async new() {
    const { settings } = await api("GET", "/api/settings");
    const val = k => (settings.find(s => s.key === k) || {}).value;
    const msg = el("div");
    const form = el("form", { onsubmit: async ev => {
      ev.preventDefault();
      const f = new FormData(form);
      msg.replaceChildren(el("p", { class: "muted" }, "Creating the project and setting up Helm's rules…"));
      try {
        const { project } = await api("POST", "/api/projects/new", Object.fromEntries(f.entries()));
        go(`#/chat/${project.id}`);
      } catch (e) { msg.replaceChildren(errorBox(e.message)); }
    }, class: "newform" },
      field("Project name", el("input", { name: "name", required: true, placeholder: "habit-tracker" })),
      field("Create it in this folder", folderField("parent", "C:\\Projects")),
      el("p", { class: "help" }, "An absolute path. The project gets its own folder inside it. If this folder doesn't exist yet, it's created."),
      field("What is it? (optional)", el("textarea", { name: "description", placeholder: "One or two sentences." })),
      field("Profile", select("profile", ["beginner", "standard", "strict"], val("profile"))),
      field("Client files to install", select("client", ["claude-code", "codex", "both"], val("client"))),
      el("div", { class: "formfoot" }, el("button", { class: "primary", type: "submit" }, "Create and open the chat"),
        el("span", { class: "help" }, "Helm creates the folder, starts a git repository, writes a README, adds its rules and skills, and commits both steps.")), msg);
    show(pageHead("Start a new project", "A new folder with Helm's rules and skills, and a chat to start in."), form);
  },

  async projects() {
    const { projects } = await api("GET", "/api/projects");
    const { settings } = await api("GET", "/api/settings");
    const val = k => (settings.find(s => s.key === k) || {}).value;
    const msg = el("div");
    const addForm = el("form", { onsubmit: async ev => {
      ev.preventDefault();
      msg.replaceChildren(el("p", { class: "muted" }, "Adding Helm's rules and skills to the project…"));
      try {
        const { project } = await api("POST", "/api/projects/add", Object.fromEntries(new FormData(addForm).entries()));
        go(`#/chat/${project.id}`);
      } catch (e) { msg.replaceChildren(errorBox(e.message)); }
    }, class: "addform" },
      field("Project folder", folderField("path", "C:\\Projects\\my-app")),
      field("Profile", select("profile", ["beginner", "standard", "strict"], val("profile"))),
      field("Client files", select("client", ["claude-code", "codex", "both"], val("client"))),
      el("button", { class: "primary", type: "submit" }, "Add and open the chat"));
    show(pageHead("Your projects", "Every folder Helm knows about. Removing one from the list keeps its files."),
      heading("Projects", projects.length),
      projects.length ? el("div", { class: "list" }, projects.map(p => el("div", { class: "item" },
          el("span", { class: "dot " + (p.exists ? "" : "bad"), title: p.exists ? "" : "folder missing" }),
          el("div", { class: "pname" }, p.name),
          el("div", { class: "ppath", title: p.path }, p.path),
          el("div", { class: "grow" }, p.exists ? el("span", { class: "pill" }, p.profile) : el("span", { class: "warn small" }, "folder missing")),
          el("div", { class: "actions" },
            el("button", { class: "ghost", onclick: async () => { if (confirm(`Remove ${p.name} from the list? Its files stay.`)) { await api("POST", `/api/projects/${p.id}/forget`); route(); } } }, "Remove from list"),
            el("button", { class: "primary small", disabled: !p.exists, onclick: () => go(`#/chat/${p.id}`) }, "Open")))))
        : el("p", { class: "empty" }, "No projects yet."),
      heading("Add an existing project"), addForm,
      el("p", { class: "help" }, "Helm adds its rules and skills next to what's there. The first chat studies the project and writes down its conventions."), msg);
  },

  async chat(arg) {
    const [pid, wantChat] = arg.split("/");
    let data = await api("GET", `/api/projects/${pid}/chats`);
    const p = data.project;
    await api("POST", `/api/projects/${pid}/open`);
    let chats = data.chats;
    // the project's one-shot runs (W-33): listed beside the chats; a running one opens its hub
    const runs = pid === "library" ? [] : ((await api("GET", `/api/projects/${pid}/runs`).catch(() => ({ runs: [] }))).runs || []);
    const liveRun = runs.find(r => r.alive);
    if (!wantChat && liveRun) return go(`#/hub/${pid}/${liveRun.id}`);
    let cid = wantChat || (chats[0] && chats[0].id);
    if (!cid) {  // a project's first chat; an added project starts by analysing itself
      cid = (await api("POST", `/api/projects/${pid}/chats`, { title: p.needs_init ? "Set up the project" : "" })).chat.id;
      if (p.needs_init) await api("POST", `/api/projects/${pid}/chats/${cid}/send`,
        { text: "Use the init-project skill to analyse this project and record its rules and conventions. Then summarise what you found." });
      return go(`#/chat/${pid}/${cid}`);
    }
    if (!wantChat) return go(`#/chat/${pid}/${cid}`);

    const log = el("div", { class: "chatlog" });
    const approvalsBox = el("div");
    const input = el("textarea", { class: "chatinput", placeholder: "Message the agent… (Ctrl+Enter sends)" });
    try { const d = sessionStorage.getItem("ai-rules-draft") || window.__draft; if (d) { input.value = d; sessionStorage.removeItem("ai-rules-draft"); window.__draft = null; } } catch (e) {}
    const sendBtn = el("button", { class: "primary" }, "Send");
    const stopBtn = el("button", {}, "Stop");
    const oneshot = el("input", { type: "checkbox", style: "width:auto", onchange: () => go(`#/hub/${pid}`) });
    const statusLine = el("span", { class: "muted" });
    const memoryBox = el("details", {}, el("summary", {}, "Project memory (shared by all chats)"),
      el("pre", { class: "memory" }, data.memory || "Empty for now: it fills in after the first answers."));
    let after = 0;
    const send = async () => {
      const text = input.value.trim();
      if (!text) return;
      try { await api("POST", `/api/projects/${pid}/chats/${cid}/send`, { text }); input.value = ""; poll(); }
      catch (e) { log.append(errorBox(e.message)); }
    };
    sendBtn.onclick = send;
    input.onkeydown = ev => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) send(); };
    stopBtn.onclick = () => api("POST", `/api/projects/${pid}/chats/${cid}/stop`).then(poll);
    const list = el("div", { class: "chatlist" });
    const memoryText = memoryBox.querySelector("pre");
    const fillList = () => list.replaceChildren(...[
      el("button", { onclick: async () => go(`#/chat/${pid}/${(await api("POST", `/api/projects/${pid}/chats`, {})).chat.id}`) }, "+ New chat"),
      ...chats.map(c => el("a", { href: `#/chat/${pid}/${c.id}`, class: c.id === cid ? "active" : "" }, c.title || c.id)),
      pid === "library" ? null : el("div", { class: "listhead" }, "One-shot runs"),
      ...runs.map(r => el("a", { href: `#/hub/${pid}/${r.id}`, class: "runlink", title: r.line || r.id },
        el("span", { class: "pill " + (r.alive ? "ok" : "") }, r.alive ? "running" : r.phase === "done" ? "finished" : "stopped"),
        " ", r.line || r.id)),
      pid === "library" ? null : el("a", { href: `#/hub/${pid}`, class: "muted" }, "+ New one-shot run")].filter(Boolean));
    fillList();
    const refresh = async () => {  // titles and the shared memory change after a turn
      const d = await api("GET", `/api/projects/${pid}/chats`);
      chats = d.chats; fillList();
      if (d.memory) memoryText.textContent = d.memory;
    };
    show(pageHead(p.name, el("span", { class: "mono" }, p.path),
        pid === "library" ? null : el("label", { class: "toggle" }, oneshot, " One-shot mode")),
      el("div", { class: "chatgrid" }, list,
        el("div", { class: "chatmain" }, runs.length ? runBanner(pid, runs[0]) : null, log, approvalsBox,
          el("div", { class: "composer" }, input,
            el("div", { class: "row" }, statusLine, stopBtn, sendBtn)),
          memoryBox)));
    const render = e => {
      if (e.kind === "user") return el("div", { class: "msg user" }, e.text);
      if (e.kind === "assistant") return el("div", { class: "msg agent md" }, md(e.text));
      if (e.kind === "tool") return el("div", { class: "msg tool" }, "▸ ", e.summary);
      if (e.kind === "approval") return el("div", { class: "msg tool" }, "⚠ Asked to approve: ", e.summary);
      if (e.kind === "approved") return el("div", { class: "msg tool ok" }, "✓ Allowed ", e.tool || "");
      if (e.kind === "denied") return el("div", { class: "msg tool warn" }, "✗ Denied ", e.tool || "");
      if (e.kind === "error") return el("div", { class: "msg error" }, e.text);
      if (e.kind === "memory") return el("div", { class: "msg tool muted" }, e.text);
      if (e.kind === "result") return el("div", { class: "msg tool muted" },
        e.is_error ? "The turn ended with an error." : "Done", e.cost != null ? ` · $${Number(e.cost).toFixed(3)}` : "",
        e.denials ? ` · ${e.denials} denied` : "");
      return null;
    };
    const myRoute = location.hash;
    async function poll() {
      if (location.hash !== myRoute) return;
      try {
        const d = await api("GET", `/api/projects/${pid}/chats/${cid}?after=${after}`);
        let changed = false;
        for (const e of d.events) {
          after = Math.max(after, e.seq); const n = render(e); if (n) log.append(n);
          if (e.kind === "user" || e.kind === "memory") changed = true;
        }
        if (changed) refresh().catch(() => {});
        if (d.events.length) log.scrollTop = log.scrollHeight;
        approvalsBox.replaceChildren(...d.approvals.map(a => el("div", { class: "card approval" },
          el("strong", {}, "The agent asks to use ", a.tool_name), el("pre", {}, JSON.stringify(a.tool_input, null, 2).slice(0, 2000)),
          el("div", { class: "row" },
            el("button", { class: "primary", onclick: async () => { await api("POST", `/api/approvals/${a.id}`, { allow: true }); poll(); } }, "Allow"),
            el("button", { onclick: async () => { await api("POST", `/api/approvals/${a.id}`, { allow: false }); poll(); } }, "Deny")))));
        sendBtn.disabled = d.running; stopBtn.disabled = !d.running;
        statusLine.textContent = d.running ? "Working…" : "";
      } catch (e) { statusLine.textContent = e.message; }
    }
    await poll();
    const timer = setInterval(() => { if (location.hash !== myRoute) clearInterval(timer); else poll(); }, 1000);
  },

  // ---------------------------------------------------------------- one-shot mode: the hub (stage 3)
  async hub(arg) {
    const [pid, rid] = arg.split("/");
    const data = await api("GET", `/api/projects/${pid}/runs`);
    const p = data.project;
    const back = el("label", { class: "toggle" }, el("input", { type: "checkbox", style: "width:auto", checked: true,
      onchange: () => go(`#/chat/${pid}`) }), " One-shot mode");
    if (!rid) {
      const live = data.runs.find(r => r.alive);
      if (live) return go(`#/hub/${pid}/${live.id}`);
      const line = el("textarea", { class: "chatinput", placeholder: "One line: what should be built or done? e.g. “A habit tracker web app with streaks”" });
      const autonomy = select("autonomy", data.autonomies, data.autonomy);
      const msg = el("div");
      const help = { checkpoint: "Decides everything, then asks you once to approve the spec and plan before building.",
        autonomous: "Decides everything and builds; you read the assumptions in the report.",
        "big-decisions": "Asks you only about choices that are consequential or hard to undo, during the build." };
      const helpLine = el("p", { class: "help" }, help[autonomy.value]);
      autonomy.onchange = () => { helpLine.textContent = help[autonomy.value]; };
      return show(pageHead(el("span", {}, p.name, " ", el("span", { class: "light" }, "one-shot")), el("span", { class: "mono" }, p.path), back),
        el("div", { class: "newform" },
          field("The request", line),
          field("Autonomy", autonomy), helpLine,
          el("div", { class: "formfoot" },
            el("button", { class: "primary", onclick: async () => {
              try { const r = await api("POST", `/api/projects/${pid}/runs`, { line: line.value, autonomy: autonomy.value }); go(`#/hub/${pid}/${r.id}`); }
              catch (e) { msg.replaceChildren(errorBox(e.message)); } } }, "Start"),
            el("span", { class: "help" }, `Starting sends this project's files to the configured provider (${data.project.client || "the provider"}'s CLI), as a normal run does.`)), msg),
        heading("Earlier runs", data.runs.length),
        data.runs.length ? el("div", { class: "list" }, data.runs.map(r => el("div", { class: "item" },
          el("span", { class: "dot " + (r.alive ? "on" : r.phase === "done" ? "ok" : "") }),
          el("a", { class: "grow clamp1", href: `#/hub/${pid}/${r.id}` }, r.line || r.id),
          el("span", { class: "pill" }, r.phase || "?"), el("span", { class: "muted small" }, r.autonomy || "")))) :
          el("p", { class: "empty" }, "None yet."));
    }

    // a run: stable containers, refreshed in place so what you type survives the updates
    const head = el("div"), asksBox = el("div"), diagram = el("div", { class: "hubmap lanes" }), detail = el("div", { class: "detail" });
    const taskBox = el("div", { class: "tasks" }), supLog = el("div", { class: "suplog" }), activity = el("pre", { class: "activity" });
    const supIn = el("textarea", { class: "chatinput", placeholder: "Message the supervisor: ask, or change the task list…" });
    const supSend = el("button", { class: "primary" }, "Send");
    const supMsg = el("span", { class: "muted small" });
    let openCell = null, askIds = "", lastSup = -1, after = 0, view = null;
    const cellIn = el("textarea", { class: "chatinput", placeholder: "Message this cell's lead session (checked against the plan first)" });
    const detailBody = el("div");
    // inside a cell (W-36): its lead session and its agents. Redrawn only when its data changes, and never while
    // you have a menu of it open; the instruction box is one element that survives the redraws.
    const insideBox = el("div"), agentIn = el("textarea", { class: "chatinput agentin", placeholder: "Instructions for this agent. They go to the cell's lead session, which passes them on." });
    let openAgent = null, insideSig = "";
    const LEVELS = ["min", "low", "medium", "high", "max"];
    const ROLE_WORDS = { explorer: "searches and reads", implementer: "makes the changes", writer: "writes the docs", reviewer: "checks finished work" };
    const runUrl = `/api/projects/${pid}/runs/${rid}`;
    supSend.onclick = async () => {
      if (!supIn.value.trim()) return;
      try { await api("POST", `${runUrl}/supervisor`, { text: supIn.value }); supIn.value = ""; supMsg.textContent = ""; poll(); }
      catch (e) { supMsg.textContent = e.message; }
    };
    const cellCmd = async (cell, line) => {
      try { await api("POST", `${runUrl}/cell`, { cell, line, army: view && view.current_army }); poll(); }
      catch (e) { alert(e.message); }
    };
    let cellAsks = false;  // while the open cell has a question, what you type answers it
    const cellSend = el("button", { class: "primary", onclick: () => {
      const text = cellIn.value.trim();
      if (!openCell || !text) return;
      cellCmd(openCell, cellAsks && !text.startsWith("/") ? "/answer " + text : text); cellIn.value = "";
    } }, "Send");
    detail.append(detailBody, insideBox, el("div", { class: "row", style: "margin-top:8px" }, cellIn, cellSend));
    detail.style.display = "none";
    show(el("div", { class: "crumbbar" }, el("div", { class: "crumb" }, el("strong", {}, p.name), " / one-shot hub / ", p.path || ""), back),
      head, asksBox,
      el("div", { class: "hubgrid" },
        el("div", {}, el("h2", {}, "Supervisor and cells"), diagram, detail),
        el("div", { class: "sidecol" }, el("h2", {}, "Task list"), taskBox,
          el("h2", {}, "Supervisor chat"), supLog, el("div", { class: "supin" }, supIn, el("div", { class: "row" }, supMsg, supSend)),
          el("details", {}, el("summary", {}, "Activity"), activity))));

    const statusClass = st => st === "done" || st === "integrated" || st === "in the plan" ? "ok" :
      (String(st || "").startsWith("problem") || ["failed", "blocked", "rejected", "conflict", "merge-failed"].includes(st)) ? "warn" : "";
    function renderHead(v) {
      const s = v.state || {};
      const canContinue = s.phase && (s.phase !== "done" || (v.tasks || []).some(t => t.request && t.status === "to do"));
      // the readout (W-50, Paper option A): one line on what's happening, what waits for you, and a few gauges
      const cells = (v.build && v.build.length) ? v.build : (v.think || []);
      const doneN = cells.filter(c => c.status === "integrated").length;
      const waiting = (v.asks || []).length + cells.filter(c => c.question).length;
      const stateWord = v.alive ? (v.stopping ? "stopping…" : "running") : (s.phase === "done" ? "finished" : "not running");
      const gauge = (value, key, cls) => el("div", { class: "gauge" }, el("div", { class: "v " + (cls || "") }, value), el("div", { class: "k" }, key));
      head.replaceChildren(el("div", { class: "readout" },
        el("div", { class: "main" },
          el("div", { class: "headline" }, v.headline || "Starting…"),
          waiting ? el("div", { class: "needs" }, `${waiting} question${waiting > 1 ? "s" : ""} waiting for you`) : null,
          el("div", { class: "idea" }, el("strong", {}, "The idea: "), s.line || "(starting…)")),
        el("div", { class: "gauges" },
          cells.length ? gauge(`${doneN}/${cells.length}`, "cells done", doneN === cells.length ? "ok" : "") : null,
          gauge(s.phase || "?", "phase"),
          gauge(stateWord, "state", waiting ? "asks" : v.alive ? "on" : s.phase === "done" ? "ok" : ""),
          gauge(s.autonomy || "?", "autonomy"),
          v.alive ? el("button", { onclick: () => api("POST", `${runUrl}/stop`).then(poll) }, "Stop") :
            (canContinue ? el("button", { class: "primary", onclick: () => api("POST", `${runUrl}/resume`).then(poll).catch(e => alert(e.message)) }, "Continue") : null))));
    }
    function renderAsks(v) {
      const ids = v.asks.map(a => a.id).join(",");
      if (ids === askIds) return;
      askIds = ids;
      asksBox.replaceChildren(...v.asks.map(a => {
        const input = el("input", { placeholder: "Your answer" });
        const send = text => api("POST", `${runUrl}/answer`, { id: a.id, text }).then(poll);
        const quick = a.question.startsWith("Build it?") ? [["Build it", "yes"], ["Plan again", "replan"], ["Not now", "no"]] :
          /\(yes\/no\)/.test(a.question) ? [["Yes", "yes"], ["No", "no"]] : [];
        const text = a.question.startsWith("Build it?") ?
          "Build it? Approve the spec and the plan (files above) to start the build, or plan again with the requests you added in the supervisor chat." : a.question;
        return el("div", { class: "card approval" }, el("strong", {}, "The run asks you"), el("pre", {}, text),
          el("div", { class: "row" }, ...quick.map(([label, text], i) => el("button", { class: i ? "" : "primary", onclick: () => send(text) }, label)),
            input, el("button", { onclick: () => send(input.value) }, "Answer")));
      }));
    }
    const SUP = "__supervisor";
    const spin = () => el("span", { class: "spin", "aria-hidden": "true" });
    function renderCells(v) {
      const all = (v.build && v.build.length) ? v.build : (v.think || []);
      const s = v.state || {};
      const label = (v.build && v.build.length) ? "Building" : (v.think && v.think.length) ? "Thinking team" : "";
      const moving = v.alive && !(v.asks || []).length;
      // one lane per cell (W-50, Paper option A): number, title, what it does, a bar that shows only what is known, its state
      const kind = c => c.question ? "asks" : ["integrated", "done", "done-unverified"].includes(c.status) ? "done" :
        c.status === "running" ? "running" : statusClass(c.status) === "warn" || c.status === "stopped" ? "bad" : "wait";
      const toggleCell = id => { openCell = openCell === id ? null : id; renderCells(view); };
      const lane = (id, num, title, what, k, state, extra) => el("div", { class: `lane ${k}` + (openCell === id ? " open" : "") + (id === SUP ? " sup" : ""),
          onclick: ev => { if (!ev.target.closest("button")) toggleCell(id); } },
        el("div", { class: "lanerow" }, el("span", { class: "num" }, num),
          el("div", { class: "name" }, el("div", { class: "title", title }, title), what ? el("div", { class: "what", title: what }, what) : null),
          el("div", { class: "bar " + (k === "sup" ? (moving ? "running" : "wait") : k) }),
          el("span", { class: "state" }, state)), extra || null);
      diagram.replaceChildren(...[
        el("div", { class: "lanehead" }, el("span", {}, "#"), el("span", {}, label || "Cells"), el("span", {}, "Progress"), el("span", {}, "State")),
        lane(SUP, "", "Supervisor", v.phase_words || "Plans, checks and merges the cells.", "sup", v.alive ? (moving ? "working" : "waiting for you") : (s.phase === "done" ? "finished" : "not running")),
        ...all.map((c, i) => lane(c.id, String(i + 1).padStart(2, "0"), c.title, c.summary, kind(c), c.label,
          c.question ? el("div", { class: "ask" }, el("div", { class: "q" }, c.question.question),
            el("div", { class: "row" },
              c.question.suggestion ? el("button", { class: "primary", onclick: () => cellCmd(c.id, "/answer " + c.question.suggestion) }, `Use this: ${c.question.suggestion}`) : null,
              el("button", { onclick: () => { openCell = c.id; renderCells(view); cellIn.focus(); } }, "Answer in my own words"))) : null)),
        !all.length ? el("div", { class: "laneinfo" }, "No cells yet: the supervisor is still planning.") : null].filter(Boolean));
      if (openCell === SUP) { insideBox.replaceChildren(); insideSig = ""; return renderSupervisorPanel(v); }
      const c = all.find(x => x.id === openCell);
      detail.style.display = c ? "" : "none";
      cellIn.parentNode.style.display = "";
      if (!c) return;
      renderInside(c, v);
      cellAsks = !!c.question;
      cellSend.textContent = cellAsks ? "Answer" : "Send";
      cellIn.placeholder = cellAsks ? "Your answer to the cell's question" : "Message this cell's lead session (checked against the plan first)";
      const changed = c.changed || [];
      detailBody.replaceChildren(el("div", { class: "card" },
        el("div", { class: "row" }, el("strong", {}, c.title), el("span", { class: "pill" }, c.label)),
        el("p", { class: "small" }, c.summary),
        c.question ? el("div", { class: "approval" }, el("strong", {}, "Asks you: "), c.question.question,
          c.question.suggestion ? el("div", { class: "small" }, "The plan says: ", c.question.suggestion,
            el("button", { onclick: () => cellCmd(c.id, "/answer " + c.question.suggestion) }, "Use this")) : null,
          el("div", { class: "muted small" }, "Type your answer below.")) : null,
        el("div", { class: "thread" }, c.thread.map(e => el("div", { class: "msg " + (e.author === "user" ? "user" : "tool") },
          el("span", { class: "muted small" }, `${e.author === "user" ? "you" : e.author}  `), e.text))),
        el("details", {}, el("summary", { class: "small" }, "Details"),
          el("div", { class: "muted small" }, `id ${c.id} · `, [c.provider, c.effort, c.attempts ? `${c.attempts} attempt(s)` : ""].filter(Boolean).join(" · ")),
          el("p", { class: "small" }, c.objective),
          el("div", { class: "muted small" }, "Owns: ", c.owns.join(", ")),
          changed.length ? el("div", { class: "muted small" }, `Changed ${changed.length} file(s): `, changed.slice(0, 20).join(", ")) : null,
          Object.keys(c.agents_used || {}).length ? el("div", { class: "muted small" }, "Agents it started: ",
            Object.entries(c.agents_used).map(([a, n]) => `${a} ×${n}`).join(", ")) : null,
          c.detail ? el("div", { class: "muted small" }, c.detail) : null)));
    }
    function strengthMenu(value, onPick, disabled) {
      const s = el("select", { class: "strength", disabled, title: "auto: the cell decides. A level: fixed by you." },
        el("option", { value: "auto" }, "auto"), LEVELS.map(l => el("option", { value: l }, l)));
      s.value = value || "auto";
      s.onchange = () => onPick(s.value);
      return s;
    }
    function renderInside(c, v) {
      const live = v.alive && !["integrated", "stopped", "skipped"].includes(c.status);
      const sig = JSON.stringify([c.id, c.lead, c.team, c.absent, c.agents, openAgent, live, c.status]);
      const busy = insideBox.contains(document.activeElement) && document.activeElement.tagName === "SELECT";
      if (sig === insideSig || busy) return;
      insideSig = sig;
      const lead = c.lead || {}, team = c.team || [], agents = c.agents || [];
      const dot = st => el("span", { class: "dot " + (st === "working" ? "on" : st === "stopped" || st === "failed" ? "bad" : "") });
      const say = a => a.status === "working" ? (a.activity || "working…") : (a.summary || a.status);
      const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
      const pairName = n => n === "critic" || n === "conservative" ? `reviewer · ${n}` : n;  // one of two debating reviewers
      const facts = a => [a.tokens ? `${Math.round(a.tokens / 1000)}k tokens` : "", a.tool_uses ? `${a.tool_uses} steps` : ""].filter(Boolean).join(" · ");
      const row = m => {
        const mine = agents.filter(a => a.role === m.role), last = mine[mine.length - 1];
        const now = mine.filter(a => a.status === "working");
        const state = now.length ? `${now.length} working` :
          last ? `${m.runs} run${m.runs > 1 ? "s" : ""} · last ${last.status}` : "not used yet";
        return [el("div", { class: "agentrow" + (openAgent === m.role ? " open" : ""),
            onclick: () => { openAgent = openAgent === m.role ? null : m.role; insideSig = ""; renderInside(c, view); } },
          dot(now.length ? "working" : ""), el("strong", {}, cap(m.role)),
          el("span", { class: "pill" }, m.choice === "auto" ? (m.level ? `auto · ${m.level}` : "auto") : `fixed · ${m.choice}`),
          m.debate ? el("span", { class: "pill", title: "For hard or risky changes the lead may use two reviewers who debate, instead of one." }, "two reviewers when it's hard") : null,
          el("span", { class: "muted small grow clamp1" }, state)),
          // each agent that is working now, with what it is doing
          ...now.map(a => el("div", { class: "agentlive small" }, "↳ ", el("span", { class: "pill" }, pairName(a.name)), " ", a.task,
            el("span", { class: "muted" }, a.activity ? ` — ${a.activity}` : "", facts(a) ? ` · ${facts(a)}` : "")))];
      };
      const sel = team.find(m => m.role === openAgent);
      const selRuns = sel ? agents.filter(a => a.role === sel.role).slice(-8).reverse() : [];
      const leadOps = live ? ["/pause", "/resume", "/stop"].map(op => el("button", { class: "small", onclick: () => cellCmd(c.id, op) }, cap(op.slice(1)))) : [];
      insideBox.replaceChildren(el("div", { class: "card inside" },
        el("div", { class: "row" }, el("strong", {}, "Inside this cell"),
          el("span", { class: "muted small" }, "Your choices go through the cell's lead session.")),
        el("div", { class: "agentrow lead" }, dot(c.status === "running" ? "working" : ""),
          el("div", { class: "grow" }, el("strong", {}, lead.supervisor ? "Lead session (supervisor)" : "Lead session"),
            el("div", { class: "muted small" }, lead.supervisor ? "Leads the cell's agents and picks a strength for each task." : (team.length ? "Does the cell's work, and may use its agents." : "Does the cell's work."),
              lead.effort ? ` Now: ${lead.effort}.` : "")),
          el("div", { class: "row leadctl" },
            el("label", { class: "small inline" }, "Strength ", strengthMenu(lead.choice, val => cellCmd(c.id, "/effort " + val), !live || lead.pinned)),
            ...leadOps)),
        team.map(row),
        sel ? el("div", { class: "agentpanel" },
          el("div", { class: "row" }, el("strong", {}, cap(sel.role)), el("span", { class: "muted small" }, ROLE_WORDS[sel.role] || ""),
            el("label", { class: "small inline", style: "margin-left:auto" }, "Strength ",
              strengthMenu(sel.choice, val => cellCmd(c.id, `/team ${sel.role} level ${val}`), !live)),
            el("button", { disabled: !live, title: "Take this agent out of the cell", onclick: () => { cellCmd(c.id, `/team ${sel.role} stop`); openAgent = null; } }, "Stop")),
          el("div", { class: "muted small" }, sel.choice === "auto" ? "Auto: the cell's lead decides the strength, and raises it on trouble." :
            `Fixed at ${sel.choice}: it stays there until you change it.`, " A new strength applies from the lead's next turn. ",
            "Stop takes the agent out of this cell; one that is working is ended by restarting the lead's turn.",
            sel.role === "reviewer" ? (sel.debate ? " For a hard or risky change the lead may use two reviewers who debate (a critic and a conservative) instead of one."
              : " One reviewer checks this cell's work; two reviewers who debate are offered only for hard work.") : ""),
          el("div", { class: "row", style: "margin-top:6px" }, agentIn, el("button", { class: "primary", disabled: !live, onclick: () => {
            const text = agentIn.value.trim().replace(/\s+/g, " ");
            if (text) { cellCmd(c.id, `/team ${sel.role} tell ${text}`); agentIn.value = ""; } } }, "Send")),
          selRuns.length ? selRuns.map(a => el("div", { class: "agentrun" }, dot(a.status),
            " ", el("span", { class: "pill" }, pairName(a.name)), " ", el("strong", { class: "small" }, a.task || "(no description)"),
            el("div", { class: "muted small" }, say(a), facts(a) ? ` · ${facts(a)}` : "")))
            : el("div", { class: "muted small", style: "margin-top:6px" }, "This cell hasn't started this agent yet.")) : null,
        (c.absent || []).length ? el("div", { class: "row absent" }, el("span", { class: "muted small" }, team.length ? "Not in this cell:" : "This cell works alone. You can add:"),
          c.absent.map(k => el("button", { class: "small", disabled: !live, title: ROLE_WORDS[k], onclick: () => cellCmd(c.id, `/team ${k} start`) }, `Start ${/^[aeiou]/.test(k) ? "an" : "a"} ${k}`))) : null,
        !live ? el("div", { class: "muted small" }, "This cell isn't working now, so its agents can't be changed.") :
          team.length && !agents.length ? el("div", { class: "muted small" }, "No agent started yet: the lead session is working alone.") : null));
    }
    function renderSupervisorPanel(v) {
      const s = v.state || {};
      detail.style.display = "";
      cellIn.parentNode.style.display = "none";  // the supervisor is messaged in its chat below
      const r = v.report || {};
      detailBody.replaceChildren(el("div", { class: "card" },
        el("div", { class: "row" }, el("strong", {}, "Supervisor"), el("span", { class: "pill" }, v.alive ? "running" : (s.phase === "done" ? "finished" : "not running"))),
        el("p", {}, v.headline || ""), el("p", { class: "muted small" }, v.phase_words || ""),
        r.how_to_run ? [el("strong", {}, "How to run and test it"), el("div", { class: "md" }, md(r.how_to_run))] : null,
        el("p", { class: "muted small" }, "Ask it anything, or change the work, in the supervisor chat below."),
        el("details", {}, el("summary", { class: "small" }, "Details"),
          ...Object.entries(v.files || {}).map(([k, f]) => el("div", { class: "muted small" }, `${k}: ${f}`)),
          el("div", { class: "muted small" }, `run ${v.id} · phase ${s.phase || "?"}`))));
    }
    function renderTasks(v) {
      const groups = [["in progress", t => t.status === "in progress"], ["to do", t => ["to do", "with the finishing session"].includes(t.status)],
        ["done", t => ["done", "in the plan"].includes(t.status)], ["other", t => true]];
      const seen = new Set();
      taskBox.replaceChildren(el("div", { class: "muted small" }, "Read-only. To change it, ask the supervisor; name a task by its number, e.g. “skip #5”."),
        ...groups.flatMap(([name, test]) => {
          const items = (v.tasks || []).filter(t => !seen.has(t.id) && test(t));
          items.forEach(t => seen.add(t.id));
          return items.length ? [el("h3", {}, name), ...items.map(t => el("div", { class: "task " + statusClass(t.status) + (t.status === "in progress" ? " now" : "") + (t.cell ? " link" : ""),
              onclick: t.cell ? () => { openCell = t.cell; renderCells(view); } : null },
            el("span", { class: "tasknum" }, `#${t.n}`), el("span", { class: "tdot" }),
            el("span", { class: "ttext" }, t.text,
              t.files ? el("span", { class: "muted small" }, ` · ${t.files} file(s)`) : null, t.request ? el("span", { class: "muted small" }, " (your request)") : null),
            el("span", { class: "pill" }, t.status)))] : [];
        }));
    }
    function renderSupervisor(v) {
      const log = v.supervisor || [];
      if (log.length !== lastSup) {
        lastSup = log.length;
        supLog.replaceChildren(...log.map(e => el("div", { class: "msg " + (e.who === "user" ? "user" : "agent md") }, e.who === "user" ? e.text : md(e.text),
          (e.actions || []).length ? el("div", { class: "muted small" }, "Done: ", e.actions.join(" · ")) : null)));
        supLog.scrollTop = supLog.scrollHeight;
      }
      supSend.disabled = !!v.supervisor_busy;
      if (v.supervisor_busy) supMsg.textContent = "The supervisor is answering…";
      else if (supMsg.textContent === "The supervisor is answering…") supMsg.textContent = "";
    }
    const myRoute = location.hash;
    async function poll() {
      if (location.hash !== myRoute) return;
      try {
        const v = await api("GET", `${runUrl}?after=${after}`);
        view = v;
        for (const e of v.events) { after = Math.max(after, e.seq); if (e.kind === "notify") activity.append(e.text + "\n"); }
        renderHead(v); renderAsks(v); renderCells(v); renderTasks(v); renderSupervisor(v);
      } catch (e) { head.replaceChildren(errorBox(e.message)); }
    }
    await poll();
    const timer = setInterval(() => { if (location.hash !== myRoute) clearInterval(timer); else poll(); }, 1500);
  },

  async settings() {
    const { settings } = await api("GET", "/api/settings");
    const msg = el("div");
    const inputs = {};
    const rows = settings.map(s => {
      let input;
      if (s.kind === "choice") input = select(s.key, s.choices, s.value);
      else if (s.kind === "bool") { input = el("input", { type: "checkbox", style: "width:auto" }); input.checked = !!s.value; }
      else if (s.kind === "int") input = el("input", { type: "number", min: 1, value: s.value });
      else if (s.kind === "json") input = el("textarea", {}, JSON.stringify(s.value || {}, null, 2));
      else input = el("input", { value: s.value ?? "" });
      inputs[s.key] = [s, input];
      return el("div", { class: "setrow", "data-group": s.group || "main" }, el("div", { class: "setlabel" }, el("label", {}, s.label), el("div", { class: "help" }, s.help)),
        el("div", { class: "setctl" }, input, s.is_default ? el("span", { class: "tag" }, "default") : null));
    });
    const save = async () => {
      const values = {};
      for (const [key, [s, input]] of Object.entries(inputs)) {
        let v;
        if (s.kind === "bool") v = input.checked;
        else if (s.kind === "int") v = parseInt(input.value, 10);
        else if (s.kind === "json") { try { v = JSON.parse(input.value || "{}"); } catch (e) { v = input.value; } }
        else v = input.value;
        if (JSON.stringify(v) !== JSON.stringify(s.value)) values[key] = v;  // only what you changed
      }
      if (!Object.keys(values).length) { msg.replaceChildren(el("p", { class: "muted" }, "Nothing changed.")); return; }
      try { await api("POST", "/api/settings", { values }); msg.replaceChildren(el("p", { class: "notice" }, "Saved.")); }
      catch (e) { msg.replaceChildren(errorBox(e.message)); }
    };
    // Replies to you (W-23): a rules item, off unless switched on; a project can override it on the Rules page.
    const cat = await api("GET", "/api/catalog");
    const styleItem = cat.items.find(i => i.id === "style.simplified-replies");
    const style = select("reply-style", ["normal", "simplified"], styleItem && styleItem.enabled_global ? "simplified" : "normal");
    const styleMsg = el("span", { class: "muted small" });
    style.onchange = async () => {
      styleMsg.textContent = "Saving and applying to your projects…";
      try {
        const r = await api("POST", "/api/catalog/toggle", { id: "style.simplified-replies", enabled: style.value === "simplified" });
        styleMsg.textContent = "Saved" + (r.applied.length ? "; applied to " + r.applied.map(a => a.project).join(", ") : "") + ".";
      } catch (e) { styleMsg.textContent = e.message; }
    };
    show(pageHead("Settings", "Saved on this computer. Every run started from Helm uses these."),
      heading("Replies to you"),
      el("div", { class: "setrow" }, el("div", { class: "setlabel" }, el("label", {}, "Writing style"),
        el("div", { class: "help" }, "Simplified: short, direct sentences following the writing rules of ASD-STE100 Simplified ",
          "Technical English (without its controlled dictionary). It changes only what agents write to you; messages between ",
          "agents and documents always follow Helm's writing guide. A project can override this on the Rules page.")),
        el("div", { class: "setctl" }, style, styleMsg)),
      heading("Runs"),
      rows.filter(r => r.dataset.group !== "advanced"),
      el("details", { class: "advanced" }, el("summary", {}, "Advanced"), rows.filter(r => r.dataset.group === "advanced")), el("div", { class: "savebar" }, msg, el("button", { class: "primary", onclick: save }, "Save")));
    msg.append(el("span", { class: "muted small" }, "Only what you changed is saved."));
  },

  async rules(arg) { return catalogPage("rule", arg); },
  async "hard-rules"(arg) { return catalogPage("hard", arg); },
  async skills(arg) { return catalogPage("skill", arg); },
};

// ------------------------------------------------------------------ rules, hard rules and skills (stage 4)

const KIND = {
  rule: { title: "Rules", one: "rule", page: "rules", help: "How agents work: Helm's rules and your own." },
  hard: { title: "Hard rules", one: "hard rule", page: "hard-rules", help: "Rules agents must never break. Switching one off removes a safeguard: do it only when you mean it." },
  skill: { title: "Skills", one: "skill", page: "skills", help: "Procedures agents load when a task matches." },
};

function draftInLibrary(text) {
  try { sessionStorage.setItem("ai-rules-draft", text); } catch (e) { window.__draft = text; }
  api("POST", "/api/projects/library/chats", { title: text.slice(0, 50) }).then(r => go(`#/chat/library/${r.chat.id}`));
}

async function catalogPage(kind, pid) {
  const k = KIND[kind];
  const data = await api("GET", "/api/catalog" + (pid ? `?pid=${pid}` : ""));
  const items = data.items.filter(i => i.kind === kind);
  const scope = el("select", {}, el("option", { value: "" }, "Every project (global)"),
    data.projects.map(p => el("option", { value: p.id }, `Only ${p.name}`)));
  scope.value = pid || "";
  scope.onchange = () => go(`#/${k.page}${scope.value ? "/" + scope.value : ""}`);
  const note = el("div", { class: "notice" }, window.__catalogNote || "");
  window.__catalogNote = "";
  const toggle = async (item, enabled) => {
    if (kind === "hard" && enabled === false &&
        !confirm(`Switch off the hard rule "${item.title}"${pid ? " in this project" : " in every project"}? Agents will no longer be bound by it.`)) return route();
    try {
      const r = await api("POST", "/api/catalog/toggle", { id: item.id, enabled, pid: pid || null });
      window.__catalogNote = r.applied.length ? "Saved and applied to: " + r.applied.map(a => a.project + (a.ok ? "" : ` (failed: ${a.error})`)).join(", ") : "Saved.";
      route();
    } catch (e) { note.replaceChildren(errorBox(e.message)); }
  };
  const row = item => {
    let control;
    if (pid) {
      control = select("state", ["follow", "on", "off"], item.override === null || item.override === undefined ? "follow" : item.override ? "on" : "off");
      control.options[0].textContent = `Follow global (${item.enabled_global ? "on" : "off"})`;
      control.options[1].textContent = "On in this project"; control.options[2].textContent = "Off in this project";
      control.style.width = "auto";
      control.onchange = () => toggle(item, control.value === "follow" ? null : control.value === "on");
    } else {
      control = el("input", { type: "checkbox", style: "width:auto", checked: item.enabled_global });
      control.onchange = () => toggle(item, control.checked);
    }
    return el("div", { class: "item catitem" + (item.enabled ? "" : " off") },
      el("label", { class: "toggle" }, control),
      el("div", { class: "grow" },
        el("div", { class: "title" }, item.title, item.enabled ? null : el("span", { class: "muted small" }, " · off")),
        el("div", { class: "where" }, item.where),
        item.description ? el("p", { class: "desc" }, item.description) : null,
        el("details", {}, el("summary", {}, "Show the text"), el("pre", { class: "memory" }, item.text))),
      el("span", { class: "pill" + (item.source === "base" ? "" : " ok") }, item.source === "base" ? "base" : "yours"),
      item.source === "user" ? el("button", { class: "small",
        onclick: () => draftInLibrary(`Change my ${k.one} "${item.title}" (${item.id}): `) }, "Change in chat") : null);
  };
  const base = items.filter(i => i.source === "base"), mine = items.filter(i => i.source === "user");
  show(pageHead(k.title, k.help, el("label", { class: "inline" }, "Applies to", scope),
      el("button", { class: "primary", onclick: () => draftInLibrary(`New ${k.one}: `) }, `New ${k.one} in chat`)),
    el("p", { class: "help" }, "You can switch any of them off, base ones too, but not edit them here: new ",
      k.one, "s and changes are made in the ", el("a", { href: "#/chat/library" }, "library chat"), ", which uses the ",
      kind === "skill" ? "skill-writer" : "rule-writer", " skill."), note,
    heading("Yours", mine.length), mine.length ? el("div", { class: "list" }, mine.map(row)) : el("p", { class: "empty" }, `No ${k.one}s of your own yet.`),
    heading("Base", base.length), base.length ? el("div", { class: "list" }, base.map(row)) : el("p", { class: "empty" }, "None."));
}

// The project's latest one-shot run, above its chat (W-33): what it is, where it stands, one click to open it.
function runBanner(pid, r) {
  const state = r.alive ? "is running" : r.phase === "done" ? "is finished" : "stopped before the end";
  const action = r.alive ? "Watch it" : r.phase === "done" ? "Open the run: results and how to run it" : "Open the run to continue it";
  return el("div", { class: "card runbanner" },
    el("div", { class: "row" }, el("span", { class: "pill " + (r.alive ? "ok" : "") }, "one-shot"),
      el("strong", {}, `This project's one-shot run ${state}.`)),
    el("div", { class: "muted small clamp" }, r.line || r.id),
    el("div", { class: "row", style: "margin-top:8px" }, el("button", { class: "primary", onclick: () => go(`#/hub/${pid}/${r.id}`) }, action),
      el("span", { class: "muted small" }, "Earlier runs are listed on the left.")));
}

// A path box with a Browse… button: the app lists this PC's folders (W-31).
function folderField(name, placeholder) {
  const input = el("input", { name, required: true, placeholder });
  const panel = el("div", { class: "picker card" });
  panel.style.display = "none";
  const open = async path => {
    let d;
    try { d = await api("GET", "/api/folders?path=" + encodeURIComponent(path || "")); }
    catch (e) { panel.replaceChildren(errorBox(e.message)); return; }
    const newName = el("input", { placeholder: "New folder name", style: "max-width:220px" });
    panel.replaceChildren(
      el("div", { class: "row" }, el("strong", { class: "pickpath" }, d.path),
        d.missing ? el("span", { class: "muted small" }, `(${d.missing} doesn't exist yet)`) : null),
      el("div", { class: "row" },
        d.parent ? el("button", { type: "button", onclick: () => open(d.parent) }, "↑ Up") : null,
        el("button", { type: "button", onclick: () => open(d.home) }, "Home"),
        ...d.roots.map(r => el("button", { type: "button", onclick: () => open(r) }, r)),
        el("button", { type: "button", class: "primary", style: "margin-left:auto",
          onclick: () => { input.value = d.path; panel.style.display = "none"; } }, "Use this folder")),
      el("div", { class: "picklist" }, d.folders.length ? d.folders.map(f => el("a", { href: "javascript:void 0",
          onclick: () => open(d.path.replace(/[\\/]+$/, "") + (d.path.includes("\\") ? "\\" : "/") + f) }, f))
        : el("div", { class: "muted small" }, "No folders here."), d.more ? el("div", { class: "muted small" }, "Only the first 500 are shown.") : null),
      el("div", { class: "row" }, newName, el("button", { type: "button", onclick: async () => {
        try { const n = await api("POST", "/api/folders/new", { path: d.path, name: newName.value }); open(n.path); }
        catch (e) { panel.append(errorBox(e.message)); } } }, "New folder")));
  };
  const browse = el("button", { type: "button", onclick: () => {
    if (panel.style.display === "none") { panel.style.display = ""; open(input.value.trim()); } else panel.style.display = "none";
  } }, "Browse…");
  return el("div", {}, el("div", { class: "row nowrap" }, input, browse), panel);
}

function select(name, choices, value) {
  const s = el("select", { name }, choices.map(c => el("option", { value: c }, c)));
  if (value) s.value = value;
  return s;
}

function projectCard(p) {
  const a = p.activity || { oneshot: [], army: [] };
  const lines = [];
  for (const o of a.oneshot.slice(0, 2)) lines.push(el("div", {}, el("span", { class: "pill" + (o.phase === "done" ? " ok" : "") }, `one-shot · ${o.phase}`),
    el("a", { href: `#/hub/${p.id}/${o.id}`, title: o.line || o.id }, o.line || o.id)));
  for (const r of a.army.slice(0, 2)) {
    const cells = Object.entries(r.cells || {}).map(([c, s]) => `${c}: ${s}`).join(" · ");
    lines.push(el("div", {}, el("span", { class: "pill" }, `army · ${r.status}`), cells));
  }
  const busy = a.oneshot.some(o => o.phase !== "done") || a.army.some(r => r.status === "running");
  return el("div", { class: "item" }, el("span", { class: "dot " + (!p.exists ? "bad" : busy ? "on" : lines.length ? "ok" : ""), title: p.exists ? "" : "folder missing" }),
    el("div", { class: "pname" }, p.name), el("div", { class: "ppath", title: p.path }, p.path),
    el("div", { class: "pact grow" }, lines.length ? lines : el("div", {}, p.exists ? "No runs yet." : el("span", { class: "warn" }, "Folder missing."))),
    el("div", { class: "actions" }, el("button", { class: "small", disabled: !p.exists, onclick: () => go(`#/chat/${p.id}`) }, "Open")));
}

// ------------------------------------------------------------------ routing

function go(hash) { location.hash = hash; }
async function route() {
  const [, name = "dashboard", arg] = (location.hash.match(/^#\/([^/]+)\/?(.*)$/) || []);
  document.querySelectorAll("#menu a").forEach(a => a.classList.toggle("active", a.dataset.page === name));
  const fn = pages[name] || pages.dashboard;
  try { await fn(arg); } catch (e) { show(pageHead("Something went wrong"), errorBox(e.message)); }
}
window.addEventListener("hashchange", route);
api("GET", "/api/status").then(s => { $("#status").textContent = `Helm ${s.version} · ${s.provider === "codex" ? "Codex" : "Claude"}`; $("#status").classList.add("on"); })
  .catch(e => { $("#status").textContent = "Not connected: open the app from the link it printed."; });
route();
