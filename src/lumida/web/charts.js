// Small SVG charts for the web app: no library, nothing loaded from elsewhere (the page's
// security policy allows only Lumida's own files). Every chart takes plain numbers that came
// from the API and is drawn with createElementNS, so no value is ever parsed as markup.
// Hover hints use <title> elements, which browsers show as tooltips.

const NS = "http://www.w3.org/2000/svg";

export function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    el.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

const tip = (text) => s("title", {}, text);
const day = (d) => d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
export const compact = (n) => (n === null || n === undefined ? "—"
  : Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n));

// Severity and score colours, the same tokens as app.css.
export const SEV_COLOR = { critical: "#f87171", high: "#fb923c", medium: "#facc15", low: "#60a5fa", info: "#71717a" };
export const SEVERITIES = ["critical", "high", "medium", "low", "info"];
export const SERIES = ["#f5d0a9", "#ffffff", "#fb923c", "#f87171", "#60a5fa", "#a78bfa", "#4ade80", "#a1a1aa"];
export const scoreColor = (score) => (score >= 85 ? "#4ade80" : score >= 60 ? "#f5d0a9" : "#f87171");

function frame(width, height, label) {
  return s("svg", { viewBox: `0 0 ${width} ${height}`, class: "chart", role: "img", "aria-label": label,
    preserveAspectRatio: "xMidYMid meet" });
}

function empty(width, height, text) {
  return s("svg", { viewBox: `0 0 ${width} ${height}`, class: "chart" },
    s("text", { x: width / 2, y: height / 2, "text-anchor": "middle", class: "chart__empty" }, text));
}

// Lines over time. series: [{name, color, points: [{at: Date, y}]}]
export function lineChart(series, { width = 640, height = 220, yMin = 0, yMax = 100, area = false,
  label = "line chart", emptyText = "Not enough checks yet" } = {}) {
  const all = series.flatMap((x) => x.points);
  if (!all.length) return empty(width, height, emptyText);
  const pad = { l: 34, r: 12, t: 12, b: 26 };
  const t0 = Math.min(...all.map((p) => +p.at));
  const t1 = Math.max(...all.map((p) => +p.at));
  const span = Math.max(t1 - t0, 1);
  const x = (at) => pad.l + ((+at - t0) / span) * (width - pad.l - pad.r) || pad.l;
  const y = (v) => pad.t + (1 - (v - yMin) / Math.max(yMax - yMin, 1e-9)) * (height - pad.t - pad.b);
  const svg = frame(width, height, label);
  for (let i = 0; i <= 4; i++) {
    const v = yMin + ((yMax - yMin) * i) / 4;
    svg.append(s("line", { x1: pad.l, x2: width - pad.r, y1: y(v), y2: y(v), class: "chart__grid" }),
      s("text", { x: pad.l - 6, y: y(v) + 3, "text-anchor": "end", class: "chart__axis" }, compact(v)));
  }
  const ticks = t1 === t0 ? [t0] : [t0, t0 + span / 2, t1];
  ticks.forEach((t, i) => svg.append(s("text", { x: x(t), y: height - 6, class: "chart__axis",
    "text-anchor": ticks.length === 1 ? "middle" : ["start", "middle", "end"][i] }, day(new Date(t)))));
  for (const line of series) {
    const pts = line.points;
    if (!pts.length) continue;
    const d = pts.map((p, i) => `${i ? "L" : "M"}${x(p.at).toFixed(1)},${y(p.y).toFixed(1)}`).join("");
    if (area && pts.length > 1) {
      svg.append(s("path", { d: `${d}L${x(pts.at(-1).at)},${y(yMin)}L${x(pts[0].at)},${y(yMin)}Z`,
        fill: line.color, "fill-opacity": 0.08 }));
    }
    svg.append(s("path", { d, fill: "none", stroke: line.color, "stroke-width": 1.6, "stroke-linejoin": "round" }));
    for (const p of pts) {
      svg.append(s("circle", { cx: x(p.at), cy: y(p.y), r: pts.length > 40 ? 1.6 : 2.6, fill: line.color, class: "chart__dot" },
        tip(`${line.name} · ${day(p.at)} · ${Math.round(p.y * 10) / 10}`)));
    }
  }
  return svg;
}

