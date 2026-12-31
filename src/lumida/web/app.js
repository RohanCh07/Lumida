// Lumida web app: plain JavaScript, no build step, served by Lumida itself.
//
// - Talks only to Lumida's own API (/api/v1). The login lives in an HttpOnly cookie that
//   this code can't read; every change also sends the X-Lumida-CSRF header.
// - Every value from the API is put on the page with textContent (the h() helper) or as an
//   SVG attribute (charts.js), never as HTML, so data can't inject markup or scripts.
// - Pages are chosen by the address after "#", e.g. #/s/shop/rules.
// - Layout and look follow the "Luminous Void" screens from Stitch (2026-11-04).

import { MAP_MAX_TABLES, SERIES, SEVERITIES, SEV_COLOR, compact, graphMap, linkMap, lineChart, ring, s, scoreColor,
  sparkline, stackedArea, stackedBars } from "./charts.js";

const API = "/api/v1";
const main = document.getElementById("main");
let me = null; // who is logged in: {email, role, ...}
let newKey = null; // an API key just made, shown once on "My account"
let about = null; // {version, ai_enabled, key_needs_password, key_max_days}
let sources = []; // the databases, refreshed on every page
let current = null; // the database the person last looked at

// --- small helpers ---------------------------------------------------------------------

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key === "style") el.style.cssText = value; // allowed by the page's security policy
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

const enc = encodeURIComponent;
const ROLE_RANK = { viewer: 0, reviewer: 1, admin: 2 };
const can = (role) => me && ROLE_RANK[me.role] >= ROLE_RANK[role];
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const sum = (obj) => Object.values(obj || {}).reduce((a, b) => a + b, 0);

