"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  lang: localStorage.getItem("lang") || null,
  view: "overview", range: 13, pf: "all", q: "", privacy: localStorage.getItem("privacy") === "1",
  config: null, summary: null, invoices: [], alerts: [], sources: null,
};

function t(key, vars = {}) {
  const dict = I18N[state.lang] || I18N.en;
  const s = dict[key] ?? I18N.en[key] ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${r.status} ${await r.text().catch(() => "")}`.trim());
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r.text();
}

// formatting

const locale = () => (state.lang === "tr" ? "tr-TR" : "en-GB");
function money(v, cur = state.config?.base_currency || "EUR", digits) {
  if (v == null) return "—";
  const d = digits ?? (Math.abs(v) >= 1000 ? 0 : 2);
  try {
    return new Intl.NumberFormat(locale(), { style: "currency", currency: cur, minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  } catch { return `${v.toFixed(d)} ${cur}`; }
}
const periodDate = (p) => new Date(+p.slice(0, 4), +p.slice(5, 7) - 1, 1);
const monthShort = (p) => new Intl.DateTimeFormat(locale(), { month: "short" }).format(periodDate(p));
const monthLong = (p) => new Intl.DateTimeFormat(locale(), { month: "long", year: "numeric" }).format(periodDate(p));
const monthName = (p) => new Intl.DateTimeFormat(locale(), { month: "long" }).format(periodDate(p));
const dayFmt = (iso, opts = { day: "numeric", month: "short", year: "numeric" }) => iso ? new Intl.DateTimeFormat(locale(), opts).format(new Date(iso)) : "—";
function ago(iso) {
  if (!iso) return "";
  const m = Math.max(0, (Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return t("ago.now");
  if (m < 60) return t("ago.m", { n: Math.round(m) });
  if (m < 48 * 60) return t("ago.h", { n: Math.round(m / 60) });
  return t("ago.d", { n: Math.round(m / 1440) });
}

// providers & colors: fixed slot per provider, never by rank

function pmeta(id) {
  const p = state.config?.providers?.[id];
  return { id, name: p?.name || id, cadence: p?.cadence || "irregular" };
}
function slot(id) {
  if (id === "other") return "var(--c0)";
  const known = state.config?.known || [];
  let i = known.indexOf(id);
  if (i < 0) i = known.length + Object.keys(state.config?.providers || {}).filter((k) => !known.includes(k) && k !== "other").indexOf(id);
  return `var(--c${(i % 8) + 1})`;
}
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v.replace(/^var\((.+)\)$/, "$1")).trim();
const mono = (id, cls = "mono", label) => `<span class="${cls}" style="background:${slot(id)}">${esc((label || pmeta(id).name)[0])}</span>`;
const pname = (inv) => inv.provider === "other" && inv.vendor ? inv.vendor : pmeta(inv.provider).name;

function statusBadge(s) {
  if (s === "failed") return `<span class="badge b-bad">✕ ${t("st.failed")}</span>`;
  if (s === "paid") return `<span class="badge b-ok">✓ ${t("st.paid")}</span>`;
  return `<span class="badge b-ok">✓ ${t("st.charged")}</span>`;
}

// shell

function applyStatic() {
  document.documentElement.lang = state.lang;
  $$("[data-t]").forEach((el) => (el.textContent = t(el.dataset.t)));
  $$("[data-t-title]").forEach((el) => (el.title = t(el.dataset.tTitle)));
  $("#q").placeholder = t("ui.search");
  $("#lang").textContent = state.lang === "tr" ? "TR" : "EN";
  $("#view-title").textContent = t(`nav.${state.view}`);
  $("#subtitle").textContent = state.config
    ? `${Object.values(state.summary?.providers || []).map((p) => p.name).join(" · ") || "cloudtab"} · ${state.config.base_currency} · ${dayFmt(new Date().toISOString(), { day: "numeric", month: "long", year: "numeric" })}`
    : "";
  document.body.classList.toggle("private", state.privacy);
  $("#privacy").setAttribute("aria-pressed", state.privacy);
  $("#privacy").textContent = state.privacy ? "◉" : "◌";
}

function go(view) {
  state.view = view;
  $$(".navbtn").forEach((b) => (b.dataset.view === view ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `v-${view}`));
  $("#view-title").textContent = t(`nav.${view}`);
  history.replaceState(null, "", `#${view}`);
}

let toastTimer;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("on"), 3200);
}

// overview