// Stacked columns. bars: [{label, parts: {key: n}}]; keys in stacking order (bottom first).
export function stackedBars(bars, keys, colors, { width = 640, height = 200, label = "bar chart",
  emptyText = "No runs yet" } = {}) {
  if (!bars.length) return empty(width, height, emptyText);
  const pad = { l: 30, r: 8, t: 10, b: 22 };
  const totals = bars.map((b) => keys.reduce((a, k) => a + (b.parts[k] || 0), 0));
  const max = Math.max(1, ...totals);
  const slot = (width - pad.l - pad.r) / bars.length;
  const bw = Math.max(3, Math.min(28, slot * 0.62));
  const y = (v) => pad.t + (1 - v / max) * (height - pad.t - pad.b);
  const svg = frame(width, height, label);
  for (const v of [0, max / 2, max]) {
    svg.append(s("line", { x1: pad.l, x2: width - pad.r, y1: y(v), y2: y(v), class: "chart__grid" }),
      s("text", { x: pad.l - 6, y: y(v) + 3, "text-anchor": "end", class: "chart__axis" }, Math.round(v)));
  }
  bars.forEach((bar, i) => {
    const cx = pad.l + slot * i + slot / 2;
    let base = 0;
    for (const k of keys) {
      const v = bar.parts[k] || 0;
      if (!v) continue;
      svg.append(s("rect", { x: cx - bw / 2, y: y(base + v), width: bw, height: Math.max(1, y(base) - y(base + v)),
        fill: colors[k], rx: 1.5 }, tip(`${bar.label} · ${k}: ${v}`)));
      base += v;
    }
    if (bars.length <= 16 || i % Math.ceil(bars.length / 8) === 0) {
      svg.append(s("text", { x: cx, y: height - 6, "text-anchor": "middle", class: "chart__axis" }, bar.short || bar.label));
    }
  });
  return svg;
}

// Stacked areas over time. points: [{at: Date, parts: {key: n}}]
export function stackedArea(points, keys, colors, { width = 900, height = 180, label = "area chart",
  emptyText = "Not enough checks yet" } = {}) {
  if (points.length < 2) return empty(width, height, emptyText);
  const pad = { l: 30, r: 10, t: 10, b: 24 };
  const t0 = +points[0].at;
  const span = Math.max(+points.at(-1).at - t0, 1);
  const max = Math.max(1, ...points.map((p) => keys.reduce((a, k) => a + (p.parts[k] || 0), 0)));
  const x = (at) => pad.l + ((+at - t0) / span) * (width - pad.l - pad.r);
  const y = (v) => pad.t + (1 - v / max) * (height - pad.t - pad.b);
  const svg = frame(width, height, label);
  for (const v of [0, max / 2, max]) {
    svg.append(s("line", { x1: pad.l, x2: width - pad.r, y1: y(v), y2: y(v), class: "chart__grid" }),
      s("text", { x: pad.l - 6, y: y(v) + 3, "text-anchor": "end", class: "chart__axis" }, Math.round(v)));
  }
  const below = points.map(() => 0);
  for (const k of keys) {
    const top = points.map((p, i) => below[i] + (p.parts[k] || 0));
    const up = points.map((p, i) => `${x(p.at).toFixed(1)},${y(top[i]).toFixed(1)}`);
    const down = points.map((p, i) => `${x(p.at).toFixed(1)},${y(below[i]).toFixed(1)}`).reverse();
    svg.append(s("polygon", { points: [...up, ...down].join(" "), fill: colors[k], "fill-opacity": 0.22,
      stroke: colors[k], "stroke-width": 1.2, "stroke-opacity": 0.8 }, tip(k)));
    top.forEach((v, i) => { below[i] = v; });
  }
  points.forEach((p, i) => {
    svg.append(s("circle", { cx: x(p.at), cy: y(below[i]), r: 2.4, class: "chart__dot", fill: "#f5d0a9" },
      tip(`${day(p.at)} · ${below[i]} open`)));
  });
  [points[0], points.at(-1)].forEach((p, i) => svg.append(s("text", { x: x(p.at), y: height - 6,
    "text-anchor": i ? "end" : "start", class: "chart__axis" }, day(p.at))));
  return svg;
}