function when(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function ago(iso) {
  if (!iso) return "—";
  const minutes = Math.round((Date.now() - new Date(iso)) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)}h ago`;
  return `${Math.round(minutes / 1440)}d ago`;
}

const date = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—");
const time = (iso) => (iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "—");
const isToday = (iso) => iso && new Date(iso).toDateString() === new Date().toDateString();

// Labels are written in sentence case: only the first letter is a capital.
const sentence = (text) => (typeof text === "string" && text ? text[0].toUpperCase() + text.slice(1) : text);
function badge(text, kind = "") {
  return h("span", { class: `badge ${kind}` }, sentence(text));
}
const sevBadge = (sev) => h("span", { class: `sev sev--${sev}` }, h("i"), sentence(sev));
const stBadge = (st) => badge(st, `st-${st}`);

function toast(message, error = false) {
  const el = h("div", { class: `toast${error ? " toast--error" : ""}` }, message);
  document.getElementById("toasts").append(el);
  setTimeout(() => el.remove(), error ? 7000 : 3500);
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function api(path, { method = "GET", body, params } = {}) {
  let url = API + path;
  if (params) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== "" && v !== null && v !== undefined) q.set(k, v);
    if ([...q].length) url += `?${q}`;
  }
  const headers = { Accept: "application/json" };
  if (method !== "GET") headers["X-Lumida-CSRF"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(url, {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401 && path !== "/auth/login") {
    me = null;
    location.hash = "#/login";
    throw new ApiError(401, "please log in");
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : response.statusText;
    throw new ApiError(response.status, detail);
  }
  return data;
}

// A 404 (e.g. no health score before the first run) becomes `fallback`.
const maybe = (promise, fallback = null) => promise.catch((err) => {
  if (err.status === 404) return fallback;
  throw err;
});

// Run an action from a button: disable it meanwhile, report the outcome.
async function act(button, action, done) {
  if (button) button.disabled = true;
  try {
    const result = await action();
    if (done) toast(typeof done === "function" ? done(result) : done);
    await route();
  } catch (err) {
    if (err.status !== 401) toast(err.message, true);
  } finally {
    if (button) button.disabled = false;
  }
}

function show(...content) {
  main.replaceChildren(...content.flat().filter(Boolean));
  main.focus({ preventScroll: true });
}

// A page title block: a small kicker, the title, a line under it, actions on the right.
function heading(title, { kicker, lead, actions = [] } = {}) {
  return h("div", { class: "head" },
    h("div", { class: "head__text" },
      kicker ? h("div", { class: "kicker" }, kicker) : null,
      h("h1", {}, title),
      lead ? h("p", { class: "head__lead" }, lead) : null),
    actions.length ? h("div", { class: "row" }, ...actions) : null);
}

function panel(title, sub, ...content) {
  return h("section", { class: "panel" },
    title ? h("div", { class: "panel__head" }, h("div", {}, h("h2", {}, title), sub ? h("p", { class: "panel__sub" }, sub) : null)) : null,
    ...content);
}

function table(columns, rows, empty = "Nothing here yet.") {
  if (!rows.length) return h("div", { class: "empty" }, empty);
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", {}, c)))),
    h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((c) => h("td", {}, c)))))));
}

function select(name, options, value, onchange) {
  return h("select", { name, "aria-label": name, onchange },
    options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)));
}

function field(id, label, input, hint) {
  return h("div", { class: "field" }, h("label", { for: id }, label), input,
    hint ? h("div", { class: "hint" }, hint) : null);
}

// Health charts start a little below the lowest score, so small changes stay visible.
const scoreFloor = (scores) => (scores.length ? Math.max(0, Math.floor((Math.min(...scores) - 5) / 10) * 10) : 0);

const meter = (score) => h("span", { class: "meter" },
  h("span", { style: `width:${Math.max(0, Math.min(100, score))}%;background:${scoreColor(score)}` }));

const KIND_NAMES = { postgres: "PostgreSQL", mysql: "MySQL", sqlserver: "SQL Server", oracle: "Oracle", snowflake: "Snowflake" };
const CATEGORY = {
  structural: "Database changes", relational: "Broken links", column_value: "Strange values", business_rule: "Broken rules",
  time_series: "Missing updates", row_outlier: "Unusual records", cross_system: "Copies that don't match",
  semantic: "Personal data", db_health: "Speed and upkeep",
};
const CAT_COLOR = {
  structural: "#e4e4e7", relational: "#f87171", column_value: "#f5d0a9", business_rule: "#fb923c",
  time_series: "#60a5fa", row_outlier: "#a78bfa", cross_system: "#4ade80", semantic: "#facc15", db_health: "#71717a",
};
const SEV_RANK = Object.fromEntries(SEVERITIES.map((sev, i) => [sev, i]));

// --- icons (simple strokes, drawn here so nothing loads from elsewhere) -------------------

const ICONS = {
  overview: "M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z",
  database: "M12 4c4.4 0 8 1.3 8 3v10c0 1.7-3.6 3-8 3s-8-1.3-8-3V7c0-1.7 3.6-3 8-3zM4 7c0 1.7 3.6 3 8 3s8-1.3 8-3M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  problems: "M12 4l9 16H3zM12 10v4M12 17v.5",
  rules: "M5 6h10M5 12h14M5 18h8M18 4l2 2-2 2",
  links: "M6 6h4v4H6zM14 14h4v4h-4zM14 4h4v4h-4zM10 8l4-2M10 8l4 8",
  questions: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6M12 16.5v.5",
  runs: "M4 12a8 8 0 1 0 2.3-5.6M4 4v4h4M12 8v4l3 2",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM3 20c0-3.3 2.7-5 6-5s6 1.7 6 5M16 4.5a3.5 3.5 0 0 1 0 6.5M18 15c2 .6 3 2.2 3 5",
  audit: "M6 3h9l4 4v14H6zM9 10h7M9 14h7M9 18h4",
  account: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.6-6 8-6s8 2 8 6",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  play: "M7 5l12 7-12 7z",
  incidents: "M4 6h16v4H4zM4 14h10v4H4zM17 14l3 2-3 2",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14",
  migrate: "M4 7h11M12 4l3 3-3 3M20 17H9M12 14l-3 3 3 3",
};
const icon = (name, size = 16) => s("svg", { viewBox: "0 0 24 24", width: size, height: size, class: "icon", "aria-hidden": "true" },
  s("path", { d: ICONS[name] }));

// --- jobs ("run now", connection tests, AI work) ---------------------------------------

const JOB_WORDS = { question: "Answering", migration_check: "Comparing", run: "Check", test_connection: "Connection test", propose_rules: "Rule suggestions", explain: "Explanation" };
const STATE_WORDS = { queued: "waiting to start", running: "in progress", succeeded: "done" };
const ACTIVE = new Set(["queued", "running"]);

// Follow a job until it's done, showing its state in `line`; stops if the page changes.
async function watchJob(job, line, done) {
  const render = (j) => line.replaceChildren(h("span", { class: `pipe pipe--${j.status}` },
    h("i"), JOB_WORDS[j.kind] || j.kind, ": ",
    STATE_WORDS[j.status] || j.status),
  j.status === "failed" && j.error ? h("span", { class: "bad small" }, ` ${j.error}`) : "");
  render(job);
  while (ACTIVE.has(job.status)) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    if (!line.isConnected) return; // the person moved on
    job = await api(`/jobs/${job.id}`);
    render(job);
  }
  if (done) await done(job);
}

function startJob(sourceName, kind, extra = {}) {
  return api(`/sources/${enc(sourceName)}/jobs`, { method: "POST", body: { kind, ...extra } });
}

// A button that starts a job, and a line that follows it; the page reloads when it ends.
function jobButton(sourceName, kind, label, { primary = false, extra = {}, line = h("span", { class: "small" }), iconName } = {}) {
  const button = h("button", { class: `btn${primary ? " btn--primary" : ""}`, type: "button", onclick: async () => {
    button.disabled = true;
    try {
      const job = await startJob(sourceName, kind, extra);
      await watchJob(job, line, async (j) => {
        const ok = j.status === "succeeded";
        toast(ok ? `${JOB_WORDS[kind]} finished` : `${JOB_WORDS[kind]} failed: ${j.error || "see Runs"}`, !ok);
        await route();
      });
    } catch (err) {
      if (err.status !== 401) toast(err.message, true);
    } finally {
      button.disabled = false;
    }
  } }, iconName ? icon(iconName, 14) : null, label);
  return [button, line];
}

// --- the frame: sidebar and top bar ----------------------------------------------------

function currentSource() {
  if (current && sources.some((x) => x.name === current)) return current;
  try { current = localStorage.getItem("lumida.source"); } catch { current = null; }
  if (!current || !sources.some((x) => x.name === current)) current = sources[0]?.name || null;
  return current;
}

function remember(name) {
  current = name;
  try { localStorage.setItem("lumida.source", name); } catch { /* private window */ }
}

// section: which nav item is lit; crumbs: [[text, href?], ...]; actions: top-bar buttons.
function frame(section, crumbs = [], actions = []) {
  const side = document.getElementById("side");
  const top = document.getElementById("top");
  side.hidden = !me;
  top.hidden = !me;
  document.body.classList.toggle("bare", !me);
  if (!me) return;
  const db = currentSource();
  const scoped = (tab) => (db ? `#/s/${enc(db)}/${tab}` : "#/databases");
  const link = ([href, text, key, iconName]) => h("a", { href, class: key === section ? "on" : "",
    "aria-current": key === section ? "page" : null }, icon(iconName), h("span", {}, text));
  document.getElementById("nav-monitor").replaceChildren(...[
    ["#/", "Overview", "overview", "overview"],
    ["#/databases", "Databases", "databases", "database"],
    ["#/problems", "Problems", "problems", "problems"],
    ["#/incidents", "Incidents", "incidents", "incidents"],
    ["#/migrations", "Moving databases", "migrations", "migrate"],
  ].map(link));
  document.getElementById("nav-db").hidden = !db;
  document.getElementById("nav-db").replaceChildren(...[
    [db ? `#/s/${enc(db)}` : "#/databases", "Summary", "source", "overview"],
    [scoped("rules"), "Rules", "rules", "rules"],
    [scoped("relationships"), "Connections", "relationships", "links"],
    [scoped("personal"), "Personal data", "personal", "lock"],
    [scoped("questions"), "Questions", "questions", "questions"],
    [scoped("runs"), "History", "runs", "runs"],
  ].map(link));
  const work = [["#/help", "What the words mean", "help", "questions"], ["#/me", "My account", "me", "account"]];
  if (can("admin")) work.unshift(["#/people", "People", "people", "people"], ["#/audit", "Audit log", "audit", "audit"]);
  document.getElementById("nav-work").replaceChildren(...work.map(link));
  document.getElementById("ver").textContent = about?.version ? `v${about.version}` : "";
  document.getElementById("side-foot").replaceChildren(icon("lock", 13), h("span", {}, "Runs on your machines. Nothing leaves them."));

  const pick = h("select", { "aria-label": "Database", onchange: (e) => {
    remember(e.target.value);
    location.hash = `#/s/${enc(e.target.value)}`;
  } },
  sources.map((x) => h("option", { value: x.name, selected: x.name === db }, x.name)));
  document.getElementById("switcher").replaceChildren(db ? h("label", { class: "switcher" },
    h("span", { class: "switcher__hint" }, "Database"), pick) : "");

  document.getElementById("crumb").replaceChildren(...crumbs.flatMap(([text, href], i) => [
    i ? h("span", { class: "top__sep" }, "/") : null,
    href ? h("a", { href }, text) : h("span", { class: "top__here" }, text)]).filter(Boolean));
  const q = h("input", { type: "search", name: "q", placeholder: "Search problems, tables, columns…", "aria-label": "Search problems" });
  const form = document.getElementById("search");
  form.replaceChildren(icon("search", 14), q);
  form.onsubmit = (e) => { e.preventDefault(); location.hash = `#/problems?${new URLSearchParams({ q: q.value })}`; };
  document.getElementById("actions").replaceChildren(...actions);
  const initials = (me.name || me.email).split(/[\s@.]/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("");
  const menu = h("details", { class: "who" },
    h("summary", { "aria-label": "Account" }, initials),
    h("div", { class: "who__menu" },
      h("div", { class: "who__id" }, h("strong", {}, me.email), h("span", { class: "muted small" }, me.role)),
      h("a", { href: "#/me" }, "My account"),
      h("button", { type: "button", class: "link", onclick: logOut }, "Log out")));
  document.getElementById("who").replaceChildren(menu);
}

async function logOut() {
  try { await api("/auth/logout", { method: "POST" }); } catch { /* already logged out */ }
  me = null;
  location.hash = "#/login";
}

document.getElementById("menu").addEventListener("click", (e) => {
  const open = document.getElementById("side").classList.toggle("side--open");
  e.currentTarget.setAttribute("aria-expanded", String(open));
});

// --- loading what the overview and the problems pages need ---------------------------------

async function loadSources() {
  sources = await api("/sources");
  return sources;
}

// Every database's open problems (or another status), most severe first.
async function allFindings(list, status = "active") {
  const pages = await Promise.all(list.map((x) => api(`/sources/${enc(x.name)}/findings`, { params: { status, limit: 500 } })));
  return pages.flatMap((p) => p.items).sort((a, b) => SEV_RANK[a.severity] - SEV_RANK[b.severity]
    || new Date(b.last_detected_at) - new Date(a.last_detected_at));
}

// Open problems over time, summed across databases: each database's latest count on each day.
function problemsOverTime(histories) {
  const days = [...new Set(histories.flatMap((hist) => hist.health.map((p) => new Date(p.at).toDateString())))]
    .map((d) => new Date(d)).sort((a, b) => a - b);
  return days.map((d) => {
    const end = +d + 86400000;
    const parts = {};
    for (const hist of histories) {
      const upTo = hist.health.filter((p) => +new Date(p.at) < end).at(-1);
      for (const [sev, n] of Object.entries(upTo?.open_findings || {})) parts[sev] = (parts[sev] || 0) + n;
    }
    return { at: d, parts };
  });
}

// --- pages ---------------------------------------------------------------------------------

async function loginPage(query) {
  frame();
  const sso = await fetch(`${API}/auth/sso`, { credentials: "same-origin" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  const email = h("input", { id: "email", type: "email", autocomplete: "username", required: true });
  const password = h("input", { id: "password", type: "password", autocomplete: "current-password", required: true });
  const error = h("p", { class: "bad small", role: "alert" }, query?.get("sso_error") || "");
  const ssoButton = sso ? h("a", { class: `btn btn--wide${sso.only ? " btn--primary" : ""}`, href: `${API}/auth/sso/start` },
    sso.provider === "google" ? h("img", { src: "google.svg", alt: "", width: 16, height: 16 }) : icon("lock", 14), sso.label) : null;
  const passwordPart = sso?.only ? [] : [
    ssoButton ? h("div", { class: "or" }, h("span", {}, "or with your password")) : null,
    field("email", "Email", email),
    field("password", "Password", password),
    h("button", { class: "btn btn--primary btn--wide", type: "submit" }, "Log in")];
  const form = h("form", { class: "panel stack", onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const reply = await api("/auth/login", { method: "POST",
        body: { email: email.value, password: password.value, cookie: true } });
      me = reply.user;
      location.hash = "#/";
    } catch (err) {
      error.textContent = err.message;
    }
  } },
    h("h1", {}, "Log in"),
    ssoButton,
    ...passwordPart,
    error,
    h("p", { class: "muted small" }, "No account? Ask your Lumida admin."));
  show(h("div", { class: "login" },
    h("div", { class: "brand brand--big" }, h("img", { src: "mark.svg", alt: "", width: 34, height: 34 }), "lumida"),
    form,
    h("p", { class: "login__foot" }, icon("lock", 13), " Runs on your machines. Nothing leaves them.")));
  if (!sso?.only) email.focus();
}

// Overview: every database at a glance.
async function overviewPage() {
  await loadSources();
  frame("overview", [["Overview", "#/"], ["All databases"]]);
  if (!sources.length) return show(welcome());
  const details = await Promise.all(sources.map(async (src) => {
    const n = enc(src.name);
    const [history, health, rules, links] = await Promise.all([
      api(`/sources/${n}/history`, { params: { tables: 0 } }),
      maybe(api(`/sources/${n}/health`)),
      api(`/sources/${n}/rules`, { params: { status: "proposed" } }),
      api(`/sources/${n}/relationships`),
    ]);
    return { src, history, health, rules: rules.length, links: links.filter((r) => r.status === "proposed").length };
  }));
  const findings = await allFindings(sources);

  // KPI tiles
  const scored = sources.filter((x) => x.health_score !== null);
  const overall = scored.length ? scored.reduce((a, x) => a + x.health_score, 0) / scored.length : null;
  const timeline = details.flatMap((d) => d.history.health.map((p) => ({ name: d.src.name, at: new Date(p.at), score: p.score })))
    .sort((a, b) => a.at - b.at);
  const latest = {};
  const fleet = timeline.map((p) => {
    latest[p.name] = p.score;
    const values = Object.values(latest);
    return values.reduce((a, b) => a + b, 0) / values.length;
  });
  const bySev = {};
  for (const src of sources) for (const [sev, n] of Object.entries(src.open_findings)) bySev[sev] = (bySev[sev] || 0) + n;
  const open = sum(bySev);
  const delta = details.reduce((a, d) => {
    const pts = d.history.health;
    return pts.length >= 2 ? a + sum(pts.at(-1).open_findings) - sum(pts.at(-2).open_findings) : a;
  }, 0);
  const proposedRules = details.reduce((a, d) => a + d.rules, 0);
  const proposedLinks = details.reduce((a, d) => a + d.links, 0);
  const ranToday = sources.filter((x) => isToday(x.last_run?.started_at));
  const failed = sources.filter((x) => x.last_run?.status === "failed");

  const healthTile = h("a", { class: "kpi kpi--glow", href: "#/databases" },
    h("div", { class: "kpi__top" }, h("span", { class: "kicker" }, "Health")),
    h("div", { class: "kpi__value" }, overall === null ? "—" : Math.round(overall), h("small", {}, "/100")),
    h("p", { class: "kpi__note" }, overall === null ? "After the first check" : overall >= 85 ? "Healthy" : overall >= 60 ? "Needs attention" : "Unhealthy"),
    fleet.length > 1 ? sparkline(fleet, { width: 240, height: 40, band: false }).svg : null);
  const sevBar = h("div", { class: "sevbar" }, SEVERITIES.filter((sev) => bySev[sev]).map((sev) =>
    h("span", { style: `flex:${bySev[sev]};background:${SEV_COLOR[sev]}`, title: `${bySev[sev]} ${sev}` })));
  const problemsTile = h("a", { class: "kpi", href: "#/problems" },
    h("div", { class: "kpi__top" }, h("span", { class: "kicker" }, "Open problems")),
    h("div", { class: "kpi__value" }, open),
    h("p", { class: "kpi__note" }, `In ${plural(sources.reduce((a, x) => a + x.tables, 0), "table")} watched`),
    open ? sevBar : null,
    h("div", { class: "kpi__legend" }, SEVERITIES.filter((sev) => bySev[sev]).map((sev) => h("span", {}, `${bySev[sev]} ${sev}`))));
  const reviewTarget = sources.find((x) => details.find((d) => d.src === x && (d.rules || d.links)));
  const reviewTile = h("a", { class: "kpi", href: reviewTarget ? `#/s/${enc(reviewTarget.name)}/${details.find((d) => d.src === reviewTarget).rules ? "rules" : "relationships"}` : "#/problems" },
    h("div", { class: "kpi__top" }, h("span", { class: "kicker" }, "Waiting for you")),
    h("div", { class: "kpi__value" }, proposedRules + proposedLinks),
    h("p", { class: "kpi__note" }, `${plural(proposedRules, "suggested rule")} and ${plural(proposedLinks, "connection")} to approve`),
    h("span", { class: "kpi__cta" }, proposedRules + proposedLinks ? "Review them" : "Nothing waiting"));
  const runsTile = h("a", { class: "kpi", href: failed[0] ? `#/s/${enc(failed[0].name)}/runs` : "#/databases" },
    h("div", { class: "kpi__top" }, h("span", { class: "kicker" }, "Checked today")),
    h("div", { class: "kpi__value" }, ranToday.filter((x) => x.last_run.status === "succeeded").length, h("small", {}, `/${sources.length}`)),
    h("p", { class: "kpi__note" }, "Databases checked without errors"),
    failed.length ? h("p", { class: "kpi__warn" }, `${failed.map((x) => x.name).join(", ")} failed`) : null);

  // charts
  const healthBars = h("div", { class: "hbars" }, sources.map((x) => h("a", { class: "hbars__row", href: `#/s/${enc(x.name)}` },
    h("div", { class: "hbars__label" }, h("strong", {}, x.name), h("span", { class: "mono muted" }, KIND_NAMES[x.kind] || x.kind),
      h("span", { class: "hbars__meta mono" }, x.disabled ? "paused" : x.last_run ? `${time(x.last_run.started_at)}${x.last_run.status === "failed" ? " (failed)" : ""}` : "not checked yet",
        h("b", { style: `color:${x.health_score === null ? "#71717a" : scoreColor(x.health_score)}` }, x.health_score === null ? "—" : ` ${Math.round(x.health_score)}/100`))),
    meter(x.health_score ?? 0))));
  const bandLegend = h("div", { class: "legend" },
    [["#f87171", "< 60 unhealthy"], ["#f5d0a9", "60–84 needs attention"], ["#4ade80", "≥ 85 healthy"]].map(([c, t]) =>
      h("span", {}, h("i", { style: `background:${c}` }), t)));
  const series = details.map((d, i) => ({ name: d.src.name, color: SERIES[i % SERIES.length],
    points: d.history.health.map((p) => ({ at: new Date(p.at), y: p.score })) }));
  const seriesLegend = h("div", { class: "legend" }, series.map((x) => h("span", {}, h("i", { style: `background:${x.color}` }), x.name)));

  const cats = Object.keys(CATEGORY).filter((c) => sources.some((x) => x.open_by_category[c]));
  const taxonomy = cats.length ? h("div", { class: "stack" },
    h("div", { class: "legend legend--chips" }, cats.map((c) => h("span", {}, h("i", { style: `background:${CAT_COLOR[c]}` }), CATEGORY[c]))),
    sources.map((x) => {
      const total = sum(x.open_by_category);
      return h("a", { class: "stackrow", href: `#/problems?db=${enc(x.name)}` },
        h("span", { class: "stackrow__label" }, x.name, h("span", { class: "muted mono" }, ` (${total})`)),
        h("span", { class: "stackrow__bar" }, total ? cats.filter((c) => x.open_by_category[c]).map((c) =>
          h("span", { style: `flex:${x.open_by_category[c]};background:${CAT_COLOR[c]}`, title: `${CATEGORY[c]}: ${x.open_by_category[c]}` }))
          : h("span", { class: "stackrow__none" }, "no open problems")));
    })) : h("div", { class: "empty" }, "No open problems in any database.");

  const worst = details.flatMap((d) => (d.health?.tables || []).filter((t) => t.score < 100).map((t) => ({ ...t, source: d.src.name })))
    .sort((a, b) => a.score - b.score).slice(0, 6);
  const worstRows = worst.map((t) => {
    const top = findings.find((f) => f.source === t.source && f.table === t.table);
    return [h("span", { class: "chip" }, t.source), h("code", {}, t.table),
      h("span", { class: "score-cell" }, h("b", { style: `color:${scoreColor(t.score)}` }, Math.round(t.score)), meter(t.score)),
      badge(`${sum(t.open_findings)} open`, "badge--soft"),
      top ? h("a", { href: `#/f/${top.id}`, class: "mono small" }, top.title) : h("span", { class: "muted small" }, "—")];
  });

  // The briefing: one sentence that says how things stand, then what changed and what waits.
  const urgent = (bySev.critical || 0) + (bySev.high || 0);
  const hour = new Date().getHours();
  const hello = hour < 5 ? "Working late" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const first = (me.name || "").trim().split(/\s+/)[0];
  const title = !open ? (sources.length === 1 ? "Your database looks right." : `All ${sources.length} databases look right.`)
    : urgent ? `${plural(urgent, "problem")} ${urgent === 1 ? "needs" : "need"} you today.`
      : `${plural(open, "small problem")} to look at when you have time.`;
  const changed = delta > 0 ? `That's ${delta} more open than the time before.` : delta < 0 ? `That's ${-delta} fewer open than the time before.`
    : open ? "No change since the time before." : "";
  const ran = failed.length ? `${failed.map((x) => x.name).join(" and ")} couldn't be checked.`
    : ranToday.length === sources.length ? (sources.length === 1 ? "It was checked today." : `All ${sources.length} were checked today.`)
      : !ranToday.length ? (sources.length === 1 ? `The last check was ${sources[0].last_run ? `on ${date(sources[0].last_run.started_at)}` : "never"}.` : `None of the ${sources.length} were checked today.`)
        : `${ranToday.length} of ${sources.length} were checked today.`;
  const waiting = proposedRules + proposedLinks ? `${plural(proposedRules + proposedLinks, "suggestion")} ${proposedRules + proposedLinks === 1 ? "waits" : "wait"} for your answer.` : "";
  const brief = h("section", { class: "brief" },
    h("p", { class: "brief__hello" }, first ? `${hello}, ${first}.` : `${hello}.`),
    h("h1", { class: "brief__title" }, title),
    h("p", { class: "brief__lead" }, [changed, ran, waiting].filter(Boolean).join(" ")),
    can("admin") ? h("a", { class: "brief__add", href: "#/databases/add" }, "Add a database") : null);

  const feed = findings.slice(0, 6).map((f) => problemRow(f));
  show(
    brief,
    h("div", { class: "kpis" }, healthTile, problemsTile, reviewTile, runsTile),
    panel("What needs you", open ? `The most severe of ${plural(open, "open problem")}` : null,
      feed.length ? h("div", { class: "feed" }, feed) : h("div", { class: "empty" }, "Nothing needs you. Everything looked right on the last check."),
      feed.length && open > feed.length ? h("a", { class: "panel__more", href: "#/problems" }, `See all ${open}`) : null),
    h("div", { class: "grid2" },
      panel("Health by database", "Out of 100, from the last check", healthBars, bandLegend),
      panel("Health over time", "Each check in the last 30 days", seriesLegend, lineChart(series, { label: "health over time", yMin: scoreFloor(series.flatMap((x) => x.points.map((p) => p.y))) }))),
    panel("Open problems by kind", `${plural(open, "open problem")} across ${plural(sources.length, "database")}`, taxonomy),
    panel("Tables that need the most care", "Lowest health first",
      table(["Database", "Table", "Score", "Problems", "Top problem"], worstRows, "Every table is at 100.")));
}

function welcome() {
  return h("div", { class: "welcome" },
    h("div", { class: "kicker" }, "Welcome"),
    h("h1", {}, "Point Lumida at your first database"),
    h("p", { class: "head__lead" }, "Lumida only reads your data and never changes it. The first check learns what's normal. From the next one on, it tells you what looks wrong."),
    can("admin") ? h("a", { class: "btn btn--primary", href: "#/databases/add" }, "+ Add a database")
      : h("p", { class: "muted" }, "Ask an admin to add a database."));
}

// One problem as a feed row.
function problemRow(f) {
  return h("a", { class: "feed__row", href: `#/f/${f.id}` },
    sevBadge(f.severity),
    h("div", { class: "feed__text" }, h("strong", {}, f.title),
      h("span", { class: "feed__where" }, f.table ? h("code", {}, [f.table, f.column].filter(Boolean).join(".")) : null,
        h("span", {}, `In ${f.source}`), h("span", {}, `Seen ${ago(f.last_detected_at)}`))),
    h("span", { class: "feed__go" }, "Open"));
}

// --- databases ---------------------------------------------------------------------------

async function databasesPage(adding) {
  await loadSources();
  frame("databases", [["Databases", "#/databases"], adding ? ["Add a database"] : ["All"]]);
  const total = sources.reduce((a, x) => a + x.tables, 0);
  const active = sources.filter((x) => !x.disabled && x.run_at).length;
  const paused = sources.filter((x) => x.disabled).length;
  const rows = sources.map((x) => {
    const trend = x.last_run?.status === "failed" ? badge("failing", "badge--hot") : x.disabled ? badge("paused", "badge--soft") : null;
    return [
      h("a", { href: `#/s/${enc(x.name)}`, class: "dbname" }, h("strong", {}, x.name), trend,
        h("span", { class: "mono muted small" }, x.connection_ref || "")),
      h("span", { class: "chip" }, KIND_NAMES[x.kind] || x.kind),
      x.health_score === null ? h("span", { class: "muted small" }, "after the first check")
        : h("span", { class: "score-cell" }, h("b", { style: `color:${scoreColor(x.health_score)}` }, Math.round(x.health_score)), meter(x.health_score)),
      h("span", { class: "mono" }, x.tables),
      sum(x.open_findings) ? h("a", { href: `#/problems?db=${enc(x.name)}` }, sum(x.open_findings)) : h("span", { class: "muted" }, "0"),
      h("span", { class: "mono small" }, x.run_at ? `daily ${x.run_at} ${x.timezone}` : "not scheduled"),
      x.last_run ? h("span", { class: `pipe pipe--${x.last_run.status}` }, h("i"), `${ago(x.last_run.started_at)}`) : h("span", { class: "muted small" }, "not checked yet"),
    ];
  });
  const content = [
    heading("Databases", { kicker: h("span", { class: "live" }, h("i"), "read-only"),
      lead: `${plural(sources.length, "database")} and ${plural(total, "table")} watched. Nothing leaves this network.`,
      actions: can("admin") ? [h("a", { class: "btn btn--primary", href: "#/databases/add" }, "+ Add a database")] : [] }),
    h("div", { class: "row pills" }, badge(`${active} scheduled`, "badge--soft"), paused ? badge(`${paused} paused`, "badge--soft") : null),
    panel(null, null, table(["Database", "Kind", "Health", "Tables", "Open", "Schedule", "Last check"], rows,
      can("admin") ? "No databases yet. Add the first one." : "No databases yet. Ask an admin to add one.")),
    h("div", { class: "grid3 promises" },
      promise("lock", "Read-only", "Lumida can only read your databases. It never changes or deletes anything."),
      promise("runs", "Learns normal", "Every night it compares your data with what it has seen before, and tells you what's different."),
      promise("database", "Nothing leaves", "Passwords stay in a file on this server. Lumida keeps only counts, averages and record numbers.")),
  ];
  if (!adding) return show(...content);
  show(...content, await addDrawer());
}

const promise = (iconName, title, text) => h("div", { class: "promise" }, icon(iconName, 18), h("h3", {}, title), h("p", {}, text));

const ZONES = ["UTC", "Europe/London", "Europe/Berlin", "America/New_York", "America/Chicago", "America/Los_Angeles",
  "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"];

async function addDrawer() {
  const connections = await api("/connections");
  const name = h("input", { id: "src-name", required: true, pattern: "[A-Za-z0-9_.-]+", placeholder: "e.g. shop" });
  let kind = "postgres";
  const kinds = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Kind" });
  const connection = h("select", { id: "src-conn" });
  const include = h("input", { id: "src-include", placeholder: "all" });
  const exclude = h("input", { id: "src-exclude", placeholder: "none" });
  const runAt = h("input", { id: "src-run-at", type: "time", value: "03:00" });
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const zone = h("input", { id: "src-zone", value: localZone, list: "zones" });
  const zones = h("datalist", { id: "zones" }, [...new Set([localZone, ...ZONES])].map((z) => h("option", { value: z })));
  const script = h("pre", { class: "code" });
  const testLine = h("div", { class: "small" });
  const error = h("p", { class: "bad small", role: "alert" });

  const fillConnections = () => {
    const matching = connections.filter((c) => c.kind === kind);
    connection.replaceChildren(...(matching.length ? matching.map((c) => h("option", { value: c.name }, c.name))
      : [h("option", { value: "" }, "none of this kind in .env")]));
  };
  const fillScript = async () => { script.textContent = (await api(`/setup-scripts/${kind}`)).script; };
  const drawKinds = () => kinds.replaceChildren(...Object.entries(KIND_NAMES).map(([k, label]) =>
    h("button", { type: "button", role: "radio", "aria-checked": String(k === kind), class: k === kind ? "on" : "",
      onclick: () => { kind = k; drawKinds(); fillConnections(); fillScript(); testLine.replaceChildren(); } },
    icon("database", 16), h("span", {}, label))));
  const list = (input) => input.value.split(",").map((x) => x.trim()).filter(Boolean);
  const scope = () => ({ include_schemas: list(include), exclude_schemas: list(exclude) });

  const test = h("button", { class: "btn", type: "button", onclick: async () => {
    if (!connection.value) { toast("Pick a connection first", true); return; }
    test.disabled = true;
    try {
      const job = await api("/connection-tests", { method: "POST", body: { kind, connection_ref: connection.value, ...scope() } });
      await watchJob(job, testLine, async (j) => {
        if (j.status !== "succeeded") return;
        const schemas = Object.entries(j.result.schemas).map(([sch, n]) => `${sch} (${n})`).join(", ");
        testLine.replaceChildren(h("div", { class: "ok-box" }, h("strong", {}, "Connected read-only. "),
          `Can see ${j.result.tables} tables`, schemas ? ` in ${schemas}.` : ". Nothing to watch: check the schemas and the login's grants."));
      });
    } catch (err) {
      if (err.status !== 401) toast(err.message, true);
    } finally { test.disabled = false; }
  } }, "Test connection");
  const runNow = h("input", { type: "checkbox", id: "src-run-now", checked: true });
  const copy = h("button", { class: "btn btn--small", type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(script.textContent); toast("Copied"); } catch { toast("Select the text and copy it", true); }
  } }, "Copy SQL");

  const close = () => { location.hash = "#/databases"; };
  const form = h("form", { class: "drawer__body", onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const added = await api("/sources", { method: "POST", body: {
        name: name.value, kind, connection_ref: connection.value,
        run_at: runAt.value || null, timezone: zone.value || "UTC", ...scope() } });
      if (runNow.checked) await startJob(added.name, "run");
      toast(`${added.name} added${runNow.checked ? "; the first check has started" : ""}`);
      remember(added.name);
      location.hash = `#/s/${enc(added.name)}`;
    } catch (err) {
      if (err.status !== 401) error.textContent = err.message;
    }
  } },
    field("src-name", "Name in Lumida", name),
    h("div", { class: "field" }, h("label", {}, "Kind"), kinds),
    field("src-conn", "Connection (a name from this server's .env)", connection),
    h("div", { class: "note" }, icon("lock", 14), h("span", {}, "Lumida never shows or stores the connection URL here. It stays in .env on this machine; you pick it by name.",
      connections.length ? "" : " No database URLs found in .env yet: add a line like SHOP_DB_URL=postgresql+psycopg://… and restart Lumida.")),
    h("div", { class: "row2" }, field("src-include", "Only these parts (schemas)", include, "comma-separated"),
      field("src-exclude", "Leave out these parts (schemas)", exclude, "e.g. aide_lab")),
    h("div", { class: "row2" }, field("src-run-at", "Check every night at", runAt, "Empty = no schedule"), field("src-zone", "Time zone", zone), zones),
    h("details", { class: "box" }, h("summary", {}, "Create a login that can only read (instructions for your database team)"),
      h("p", { class: "muted small" }, "Fill in the <placeholders>. It grants reading only."), script, copy),
    h("div", { class: "row" }, test), testLine,
    h("label", { class: "check" }, runNow, h("span", {}, "Check it right after adding (the first check learns what's normal and sends no messages)")),
    error,
    h("div", { class: "drawer__foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Cancel"),
      h("button", { class: "btn btn--primary", type: "submit" }, "Add database")));
  drawKinds();
  fillConnections();
  await fillScript();
  const drawer = h("div", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-labelledby": "drawer-title" },
    h("div", { class: "drawer__scrim", onclick: close }),
    h("div", { class: "drawer__panel" },
      h("div", { class: "drawer__head" }, h("div", {}, h("h2", { id: "drawer-title" }, h("span", { class: "dot" }), "Add a database"),
        h("p", { class: "muted small" }, "Lumida connects read-only using a connection from this server's .env.")),
      h("button", { class: "btn btn--ghost", type: "button", "aria-label": "Close", onclick: close }, "✕")),
      form));
  drawer.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  setTimeout(() => name.focus(), 0);
  return drawer;
}