function renderOverview() {
  const s = state.summary;
  const el = $("#v-overview");
  if (!s || !s.providers.length) {
    el.innerHTML = `<div class="card empty">
      <div class="brand" style="justify-content:center;padding:0"><div class="logo">◎</div></div>
      <h2>${t("empty.title")}</h2><p>${t("empty.text")}</p>
      <div class="ways">
        <div class="card"><b>⤓ ${t("empty.upload")}</b><span class="muted">${t("empty.upload_t")}</span>
          <div class="actions"><button class="btn primary" data-act="upload">${t("ui.upload")}</button></div></div>
        <div class="card"><b>✉ ${t("empty.imap")}</b><span class="muted">${t("empty.imap_t")}</span></div>
        <div class="card"><b>↪ ${t("empty.forward")}</b><span class="muted">${t("empty.forward_t")}</span></div>
      </div></div>`;
    return;
  }
  const k = s.kpi;
  const openAlerts = state.alerts.filter((a) => !a.resolved_at);
  const top = openAlerts.sort((a, b) => (a.severity === "critical" ? -1 : 1) - (b.severity === "critical" ? -1 : 1))[0];
  const curPeriod = s.periods[s.periods.length - 1];
  const lastPeriod = s.periods[s.periods.length - 2];
  const delta = k.last.previous != null ? k.last.amount - k.last.previous : null;
  const splitTotal = k.current.split.reduce((a, b) => a + b.amount, 0) || 1;

  el.innerHTML = `
    ${top ? `<div class="banner info"><div class="bi" style="${top.severity === "critical" ? "background:color-mix(in srgb,var(--critical) 15%,transparent);color:var(--crit-text)" : ""}">!</div>
      <div><b>${esc(alertTitle(top))}</b><div class="meta">${esc(alertDetail(top))}</div></div>
      <button class="link go" data-goto="alerts">${t("banner.more")}</button></div>` : ""}
    <div class="grid hero mb">
      <div class="card">
        <div class="kpi-label">${t("kpi.this_month")} · ${esc(monthName(curPeriod))} ${k.current.estimated ? `<span class="est">${t("ui.estimated")}</span>` : ""}</div>
        <div class="big money num">${money(k.current.amount)}</div>
        <div class="kpi-sub">${t("kpi.so_far", { day: new Date().getDate(), month: esc(monthName(curPeriod)) })}</div>
        <div class="split">${k.current.split.map((x) => `<span style="width:${(x.amount / splitTotal) * 100}%;background:${slot(x.provider)}"></span>`).join("")}</div>
        <div class="split-legend">${k.current.split.map((x) => `<span class="k"><i class="sw" style="background:${slot(x.provider)}"></i>${esc(pmeta(x.provider).name)}</span>
          <span class="money num">${money(x.amount)}</span><span class="pct num">${Math.round((x.amount / splitTotal) * 100)}%</span>`).join("")}</div>
      </div>
      <div class="card">
        <div class="kpi-label">${t("kpi.last_month")} · ${esc(monthName(lastPeriod))} ${k.last.estimated ? `<span class="est">${t("ui.estimated")}</span>` : ""}</div>
        <div class="big money num">${money(k.last.amount)}</div>
        <div class="kpi-sub">${delta != null && Math.abs(delta) >= 0.01 ? `<span class="${delta > 0 ? "delta-up" : "delta-down"}">${delta > 0 ? "▲" : "▼"} <span class="money">${money(Math.abs(delta))}</span></span> ${t("kpi.vs", { month: esc(monthName(s.periods[s.periods.length - 3])) })}` : "&nbsp;"}</div>
        <svg class="spark" id="spark" width="100%" height="46" preserveAspectRatio="none"></svg>
        <div class="kpi-sub">${t("kpi.spark")}</div>
      </div>
      <div class="card">
        <div class="kpi-label">${k.year.months < 12 ? t("kpi.months", { n: k.year.months }) : t("kpi.year")}</div>
        <div class="big money num">${money(k.year.actual)}</div>
        <div class="kpi-sub">${t("kpi.avg", { amount: `<span class="money">${money(k.year.monthly_avg)}</span>`, n: k.year.months })}</div>
        <div style="margin-top:14px;font-size:12.5px;display:grid;gap:6px">
          <div style="display:flex;justify-content:space-between"><span class="muted">${t("kpi.recurring")}</span><span class="money num">${money(k.year.recurring)}</span></div>
          <div style="display:flex;justify-content:space-between"><span class="muted">${t("kpi.irregular")}</span><span class="money num">${money(k.year.irregular)}</span></div>
        </div>
      </div>
    </div>
    <div class="grid two mb">
      <div class="card">
        <div class="card-head">
          <div><h2>${t("chart.title")}</h2><div class="hint">${t("chart.hint")}</div></div>
          <div class="seg" role="group">
            <button aria-pressed="${state.range === 6}" data-range="6">${t("range.6")}</button>
            <button aria-pressed="${state.range === 13}" data-range="13">${t("range.13")}</button>
          </div>
        </div>
        <div class="legend" id="legend"></div>
        <div class="chart" id="chart"><div class="tip" id="tip"></div></div>
      </div>
      <div class="card">
        <h2>${t("up.title")}</h2><div class="hint">${t("up.hint")}</div>
        <ul class="upcoming">${renderUpcoming(s.upcoming)}</ul>
      </div>
    </div>
    <div class="grid three mb">${s.providers.map(renderProviderCard).join("")}</div>
    <div class="grid two">
      <div class="card where">
        <h2>${t("where.title")}</h2><div class="hint">${t("where.hint")}</div>
        ${renderBreakdown(s.breakdown)}
      </div>
      <div class="card">
        <h2>${t("nav.alerts")}</h2><div class="hint">&nbsp;</div>
        <ul class="alerts">${renderAlertItems(state.alerts.slice(0, 4), true)}</ul>
        ${state.alerts.length > 4 ? `<button class="link" data-goto="alerts">${t("ui.more")}</button>` : ""}
      </div>
    </div>`;
  renderSpark();
  renderChart();
}