// A tiny line. With `band`, a shaded envelope shows where each run was expected to land,
// from how much the value usually changes per run (so steady growth is normal), and the
// latest point turns orange when its change was unusual. The envelope is a picture, not
// a check: Lumida's own volume checks decide what becomes a problem.
export const BAND_SIGMAS = 3; // how many standard deviations of the usual change count as normal
export const BAND_MIN_SHARE = 0.01; // never narrower than 1% of the value

export function sparkline(values, { width = 220, height = 44, band = true } = {}) {
  if (!values.length) return { svg: empty(width, height, "no measurements yet"), out: false, change: null };
  const last = values.at(-1);
  const changes = values.slice(1).map((v, i) => v - values[i]);
  const earlier = changes.slice(0, -1);
  let envelope = null;
  let change = null;
  if (band && earlier.length >= 2) {
    change = earlier.reduce((a, b) => a + b, 0) / earlier.length;
    const sd = Math.sqrt(earlier.reduce((a, b) => a + (b - change) ** 2, 0) / earlier.length);
    envelope = values.slice(1).map((_, i) => {
      const expected = values[i] + change;
      const tol = Math.max(BAND_SIGMAS * sd, Math.abs(values[i]) * BAND_MIN_SHARE, 1);
      return [expected - tol, expected + tol];
    });
  }
  const all = [...values, ...(envelope || []).flat()];
  const min = Math.min(...all);
  const max = Math.max(...all);
  const span = max - min || Math.max(1, Math.abs(max) * 0.05);
  const x = (i) => (values.length === 1 ? width / 2 : 3 + (i / (values.length - 1)) * (width - 6));
  const y = (v) => 4 + (1 - (v - min) / span) * (height - 8);
  const out = envelope !== null && (last < envelope.at(-1)[0] || last > envelope.at(-1)[1]);
  const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, class: "spark", "aria-hidden": "true" });
  if (envelope) {
    const up = envelope.map(([, hi], i) => `${x(i + 1).toFixed(1)},${y(hi).toFixed(1)}`);
    const down = envelope.map(([lo], i) => `${x(i + 1).toFixed(1)},${y(lo).toFixed(1)}`).reverse();
    svg.append(s("polygon", { points: [...up, ...down].join(" "), class: "spark__band" }));
  }
  svg.append(s("path", { d: values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(""),
    fill: "none", stroke: out ? "#fb923c" : "#f5d0a9", "stroke-width": 1.5 }));
  svg.append(s("circle", { cx: x(values.length - 1), cy: y(last), r: 2.8, fill: out ? "#fb923c" : "#f5d0a9" }));
  return { svg, out, change };
}

// A score ring, 0-100.
export function ring(score, { size = 64 } = {}) {
  const r = size / 2 - 5;
  const c = 2 * Math.PI * r;
  const v = score === null || score === undefined ? 0 : Math.max(0, Math.min(100, score));
  return s("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, class: "ring", role: "img",
    "aria-label": score === null || score === undefined ? "no score yet" : `health ${Math.round(v)} of 100` },
  s("circle", { cx: size / 2, cy: size / 2, r, class: "ring__track" }),
  s("circle", { cx: size / 2, cy: size / 2, r, fill: "none", stroke: scoreColor(v), "stroke-width": 4,
    "stroke-linecap": "round", "stroke-dasharray": `${(c * v) / 100} ${c}`,
    transform: `rotate(-90 ${size / 2} ${size / 2})` }),
  s("text", { x: size / 2, y: size / 2 + 5, "text-anchor": "middle", class: "ring__text" },
    score === null || score === undefined ? "—" : Math.round(v)));
}