// --- one database --------------------------------------------------------------------------

const TABS = [["", "Overview"], ["problems", "Problems"], ["rules", "Rules"], ["relationships", "Connections"],
  ["personal", "Personal data"], ["questions", "Questions"], ["runs", "History"]];

async function sourcePage(name, tab, query) {
  await loadSources();
  const source = await api(`/sources/${enc(name)}`);
  remember(source.name);
  const section = ["rules", "relationships", "questions", "runs", "personal"].includes(tab) ? tab : "source";
  const status = h("span", { class: "small" });
  const runControls = can("reviewer") ? jobButton(source.name, "run", "Check now", { line: status, iconName: "play" }) : [];
  frame(section, [["Databases", "#/databases"], [source.name, `#/s/${enc(source.name)}`],
    ...(tab ? [[TABS.find(([k]) => k === tab)?.[1] || "Settings"]] : [])], runControls.slice(0, 1));

  const shown = can("admin") ? [...TABS, ["settings", "Settings"]] : TABS;
  const counts = { problems: sum(source.open_findings) };
  const tabs = h("nav", { class: "tabs", "aria-label": "Sections" },
    shown.map(([key, label]) => h("a", { href: `#/s/${enc(name)}${key ? `/${key}` : ""}`, class: key === tab ? "on" : "",
      "aria-current": key === tab ? "page" : null }, label, counts[key] ? h("span", { class: "tabs__n" }, counts[key]) : null)));
  const pages = {
    "": () => sourceOverview(source),
    problems: () => problemsView([source], query, `#/s/${enc(source.name)}/problems`),
    rules: () => rulesTab(source),
    relationships: () => relationshipsTab(source, query),
    personal: () => personalTab(source),
    questions: () => questionsTab(source),
    runs: () => runsTab(source),
    settings: () => (can("admin") ? settingsTab(source) : h("div", { class: "panel muted" }, "Settings need the admin role.")),
  };
  const body = await (pages[tab] || pages[""])();
  const [latest] = await api(`/sources/${enc(source.name)}/jobs`, { params: { limit: 1 } });
  if (latest && ACTIVE.has(latest.status)) watchJob(latest, status, () => route());
  const run = source.last_run;
  const propose = about.ai_enabled && can("reviewer") ? jobButton(source.name, "propose_rules", "Suggest rules (AI)")[0] : null;
  const head = h("section", { class: "dbhead" },
    h("div", { class: "dbhead__main" },
      h("h1", {}, source.name),
      h("div", { class: "row" }, h("span", { class: "chip" }, icon("database", 12), KIND_NAMES[source.kind] || source.kind),
        source.connection_ref ? h("span", { class: "chip mono" }, source.connection_ref) : null,
        source.disabled ? badge("paused", "badge--soft") : null,
        !source.baseline_done ? badge("still learning", "badge--soft") : null),
      h("ul", { class: "facts" },
        h("li", {}, run ? `Last checked ${when(run.started_at)}${run.status === "succeeded" ? "" : `, ${STATE_WORDS[run.status] || run.status}`}` : "Not checked yet"),
        run?.finished_at ? h("li", {}, `Took ${duration(run.started_at, run.finished_at)}`) : null,
        h("li", {}, `${plural(source.tables, "table")} watched`),
        h("li", {}, source.run_at ? `Checked daily at ${source.run_at} (${source.timezone})` : "No nightly schedule"))),
    h("div", { class: "dbhead__score" }, ring(source.health_score, { size: 76 }),
      h("div", {}, h("div", { class: "kicker" }, "Health"),
        h("div", { class: "muted small" }, source.health_score === null ? "after the first check"
          : source.health_score >= 85 ? "healthy" : source.health_score >= 60 ? "needs attention" : "unhealthy"))),
    h("div", { class: "dbhead__actions" }, h("div", { class: "row" }, ...runControls.slice(0, 1), propose,
      h("a", { class: "btn", href: `${API}/sources/${enc(source.name)}/audit`, download: "",
        title: "A report of this database's health to share: open it in a browser, or print it to PDF" },
      icon("download", 14), "Health report")), status));
  show(head, tabs, body);
}

function duration(start, end) {
  const secs = Math.max(0, Math.round((new Date(end) - new Date(start)) / 1000));
  return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`;
}

async function sourceOverview(source) {
  const n = enc(source.name);
  const [history, health, newTables] = await Promise.all([
    api(`/sources/${n}/history`, { params: { tables: 30 } }),
    maybe(api(`/sources/${n}/health`)),
    api(`/sources/${n}/new-tables`),
  ]);
  const points = history.health.map((p) => ({ at: new Date(p.at), y: p.score }));
  const scores = points.map((p) => p.y);
  const healthPanel = panel("Health score", `Each check, last ${history.days} days`,
    scores.length ? h("div", { class: "statline" },
      h("b", {}, scores.at(-1).toFixed(1), h("small", {}, " / 100")),
      h("span", { class: "mono muted small" }, `low ${Math.min(...scores).toFixed(1)} · high ${Math.max(...scores).toFixed(1)}`)) : null,
    lineChart([{ name: source.name, color: "#f5d0a9", points }], { area: true, yMin: scoreFloor(scores), label: "health score over time" }));
  const runs = history.health.map((p) => ({ label: new Date(p.at).toLocaleDateString(), short: new Date(p.at).getDate(), parts: p.open_findings }));
  const last = history.health.at(-1)?.open_findings || {};
  const problemsPanel = panel("Open problems at each check", `${plural(runs.length, "check")}`,
    h("div", { class: "legend" }, SEVERITIES.filter((sev) => last[sev]).map((sev) => h("span", {}, h("i", { style: `background:${SEV_COLOR[sev]}` }), `${last[sev]} ${sev}`))),
    stackedBars(runs.slice(-30), [...SEVERITIES].reverse(), SEV_COLOR, { label: "open problems per check" }));

  const tiles = history.tables.slice(0, 9).map((t) => {
    const values = t.points.map((p) => p.rows);
    const spark = sparkline(values);
    const prev = values.at(-2);
    const change = prev === undefined ? null : values.at(-1) - prev;
    return h("div", { class: `tile${spark.out ? " tile--out" : ""}` },
      h("div", { class: "tile__top" }, h("code", {}, t.table),
        spark.out ? badge("unusual change", "badge--hot")
          : change ? h("span", { class: "mono muted small" }, `${change > 0 ? "+" : ""}${compact(change)}`) : null),
      h("div", { class: "tile__value mono" }, t.rows === null ? "—" : t.rows.toLocaleString()),
      spark.svg,
      h("div", { class: "tile__foot mono" }, spark.change === null ? "learning (needs 4 checks)"
        : `usually ${spark.change >= 0 ? "+" : ""}${compact(spark.change)} per check`,
      h("span", {}, plural(values.length, "check"))));
  });
  const fresh = history.tables.filter((t) => t.last_modified_at)
    .sort((a, b) => new Date(a.last_modified_at) - new Date(b.last_modified_at)).slice(0, 8);
  const oldest = fresh.length ? Math.max(...fresh.map((t) => Date.now() - new Date(t.last_modified_at))) : 1;
  const freshPanel = panel("Last updated", "When each table's data last changed (oldest first)",
    fresh.length ? h("div", { class: "fresh" }, fresh.map((t) => {
      const age = Date.now() - new Date(t.last_modified_at);
      const tone = age > 2 * 86400000 ? "#f87171" : age > 86400000 ? "#fb923c" : "#f5d0a9";
      return h("div", { class: "fresh__row" }, h("div", { class: "row between" }, h("code", {}, t.table),
        h("span", { class: "mono small", style: `color:${tone}` }, ago(t.last_modified_at))),
      h("span", { class: "meter meter--thin" }, h("span", { style: `width:${Math.max(4, (age / oldest) * 100)}%;background:${tone}` })));
    })) : h("div", { class: "empty" }, "This database doesn't report when tables change. Answer the questions about deadlines and Lumida will warn you when data is late."));
  const schemas = health ? Object.entries(health.schemas) : [];
  const schemaPanel = panel("Health by part of the database", health ? `From the check on ${when(health.computed_at)}` : "After the first check",
    schemas.length ? h("div", { class: "schemas" }, schemas.map(([name, sc]) => h("a", { class: "schema", href: `#/s/${enc(source.name)}/problems?q=${enc(`${name}.`)}` },
      h("div", { class: "row between" }, h("strong", {}, name), h("span", { class: "mono", style: `color:${scoreColor(sc.score)}` }, `${Math.round(sc.score)}`)),
      meter(sc.score),
      h("div", { class: "row between muted small" }, h("span", {}, `${plural(sum(sc.open_findings), "open problem")}`),
        sc.worst_table !== null && sc.worst_table !== undefined ? h("span", {}, `worst table ${Math.round(sc.worst_table)}`) : null))))
      : h("div", { class: "empty" }, "No score yet."));
  return h("div", { class: "stack-lg" }, askBox(source), newTablesPanel(source, newTables),
    h("div", { class: "grid2" }, healthPanel, problemsPanel),
    h("section", {}, h("div", { class: "section-head" }, h("div", {}, h("div", { class: "kicker" }, "How much data"),
      h("h2", {}, "The biggest tables")), h("p", { class: "muted small" }, "How many records each table has. The shaded area is what Lumida expected. Orange means the latest change was unusual.")),
    tiles.length ? h("div", { class: "tiles" }, tiles) : h("div", { class: "panel empty" }, "No measurements yet: they come with the first check.")),
    h("div", { class: "grid2" }, freshPanel, schemaPanel));
}