function renderUpcoming(items) {
  if (!items.length) return `<li><span></span><span class="muted">${t("up.none")}</span></li>`;
  return items.slice(0, 5).map((u) => {
    const d = new Date(u.date);
    const name = u.vendor || pmeta(u.provider).name;
    const title = u.kind === "monthly"
      ? t("up.monthly", { name: esc(name), month: esc(monthName(u.period)) })
      : t("up.yearly", { name: esc(name) });
    const sub = u.failed_before ? `<span style="color:var(--warn-text)">⚠ ${t("up.failed")}</span>`
      : u.kind === "monthly" ? t("up.every") : t("up.yearly_sub", { date: dayFmt(addYears(u.date, -1)) });
    return `<li><div class="cal"><div class="m">${esc(dayFmt(u.date, { month: "short" }))}</div><div class="d">${d.getDate()}</div></div>
      <div><div class="up-title">${mono(u.provider, "mini-mono", name)}${title}</div><div class="up-sub">${sub}</div></div>
      <div class="up-amt"><span class="money num">${money(u.amount)}</span>${u.estimated ? `<div><span class="est">${t("ui.estimated")}</span></div>` : ""}</div></li>`;
  }).join("");
}
const addYears = (iso, n) => { const d = new Date(iso); d.setFullYear(d.getFullYear() + n); return d.toISOString(); };

function renderProviderCard(p) {
  const vals = p.spark;
  const max = Math.max(...vals, 0.01);
  const bars = vals.map((v, j) => `<rect x="${j * 10}" y="${28 - (v / max) * 26}" width="7" height="${Math.max((v / max) * 26, v > 0 ? 1.5 : 0.8)}" rx="1.5" fill="${css(slot(p.id))}" opacity="${v > 0 ? (j === vals.length - 1 ? 1 : 0.55) : 0.2}"/>`).join("");
  const last = p.last;
  return `<div class="card prov-card" data-inv="${last.id}" style="cursor:pointer">
    <div class="top">${mono(p.id)}<div><div class="name">${esc(p.name)}</div><div class="src">${t("prov.count", { n: p.count })}</div></div></div>
    <div class="amt money num">${money(last.base)}</div>
    <div class="foot"><span>${t("prov.last", { month: esc(monthName(last.period)) })}</span>${statusBadge(last.status)}</div>
    <svg viewBox="0 0 118 30" width="100%" height="34" style="margin-top:10px" preserveAspectRatio="none" aria-hidden="true">${bars}</svg>
  </div>`;
}

function renderBreakdown(rows) {
  if (!rows.length) return `<div class="muted">${t("ui.none")}</div>`;
  const top = rows.slice(0, 7);
  const max = Math.max(...top.map((r) => r.amount));
  return top.map((r) => `<div class="row"><div class="lbl">${esc(r.label || t("where.unitemized", { name: pmeta(r.provider).name }))}<small>${esc(pmeta(r.provider).name)}</small></div>
    <div class="bar"><span style="width:${(r.amount / max) * 100}%;background:${slot(r.provider)}"></span></div>
    <div class="v money num">${money(r.amount)}<div class="muted" style="font-size:11px;font-weight:400">${r.share}%</div></div></div>`).join("")
    + (state.summary.breakdown.length > 4 ? `<div class="hint" style="margin:10px 0 0">${t("where.rules")}</div>` : "");
}