// The tables linked to one table: parents on the left, children on the right.
// links: [{from, to, label, kind}] where from/to are "schema.table".
export function linkMap(center, links, { width = 640 } = {}) {
  const parents = [...new Set(links.filter((l) => l.from === center).map((l) => l.to))];
  const children = [...new Set(links.filter((l) => l.to === center).map((l) => l.from))];
  if (!parents.length && !children.length) return null;
  const rows = Math.max(parents.length, children.length, 1);
  const height = Math.max(120, rows * 46 + 24);
  const bw = 170;
  const bh = 30;
  const svg = frame(width, height, `tables linked to ${center}`);
  const box = (x, yy, text, cls) => s("g", {},
    s("rect", { x, y: yy, width: bw, height: bh, rx: 6, class: `map__box ${cls}` }),
    s("text", { x: x + bw / 2, y: yy + bh / 2 + 4, "text-anchor": "middle", class: "map__text" },
      text.length > 24 ? `${text.slice(0, 23)}…` : text), tip(text));
  const cx = (width - bw) / 2;
  const cy = (height - bh) / 2;
  const place = (list) => list.map((name, i) => ({ name, y: ((i + 0.5) * height) / list.length - bh / 2 }));
  const edge = (x1, y1, x2, y2, kind) => s("path", { d: `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`,
    class: `map__edge${kind === "declared" ? "" : " map__edge--inferred"}` });
  for (const p of place(parents)) {
    const kind = links.find((l) => l.from === center && l.to === p.name)?.kind;
    svg.append(edge(10 + bw, p.y + bh / 2, cx, cy + bh / 2, kind), box(10, p.y, p.name, ""));
  }
  for (const c of place(children)) {
    const kind = links.find((l) => l.to === center && l.from === c.name)?.kind;
    svg.append(edge(cx + bw, cy + bh / 2, width - 10 - bw, c.y + bh / 2, kind), box(width - 10 - bw, c.y, c.name, ""));
  }
  svg.append(box(cx, cy, center, "map__box--center"));
  return svg;
}

// The whole database: tables in layers by their longest chain of parents (parents left,
// the tables that point at them right), ordered within a layer to cut crossings, drawn
// with pan (drag) and zoom (wheel). nodes: [{table, rows, health, problems, in_source}],
// edges: [{child, parent, kind, status, child_columns}]. onPick(kind, item) on a click.
export const MAP_MAX_TABLES = 150;

export function layoutMap(nodes, edges) {
  const names = nodes.map((n) => n.table);
  const parentsOf = new Map(names.map((n) => [n, []]));
  for (const e of edges) if (parentsOf.has(e.child) && parentsOf.has(e.parent) && e.child !== e.parent) parentsOf.get(e.child).push(e.parent);
  // Longest path from a table with no parents; a cycle can't push a layer past the count.
  const layer = new Map(names.map((n) => [n, 0]));
  for (let pass = 0; pass < names.length; pass++) {
    let moved = false;
    for (const n of names) {
      const want = Math.min(names.length - 1, Math.max(0, ...parentsOf.get(n).map((p) => layer.get(p) + 1)));
      if (want > layer.get(n)) { layer.set(n, want); moved = true; }
    }
    if (!moved) break;
  }
  const layers = [];
  for (const n of [...names].sort()) (layers[layer.get(n)] ||= []).push(n);
  const filled = layers.filter(Boolean);
  // Barycenter ordering: each table near the average position of its parents.
  const pos = new Map();
  filled.forEach((l) => l.forEach((n, i) => pos.set(n, i)));
  for (let sweep = 0; sweep < 4; sweep++) {
    for (const l of filled.slice(1)) {
      const bary = (n) => { const ps = parentsOf.get(n); return ps.length ? ps.reduce((a, p) => a + pos.get(p), 0) / ps.length : pos.get(n); };
      l.sort((a, b) => bary(a) - bary(b) || a.localeCompare(b));
      l.forEach((n, i) => pos.set(n, i));
    }
  }
  return filled;
}