// --- problems (all databases, or one) --------------------------------------------------------

const STATUS_TABS = [["active", "Needs attention"], ["open", "Open"], ["confirmed", "Confirmed"], ["rejected", "Rejected"], ["resolved", "Resolved"]];
const PAGE = 25;

async function problemsPage(query) {
  await loadSources();
  frame("problems", [["Problems", "#/problems"], [query.get("db") || "All databases"]]);
  const only = query.get("db") ? sources.filter((x) => x.name === query.get("db")) : sources;
  const body = await problemsView(only, query, "#/problems");
  const open = sum(Object.fromEntries(only.map((x) => [x.name, sum(x.open_findings)])));
  show(heading("Problems", { kicker: `${plural(open, "open problem")} in ${plural(only.length, "database")}`,
    lead: "Everything Lumida found, most serious first. Tell it what's a real problem and what isn't, and it remembers." }), body);
}

async function problemsView(list, query, base) {
  const status = query.get("status") || "active";
  const severity = query.get("severity") || "";
  const category = query.get("category") || "";
  const db = query.get("db") || "";
  const q = (query.get("q") || "").trim().toLowerCase();
  const page = Number(query.get("page") || 0);
  const go = (change) => {
    const next = new URLSearchParams({ status, severity, category, db, q, page: 0, ...change });
    for (const [k, v] of [...next]) if (v === "" || (k === "page" && v === "0")) next.delete(k);
    location.hash = `${base}?${next}`;
  };
  const [items, histories] = await Promise.all([
    allFindings(list, status),
    Promise.all(list.map((x) => api(`/sources/${enc(x.name)}/history`, { params: { tables: 0 } }))),
  ]);
  const matching = items.filter((f) => (!severity || f.severity === severity) && (!category || f.category === category)
    && (!q || [f.title, f.table, f.column, f.check_name, f.source].filter(Boolean).join(" ").toLowerCase().includes(q)));
  const bySev = Object.fromEntries(SEVERITIES.map((sev) => [sev, items.filter((f) => f.severity === sev).length]));
  const newest = items.filter((f) => Date.now() - new Date(f.first_detected_at) < 86400000).length;

  const sevTiles = h("div", { class: "sevtiles" }, ["critical", "high", "medium", "low"].map((sev) =>
    h("button", { type: "button", class: `sevtile${severity === sev ? " on" : ""}`, onclick: () => go({ severity: severity === sev ? "" : sev }) },
      h("span", { class: "row between" }, h("span", { class: "kicker", style: `color:${SEV_COLOR[sev]}` }, sev), h("i", { style: `background:${SEV_COLOR[sev]}` })),
      h("b", {}, String(bySev[sev]).padStart(2, "0")))));
  const summary = h("div", { class: "grid-summary" },
    h("section", { class: "panel" }, h("div", { class: "kicker" }, "How serious"),
      h("div", { class: "bignum" }, items.length, h("span", {}, ` ${STATUS_TABS.find(([k]) => k === status)?.[1].toLowerCase() || status}`),
        newest ? badge(`${newest} new in 24 h`, "badge--hot") : null), sevTiles),
    list.length > 1 ? h("section", { class: "panel" }, h("div", { class: "kicker" }, "By database"),
      h("ul", { class: "dblist" }, list.map((x) => h("li", {}, h("a", { href: `${base}?db=${enc(x.name)}` }, h("i", { style: `background:${x.health_score === null ? "#71717a" : scoreColor(x.health_score)}` }), x.name,
        h("span", { class: "muted mono small" }, ` ${KIND_NAMES[x.kind] || x.kind}`)), h("span", { class: "mono small" }, plural(sum(x.open_findings), "problem")))))) : null);

  const over = problemsOverTime(histories);
  const chart = panel("Open problems over time", "All databases together, at each night's check",
    h("div", { class: "legend" }, ["critical", "high", "medium", "low"].map((sev) => h("span", {}, h("i", { style: `background:${SEV_COLOR[sev]}` }), sev))),
    stackedArea(over, ["low", "medium", "high", "critical"], SEV_COLOR, { label: "open problems over time" }));

  const tabs = h("div", { class: "seg" }, STATUS_TABS.map(([k, label]) =>
    h("button", { type: "button", class: k === status ? "on" : "", onclick: () => go({ status: k }) }, label)));
  const search = h("input", { type: "search", value: query.get("q") || "", placeholder: "Filter by table, column or words (e.g. orders.customer_id)", "aria-label": "Filter problems",
    onkeydown: (e) => { if (e.key === "Enter") go({ q: e.target.value }); } });
  const filters = h("div", { class: "filters" }, tabs,
    h("div", { class: "row" },
      list.length > 1 || db ? select("database", [["", "All databases"], ...sources.map((x) => [x.name, x.name])], db, (e) => go({ db: e.target.value })) : null,
      select("severity", [["", "How serious: all"], ...SEVERITIES.map((sev) => [sev, sentence(sev)])], severity, (e) => go({ severity: e.target.value })),
      select("category", [["", "All kinds"], ...Object.entries(CATEGORY)], category, (e) => go({ category: e.target.value }))),
    h("div", { class: "searchbox" }, icon("search", 14), search));

  const chosen = new Set();
  const shown = matching.slice(page * PAGE, page * PAGE + PAGE);
  const bulk = h("div", { class: "bulk", hidden: true });
  const drawBulk = () => {
    bulk.hidden = !chosen.size;
    const picked = shown.filter((f) => chosen.has(f.id));
    const run = (action, button) => act(button, async () => {
      for (const f of picked) await api(`/findings/${f.id}/review`, { method: "POST", body: { action } });
    }, `${action === "confirm" ? "Confirmed" : "Rejected"} ${plural(picked.length, "problem")}`);
    const confirmB = h("button", { class: "btn btn--small", type: "button", disabled: !picked.every((f) => f.status === "open"),
      onclick: () => run("confirm", confirmB) }, `Confirm (${picked.length})`);
    const rejectB = h("button", { class: "btn btn--small", type: "button", disabled: !picked.every((f) => ["open", "confirmed"].includes(f.status)),
      onclick: () => run("reject", rejectB) }, `Reject (${picked.length})`);
    bulk.replaceChildren(h("span", {}, `${plural(picked.length, "problem")} selected`), h("div", { class: "row" }, confirmB, rejectB));
  };
  const reviewer = can("reviewer");
  const rows = shown.map((f) => [
    reviewer ? h("input", { type: "checkbox", "aria-label": `select ${f.title}`, onchange: (e) => {
      if (e.target.checked) chosen.add(f.id); else chosen.delete(f.id);
      drawBulk();
    } }) : "",
    sevBadge(f.severity),
    h("a", { href: `#/f/${f.id}`, class: `ptitle${f.status === "rejected" ? " ptitle--off" : ""}` }, f.title),
    h("span", { class: "small muted" }, CATEGORY[f.category] || f.category),
    h("span", { class: "mono small" }, h("span", { class: "accent" }, f.source), f.table ? ` · ${f.column ? `${f.table}.${f.column}` : f.table}` : ""),
    h("span", { class: "mono small muted", title: when(f.first_detected_at) }, date(f.first_detected_at)),
    h("span", { class: "mono small" }, ago(f.last_detected_at)),
    stBadge(f.status),
  ]);
  const pages = Math.max(1, Math.ceil(matching.length / PAGE));
  const pager = h("div", { class: "pager" },
    h("span", { class: "muted small mono" }, matching.length ? `${page * PAGE + 1}–${Math.min(matching.length, (page + 1) * PAGE)} of ${matching.length}` : ""),
    h("div", { class: "row" },
      h("button", { class: "btn btn--small", type: "button", disabled: page === 0, onclick: () => go({ page: page - 1 }) }, "Previous"),
      h("span", { class: "mono small" }, `${page + 1} / ${pages}`),
      h("button", { class: "btn btn--small", type: "button", disabled: page + 1 >= pages, onclick: () => go({ page: page + 1 }) }, "Next")));
  return h("div", { class: "stack-lg" }, summary, chart,
    h("section", { class: "panel panel--flush" }, filters, bulk,
      table([reviewer ? "" : null, "How serious", "Problem", "Kind", "Where", "First seen", "Last seen", "Status"].filter((c) => c !== null),
        rows.map((r) => (reviewer ? r : r.slice(1))), "No problems match."), pager));
}

// --- one problem ---------------------------------------------------------------------------

const REVIEWED = { confirm: "Confirmed", reject: "Rejected", resolve: "Marked resolved", reopen: "Reopened" };
const FINDING_ACTIONS = {
  open: [["confirm", "Yes, it's a real problem"], ["reject", "No, this is normal"], ["resolve", "It's fixed"]],
  confirmed: [["resolve", "It's fixed"], ["reject", "No, this is normal"]],
  rejected: [["reopen", "Reopen"]],
  resolved: [["reopen", "Reopen"]],
};

// Everyday names for the numbers people see most often; others show their own name.
const EVIDENCE_WORDS = { null_rows: "Rows left empty", baseline_null_rate: "Usually empty", current_null_rate: "Empty now",
  robust_z: "How unusual", threshold_z: "Reported from", min_increase: "Smallest jump reported", history_scans: "Checks compared",
  rows_added: "New rows", usual_rows_added: "Usual new rows", current_min: "Smallest now", current_max: "Largest now",
  historical_min: "Smallest before", historical_max: "Largest before" };

// A number from the evidence, as a person would write it: shares and confidences as percentages.
function evidenceNumber(key, value) {
  if (Number.isInteger(value)) return value.toLocaleString();
  if (/confidence|ratio|share|fraction|rate/.test(key) && value >= 0 && value <= 1) return `${Number((value * 100).toPrecision(3))}%`;
  return Number(value.toPrecision(4)).toLocaleString();
}

// Split evidence into numbers to show big, SQL to show as code, ID lists, and the rest.
function evidenceParts(evidence) {
  const numbers = [];
  const sql = [];
  const ids = [];
  const rest = {};
  for (const [key, value] of Object.entries(evidence || {})) {
    const words = key.replaceAll("_", " ");
    if (typeof value === "number") numbers.push([words, value]);
    else if (typeof value === "string" && /^\s*(select|with)\b/i.test(value)) sql.push([words, value]);
    else if (Array.isArray(value) && value.length && value.every((v) => typeof v === "string" || typeof v === "number")) ids.push([words, value]);
    else rest[key] = value;
  }
  return { numbers, sql, ids, rest };
}

async function findingPage(id) {
  await loadSources();
  const f = await api(`/findings/${enc(id)}`);
  remember(f.source);
  frame("problems", [["Problems", "#/problems"], [f.source, `#/s/${enc(f.source)}`], [f.table || "Problem"]].filter(Boolean));
  const note = h("input", { id: "note", placeholder: "Why? (kept in the history and the audit log)", maxlength: 2000, "aria-label": "Review note" });
  const actions = (FINDING_ACTIONS[f.status] || []).map(([action, label], i) => {
    const button = h("button", { type: "button", class: `btn${i === 0 ? " btn--primary" : ""}`, onclick: () => act(button,
      () => api(`/findings/${f.id}/review`, { method: "POST", body: { action, note: note.value || null } }), REVIEWED[action]) }, label);
    return button;
  });
  const review = can("reviewer")
    ? h("section", { class: "panel review" },
      h("div", { class: "review__top" }, h("div", {}, h("h2", {}, "Is this a real problem?"),
        h("p", { class: "muted small" }, f.reviewed_by ? `Last reviewed by ${f.reviewed_by} · ${when(f.reviewed_at)}` : "Lumida learns from your answer. If this is normal here, it won't be reported again.")),
      h("div", { class: "row" }, actions)), h("div", { class: "searchbox" }, note))
    : h("section", { class: "panel muted small" }, "Reviewing needs the reviewer role.");

  // The same words for every problem of this kind (lumida/plain.py), so nobody needs the details.
  const plain = f.plain ? h("section", { class: "panel plain" }, h("h2", {}, "What this means"), h("p", {}, f.plain.means),
    h("p", {}, h("strong", {}, "What to do: "), f.plain.do)) : null;

  const ev = evidenceParts(f.evidence);
  const evidence = panel("The details", "The exact numbers behind this, for the person who fixes it",
    h("p", {}, f.description),
    ev.numbers.length ? h("div", { class: "numbers" }, ev.numbers.map(([k, v]) => h("div", { class: "number" },
      h("span", { class: "kicker" }, EVIDENCE_WORDS[k.replaceAll(" ", "_")] || sentence(k)), h("b", { class: "mono" }, evidenceNumber(k, v))))) : null,
    ev.sql.map(([k, v]) => h("div", { class: "stack" }, h("div", { class: "row between" }, h("span", { class: "kicker" }, k),
      h("button", { class: "btn btn--small", type: "button", onclick: async () => {
        try { await navigator.clipboard.writeText(v); toast("Copied"); } catch { toast("Select the text and copy it", true); }
      } }, "Copy SQL")), h("pre", { class: "code" }, v))),
    ev.ids.map(([k, v]) => h("div", { class: "stack" }, h("span", { class: "kicker" }, `${k} (${v.length}${v.length >= 20 ? "+" : ""})`),
      h("div", { class: "ids" }, v.slice(0, 40).map((x) => h("code", {}, String(x)))))),
    Object.keys(ev.rest).length ? h("details", { class: "box" }, h("summary", {}, "All details"),
      h("dl", { class: "details-list" }, Object.entries(ev.rest).map(([k, v]) => h("div", {}, h("dt", {}, sentence(k.replaceAll("_", " "))),
        h("dd", {}, v !== null && typeof v === "object" ? h("pre", { class: "code" }, JSON.stringify(v, null, 2)) : String(v).replaceAll("_", " ")))))) : null);

  const e = f.explanation;
  const explanation = e ? h("section", { class: "panel ai" },
    h("div", { class: "panel__head" }, h("h2", {}, "AI explanation"),
      badge(e.confidence !== undefined && e.confidence !== null ? `confidence ${Number(e.confidence).toFixed(2)}` : "AI", "badge--soft")),
    h("p", { class: "muted small" }, "Written by AI from the evidence above. Review before trusting it."),
    h("div", { class: "ai__box" }, h("p", {}, e.summary), e.impact ? h("p", {}, h("strong", {}, "What it affects: "), e.impact) : null),
    (e.likely_causes || []).length ? h("div", {}, h("div", { class: "kicker" }, "Possible causes"), h("ul", {}, e.likely_causes.map((c) => h("li", {}, c)))) : null,
    (e.next_steps || []).length ? h("div", {}, h("div", { class: "kicker" }, "What to check"),
      h("ol", { class: "steps" }, e.next_steps.map((c) => h("li", {}, c)))) : null,
    h("p", { class: "muted small mono" }, `${e.provider || "AI"}${e.model ? ` / ${e.model}` : ""}`,
      e.explained_title && e.explained_title !== f.title ? " · written for an earlier version of this problem" : "")) : null;
  const explainButton = about.ai_enabled && can("reviewer") && ["open", "confirmed"].includes(f.status)
    ? h("section", { class: "panel row" }, ...jobButton(f.source, "explain", e ? "Explain again with AI" : "Explain with AI", { extra: { finding_id: f.id } }))
    : null;

  let impact = null;
  if (f.table) {
    const rels = (await api(`/sources/${enc(f.source)}/relationships`)).filter((r) => r.status !== "rejected"
      && (r.from_table === f.table || r.to_table === f.table));
    const map = linkMap(f.table, rels.map((r) => ({ from: r.from_table, to: r.to_table, kind: r.kind })));
    impact = panel("What it touches", rels.length ? `${plural(rels.length, "connected table")} that may be affected too` : null,
      map || h("div", { class: "empty" }, "No known connections to other tables."),
      map ? h("div", { class: "legend" }, h("span", {}, h("i", { class: "line" }), "set up in the database"), h("span", {}, h("i", { class: "line line--dash" }), "found by Lumida")) : null);
  }

  const history = panel("History", plural(f.history.length, "event"),
    h("ol", { class: "timeline" }, f.history.map((ev2) => h("li", {},
      h("div", { class: "row between" }, h("strong", {}, ev2.from_status ? `${sentence(ev2.from_status)} to ${ev2.to_status}` : `Found, ${ev2.to_status}`),
        h("span", { class: "mono small muted" }, when(ev2.at))),
      h("div", { class: "small muted" }, ev2.by, ev2.note ? `: “${ev2.note}”` : "")))));

  show(
    h("div", { class: "fhead" },
      h("div", { class: "row" }, sevBadge(f.severity), badge(CATEGORY[f.category] || f.category, "badge--soft"), stBadge(f.status),
        h("span", { class: "mono small muted" }, `First seen ${when(f.first_detected_at)}, last seen ${ago(f.last_detected_at)}`)),
      h("h1", {}, f.title),
      h("div", { class: "row" }, h("a", { class: "chip", href: `#/s/${enc(f.source)}` }, icon("database", 12), f.source),
        f.table ? h("span", { class: "chip mono" }, f.column ? `${f.table}.${f.column}` : f.table) : null,
        h("span", { class: "chip mono" }, f.check_name),
        f.incident ? h("a", { class: "chip", href: `#/i/${f.incident}` }, icon("incidents", 12), `Incident ${f.incident}`) : null)),
    review,
    plain,
    h("div", { class: "grid-detail" },
      h("div", { class: "stack-lg" }, evidence, changesPanel(f.changes_before, "Changes Lumida saw before this problem was first found"), impact),
      h("div", { class: "stack-lg" }, explanation, explainButton, history)));
}