function renderSpark() {
  const svg = $("#spark");
  if (!svg) return;
  const W = 300, H = 46;
  const vals = state.summary.totals.slice(-13, -1);
  const max = Math.max(...vals), min = Math.min(...vals) * 0.9;
  const span = max - min || 1;
  const pts = vals.map((v, j) => [(j / Math.max(vals.length - 1, 1)) * (W - 8) + 4, H - 6 - ((v - min) / span) * (H - 14)]);
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const c = css("var(--accent)");
  const last = pts[pts.length - 1];
  svg.innerHTML = `<polyline points="${pts.map((p) => p.join(",")).join(" ")}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`
    + `<circle cx="${last[0]}" cy="${last[1]}" r="4" fill="${c}" stroke="${css("var(--surface)")}" stroke-width="2"/>`;
}

function niceScale(v) {
  if (v <= 0) return { max: 1, step: 0.25 };
  const raw = v / 4, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((s) => s * mag).find((s) => s >= raw);
  return { max: Math.ceil(v / step) * step, step };
}

function renderChart() {
  const el = $("#chart"), tip = $("#tip"), s = state.summary;
  if (!el) return;
  const n = s.periods.length;
  const idx = [...Array(n).keys()].slice(-state.range);
  const order = s.providers.map((p) => p.id);
  const W = 660, H = 270, m = { t: 22, r: 6, b: 28, l: 52 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const { max, step } = niceScale(Math.max(...idx.map((i) => s.totals[i]), 0));
  const y = (v) => m.t + ph - (v / max) * ph;
  const band = pw / idx.length, bw = Math.min(30, band * 0.56);
  let out = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t("chart.title"))}"><defs>`;
  order.forEach((p) => {
    out += `<pattern id="hatch-${esc(p)}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
      <rect width="6" height="6" fill="${css(slot(p))}" opacity=".28"/><line x1="0" y1="0" x2="0" y2="6" stroke="${css(slot(p))}" stroke-width="2.4"/></pattern>`;
  });
  out += "</defs>";
  const cur = state.config.base_currency;
  for (let v = 0; v <= max + 1e-9; v += step) {
    const yy = y(v);
    out += `<line x1="${m.l}" x2="${W - m.r}" y1="${yy}" y2="${yy}" stroke="${css("var(--grid)")}"/>`;
    out += `<text x="${m.l - 8}" y="${yy + 4}" text-anchor="end" font-size="11" fill="${css("var(--ink-2)")}" class="money">${esc(money(v, cur, step < 1 ? 2 : 0))}</text>`;
  }
  const lastClosed = n - 2;
  idx.forEach((i, k) => {
    const cx = m.l + band * k + band / 2, x = cx - bw / 2;
    let acc = 0;
    const segs = order.map((p) => ({ p, v: s.series[p][i], est: s.estimated[p][i] })).filter((d) => d.v > 0);
    segs.forEach((d, j) => {
      const bot = y(acc) - (j > 0 ? 2 : 0), top = y(acc + d.v);
      const h = Math.max(bot - top, 1.5), yy = bot - h, r = j === segs.length - 1 ? Math.min(4, h / 2) : 0;
      const fill = d.est ? `url(#hatch-${esc(d.p)})` : css(slot(d.p));
      out += `<path d="M${x},${bot} V${yy + r} Q${x},${yy} ${x + r},${yy} H${x + bw - r} Q${x + bw},${yy} ${x + bw},${yy + r} V${bot} Z" fill="${fill}"/>`;
      acc += d.v;
    });
    const isCur = i === n - 1;
    out += `<text x="${cx}" y="${H - 9}" text-anchor="middle" font-size="11" fill="${css(isCur ? "var(--ink)" : "var(--ink-2)")}" font-weight="${isCur ? 600 : 400}">${esc(monthShort(s.periods[i]))}</text>`;
    if (i === lastClosed && acc > 0) out += `<text x="${cx}" y="${y(acc) - 7}" text-anchor="middle" font-size="11" font-weight="650" fill="${css("var(--ink)")}" class="money">${esc(money(acc))}</text>`;
    out += `<rect class="hit" x="${m.l + band * k}" y="${m.t}" width="${band}" height="${ph}" fill="transparent" data-i="${i}"/>`;
  });
  out += "</svg>";
  el.querySelector("svg")?.remove();
  el.insertAdjacentHTML("afterbegin", out);
  $$(".hit", el).forEach((r) => {
    r.addEventListener("mousemove", (e) => {
      const i = +r.dataset.i;
      const rows = order.filter((p) => s.series[p][i] > 0);
      tip.innerHTML = `<div class="t">${esc(monthLong(s.periods[i]))}</div>`
        + rows.map((p) => `<div class="row"><span><i class="sw" style="background:${slot(p)}"></i>${esc(pmeta(p).name)}${s.estimated[p][i] ? ` <span class="est">${t("ui.estimated")}</span>` : ""}</span><span class="money num">${money(s.series[p][i])}</span></div>`).join("")
        + `<div class="row tot"><span>${t("chart.total")}</span><span class="money num">${money(s.totals[i])}</span></div>`;
      const b = el.getBoundingClientRect();
      let lx = e.clientX - b.left + 16;
      if (lx + 200 > b.width) lx = e.clientX - b.left - 206;
      tip.style.left = `${lx}px`;
      tip.style.top = `${Math.max(0, e.clientY - b.top - 40)}px`;
      tip.style.opacity = 1;
    });
    r.addEventListener("mouseleave", () => (tip.style.opacity = 0));
  });
  const anyEst = order.some((p) => s.estimated[p].some(Boolean));
  $("#legend").innerHTML = order.map((p) => `<span><i class="sw" style="background:${slot(p)}"></i>${esc(pmeta(p).name)}</span>`).join("")
    + (anyEst ? `<span><i class="sw" style="background:repeating-linear-gradient(45deg,var(--ink-3) 0 2px,transparent 2px 5px)"></i>${t("chart.estimate")}</span>` : "");
}