export function graphMap(nodes, edges, onPick, { boxW = 190, boxH = 44, gapX = 90, gapY = 18 } = {}) {
  if (!nodes.length) return null;
  const layers = layoutMap(nodes, edges);
  const tallest = Math.max(...layers.map((l) => l.length));
  const width = layers.length * (boxW + gapX) - gapX + 40;
  const height = tallest * (boxH + gapY) - gapY + 40;
  const at = new Map();
  layers.forEach((l, li) => {
    const offset = ((tallest - l.length) * (boxH + gapY)) / 2;
    l.forEach((n, i) => at.set(n, { x: 20 + li * (boxW + gapX), y: 20 + offset + i * (boxH + gapY) }));
  });
  const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, class: "chart graph", role: "img",
    "aria-label": `map of ${nodes.length} tables and ${edges.length} links` });
  const view = { x: 0, y: 0, w: width, h: height };
  const apply = () => svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
  svg.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const k = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
    const r = svg.getBoundingClientRect();
    const fx = (ev.clientX - r.left) / r.width;
    const fy = (ev.clientY - r.top) / r.height;
    const w = Math.min(width * 3, Math.max(width / 12, view.w * k));
    const hh = (w / view.w) * view.h;
    view.x += (view.w - w) * fx; view.y += (view.h - hh) * fy; view.w = w; view.h = hh;
    apply();
  }, { passive: false });
  let drag = null;
  svg.addEventListener("pointerdown", (ev) => { drag = { x: ev.clientX, y: ev.clientY, moved: false }; });
  svg.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    const r = svg.getBoundingClientRect();
    const dx = ((ev.clientX - drag.x) * view.w) / r.width;
    const dy = ((ev.clientY - drag.y) * view.h) / r.height;
    if (Math.abs(ev.clientX - drag.x) + Math.abs(ev.clientY - drag.y) > 3) drag.moved = true;
    view.x -= dx; view.y -= dy; drag.x = ev.clientX; drag.y = ev.clientY;
    apply();
  });
  const stop = () => { setTimeout(() => { drag = null; }, 0); };
  svg.addEventListener("pointerup", stop);
  svg.addEventListener("pointerleave", stop);
  const click = (kind, item) => (ev) => { if (drag?.moved) return; ev.stopPropagation(); onPick(kind, item); };

  for (const e of edges) {
    const p = at.get(e.parent);
    const c = at.get(e.child);
    if (!p || !c) continue;
    const x1 = p.x + boxW; const y1 = p.y + boxH / 2; const x2 = c.x; const y2 = c.y + boxH / 2;
    const back = x2 <= x1; // same layer or a cycle: loop around
    const d = back ? `M${x1},${y1} C${x1 + 60},${y1} ${x2 - 60},${y2} ${x2},${y2}`
      : `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
    const cls = `map__edge${e.kind === "declared" ? "" : " map__edge--inferred"}${e.status === "proposed" ? " map__edge--proposed" : ""}`;
    svg.append(s("g", { class: "graph__link", onclick: null },
      s("path", { d, class: "graph__hit" }), s("path", { d, class: cls }),
      tip(`${e.child}(${e.child_columns.join(", ")}) → ${e.parent} · ${e.kind === "declared" ? "foreign key" : `found, ${e.status}`}`)));
    svg.lastChild.addEventListener("click", click("edge", e));
  }
  for (const n of nodes) {
    const { x, y } = at.get(n.table);
    const open = Object.values(n.problems || {}).reduce((a, b) => a + b, 0);
    const worst = SEVERITIES.find((sv) => n.problems?.[sv]);
    const name = n.table.length > 26 ? `${n.table.slice(0, 25)}…` : n.table;
    const g = s("g", { class: `graph__node${n.in_source ? "" : " graph__node--outside"}`, tabindex: 0, role: "button",
      "aria-label": n.table },
    s("rect", { x, y, width: boxW, height: boxH, rx: 7, class: `map__box${n.health === null || n.health === undefined ? ""
      : n.health >= 85 ? " graph__box--good" : n.health >= 60 ? " graph__box--fair" : " graph__box--bad"}` }),
    s("text", { x: x + 10, y: y + 18, class: "map__text" }, name),
    s("text", { x: x + 10, y: y + 34, class: "chart__axis" },
      n.in_source ? `${compact(n.rows)} rows${n.health === null || n.health === undefined ? "" : ` · health ${Math.round(n.health)}`}` : "another database"),
    open ? s("g", {}, s("circle", { cx: x + boxW - 14, cy: y + 14, r: 8, fill: SEV_COLOR[worst] }),
      s("text", { x: x + boxW - 14, y: y + 17.5, "text-anchor": "middle", class: "graph__count" }, open > 99 ? "99+" : open)) : null,
    tip(`${n.table}${open ? ` · ${open} open problem${open === 1 ? "" : "s"}` : ""}`));
    g.addEventListener("click", click("node", n));
    g.addEventListener("keydown", (ev) => { if (ev.key === "Enter") onPick("node", n); });
    svg.append(g);
  }
  return svg;
}