// --- what changed, incidents --------------------------------------------------------------

const CHANGE_KIND = { schema: "Database change", rows: "Amount of data", scan: "Check", deploy: "New app version", etl: "Data import", migration: "Move to a new database",
  config: "Settings change", other: "Change" };

function changesPanel(found, sub) {
  if (!found) return null;
  const list = found.changes || [];
  return panel("What changed just before", sub,
    list.length ? h("ol", { class: "timeline" }, list.map((c) => h("li", {},
      h("div", { class: "row between" }, h("strong", {}, c.title), h("span", { class: "mono small muted" }, when(c.at))),
      h("div", { class: "small muted" }, CHANGE_KIND[c.kind] || c.kind,
        c.scope !== "database" ? ` · ${c.scope}` : "", c.details?.recorded_by ? ` · recorded by ${c.details.recorded_by}` : ""))))
      : h("div", { class: "empty" }, `Nothing that Lumida knows of changed since ${date(found.since)}.`),
    found.more ? h("p", { class: "muted small" }, `… and ${plural(found.more, "earlier change")}.`) : null);
}

const INCIDENT_TABS = [["open", "Open"], ["resolved", "Resolved"], ["all", "All"]];

async function incidentsPage(query) {
  await loadSources();
  const status = query.get("status") || "open";
  frame("incidents", [["Incidents"]]);
  const list = await api("/incidents", { params: { status } });
  const tabs = h("div", { class: "seg" }, INCIDENT_TABS.map(([k, label]) =>
    h("button", { type: "button", class: k === status ? "on" : "", onclick: () => { location.hash = `#/incidents?status=${k}`; } }, label)));
  const rows = list.map((i) => [
    h("span", { class: "mono" }, `#${i.number}`),
    sevBadge(i.severity),
    h("a", { href: `#/i/${i.number}` }, i.title),
    h("a", { class: "chip", href: `#/s/${enc(i.source)}` }, i.source),
    h("span", { class: "mono small" }, i.status === "open" ? `${i.active_problems} of ${i.problems}` : `${i.problems}`),
    i.owner ? h("span", { class: "small" }, i.owner) : h("span", { class: "muted small" }, "nobody"),
    i.ticket_url ? h("a", { href: i.ticket_url, target: "_blank", rel: "noopener noreferrer", class: "mono small" }, i.ticket_key) : "",
    h("span", { class: "muted small" }, ago(i.updated_at)),
  ]);
  show(heading("Incidents", { kicker: plural(list.length, `${status === "all" ? "" : `${status} `}incident`),
    lead: "Related problems, grouped together because they probably have the same cause. Put one person in charge and fix it once." }),
  h("div", { class: "filters" }, tabs),
  panel(null, null, table(["#", "Severity", "Incident", "Database", "Problems", "Owner", "Ticket", "Updated"], rows,
    status === "open" ? "No open incidents. Problems rated medium or worse are grouped here after each check." : "None.")));
}

const INCIDENT_WORDS = { opened: "Opened", grouped: "Problems added", assigned: "Assigned", unassigned: "Owner removed",
  renamed: "Renamed", resolved: "Resolved", reopened: "Reopened", ticket: "Ticket opened" };

async function incidentPage(number) {
  await loadSources();
  const i = await api(`/incidents/${enc(number)}`);
  remember(i.source);
  frame("incidents", [["Incidents", "#/incidents"], [i.source, `#/s/${enc(i.source)}`], [`#${i.number}`]]);
  const call = (button, body, done) => act(button, () => api(`/incidents/${i.number}`, { method: "POST", body }), done);
  let controls;
  if (can("reviewer")) {
    const owner = h("input", { id: "owner", type: "email", placeholder: "Owner's email", value: i.owner || "", "aria-label": "Owner's email", maxlength: 320 });
    const note = h("input", { id: "inote", placeholder: "Note (kept in the history)", maxlength: 2000, "aria-label": "Note" });
    const assignBtn = h("button", { type: "button", class: "btn", onclick: () => call(assignBtn, { action: "assign", owner: owner.value }, "Owner set") }, "Assign");
    const meBtn = h("button", { type: "button", class: "btn btn--small", onclick: () => call(meBtn, { action: "assign", owner: me.email }, "It's yours") }, "Assign to me");
    const resolveBtn = i.status === "open"
      ? h("button", { type: "button", class: "btn btn--primary", onclick: () => call(resolveBtn, { action: "resolve", note: note.value || null }, "Resolved, with its problems") }, "Resolve incident")
      : h("button", { type: "button", class: "btn", onclick: () => call(resolveBtn, { action: "reopen", note: note.value || null }, "Reopened") }, "Reopen");
    const ticketBtn = about.tickets && !i.ticket_url
      ? h("button", { type: "button", class: "btn", onclick: () => act(ticketBtn, () => api(`/incidents/${i.number}/ticket`, { method: "POST" }), "Ticket opened") },
        about.tickets === "github" ? "Open a GitHub issue" : "Open a Jira issue")
      : null;
    controls = h("section", { class: "panel review" },
      h("div", { class: "review__top" }, h("div", {}, h("h2", {}, "Who fixes it"),
        h("p", { class: "muted small" }, "Resolving the incident resolves its open problems too. If one comes back, Lumida opens a new incident.")),
      h("div", { class: "row" }, resolveBtn, ticketBtn)),
      h("div", { class: "row" }, h("div", { class: "searchbox" }, owner), assignBtn, meBtn),
      h("div", { class: "searchbox" }, note));
  } else {
    controls = h("section", { class: "panel muted small" }, "Assigning and resolving need the reviewer role.");
  }
  const problems = panel("Problems", `${i.active_problems} of ${plural(i.problems, "problem")} ${i.active_problems === 1 ? "still needs" : "still need"} attention`,
    h("div", { class: "feed" }, i.findings.map((f) => problemRow(f))));
  const history = panel("History", plural(i.history.length, "event"),
    h("ol", { class: "timeline" }, i.history.map((ev) => h("li", {},
      h("div", { class: "row between" }, h("strong", {}, INCIDENT_WORDS[ev.action] || sentence(ev.action)), h("span", { class: "mono small muted" }, when(ev.at))),
      h("div", { class: "small muted" }, ev.by, ev.note ? `: “${ev.note}”` : "")))));
  show(
    h("div", { class: "fhead" },
      h("div", { class: "row" }, sevBadge(i.severity), stBadge(i.status),
        h("span", { class: "mono small muted" }, `Opened ${when(i.created_at)}, updated ${ago(i.updated_at)}`)),
      h("h1", {}, i.title),
      h("div", { class: "row" }, h("span", { class: "chip mono" }, `Incident #${i.number}`),
        h("a", { class: "chip", href: `#/s/${enc(i.source)}` }, icon("database", 12), i.source),
        h("span", { class: "chip" }, icon("account", 12), i.owner || "No owner yet"),
        i.ticket_url ? h("a", { class: "chip", href: i.ticket_url, target: "_blank", rel: "noopener noreferrer" }, i.ticket_key) : null,
        ...i.tables.slice(0, 6).map((t) => h("span", { class: "chip mono" }, t)))),
    controls,
    h("div", { class: "grid-detail" },
      h("div", { class: "stack-lg" }, problems, changesPanel(i.changes_before, "Across its tables and the tables linked to them")),
      h("div", { class: "stack-lg" }, history)));
}

// --- rules, relationships, questions, runs ---------------------------------------------------

const RULE_ACTIONS = {
  proposed: [["approve", "Approve"], ["reject", "Reject"]],
  active: [["disable", "Disable"]],
  disabled: [["enable", "Enable"]],
  rejected: [["reconsider", "Reconsider"]],
};
const SUGGESTED_BY = { system: "Lumida", user: "a person", ai: "AI" };
const RULE_ORDER = { proposed: 0, active: 1, disabled: 2, rejected: 3 };

async function rulesTab(source) {
  const rules = (await api(`/sources/${enc(source.name)}/rules`)).sort((a, b) => RULE_ORDER[a.status] - RULE_ORDER[b.status]);
  const byStatus = Object.fromEntries(Object.keys(RULE_ORDER).map((k) => [k, rules.filter((r) => r.status === k).length]));
  const rows = rules.map((r) => [
    stBadge(r.status),
    h("details", { class: "rule" }, h("summary", {}, r.name),
      r.rationale ? h("p", { class: "muted small" }, r.rationale) : null,
      h("pre", { class: "code" }, JSON.stringify(r.spec, null, 2))),
    h("span", { class: "small" }, SUGGESTED_BY[r.origin] || r.origin, r.confidence === null ? "" : h("span", { class: "mono muted" }, ` · ${r.confidence.toFixed(2)}`)),
    can("reviewer") ? h("div", { class: "row" }, (RULE_ACTIONS[r.status] || []).map(([action, label]) => {
      const button = h("button", { type: "button", class: `btn btn--small${action === "approve" ? " btn--primary" : ""}`,
        onclick: () => act(button, () => api(`/rules/${r.id}/review`, { method: "POST", body: { action } }), `${label}: done`) }, label);
      return button;
    })) : "",
  ]);
  const propose = about.ai_enabled && can("reviewer")
    ? h("div", { class: "row" }, ...jobButton(source.name, "propose_rules", "Suggest rules with AI"),
      h("span", { class: "muted small" }, "AI looks at table names and totals, never at your records, and suggests rules. You decide which ones to use."))
    : null;
  return h("div", { class: "stack-lg" },
    h("div", { class: "statrow" }, [["proposed", "waiting for review"], ["active", "checked every night"], ["disabled", "paused"], ["rejected", "rejected"]].map(([k, text]) =>
      h("div", { class: "stat" }, h("b", {}, byStatus[k]), h("span", {}, text)))),
    panel("Rules", "Things that should always be true. Lumida checks the approved ones every night",
      propose,
      h("div", { class: "row" },
        h("a", { class: "btn btn--small", href: `${API}/sources/${enc(source.name)}/rules/export`, download: `lumida-rules-${source.name}.yaml` }, "Download (YAML)"),
        h("span", { class: "muted small" }, "For developers: keep the rules with your code, and ", h("code", {}, "lumida check"), " tests them.")),
      table(["Status", "Rule", "Suggested by", ""], rows, "No rules yet. Answer a few questions, and Lumida suggests some for new tables by itself.")));
}

async function relationshipsTab(source, query) {
  const all = query.get("all") === "1";
  const view = query.get("view") === "list" ? "list" : "map";
  const base = `#/s/${enc(source.name)}/relationships`;
  const go = (params) => { location.hash = `${base}?${new URLSearchParams(params)}`; };
  const seg = h("div", { class: "seg" }, [["map", "Map"], ["list", "List"]].map(([k, label]) =>
    h("button", { type: "button", class: k === view ? "on" : "", onclick: () => go({ view: k, ...(all ? { all: 1 } : {}) }) }, label)));
  if (view === "map") return h("div", {}, h("div", { class: "filters" }, seg), await mapPanel(source, all));
  const rels = await api(`/sources/${enc(source.name)}/relationships`, { params: { include_rejected: all } });
  const proposed = rels.filter((r) => r.status === "proposed").length;
  const rows = rels.map((r) => [
    h("div", { class: "rel" }, h("code", {}, `${r.from_table}(${r.from_columns.join(", ")})`), h("span", { class: "rel__arrow" }, "→"),
      h("code", {}, `${r.to_table}(${r.to_columns.join(", ")})`)),
    r.kind === "declared" ? badge("set up in the database", "badge--soft")
      : h("div", { class: "conf" }, h("span", { class: "meter meter--thin" }, h("span", { style: `width:${(r.confidence || 0) * 100}%;background:#f5d0a9` })),
        h("span", { class: "mono small" }, `${Math.round((r.confidence || 0) * 100)}%`)),
    h("div", { class: "row chips" }, r.signals.map((sig) => h("span", { class: "chip chip--small" }, sig.replaceAll("_", " "))),
      r.ai_review ? h("span", { class: "chip chip--small" }, `AI: ${r.ai_review.verdict}`) : null),
    stBadge(r.status),
    can("reviewer") && r.status === "proposed" ? h("div", { class: "row" }, [["confirm", "Confirm"], ["reject", "Reject"]].map(([action, label]) => {
      const button = h("button", { type: "button", class: `btn btn--small${action === "confirm" ? " btn--primary" : ""}`, onclick: () => act(button,
        () => api(`/relationships/${r.id}/review`, { method: "POST", body: { action } }), `${label}ed`) }, label);
      return button;
    })) : "",
  ]);
  return panel("Connections", `${plural(rels.length, "link")} between tables${proposed ? ` · ${proposed} waiting for review` : ""}. Some are set up in the database, and Lumida found the others by comparing names and values`,
    h("div", { class: "filters" }, seg,
      h("a", { class: "small", href: `${base}?view=list${all ? "" : "&all=1"}` }, all ? "Hide rejected" : "Show rejected")),
    table(["Connection", "How sure", "Found by", "Status", ""], rows, "No connections found yet."));
}