// invoices

function renderInvoices() {
  const ids = [...new Set(state.invoices.map((v) => v.provider))];
  $("#pchips").innerHTML = [["all", t("ui.all")], ...ids.map((k) => [k, pmeta(k).name])].map(([k, n]) =>
    `<button class="chip" data-pf="${esc(k)}" aria-pressed="${state.pf === k}">${k !== "all" ? `<i class="sw" style="background:${slot(k)}"></i>` : ""}${esc(n)}</button>`).join(" ");
  const q = state.q.toLowerCase();
  const rows = state.invoices.filter((v) => (state.pf === "all" || v.provider === state.pf)
    && (!q || [v.number, monthLong(v.period), pname(v), v.period].join(" ").toLowerCase().includes(q)));
  $("#inv-body").innerHTML = rows.map((v) => `
    <tr data-inv="${v.id}"><td>${esc(monthLong(v.period))}</td>
      <td><span class="pcell">${mono(v.provider, "mini-mono", pname(v))}${esc(pname(v))}</span>${v.confidence === "low" ? `<span class="low">${t("st.low")}</span>` : ""}</td>
      <td class="muted num">${esc(v.number || "—")}</td><td>${statusBadge(v.status)}</td>
      <td class="pdf">${esc(dayFmt(v.issued_on))}</td>
      <td class="r muted num">${money(v.total, v.currency)}</td><td class="r money num" style="font-weight:650">${money(v.base)}</td></tr>`).join("")
    || `<tr><td colspan="7" class="muted" style="text-align:center;padding:30px">${t("inv.empty")}</td></tr>`;
  $("#inv-count").textContent = state.invoices.length || "";
}

async function openDrawer(id) {
  const v = await api(`/api/invoices/${id}`);
  const docs = v.documents;
  const pdf = docs.find((d) => d.kind === "pdf"), mail = docs.find((d) => d.kind === "email");
  const diff = v.previous && v.base != null && v.previous.base != null ? v.base - v.previous.base : null;
  const lineSum = v.lines.reduce((a, l) => a + parseFloat(l.amount), 0);
  const timeline = [
    ...docs.map((d) => ({ at: d.received_at, icon: d.kind === "pdf" ? "▤" : "✉", tone: "n", text: t("tl.received", { kind: t(`tl.${d.kind}`) }) + (d.subject ? ` — ${d.subject}` : "") })),
    ...v.events.map((e) => ({ at: e.occurred_at, icon: e.kind === "paid" ? "✓" : "!", tone: e.kind === "paid" ? "g" : e.kind === "card_expired" ? "w" : "c",
      text: t(`ev.${e.kind}`) + (e.resolved_at ? ` · ${t("ev.resolved")}` : "") })),
  ].sort((a, b) => a.at.localeCompare(b.at));
  if (v.status === "paid") timeline.push({ at: "", icon: "✓", tone: "g", text: t("st.paid") });
  const tone = { n: ["var(--surface-3)", "var(--ink-2)"], c: ["color-mix(in srgb,var(--critical) 15%,transparent)", "var(--crit-text)"],
    w: ["color-mix(in srgb,var(--warning) 22%,transparent)", "var(--warn-text)"], g: ["color-mix(in srgb,var(--good) 15%,transparent)", "var(--good-text)"] };
  const cur = v.currency;
  $("#drawer").innerHTML = `
    <div class="dh"><div class="row1"><div class="title">${mono(v.provider, "mono", pname(v))}<div>${esc(pname(v))}<div class="muted" style="font-size:12.5px;font-weight:400">${esc(monthLong(v.period))}</div></div></div>
      <button class="close" id="dclose" aria-label="${t("ui.close")}">✕</button></div></div>
    <div class="db">
      <div style="display:flex;justify-content:space-between;align-items:center"><div class="amount money num">${money(v.base)}</div>${statusBadge(v.status)}</div>
      ${cur !== state.config.base_currency ? `<div class="orig">${t("d.original", { amount: `<span class="money">${money(v.total, cur)}</span>`, date: dayFmt(v.issued_on) })}</div>` : ""}
      ${v.confidence === "low" ? `<div class="orig" style="color:var(--warn-text);margin-top:6px">⚠ ${t("d.low")}</div>` : ""}
      <div class="facts">
        <div><small>${t("d.number")}</small><span class="num">${esc(v.number || "—")}</span></div>
        <div><small>${t("d.issued")}</small><span class="num">${esc(dayFmt(v.issued_on))}</span></div>
        <div><small>${t("d.vs_prev")}</small>${diff != null ? `<span class="money num">${diff >= 0 ? "+" : "−"}${money(Math.abs(diff))}</span>` : "—"}</div>
        <div><small>${t("d.account")}</small><span class="num">${esc(v.account || "—")}</span></div>
      </div>
      <div class="sect">${t("d.lines")}</div>
      ${v.lines.length ? `<table class="lines"><tbody>
        ${v.lines.map((l) => `<tr><td>${esc(l.description)}${l.grp ? `<div class="muted" style="font-size:11.5px">${esc(l.grp)}${l.quantity && l.unit ? ` · ${esc(+l.quantity)} ${esc(l.unit)}` : ""}</div>` : ""}</td><td class="r money num">${money(parseFloat(l.amount), cur)}</td></tr>`).join("")}
        ${v.tax != null && parseFloat(v.tax) > 0 ? `<tr><td class="muted">${t("d.tax")}</td><td class="r money num">${money(parseFloat(v.tax), cur)}</td></tr>` : ""}
        <tr class="total"><td>${t("d.total")}</td><td class="r money num">${money(v.total, cur)}</td></tr>
      </tbody></table>` : `<div class="muted" style="font-size:13px">${t("d.no_lines")}</div>`}
      <div class="sect">${t("d.timeline")}</div>
      <ul class="tl">${timeline.map((x) => `<li><span class="w">${x.at ? esc(dayFmt(x.at, { day: "numeric", month: "short" })) : ""}</span><span class="c" style="background:${tone[x.tone][0]};color:${tone[x.tone][1]}">${x.icon}</span><span>${esc(x.text)}</span></li>`).join("")}</ul>
      ${docs.length ? `<div class="sect">${t("d.docs")}</div>
      <div class="preview">
        <div class="ph" role="tablist">
          ${pdf ? `<button class="tab" role="tab" aria-selected="true" data-tab="pdf">▤ ${t("d.pdf")}</button>` : ""}
          ${mail ? `<button class="tab" role="tab" aria-selected="${!pdf}" data-tab="mail">✉ ${t("d.email")}</button>` : ""}
          <span style="flex:1"></span>
          <a class="tab" id="dl" href="#" download>${t("d.download")} ↓</a>
        </div>
        <div class="pb" id="pbody"></div>
      </div>` : ""}
      <div class="actions">
        ${v.status === "failed" ? `<button class="btn primary" id="mark-paid">✓ ${t("d.mark_paid")}</button>` : ""}
        <button class="btn danger" id="del-inv">${t("d.delete")}</button>
      </div>
    </div>`;
  const showDoc = async (kind) => {
    const doc = kind === "pdf" ? pdf : mail;
    $$("[data-tab]").forEach((x) => x.setAttribute("aria-selected", x.dataset.tab === kind));
    $("#dl").href = `/api/documents/${doc.id}?download=true`;
    const pb = $("#pbody");
    if (kind === "pdf") {
      pb.innerHTML = `<iframe class="pdf-frame" src="/api/documents/${doc.id}" title="PDF"></iframe>`;
    } else {
      pb.innerHTML = `<div class="mail"></div>`;
      $(".mail", pb).textContent = await api(`/api/documents/${doc.id}/text`);
    }
  };
  $$("[data-tab]").forEach((b) => b.addEventListener("click", () => showDoc(b.dataset.tab)));
  if (pdf || mail) showDoc(pdf ? "pdf" : "mail");
  $("#dclose").addEventListener("click", closeDrawer);
  $("#mark-paid")?.addEventListener("click", async () => { await api(`/api/invoices/${id}/paid`, { method: "POST" }); closeDrawer(); await load(); });
  $("#del-inv").addEventListener("click", async () => {
    if (!confirm(t("d.confirm_delete"))) return;
    await api(`/api/invoices/${id}`, { method: "DELETE" });
    closeDrawer();
    await load();
  });
  document.body.classList.add("open");
}
function closeDrawer() { document.body.classList.remove("open"); }