const linkText = (e) => `${e.child}(${e.child_columns.join(", ")}) → ${e.parent}(${e.parent_columns.join(", ")})`;

function reviewButtons(edge) {
  if (!can("reviewer") || edge.status !== "proposed") return null;
  return h("div", { class: "row" }, [["confirm", "Confirm"], ["reject", "Reject"]].map(([action, label]) => {
    const button = h("button", { type: "button", class: `btn btn--small${action === "confirm" ? " btn--primary" : ""}`, onclick: () => act(button,
      () => api(`/relationships/${edge.id}/review`, { method: "POST", body: { action } }), `${label}ed`) }, label);
    return button;
  }));
}

async function mapPanel(source, all) {
  const found = await api(`/sources/${enc(source.name)}/map`, { params: { include_rejected: all } });
  let { nodes, edges } = found;
  let note = null;
  if (nodes.length > MAP_MAX_TABLES) {
    // Too many to read at once: keep the most linked tables, list the rest.
    const degree = new Map(nodes.map((n) => [n.table, 0]));
    for (const e of edges) { degree.set(e.child, (degree.get(e.child) || 0) + 1); degree.set(e.parent, (degree.get(e.parent) || 0) + 1); }
    const keep = new Set([...nodes].sort((a, b) => degree.get(b.table) - degree.get(a.table) || a.table.localeCompare(b.table))
      .slice(0, MAP_MAX_TABLES).map((n) => n.table));
    note = `Showing the ${MAP_MAX_TABLES} most linked of ${nodes.length} tables. Use the List view for the rest.`;
    nodes = nodes.filter((n) => keep.has(n.table));
    edges = edges.filter((e) => keep.has(e.child) && keep.has(e.parent));
  }
  const side = h("aside", { class: "mapside" }, h("p", { class: "muted small" },
    "Click a table to see its health and problems, or a line to see how Lumida found that link. Drag to move, scroll to zoom."));
  const showNode = (n) => {
    const open = sum(n.problems);
    side.replaceChildren(h("div", { class: "kicker" }, "Table"), h("h3", {}, n.table),
      n.in_source ? h("ul", { class: "facts" },
        h("li", {}, `${compact(n.rows)} rows`),
        h("li", {}, n.health === null ? "No health score yet" : `Health ${Math.round(n.health)}`),
        h("li", {}, open ? plural(open, "open problem") : "No open problems"),
        h("li", {}, plural(found.edges.filter((e) => e.child === n.table || e.parent === n.table).length, "link")))
        : h("p", { class: "muted small" }, "A table in another database that this one points to."),
      n.in_source ? h("div", { class: "row" },
        h("a", { class: "btn btn--small btn--primary", href: `#/s/${enc(source.name)}/t/${enc(n.table)}` }, "Fields and history"),
        open ? h("a", { class: "btn btn--small", href: `#/s/${enc(source.name)}/problems?q=${enc(n.table)}` }, "Problems") : null) : null);
  };
  const showEdge = (e) => {
    side.replaceChildren(h("div", { class: "kicker" }, e.kind === "declared" ? "Set up in the database" : "Found by Lumida"),
      h("p", {}, h("code", {}, linkText(e))),
      h("ul", { class: "facts" }, h("li", {}, `Status: ${e.status}`),
        e.confidence === null ? null : h("li", {}, `Lumida is ${Math.round(e.confidence * 100)}% sure`)),
      reviewButtons(e));
  };
  const svg = graphMap(nodes, edges, (kind, item) => (kind === "node" ? showNode(item) : showEdge(item)));
  if (!svg) return panel("Map", "", h("div", { class: "empty" }, "No tables yet: the map comes with the first check."));
  const proposed = found.edges.filter((e) => e.status === "proposed").length;
  return panel("Map", `${plural(found.nodes.filter((n) => n.in_source).length, "table")} and ${plural(found.edges.length, "link")}${proposed ? ` · ${proposed} waiting for review` : ""}. Tables on the right belong to the ones on the left`,
    note ? h("p", { class: "muted small" }, note) : null,
    h("div", { class: "mapwrap" }, svg, side),
    h("div", { class: "legend" }, h("span", {}, h("i", { class: "line" }), "set up in the database"), h("span", {}, h("i", { class: "line line--dash" }), "found by Lumida"),
      h("span", {}, "border colour = health, dot = open problems")));
}

const pct = (v) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(v < 0.01 && v > 0 ? 2 : 1)}%`);

async function tablePage(name, ref, query) {
  await loadSources();
  const n = enc(name);
  const t = await api(`/sources/${n}/tables/${enc(ref)}`);
  frame("source", [["Databases", "#/databases"], [name, `#/s/${n}`], ["Connections", `#/s/${n}/relationships`], [ref]]);
  const picked = query.get("c") || t.columns.find((c) => (c.null_rate || 0) > 0)?.name || t.columns[0]?.name;
  const chartBox = h("div", {});
  const drawColumn = async (column) => {
    chartBox.replaceChildren(h("p", { class: "muted small" }, "Loading…"));
    const hist = await api(`/sources/${n}/tables/${enc(ref)}/columns/${enc(column)}/history`, { params: { days: 365 } });
    const pts = hist.points.map((p) => ({ ...p, at: new Date(p.at) }));
    const distinct = pts.filter((p) => p.distinct_count !== null);
    const dMax = Math.max(1, ...distinct.map((p) => p.distinct_count));
    chartBox.replaceChildren(...[
      h("h3", {}, column),
      h("div", { class: "grid2" },
        h("div", {}, h("div", { class: "kicker" }, "Left empty, % of records"),
          lineChart([{ name: "left empty", color: SERIES[0], points: pts.filter((p) => p.null_rate !== null).map((p) => ({ at: p.at, y: p.null_rate * 100 })) }],
            { height: 180, yMax: Math.min(100, Math.max(5, Math.ceil(Math.max(0, ...pts.map((p) => (p.null_rate || 0) * 100)) * 1.3))),
              label: `null rate of ${column}`, area: true })),
        h("div", {}, h("div", { class: "kicker" }, "How many different values"),
          lineChart([{ name: "distinct", color: SERIES[4], points: distinct.map((p) => ({ at: p.at, y: p.distinct_count })) }],
            { height: 180, yMax: dMax * 1.1, label: `distinct values of ${column}` }))),
      pts.length ? h("p", { class: "muted small" }, `${plural(pts.length, "measurement")} in the last year. Latest: min ${pts.at(-1).min_repr ?? "—"}, max ${pts.at(-1).max_repr ?? "—"}${pts.at(-1).mean === null ? "" : `, mean ${compact(pts.at(-1).mean)}`}.`) : null].filter(Boolean));
  };
  const rows = t.columns.map((c) => {
    const tr = h("tr", { class: `colrow${c.name === picked ? " on" : ""}`, tabindex: 0, onclick: () => {
      tr.parentNode.querySelectorAll("tr").forEach((r) => r.classList.remove("on"));
      tr.classList.add("on");
      history.replaceState(null, "", `#/s/${n}/t/${enc(ref)}?c=${enc(c.name)}`);
      drawColumn(c.name);
    } },
    h("td", {}, h("code", {}, c.name), c.in_primary_key ? [" ", h("span", { class: "chip chip--small" }, "key")] : null),
    h("td", { class: "mono small" }, c.type), h("td", {}, c.nullable ? "yes" : "no"),
    h("td", { class: "mono" }, pct(c.null_rate)), h("td", { class: "mono" }, compact(c.distinct)),
    h("td", { class: "mono small" }, c.min ?? "—"), h("td", { class: "mono small" }, c.max ?? "—"));
    return tr;
  });
  const links = t.links.map((e) => ({ from: e.child, to: e.parent, kind: e.kind }));
  const open = sum(t.problems);
  show(heading(ref, { kicker: `${name} · ${t.kind}`,
    lead: `${compact(t.rows)} rows · ${t.health === null ? "no health score yet" : `health ${Math.round(t.health)}`} · ${open ? plural(open, "open problem") : "no open problems"}`,
    actions: open ? [h("a", { class: "btn", href: `#/s/${n}/problems?q=${enc(ref)}` }, "See problems")] : [] }),
  panel("Fields", "From the last check. Click a field to see its history", h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Field", "Type", "May be empty", "Empty now", "Different values", "Smallest", "Largest"].map((c) => h("th", {}, c)))),
    h("tbody", {}, rows)))),
  t.by_date ? panel("Records per day", ["Read from the dates in ", h("code", {}, t.by_date.column), ", so Lumida knows what's usual before it has watched this table for a week"],
    lineChart([{ name: "records", color: SERIES[0], points: t.by_date.days.map((d) => ({ at: new Date(`${d.day}T12:00:00`), y: d.rows })) }],
      { width: 1080, height: 200, yMax: Math.max(5, ...t.by_date.days.map((d) => d.rows)) * 1.15, label: `records per day in ${ref}`, area: true })) : null,
  panel("History", "", chartBox),
  links.length ? panel("Links", plural(links.length, "link"), linkMap(ref, links)) : null);
  if (picked) drawColumn(picked);
}

async function personalTab(source) {
  const n = enc(source.name);
  const d = await api(`/sources/${n}/personal-data`);
  const download = h("a", { class: "btn", href: `${API}/sources/${n}/personal-data/report`, download: "",
    title: "Where personal data lives and who can read it: a page for your privacy officer or an auditor" }, icon("download", 14), "Access report");
  const intro = panel("Personal data", d.taken_at ? `From the check on ${when(d.taken_at)}` : "",
    h("ul", { class: "takeaways" }, d.takeaways.map((t) => h("li", {}, t))), h("div", { class: "row" }, download));
  if (!d.columns.length) return intro;
  const who = (c) => (!c.known ? h("span", { class: "muted" }, "unknown")
    : h("span", {}, String(c.readers.filter((r) => !r.superuser).length), c.everyone ? [" ", badge("everyone", "badge--warn")] : null));
  const rows = d.columns.map((c) => [
    h("code", {}, `${c.table}.${c.column}`),
    h("div", { class: "row chips" }, c.labels.map((l) => h("span", { class: "chip chip--small" }, l)), c.sensitive ? badge("sensitive", "badge--soft") : null),
    who(c),
    c.known ? (c.row_security ? "on" : "off") : "—",
    c.readers.length ? h("details", {}, h("summary", { class: "small" }, "Who and how"),
      h("ul", { class: "small readers" }, c.readers.map((r) => h("li", {}, h("b", {}, r.name), ` ${r.via}`)))) : "",
  ]);
  const changes = d.changes.length ? panel("Changes since the check before", d.previous_at ? `Compared with ${when(d.previous_at)}` : "",
    table(["Field", "Login", "Change"], d.changes.map((x) => [h("code", {}, x.column), x.login,
      x.change === "gained" ? badge("can now read it", "badge--warn") : badge("can no longer read it", "badge--soft")]))) : null;
  return h("div", {}, intro,
    panel("Where it lives and who can read it", "How many logins can read each field, not counting administrators",
      table(["Field", "What's in it", "Logins that can read it", "Row-by-row limits", ""], rows)), changes);
}

function citeLink(source, c) {
  const href = c.kind === "problem" ? `#/f/${c.ref}` : c.kind === "incident" ? `#/i/${enc(c.ref)}`
    : `#/s/${enc(source.name)}/t/${enc(c.ref)}`;
  return h("li", {}, h("span", { class: "chip chip--small" }, c.kind), " ", h("a", { href }, c.label));
}

function askBox(source) {
  const out = h("div", { class: "ask__out", "aria-live": "polite" });
  const input = h("input", { type: "search", maxlength: 500, "aria-label": "Ask about this database",
    placeholder: `Ask about ${source.name}, e.g. "what's wrong with orders?" or "which tables hold emails?"` });
  const render = (a) => out.replaceChildren(h("p", {}, a.text),
    a.cites.length ? h("ul", { class: "ask__cites" }, a.cites.map((c) => citeLink(source, c))) : null,
    h("p", { class: "muted small" }, a.by === "search" ? "Found in what Lumida already knows. Your data wasn't read."
      : `Answered by ${a.by} from what Lumida knows about this database. Its data was never sent.`));
  const go = async () => {
    const question = input.value.trim();
    if (!question) return;
    out.replaceChildren(h("p", { class: "muted small" }, "Thinking…"));
    try {
      const r = await api(`/sources/${enc(source.name)}/ask`, { method: "POST", body: { question } });
      if (r.mode === "search") return render(r.answer);
      const line = h("span", { class: "small" });
      out.replaceChildren(h("p", { class: "muted small" }, "Thinking…"), line);
      watchJob(r.job, line, async () => {
        const job = await api(`/jobs/${r.job.id}`);
        if (job.status === "succeeded") render(job.result.answer);
        else out.replaceChildren(h("p", { class: "muted" }, job.error || "No answer this time. Try rephrasing."));
      });
    } catch (err) { out.replaceChildren(h("p", { class: "muted" }, err.message)); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  return h("section", { class: "ask" }, h("div", { class: "row" }, input,
    h("button", { type: "button", class: "btn btn--primary", onclick: go }, "Ask")), out);
}

const sampleKeys = (t) => [...t.sample_missing.slice(0, 3).map((k) => `−${k}`), ...t.sample_extra.slice(0, 3).map((k) => `+${k}`),
  ...t.sample_changed.slice(0, 3).map((k) => `~${k}`)].join("  ");

async function migrationsPage() {
  frame("migrations", [["Moving databases"]]);
  const pairs = await api("/pairs");
  const head = heading("Moving databases", { kicker: "Before you switch",
    lead: "Moving to a new database? Lumida compares the old and the new one row by row and tells you if anything is missing or changed. The contents stay where they are." });
  if (!pairs.length) {
    return show(head, h("p", { class: "muted" }, "Nothing to compare yet. Ask someone technical to connect the old database to the new one first, with ",
      h("code", {}, "lumida reconcile add cutover --left old --right new"), ", then check it here or with ",
      h("code", {}, "lumida migration check cutover"), "."));
  }
  const cards = pairs.map((p) => {
    const c = p.last_check;
    const status = h("span", { class: "small" });
    const start = can("reviewer") ? h("button", { type: "button", class: "btn btn--primary", onclick: async () => {
      start.disabled = true;
      try {
        const job = await api(`/pairs/${enc(p.name)}/migration-checks`, { method: "POST", body: {} });
        watchJob(job, status, () => route());
      } catch (err) { toast(err.message, true); start.disabled = false; }
    } }, icon("play", 14), c ? "Check again" : "Check now") : null;
    const verdict = !c ? h("p", { class: "muted" }, "Not checked yet.")
      : c.status !== "done" ? h("p", {}, badge(c.status, "badge--warn"), " ", c.error || "")
        : c.safe ? h("p", {}, badge("safe to switch", "badge--soft"), ` Every row matched, checked ${when(c.finished_at)}.`)
          : h("p", {}, badge("rows differ", "badge--warn"), ` Checked ${when(c.finished_at)}.`);
    const rows = (c?.tables || []).map((t) => [h("code", {}, t.left), `${compact(t.rows_left)} → ${compact(t.rows_right)}`,
      compact(t.matched), t.missing ? h("b", {}, t.missing.toLocaleString()) : "0", t.extra ? h("b", {}, t.extra.toLocaleString()) : "0",
      t.changed ? h("b", {}, t.changed.toLocaleString()) : "0",
      t.note ? h("span", { class: "small muted" }, t.note) : h("span", { class: "mono small" }, sampleKeys(t))]);
    return panel(p.name, `${p.left} → ${p.right}`, verdict,
      h("div", { class: "row" }, start, c ? h("a", { class: "btn", href: `${API}/migration-checks/${c.id}/report`, download: "" }, icon("download", 14), "Report") : null, status),
      rows.length ? table(["Table", "Records (old → new)", "Same", "Missing", "Extra", "Changed", "Which ones (− missing, + extra, ~ changed)"], rows) : null);
  });
  show(head, ...cards);
}

// Tables that appeared in the last two weeks: how far learning is, and what people can do now.
function newTablesPanel(source, list) {
  if (!list.length) return null;
  const n = enc(source.name);
  const todo = (count, word, href) => (count ? h("a", { href }, plural(count, word)) : null);
  return panel("New tables", "They appeared recently, so Lumida is still getting to know them. Your answers help most here",
    table(["Table", "Records", "Learning", "What you can do now"], list.map((t) => {
      const done = Math.min(t.checks_done, t.checks_needed);
      return [
        h("div", {}, h("a", { href: `#/s/${n}/t/${enc(t.table)}` }, h("code", {}, t.table)), h("div", { class: "muted small" }, `first seen ${ago(t.first_seen_at)}`)),
        h("span", { class: "mono" }, compact(t.rows)),
        h("div", {}, h("span", { class: "small" }, done < t.checks_needed ? `${done} of ${t.checks_needed} checks` : "done"),
          t.learned_from && done < t.checks_needed ? h("div", { class: "muted small" }, "already using the dates in ", h("code", {}, t.learned_from)) : null),
        h("div", { class: "todo small" }, todo(t.problems, "problem", `#/s/${n}/problems?q=${enc(t.table)}`),
          todo(t.open_questions, "question", `#/s/${n}/questions`), todo(t.suggested_rules, "suggested rule", `#/s/${n}/rules`),
          t.problems + t.open_questions + t.suggested_rules ? null : h("span", { class: "muted small" }, "nothing for now")),
      ];
    })));
}

const QUESTION_KIND = { closed_weekdays: "Days off", link: "Connection", unique: "No doubles", required: "Always filled in",
  allowed: "Allowed values", freshness: "Deadline", criticality: "Importance" };

async function questionsTab(source) {
  const questions = await api(`/sources/${enc(source.name)}/questions`, { params: { limit: 20 } });
  if (!questions.length) return h("div", { class: "panel empty" }, "No open questions: everything useful has been answered.");
  return h("div", { class: "stack-lg" },
    h("p", { class: "muted" }, "Only you know these. From the next check on, Lumida uses your answers. Not sure? Choose “Don't know”."),
    h("div", { class: "qgrid" }, questions.map((q) => {
      const input = h("input", { value: q.suggested, "aria-label": "answer" });
      const yesNo = q.hint === "yes / no"; // two buttons instead of typing
      const send = (value, button) => act(button,
        () => api(`/sources/${enc(source.name)}/answers`, { method: "POST", body: { key: q.key, value } }),
        (reply) => reply.outcome);
      const answer = h("button", { type: "button", class: "btn btn--primary btn--small", onclick: () => send(input.value, answer) }, "Answer");
      const choices = ["yes", "no"].map((value) => {
        const choice = h("button", { type: "button", class: `btn btn--small${value === q.suggested ? " btn--primary" : ""}`, onclick: () => send(value, choice) }, sentence(value));
        return choice;
      });
      const skip = h("button", { type: "button", class: "btn btn--small", onclick: () => send("?", skip) }, "Don't know");
      return h("section", { class: "panel question" }, h("span", { class: "kicker" }, QUESTION_KIND[q.kind] || sentence(q.kind.replaceAll("_", " ")), q.new_table ? " · new table" : ""), h("h3", {}, q.prompt),
        yesNo ? null : h("p", { class: "muted small" }, q.hint),
        can("reviewer") ? h("div", { class: "row" }, yesNo ? choices : [input, answer], skip) : h("p", { class: "muted small" }, "Answering needs the reviewer role."));
    })));
}

async function runsTab(source) {
  const [runs, jobs] = await Promise.all([
    api(`/sources/${enc(source.name)}/runs`, { params: { limit: 30 } }),
    api(`/sources/${enc(source.name)}/jobs`, { params: { limit: 20 } }),
  ]);
  const longest = Math.max(1, ...runs.filter((r) => r.finished_at).map((r) => new Date(r.finished_at) - new Date(r.started_at)));
  const done = runs.filter((r) => r.status === "succeeded").length;
  return h("div", { class: "stack-lg" },
    h("div", { class: "statrow" },
      h("div", { class: "stat" }, h("b", {}, runs.length), h("span", {}, "recent checks")),
      h("div", { class: "stat" }, h("b", {}, runs.length ? `${Math.round((done / runs.length) * 100)}%` : "—"), h("span", {}, "succeeded")),
      h("div", { class: "stat" }, h("b", {}, runs[0]?.finished_at ? duration(runs[0].started_at, runs[0].finished_at) : "—"), h("span", {}, "last check took"))),
    panel("Checks", "Every night at the set time, or when someone presses Check now",
      table(["Started", "Took", "Status", "Problem"], runs.map((r) => [
        h("span", { class: "mono small" }, when(r.started_at)),
        r.finished_at ? h("div", { class: "dur" }, h("span", { class: "meter meter--thin" },
          h("span", { style: `width:${((new Date(r.finished_at) - new Date(r.started_at)) / longest) * 100}%;background:${r.status === "failed" ? "#f87171" : "#f5d0a9"}` })),
        h("span", { class: "mono small" }, duration(r.started_at, r.finished_at))) : h("span", { class: "muted small" }, "—"),
        stBadge(r.status), h("span", { class: "small bad" }, r.error_message || "")]),
      "No checks yet. Lumida checks every night at the set time, or press Check now.")),
    panel("Started by a person", null, table(["Asked", "What", "By", "Status", "Outcome"],
      jobs.map((j) => [h("span", { class: "mono small" }, when(j.requested_at)), JOB_WORDS[j.kind] || j.kind, j.requested_by, stBadge(j.status),
        h("span", { class: "small" }, j.error || (j.result.summary || []).slice(0, 1).join(""))]),
      "Nothing asked for yet.")));
}

// --- a database's settings (admins) -----------------------------------------------------

async function settingsTab(source) {
  const runAt = h("input", { id: "set-run-at", type: "time", value: source.run_at || "" });
  const zone = h("input", { id: "set-zone", value: source.timezone });
  const include = h("input", { id: "set-include", value: (source.include_schemas || []).join(", "), placeholder: "all" });
  const exclude = h("input", { id: "set-exclude", value: (source.exclude_schemas || []).join(", "), placeholder: "none" });
  const list = (input) => input.value.split(",").map((x) => x.trim()).filter(Boolean);
  const save = h("form", { class: "panel stack", onsubmit: (event) => {
    event.preventDefault();
    act(event.submitter, () => api(`/sources/${enc(source.name)}`, { method: "PATCH", body: {
      run_at: runAt.value || null, timezone: zone.value || "UTC",
      include_schemas: list(include), exclude_schemas: list(exclude) } }), "Saved");
  } },
    h("h2", {}, "Schedule and scope"),
    h("div", { class: "row2" }, field("set-run-at", "Check every night at", runAt, "Empty = no schedule"), field("set-zone", "Time zone", zone)),
    h("div", { class: "row2" }, field("set-include", "Only these parts (schemas)", include), field("set-exclude", "Leave out these parts (schemas)", exclude)),
    h("p", { class: "muted small" }, "Connection: ", h("code", {}, source.connection_ref || "—"), " (in the server's .env)."),
    h("div", {}, h("button", { class: "btn btn--primary", type: "submit" }, "Save")));

  // Alerts: one of the webhook settings in the server's .env, or the default.
  const KIND_NAMES = { slack: "Slack", teams: "Microsoft Teams", "teams-connector": "Microsoft Teams",
    discord: "Discord", "google-chat": "Google Chat", webhook: "webhook" };
  const hooks = await api("/webhooks").catch(() => []);
  const current = source.alert_webhook_ref || "";
  const options = [["", "Default (LUMIDA_ALERT_WEBHOOK_URL, else none)"],
    ...hooks.map((w) => [w.name, `${w.name} (${KIND_NAMES[w.kind] || w.kind})`])];
  if (current && !hooks.some((w) => w.name === current)) options.push([current, `${current} (not in .env)`]);
  const hook = select("alert-webhook", options, current);
  hook.id = "set-alerts";
  const alerts = h("form", { class: "panel stack", onsubmit: (event) => {
    event.preventDefault();
    act(event.submitter, () => api(`/sources/${enc(source.name)}`, { method: "PATCH",
      body: { alert_webhook_ref: hook.value || null } }), "Saved");
  } },
    h("h2", {}, "Alerts"),
    h("p", { class: "muted small" }, "New problems are sent once a night, in one message, to Slack, Microsoft Teams, Discord, Google Chat or another tool (any https webhook). Now: ", h("strong", {}, source.alerts_to), "."),
    field("set-alerts", "Send this database's alerts to", hook,
      "Add a webhook URL under a name of your own in the server's .env, restart Lumida, then pick it here."),
    h("div", { class: "row" },
      h("button", { class: "btn btn--primary", type: "submit" }, "Save"),
      h("button", { type: "button", class: "btn", onclick: (event) => act(event.currentTarget,
        () => api(`/sources/${enc(source.name)}/alerts/test`, { method: "POST" }).then((r) => {
          if (!r.sent) throw new Error(`Test alert to ${r.to} failed: ${r.error}`);
          return r;
        }), (r) => `Test alert sent to ${r.to}`) }, "Send a test alert")));

  const pause = h("button", { type: "button", class: "btn", onclick: () => act(pause,
    () => api(`/sources/${enc(source.name)}`, { method: "PATCH", body: { paused: !source.disabled } }),
    source.disabled ? "Nightly checks resumed" : "Paused: no nightly checks until you resume") },
  source.disabled ? "Resume nightly checks" : "Pause nightly checks");

  const confirm = h("input", { id: "remove-confirm", placeholder: source.name, autocomplete: "off" });
  const remove = h("button", { type: "button", class: "btn btn--danger", onclick: async () => {
    if (confirm.value !== source.name) { toast(`Type ${source.name} to confirm`, true); return; }
    remove.disabled = true;
    try {
      await api(`/sources/${enc(source.name)}`, { method: "DELETE", params: { confirm: confirm.value } });
      toast(`${source.name} removed`);
      location.hash = "#/databases";
    } catch (err) {
      if (err.status !== 401) toast(err.message, true);
      remove.disabled = false;
    }
  } }, "Remove");

  return h("div", { class: "grid2" },
    h("div", { class: "stack-lg" }, save, alerts),
    h("div", { class: "stack-lg" },
      h("section", { class: "panel stack" }, h("h2", {}, "Pause"),
        h("p", { class: "muted small" }, source.disabled
          ? "Paused: Lumida doesn't check this database at night. Check now still works."
          : "Stop the nightly checks for a while, for example during a big change. Nothing is deleted."),
        h("div", {}, pause)),
      h("section", { class: "panel stack danger" }, h("h2", {}, "Remove"),
        h("p", { class: "muted small" }, "Forget everything Lumida learned about this database: its history, problems, rules and answers. The database itself is never touched. This can't be undone."),
        h("label", { for: "remove-confirm" }, `Type ${source.name} to confirm`), h("div", { class: "row" }, confirm, remove))));
}

// --- people, audit log, my account ---------------------------------------------------------

async function peoplePage() {
  await loadSources();
  frame("people", [["Workspace"], ["People"]]);
  const users = await api("/users");
  const email = h("input", { id: "new-email", type: "email", required: true });
  const name = h("input", { id: "new-name" });
  const role = select("role", [["viewer", "viewer"], ["reviewer", "reviewer"], ["admin", "admin"]], "viewer");
  const password = h("input", { id: "new-password", type: "password", minlength: 12, required: true, autocomplete: "new-password" });
  const add = h("form", { class: "panel stack", onsubmit: (event) => {
    event.preventDefault();
    act(event.submitter, () => api("/users", { method: "POST",
      body: { email: email.value, name: name.value, role: role.value, password: password.value } }), "Account created");
  } },
    h("h2", {}, "Add a person"), field("new-email", "Email", email), field("new-name", "Name", name),
    h("div", { class: "field" }, h("label", {}, "Role"), role,
      h("div", { class: "hint" }, "Viewers read; reviewers also confirm problems and approve rules; admins also manage databases and people.")),
    field("new-password", "First password (12+ characters; tell them to change it)", password),
    h("div", {}, h("button", { class: "btn btn--primary", type: "submit" }, "Create account")));
  const rows = users.map((u) => {
    const self = u.email === me.email;
    const roleSelect = select(`role of ${u.email}`, [["viewer", "viewer"], ["reviewer", "reviewer"], ["admin", "admin"]], u.role,
      (e) => act(e.target, () => api(`/users/${u.id}`, { method: "PATCH", body: { role: e.target.value } }), "Role changed"));
    roleSelect.disabled = self;
    const toggle = h("button", { type: "button", class: `btn btn--small${u.disabled ? "" : " btn--danger"}`, disabled: self,
      onclick: () => act(toggle, () => api(`/users/${u.id}`, { method: "PATCH", body: { disabled: !u.disabled } }),
        u.disabled ? "Enabled" : "Disabled; their sessions ended") }, u.disabled ? "Enable" : "Disable");
    const newPassword = h("input", { type: "password", minlength: 12, autocomplete: "new-password",
      placeholder: "new password", "aria-label": `new password for ${u.email}`, hidden: true });
    const reset = h("button", { type: "button", class: "btn btn--small", onclick: () => {
      if (newPassword.hidden) { newPassword.hidden = false; reset.textContent = "Set password"; newPassword.focus(); return; }
      act(reset, () => api(`/users/${u.id}/password`, { method: "POST", body: { password: newPassword.value } }),
        "Password set; their sessions ended");
    } }, "Reset password");
    return [h("div", {}, h("strong", {}, u.email), h("div", { class: "muted small" }, u.name)), roleSelect,
      u.disabled ? badge("disabled", "st-disabled") : u.locked ? badge("locked", "st-failed") : badge("active", "st-active"),
      h("span", { class: "small mono muted" }, when(u.last_login_at)), h("div", { class: "row" }, toggle, newPassword, reset)];
  });
  show(heading("People", { kicker: plural(users.length, "account"), lead: "Who can log in to this Lumida, and what they may do." }),
    h("div", { class: "grid-side" }, panel(null, null, table(["Person", "Role", "State", "Last login", ""], rows)), add));
}

async function auditPage(query) {
  await loadSources();
  frame("audit", [["Workspace"], ["Audit log"]]);
  const action = query.get("action") || "";
  const offset = Number(query.get("offset") || 0);
  const events = await api("/audit", { params: { action, limit: 50, offset } });
  const go = (change) => { location.hash = `#/audit?${new URLSearchParams({ action, offset: 0, ...change })}`; };
  const filter = select("action", [["", "Everything"], ["auth", "Logins"], ["finding", "Problem reviews"],
    ["rule", "Rules"], ["relationship", "Relationships"], ["question", "Answers"], ["user", "People"], ["key", "API keys"]],
  action, (e) => go({ action: e.target.value }));
  const rows = events.map((e) => [h("span", { class: "small mono" }, when(e.at)), e.actor, h("code", {}, e.action),
    h("span", { class: "small muted" }, Object.entries(e.details).map(([k, v]) => `${k}: ${v}`).join(", "))]);
  show(heading("Audit log", { kicker: "Who did what, when", lead: "Every login, review and change, kept in Lumida's own database.", actions: [filter] }),
    panel(null, null, table(["When", "Who", "What", "Details"], rows, "Nothing recorded yet."),
      h("div", { class: "pager" }, h("span", {}),
        h("div", { class: "row" },
          h("button", { type: "button", class: "btn btn--small", disabled: offset === 0, onclick: () => go({ offset: Math.max(0, offset - 50) }) }, "Newer"),
          h("button", { type: "button", class: "btn btn--small", disabled: events.length < 50, onclick: () => go({ offset: offset + 50 }) }, "Older")))));
}

async function mePage() {
  await loadSources();
  frame("me", [["Workspace"], ["My account"]]);
  const keys = await api("/auth/keys");
  const currentPw = h("input", { id: "pw-current", type: "password", autocomplete: "current-password", required: true });
  const fresh = h("input", { id: "pw-new", type: "password", autocomplete: "new-password", minlength: 12, required: true });
  const stopKeys = h("input", { type: "checkbox" });
  const passwordForm = h("form", { class: "panel stack", onsubmit: async (event) => {
    event.preventDefault();
    try {
      await api("/auth/password", { method: "POST", body: { current_password: currentPw.value, new_password: fresh.value, keep_api_keys: !stopKeys.checked } });
      toast("Password changed. Please log in again.");
      me = null;
      location.hash = "#/login";
    } catch (err) {
      if (err.status !== 401) toast(err.message, true);
    }
  } },
    h("h2", {}, "Change password"),
    field("pw-current", "Current password", currentPw),
    field("pw-new", "New password (12+ characters)", fresh),
    h("label", { class: "check" }, stopKeys, h("span", {}, "Also stop my API keys")),
    h("div", {}, h("button", { class: "btn btn--primary", type: "submit" }, "Change password")));
  const label = h("input", { "aria-label": "key label", placeholder: "e.g. jira sync", maxlength: 200 });
  if (!about) about = await api("/about").catch(() => ({ ai_enabled: false }));
  const needsPassword = Boolean(about.key_needs_password);
  const maxDays = Number(about.key_max_days) || 0;
  const keyPassword = h("input", { type: "password", "aria-label": "your password", placeholder: "your password", autocomplete: "current-password" });
  const dayChoices = [["", "Until revoked"], ["30", "30 days"], ["90", "90 days"], ["180", "180 days"], ["365", "1 year"]]
    .filter(([d]) => (maxDays ? d && Number(d) <= maxDays : true));
  const keyDays = select("key-days", dayChoices.length ? dayChoices : [[String(maxDays), `${maxDays} days`]], dayChoices.length ? dayChoices[0][0] : String(maxDays));
  const made = h("div");
  if (newKey) {
    made.append(h("div", { class: "stack" },
      h("p", { class: "small" }, "Your new key. Copy it now: it won't be shown again."),
      h("div", { class: "keybox" }, newKey),
      h("p", { class: "muted small" }, "Send it as Authorization: Bearer <key>.")));
    newKey = null; // shown once
  }
  const create = h("button", { type: "button", class: "btn btn--primary btn--small", onclick: async () => {
    if (!label.value.trim()) { toast("Give the key a name first", true); return; }
    if (needsPassword && !keyPassword.value) { toast("Enter your password to create a key", true); return; }
    const body = { label: label.value };
    if (keyDays.value) body.days = Number(keyDays.value);
    if (needsPassword) body.password = keyPassword.value;
    try {
      newKey = (await api("/auth/keys", { method: "POST", body })).key;
      await mePage();
    } catch (err) { toast(err.message, true); }
  } }, "Create key");
  const rows = keys.map((k) => {
    const revoke = h("button", { type: "button", class: "btn btn--small btn--danger", onclick: () => act(revoke,
      () => api(`/auth/keys/${k.id}`, { method: "DELETE" }), "Key revoked") }, "Revoke");
    return [k.label, h("span", { class: "mono small" }, when(k.created_at)), h("span", { class: "mono small" }, when(k.last_used_at)),
      h("span", { class: "mono small" }, k.expires_at ? when(k.expires_at) : "never"), revoke];
  });
  show(heading("My account", { kicker: me.role, lead: me.email }),
    h("div", { class: "grid-side" },
      h("section", { class: "panel stack" }, h("h2", {}, "API keys"),
        h("p", { class: "muted small" }, "For scripts: a key acts as you, with your role, until you revoke it or it expires."),
        h("div", { class: "row" }, label, keyDays), h("div", { class: "row" }, needsPassword ? keyPassword : null, create), made,
        table(["Name", "Created", "Last used", "Expires", ""], rows, "No keys.")),
      passwordForm));
}

// --- first-run setup (0.4.1) -------------------------------------------------------------
// Shown before anything else while Lumida's memory or its first admin is missing. Every
// step sends the one-time setup code printed where Lumida was started.

let setupDone = false;
let setupCode = "";

async function setupStatus() {
  try {
    const response = await fetch("/api/setup/status", { credentials: "same-origin" });
    return response.ok ? await response.json() : { ready: true };
  } catch {
    return { ready: false, starting: true }; // Lumida is restarting after setup
  }
}

async function setupCall(path, body) {
  const response = await fetch(`/api/setup${path}`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Lumida-Setup-Code": setupCode },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail
      : Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : response.statusText;
    throw new ApiError(response.status, detail);
  }
  return data;
}

function setupShell(step, ...content) {
  frame();
  const steps = [["memory", "Lumida's memory"], ["admin", "Your admin account"], ["done", "Start"]];
  return show(h("div", { class: "setup" },
    h("div", { class: "brand brand--big" }, h("img", { src: "mark.svg", alt: "", width: 34, height: 34 }), "lumida"),
    h("h1", {}, "Set up Lumida"),
    h("p", { class: "muted" }, "Everything stays on this machine. Nothing is sent to Lumida's makers."),
    h("ol", { class: "setup__steps" }, steps.map(([key, label]) =>
      h("li", { class: key === step ? "on" : "" }, label))),
    ...content));
}

function codeField() {
  const input = h("input", { id: "setup-code", value: setupCode, placeholder: "1234-5678", autocomplete: "off",
    oninput: (e) => { setupCode = e.target.value.trim(); } });
  return field("setup-code", "Setup code", input, "Printed where Lumida was started (the terminal, or docker compose logs lumida).");
}

async function setupPage(status) {
  if (status.starting || (status.setup_mode && !status.needs_memory && !status.needs_admin)) {
    setupShell("done", h("div", { class: "panel stack" }, h("h2", {}, "Starting Lumida…"),
      h("p", { class: "muted" }, "This takes a few seconds. The page continues by itself.")));
    setTimeout(route, 1500);
    return;
  }
  if (status.needs_memory) return memoryStep(status);
  return adminStep();
}

function memoryStep(status) {
  const error = h("p", { class: "bad small", role: "alert" });
  const result = h("p", { class: "small" });
  const host = h("input", { id: "pg-host", value: "localhost" });
  const port = h("input", { id: "pg-port", value: "5432", inputmode: "numeric" });
  const database = h("input", { id: "pg-db", value: "lumida" });
  const user = h("input", { id: "pg-user", value: "postgres" });
  const password = h("input", { id: "pg-password", type: "password", autocomplete: "off" });
  const existing = () => ({ host: host.value.trim(), port: Number(port.value), database: database.value.trim(),
    user: user.value.trim(), password: password.value });
  const fields = h("div", { class: "setup__fields", hidden: true },
    h("div", { class: "row2" }, field("pg-host", "Host", host), field("pg-port", "Port", port)),
    h("div", { class: "row2" }, field("pg-db", "Database (created if missing)", database), field("pg-user", "User", user)),
    field("pg-password", "Password", password));

  const option = (value, title, hint, disabled = false) => h("label", { class: `choice${disabled ? " choice--off" : ""}` },
    h("input", { type: "radio", name: "memory", value, disabled, onchange: () => { fields.hidden = value !== "existing"; result.textContent = ""; } }),
    h("span", {}, h("strong", {}, title), h("span", { class: "muted small" }, hint)));
  const dockerHint = status.docker ? "Recommended. Lumida starts a private Postgres in Docker (about 20 seconds)."
    : "Needs Docker, which isn't running on this machine. Start Docker Desktop and reload, or use a Postgres you have.";
  const choices = h("div", { class: "stack" },
    option("docker", "Start one for me", dockerHint, !status.docker),
    option("existing", "Use a Postgres I already have", "Any Postgres you can reach, e.g. a spare database on an existing server."),
    option("none", "Without a separate database", "Coming in a later version.", true));
  const chosen = () => (choices.querySelector("input[name=memory]:checked") || {}).value;

  const test = h("button", { class: "btn", type: "button", onclick: async () => {
    error.textContent = ""; result.textContent = "Testing…"; test.disabled = true;
    try {
      const found = await setupCall("/memory/test", existing());
      result.className = `small ${found.ok ? "good" : "bad"}`;
      result.textContent = found.message;
    } catch (err) { result.textContent = ""; error.textContent = err.message; }
    finally { test.disabled = false; }
  } }, "Test connection");
  fields.append(h("div", { class: "row" }, test), result);

  const go = h("button", { class: "btn btn--primary", type: "submit" }, "Continue");
  const form = h("form", { class: "panel stack", onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = "";
    const mode = chosen();
    if (!mode) { error.textContent = "Choose where Lumida keeps what it learns."; return; }
    go.disabled = true;
    go.textContent = mode === "docker" ? "Starting Postgres… (about 20 s)" : "Preparing…";
    try {
      const next = await setupCall("/memory", mode === "docker" ? { mode } : { mode, existing: existing() });
      setupPage(next);
    } catch (err) {
      error.textContent = err.message;
      go.disabled = false; go.textContent = "Continue";
    }
  } },
    codeField(),
    h("h2", {}, "Where should Lumida keep what it learns?"),
    h("p", { class: "muted small" }, "Lumida remembers what's normal, the problems it found and your decisions. It needs a small database of its own for that (Postgres). It never changes the databases it checks."),
    choices, fields, error, h("div", {}, go));
  setupShell("memory", form);
}

function adminStep() {
  const error = h("p", { class: "bad small", role: "alert" });
  const name = h("input", { id: "admin-name", autocomplete: "name" });
  const email = h("input", { id: "admin-email", type: "email", required: true, autocomplete: "username" });
  const password = h("input", { id: "admin-password", type: "password", minlength: 12, required: true, autocomplete: "new-password" });
  const again = h("input", { id: "admin-again", type: "password", minlength: 12, required: true, autocomplete: "new-password" });
  const go = h("button", { class: "btn btn--primary", type: "submit" }, "Create admin");
  const form = h("form", { class: "panel stack", onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = "";
    if (password.value !== again.value) { error.textContent = "The two passwords differ."; return; }
    go.disabled = true;
    try {
      const next = await setupCall("/admin", { name: name.value, email: email.value, password: password.value });
      toast("Admin created. Log in with it.");
      setupCode = "";
      if (next.ready) { setupDone = true; location.hash = "#/login"; return route(); }
      setupPage({ ...next, starting: true });
    } catch (err) {
      error.textContent = err.message;
      go.disabled = false;
    }
  } },
    codeField(),
    h("h2", {}, "Your admin account"),
    h("p", { class: "muted small" }, "The first person who can log in. Admins add colleagues later under People."),
    field("admin-name", "Name", name), field("admin-email", "Email", email),
    field("admin-password", "Password (12+ characters)", password), field("admin-again", "Password again", again),
    error, h("div", {}, go));
  setupShell("admin", form);
}