// alerts

function alertTitle(a) { return t(`al.${a.kind}`, a.params || {}); }
function alertDetail(a) {
  const key = { payment_failed: "payment", past_due: "payment", card_expired: "payment", missing: "missing", spike: "spike", stale: "stale" }[a.kind];
  return key ? t(`al.d.${key}`) : "";
}
function renderAlertItems(list, compact = false) {
  if (!list.length) return `<li><div class="ai ok">✓</div><div class="t">${t("al.empty")}</div><span></span></li>`;
  return list.map((a) => {
    const open = !a.resolved_at;
    const cls = !open ? "ok" : a.severity === "critical" ? "crit" : "warn";
    return `<li><div class="ai ${cls}">${!open ? "✓" : a.severity === "critical" ? "✕" : "!"}</div>
      <div><div class="t">${esc(alertTitle(a))}</div>${compact ? "" : `<div class="d">${esc(alertDetail(a))}</div>`}</div>
      <div style="text-align:right"><span class="badge ${open ? (a.severity === "critical" ? "b-bad" : "b-warn") : "b-ok"}">${open ? t("al.open") : t("al.resolved")}</span>
        <div class="muted" style="font-size:12px;margin-top:4px">${esc(dayFmt(a.opened_at, { day: "numeric", month: "short" }))}</div>
        ${open && !compact ? `<button class="btn" style="margin-top:6px" data-dismiss="${a.id}">${t("al.dismiss")}</button>` : ""}</div></li>`;
  }).join("");
}
function renderAlerts() {
  $("#alert-list").innerHTML = renderAlertItems(state.alerts);
  const n = state.alerts.filter((a) => !a.resolved_at).length;
  $("#alert-count").hidden = !n;
  $("#alert-count").textContent = n;
}

// sources

function sourceState(name, enabled) {
  if (!enabled) return `<span class="badge b-neutral">${t("src.off")}</span>`;
  const s = state.sources.sources[name];
  if (!s) return `<span class="badge b-neutral">${t("src.waiting")}</span>`;
  if (s.last_error && (!s.last_ok_at || s.last_error_at > s.last_ok_at))
    return `<span class="badge b-bad" title="${esc(s.last_error)}">✕ ${t("src.err", { ago: ago(s.last_error_at) })}</span>`;
  return `<span class="badge b-ok">✓ ${t("src.ok", { ago: ago(s.last_ok_at) })}</span>`;
}
function renderSources() {
  const s = state.sources;
  const rows = [
    ["imap", t("src.imap"), t("src.imap_w", { folder: s.imap.folder }), s.imap.enabled],
    ["webhook", t("src.webhook"), t("src.webhook_w"), s.webhook],
    ["fx", t("src.fx"), t("src.fx_w"), s.fx],
  ];
  const docStatus = (st) => {
    const cls = { parsed: "b-ok", unrecognized: "b-warn", error: "b-bad" }[st] || "b-neutral";
    return `<span class="badge ${cls}">${t(`doc.${st}`)}</span>`;
  };
  $("#v-sources").innerHTML = `
    <div class="card mb">
      <h2>${t("src.title")}</h2><div class="hint">${t("src.hint")}</div>
      <table class="src-table"><thead><tr><th>${t("src.name")}</th><th>${t("src.what")}</th><th>${t("src.state")}</th></tr></thead><tbody>
        ${rows.map(([k, n, w, en]) => `<tr><td>${esc(n)}</td><td class="muted">${esc(w)}</td><td>${sourceState(k, en)}</td></tr>`).join("")}
        <tr><td>${t("src.upload")}</td><td class="muted">${t("src.upload_w")}</td><td><button class="btn" data-act="upload">${t("ui.upload")}</button></td></tr>
      </tbody></table>
    </div>
    <div class="card">
      <div class="card-head"><div><h2>${t("src.recent")}</h2><div class="hint">${t("src.recent_hint")}</div></div>
        <button class="btn" id="reparse">${t("src.reparse")}</button></div>
      <table><tbody>${s.recent.map((d) => `<tr><td class="muted num" style="white-space:nowrap">${esc(dayFmt(d.received_at))}</td>
        <td>${d.kind === "email" ? `<a href="/api/documents/${d.id}/text" target="_blank" rel="noopener">${esc(d.subject || d.filename)}</a>` : esc(d.filename)}<div class="muted" style="font-size:12px">${esc(d.sender || d.via)}</div></td>
        <td>${d.provider ? esc(pmeta(d.provider).name) : ""}</td><td class="r">${docStatus(d.status)}</td></tr>`).join("")
        || `<tr><td class="muted">${t("ui.none")}</td></tr>`}</tbody></table>
    </div>`;
  $("#reparse").addEventListener("click", async (e) => {
    e.target.disabled = true;
    const r = await api("/api/reparse", { method: "POST" });
    toast(t("src.reparsed", { n: r.reparsed }));
    await load();
  });
}