// --- what the words mean ---------------------------------------------------------------------

const WORDS = [
  ["Database", "Where your software keeps its information: customers, orders, payments and so on."],
  ["Table", "One list inside a database, like a sheet in Excel. For example, the list of all orders."],
  ["Record (or row)", "One line in a table. For example, one order."],
  ["Field (or column)", "One piece of information that every record has. For example, the order date."],
  ["Schema", "A named part of a database that groups tables, like a folder."],
  ["Connection", "Two tables that belong together. For example, every order belongs to a customer."],
  ["Check", "One look at the whole database, usually at night. Lumida only reads and never changes anything."],
  ["Problem", "Something that looks wrong, with the numbers that show why."],
  ["Incident", "A group of problems that probably have the same cause, so one person can take care of them."],
  ["Rule", "Something that should always be true. For example, an order can't be shipped before it's placed."],
  ["Health score", "100 means no open problems. 85 or more is healthy, 60 to 84 needs attention, and below 60 is unhealthy."],
];
const SERIOUS = [
  ["critical", "Look at this now. Something important is probably broken."],
  ["high", "Look at this today. Reports or customers may be affected."],
  ["medium", "Look at this in the next few days."],
  ["low", "Good to know. Fix it when you have time."],
  ["info", "Only for your information."],
];

function helpPage() {
  frame("help", [["What the words mean"]]);
  const list = (rows) => h("dl", { class: "words" }, rows.map(([word, text]) => h("div", {}, h("dt", {}, word), h("dd", {}, text))));
  show(heading("What the words mean", { lead: "No technical knowledge needed. These are the words you'll see in Lumida." }),
    h("div", { class: "stack-lg" },
      panel("What to do each morning", null, h("ol", { class: "steps" },
        h("li", {}, "Open the overview and read the first sentence. If it says everything looks right, you're done."),
        h("li", {}, "Open a problem and read “What this means”."),
        h("li", {}, "Say whether it's a real problem. If you're not sure, send the page to someone who knows the data."))),
      panel("Words", null, list(WORDS)),
      panel("How serious is it?", null, list(SERIOUS.map(([sev, text]) => [sevBadge(sev), text])))));
}

// --- routing ---------------------------------------------------------------------------

async function route() {
  const [path, search = ""] = location.hash.replace(/^#/, "").split("?");
  const query = new URLSearchParams(search);
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  document.getElementById("side").classList.remove("side--open");
  if (!setupDone) {
    const status = await setupStatus();
    if (!status.ready) return setupPage(status);
    setupDone = true;
  }
  if (parts[0] === "login") return loginPage(query);
  if (!me) {
    try {
      me = await api("/auth/me");
    } catch {
      return; // api() has sent us to the login page
    }
  }
  if (!about) about = await api("/about").catch(() => ({ ai_enabled: false }));
  try {
    if (parts.length === 0) return await overviewPage();
    if (parts[0] === "databases") return await databasesPage(parts[1] === "add" && can("admin"));
    if (parts[0] === "add" && can("admin")) return await databasesPage(true);
    if (parts[0] === "problems") return await problemsPage(query);
    if (parts[0] === "s" && parts[1] && parts[2] === "t" && parts[3]) return await tablePage(parts[1], parts[3], query);
    if (parts[0] === "s" && parts[1]) return await sourcePage(parts[1], parts[2] || "", query);
    if (parts[0] === "f" && parts[1]) return await findingPage(parts[1]);
    if (parts[0] === "incidents") return await incidentsPage(query);
    if (parts[0] === "migrations") return await migrationsPage();
    if (parts[0] === "i" && parts[1]) return await incidentPage(parts[1]);
    if (parts[0] === "people" && can("admin")) return await peoplePage();
    if (parts[0] === "audit" && can("admin")) return await auditPage(query);
    if (parts[0] === "help") return helpPage();
    if (parts[0] === "me") return await mePage();
    frame("", [["Not found"]]);
    show(h("div", { class: "panel empty" }, "Page not found. ", h("a", { href: "#/" }, "Back to the overview")));
  } catch (err) {
    if (err.status === 401) return;
    show(heading("Something went wrong"), h("div", { class: "panel" }, h("p", {}, err.message),
      h("a", { href: "#/" }, "Back to the overview")));
  }
}

window.addEventListener("hashchange", route);
route();