function renderFresh() {
  const s = state.sources;
  if (!s) return;
  const items = [];
  if (s.imap.enabled) items.push(["imap", "IMAP"]);
  if (s.webhook) items.push(["webhook", "Webhook"]);
  if (s.fx) items.push(["fx", t("src.fx")]);
  $("#fresh").innerHTML = items.length ? items.map(([k, n]) => {
    const src = s.sources[k];
    const bad = src?.last_error && (!src.last_ok_at || src.last_error_at > src.last_ok_at);
    const when = bad ? src.last_error_at : src?.last_ok_at;
    return `<div><span><span class="${bad ? "dot-bad" : src ? "dot-ok" : "dot-off"}"></span>${esc(n)}</span><span>${when ? esc(ago(when)) : "—"}</span></div>`;
  }).join("") : `<div class="muted">${t("fresh.none")}</div>`;
}

// data

async function load() {
  const [config, summary, invoices, alerts, sources] = await Promise.all([
    state.config ? Promise.resolve(state.config) : api("/api/config"),
    api("/api/summary"), api("/api/invoices"), api("/api/alerts"), api("/api/sources"),
  ]);
  Object.assign(state, { config, summary, invoices, alerts, sources });
  if (!state.lang) state.lang = config.language === "tr" ? "tr" : "en";
  renderAll();
}
function renderAll() {
  applyStatic();
  renderOverview();
  renderInvoices();
  renderAlerts();
  renderSources();
  renderFresh();
}

async function uploadFiles(files) {
  if (!files.length) return;
  const fd = new FormData();
  [...files].forEach((f) => fd.append("files", f));
  try {
    const res = await api("/api/upload", { method: "POST", body: fd });
    toast(t("toast.uploaded", { n: res.filter((r) => !r.duplicate).length }));
    await load();
  } catch (e) { toast(t("toast.failed", { msg: e.message })); }
}

// events

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-goto],[data-range],[data-pf],[data-inv],[data-dismiss],[data-act],.navbtn");
  if (!el) return;
  if (el.classList.contains("navbtn")) return go(el.dataset.view);
  if (el.dataset.goto) return go(el.dataset.goto);
  if (el.dataset.range) { state.range = +el.dataset.range; $$("[data-range]").forEach((b) => b.setAttribute("aria-pressed", b === el)); return renderChart(); }
  if (el.dataset.pf) { state.pf = el.dataset.pf; return renderInvoices(); }
  if (el.dataset.inv) return openDrawer(el.dataset.inv);
  if (el.dataset.act === "upload") return $("#file").click();
  if (el.dataset.dismiss) return api(`/api/alerts/${el.dataset.dismiss}/dismiss`, { method: "POST" }).then(load);
});
$("#upload-btn").addEventListener("click", () => $("#file").click());
$("#file").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });
$("#sync-btn").addEventListener("click", async (e) => {
  e.currentTarget.disabled = true;
  try { const r = await api("/api/sync", { method: "POST" }); toast(t("toast.synced", { n: r.new })); await load(); }
  catch (err) { toast(t("toast.failed", { msg: err.message })); }
  finally { $("#sync-btn").disabled = false; }
});
$("#q").addEventListener("input", (e) => { state.q = e.target.value; renderInvoices(); });
$("#privacy").addEventListener("click", () => { state.privacy = !state.privacy; localStorage.setItem("privacy", state.privacy ? "1" : "0"); applyStatic(); });
$("#lang").addEventListener("click", () => { state.lang = state.lang === "tr" ? "en" : "tr"; localStorage.setItem("lang", state.lang); renderAll(); });
$("#theme").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("theme", root.dataset.theme);
  renderAll();
});
$("#dbg").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

let dragDepth = 0;
window.addEventListener("dragenter", (e) => { if (e.dataTransfer?.types?.includes("Files")) { dragDepth++; $("#dropzone").classList.add("on"); } });
window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#dropzone").classList.remove("on"); } });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; $("#dropzone").classList.remove("on"); uploadFiles(e.dataTransfer.files); });

if (localStorage.getItem("theme")) document.documentElement.dataset.theme = localStorage.getItem("theme");
const initial = location.hash.slice(1);
load().then(() => { if (["overview", "invoices", "alerts", "sources"].includes(initial)) go(initial); })
  .catch((e) => { document.querySelector("main").insertAdjacentHTML("afterbegin", `<div class="banner">${esc(e.message)}</div>`); });
