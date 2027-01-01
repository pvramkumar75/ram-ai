"use strict";
// Token arrives in the URL fragment (never sent to servers / logged) and lives only in sessionStorage.
if (location.hash.startsWith("#token=")) { sessionStorage.setItem("t", location.hash.slice(7)); history.replaceState(null, "", location.pathname); }
let TOKEN = sessionStorage.getItem("t") || "";
const $ = s => document.querySelector(s);
const IC = n => `<svg class="i" aria-hidden="true"><use href="icons.svg#${n}"/></svg>`;   // Lucide icons from icons.svg
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toast = (m, ms = 3000) => { const t = $("#toast"); t.textContent = m; t.style.display = "block"; clearTimeout(toast._t); toast._t = setTimeout(() => t.style.display = "none", ms); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function refreshToken() {
  try { const r = await fetch("/bootstrap", { cache: "no-store" }); if (r.ok) { TOKEN = (await r.json()).token; sessionStorage.setItem("t", TOKEN); tokenBad = false; return true; } } catch { }
  return false;
}
async function api(path, method = "GET", body, raw, retried) {
  const r = await fetch("/api" + path, { method, cache: "no-store", headers: { "X-RAM-Token": TOKEN, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (r.status === 401 && !retried && await refreshToken()) return api(path, method, body, raw, true);
  if (raw) return r;
  let d = null; try { d = await r.json(); } catch { }
  if (!r.ok) throw new Error((d && d.detail) || r.statusText);
  return d;
}

var S = null, devices = [], tokenBad = false;
const remoteSel = () => { const id = $("#device").value; const d = devices.find(x => x.id === id); return d && !d.this_pc ? d : null; };

// ---------------------------------------------------------------- Markdown (safe) for agent replies
const CHECK_RE = /^[\s#*_>]*needs your check[\s:*_]*$/i;
function md(src) {
  const inline = s => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/__([^_]+)__/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  const lines = String(src ?? "").replace(/\r/g, "").split("\n");
  let out = "", i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) { let buf = []; i++; while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]); i++; out += `<pre>${esc(buf.join("\n"))}</pre>`; continue; }
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const rows = []; while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      const cells = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      const body = rows.filter(r => !/^[\s|:-]+$/.test(r));
      const save = body.length > 2 ? `<button type="button" class="more csv">${IC("download")}Save for Excel</button>` : "";
      out += `<div class="tbl">${save}<div class="tbl-x"><table>` + body.map((r, k) => "<tr>" + cells(r).map(c => k === 0 ? `<th scope="col">${inline(c)}</th>` : `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</table></div></div>";
      continue;
    }
    if (CHECK_RE.test(l)) {   // "NEEDS YOUR CHECK:" + bullets "problem => next step"
      const its = []; i++;
      while (i < lines.length && (!lines[i].trim() || /^\s*([-*•]|\d+[.)])\s+/.test(lines[i]))) { if (lines[i].trim()) its.push(lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, "")); else if (its.length) break; i++; }
      if (its.length) out += `<section class="check"><div class="check-h">${IC("triangle-alert")}Needs your check</div>` + its.map(t => {
        const [what, next] = t.split(/\s*=>\s*/); const plain = x => x.replace(/[*_`]/g, "").trim();
        return `<div class="check-i"><div>${inline(what)}</div>${next ? `<button type="button" class="ghost act" data-ask="${esc(plain(next).replace(/[.\s]+$/, "") + ". About: " + plain(what))}">${esc(plain(next).replace(/[.\s]+$/, ""))}</button>` : ""}</div>`;
      }).join("") + "</section>";
      continue;
    }
    if (/^\s*([-*•]|\d+[.)])\s+/.test(l)) {
      const ordered = /^\s*\d+[.)]\s+/.test(l); const items = [];
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*•]|\d+[.)])\s+/, ""));
      out += (ordered ? "<ol>" : "<ul>") + items.map(t => `<li>${inline(t)}</li>`).join("") + (ordered ? "</ol>" : "</ul>");
      continue;
    }
    const h = l.match(/^#{1,6}\s+(.*)$/);
    if (h) { out += `<p class="h">${inline(h[1])}</p>`; i++; continue; }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(l) || !l.trim()) { i++; continue; }
    const para = []; while (i < lines.length && lines[i].trim() && !(para.length && CHECK_RE.test(lines[i])) && !/^(```|#{1,6}\s|\s*\||\s*([-*•]|\d+[.)])\s+)/.test(lines[i])) para.push(lines[i++]);
    const lead = !out && para.length === 1 && para[0].length <= 160;   // the outcome, in one line
    out += `<p${lead ? ' class="lead"' : ""}>${para.map(inline).join("<br>")}</p>`;
  }
  return out;
}

// ---------------------------------------------------------------- tabs
function showView(v) {
  for (const x of ["main", "sched", "hist", "set"]) { $("#view-" + x).classList.toggle("hidden", x !== v); const b = $("#tab-" + x); b.classList.toggle("active", x === v); if (x === v) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); }
}
for (const v of ["main", "sched", "hist", "set"]) $("#tab-" + v).onclick = () => {
  showView(v);
  if (v === "hist") loadHistory(); if (v === "set") renderSettings(); if (v === "sched") loadSchedules();
};

// ---------------------------------------------------------------- schedules
(function initSchedForm() {
  const days = $("#sc-days"); days.innerHTML = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map(d => `<label class="inline"><input type="checkbox" value="${d}"> ${d[0].toUpperCase() + d.slice(1)}</label>`).join(" ");
  const kind = $("#sc-kind");
  const sync = () => {
    const k = kind.value;
    $("#sc-date").classList.toggle("hidden", k !== "once"); $("#sc-days").classList.toggle("hidden", k !== "weekly");
    $("#sc-dom").classList.toggle("hidden", k !== "monthly"); $("#sc-every").classList.toggle("hidden", k !== "interval");
    $("#sc-time").classList.toggle("hidden", k === "interval");
    $("#sc-until-wrap").classList.toggle("hidden", k !== "hourly");
  };
  kind.onchange = sync; sync();
  const d = new Date(Date.now() + 86400000); $("#sc-date").value = d.toISOString().slice(0, 10);
  $("#sc-add").onclick = async () => {
    const msg = $("#sc-msg");
    const body = { title: $("#sc-title").value.trim(), instruction: $("#sc-ins").value.trim(), kind: kind.value, time: $("#sc-time").value,
      date: $("#sc-date").value, until: $("#sc-until").value, days: [...days.querySelectorAll("input:checked")].map(x => x.value), day_of_month: +$("#sc-dom").value,
      every_minutes: +$("#sc-every").value, allowed: $("#sc-allowed").value };
    if (body.instruction.length < 10) { msg.className = "msg err"; msg.textContent = "Describe what it should do."; return; }
    const before = editing ? editing.allowed.join(", ") : "";
    if (body.allowed && body.allowed !== before && !confirm("This schedule may send to: " + body.allowed + "\nwithout asking you each time. OK?")) return;
    try {
      const r = editing ? await api(`/schedules/${editing.id}`, "PUT", body) : await api("/schedules", "POST", body);
      msg.className = "msg ok";
      msg.textContent = editing ? `Saved “${r.title}”: ${r.when}.${r.enabled ? " Next run: " + r.next_run_text + "." : " It is paused."}` : `Scheduled “${r.title}”: ${r.when}. First run: ${r.next_run_text}.`;
      stopEditing(); loadSchedules();
    }
    catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
  };
  $("#sc-cancel").onclick = () => { stopEditing(); $("#sc-msg").textContent = ""; };
  $("#sc-auto").onchange = async e => { try { const r = await api("/autostart", "POST", { enabled: e.target.checked }); toast(r.enabled ? "RAM AI will start when you sign in to Windows" : "Autostart off"); } catch (x) { toast(x.message); } };
})();

// editing reuses the form at the top: fill it with the schedule, save with the same button
let editing = null;
function editSchedule(s) {
  editing = s;
  const sp = s.spec;
  $("#sc-title").value = s.title; $("#sc-ins").value = s.instruction; $("#sc-allowed").value = s.allowed.join(", ");
  $("#sc-kind").value = sp.kind; $("#sc-time").value = (sp.time || "09:00").padStart(5, "0"); $("#sc-until").value = (sp.until || "18:00").padStart(5, "0");
  if (sp.date) $("#sc-date").value = sp.date;
  $("#sc-dom").value = sp.day_of_month || 1; $("#sc-every").value = sp.every_minutes || 60;
  document.querySelectorAll("#sc-days input").forEach(x => x.checked = (sp.days || []).includes(x.value));
  $("#sc-kind").onchange();
  $("#sc-head").textContent = "Edit schedule"; $("#sc-add").innerHTML = IC("check") + "Save changes"; $("#sc-cancel").classList.remove("hidden"); $("#sc-msg").textContent = "";
  $("#sc-head").scrollIntoView({ behavior: "smooth", block: "start" }); $("#sc-title").focus({ preventScroll: true });
}
function stopEditing() {
  editing = null;
  $("#sc-title").value = ""; $("#sc-ins").value = ""; $("#sc-allowed").value = "";
  $("#sc-kind").value = "daily"; $("#sc-time").value = "09:00"; $("#sc-until").value = "18:00"; $("#sc-kind").onchange();
  $("#sc-head").textContent = "New schedule"; $("#sc-add").innerHTML = IC("calendar-clock") + "Create schedule"; $("#sc-cancel").classList.add("hidden");
}
setInterval(() => { if (!$("#view-sched").classList.contains("hidden")) loadSchedules().catch(() => { }); }, 5000);   // shows when a run starts or ends

let shownSchedules = "";
const schedUi = {};   // per schedule: { history: [earlier versions] when the History panel is open, fixing: true while a fix is being worked out }
const redraw = () => { shownSchedules = ""; return loadSchedules(); };
const fixHtml = p => p.state === "none"
  ? `<div class="fix"><div class="fix-head">${IC("triangle-alert")}<b>Changing the instructions will not fix this</b></div>
      <div class="small">${esc(p.why)}</div><div class="row"><button class="ghost f-dismiss">${IC("x")}OK</button></div></div>`
  : `<div class="fix"><div class="fix-head">${IC("sparkles")}<b>Suggested fix</b><span class="muted small">${esc(p.when)}</span></div>
      <div class="small">${esc(p.why)}</div>
      <div class="diff small">${p.diff.map(d => d.t === "add" ? `<ins>${esc(d.x)}</ins>` : d.t === "del" ? `<del>${esc(d.x)}</del>` : esc(d.x)).join("")}</div>
      ${p.test ? `<div class="muted small">Test run: <b>${esc(p.test.state)}</b>${p.test.detail ? " — " + esc(p.test.detail) : ""}</div>` : ""}
      <div class="row"><button class="ghost f-test">${IC("play")}Test run</button><button class="f-apply">${IC("check")}Apply</button><button class="ghost f-dismiss">${IC("x")}Dismiss</button>
        <span class="muted small">Nothing changes until you press Apply. A test run asks you before every send.</span></div></div>`;
const histHtml = vs => `<div class="hist"><div class="fix-head">${IC("history")}<b>Earlier versions</b><span class="muted small">Restore puts one back. The current version is kept too.</span></div>
  ${vs.length ? vs.map(v => `<div class="hist-row"><div class="grow"><div class="small"><b>${esc(v.saved)}</b> · ${esc(v.why)} · differs in: ${esc((v.differs || []).join(", ") || "nothing")}</div>
    <div class="muted small">${esc(v.when_text)} — ${esc(v.instruction.slice(0, 180))}${v.instruction.length > 180 ? "…" : ""}</div></div>
    <button class="ghost h-restore" data-v="${v.id}">Restore</button></div>`).join("") : '<p class="muted small">No earlier versions.</p>'}</div>`;
async function loadSchedules() {
  try { $("#sc-auto").checked = (await api("/autostart")).enabled; } catch { }
  const list = await api("/schedules"), box = $("#sc-list");
  const now = JSON.stringify(list);
  if (now === shownSchedules && box.children.length) return;   // rebuilding under the mouse would lose clicks
  shownSchedules = now;
  box.innerHTML = list.length ? list.map(s => `<div class="sched ${s.enabled ? "" : "off"}" data-id="${esc(s.id)}">
      <div class="sched-top"><b>${esc(s.title)}</b><span class="pill ${s.enabled ? "on" : ""}">${s.enabled ? "active" : "paused"}</span>${s.running ? '<span class="pill on">running now</span>' : ""}<span class="spacer"></span>
        ${s.running ? `<button class="danger s-stop">${IC("octagon-x")}Cancel run</button>` : `<button class="ghost s-run">${IC("play")}Run now</button>`}${s.problem && !s.proposal && !s.running ? `<button class="ghost s-fix">${IC("sparkles")}Fix it</button>` : ""}<button class="ghost s-edit">${IC("settings")}Modify</button>${s.versions ? `<button class="ghost s-hist">${IC("history")}History</button>` : ""}<button class="ghost s-tog">${IC(s.enabled ? "circle-pause" : "play")}${s.enabled ? "Pause" : "Resume"}</button><button class="ghost s-del">${IC("trash-2")}Delete</button></div>
      <div class="muted small">${esc(s.when)} · next: <b>${esc(s.enabled ? s.next_run_text : "—")}</b> · last: ${esc(s.last_run_text)}${s.last_status ? " (" + esc(s.last_status) + ")" : ""}</div>
      <div class="small">${esc(s.instruction)}</div>
      <div class="muted small">Sends without asking to: ${s.allowed.length ? esc(s.allowed.join(", ")) : "nobody — asks you first"}</div>
      ${schedUi[s.id]?.fixing ? '<div class="fix muted small">Looking at what went wrong and working out a fix…</div>' : s.proposal ? fixHtml(s.proposal) : ""}
      ${schedUi[s.id]?.history ? histHtml(schedUi[s.id].history) : ""}</div>`).join("")
    : '<p class="muted">No schedules yet.</p>';
  box.querySelectorAll(".sched").forEach(el => {
    const id = el.dataset.id;
    const s = list.find(x => x.id === id), run = el.querySelector(".s-run"), stop = el.querySelector(".s-stop");
    if (run) run.onclick = async () => { const r = await api(`/schedules/${id}/run`, "POST"); toast("Started — see the Agent tab"); trackTask(r.task_id); loadSchedules(); };
    if (stop) stop.onclick = async () => { const r = await api(`/schedules/${id}/cancel`, "POST"); toast(r.cancelled ? "Run cancelled. The schedule stays." : "It had already finished"); loadSchedules(); };
    el.querySelector(".s-edit").onclick = () => editSchedule(s);
    const on = (sel, fn) => { const b = el.querySelector(sel); if (b) b.onclick = fn; };
    const u = schedUi[id] || (schedUi[id] = {});
    const refreshHistory = async () => { if (u.history) u.history = await api(`/schedules/${id}/versions`); };
    on(".s-fix", async () => {
      u.fixing = true; redraw();
      try { await api(`/schedules/${id}/repair`, "POST"); } catch (e) { toast(e.message, 7000); }
      u.fixing = false; redraw();
    });
    on(".s-hist", async () => { u.history = u.history ? null : await api(`/schedules/${id}/versions`); redraw(); });
    el.querySelectorAll(".h-restore").forEach(b => b.onclick = async () => {
      if (!confirm("Put this earlier version back? The current one is kept in History.")) return;
      try { await api(`/schedules/${id}/restore`, "POST", { version_id: +b.dataset.v }); toast("Earlier version restored"); } catch (e) { toast(e.message, 6000); }
      await refreshHistory(); redraw();
    });
    const p = s.proposal;
    if (p) {
      on(".f-test", async () => { try { const r = await api(`/schedules/${id}/proposals/${p.id}/test`, "POST"); toast("Test run started. It asks you before any send.", 6000); trackTask(r.task_id); } catch (e) { toast(e.message, 6000); } redraw(); });
      on(".f-apply", async () => {
        if (!confirm("Change the routine to the suggested wording? You can undo it from History.")) return;
        try { await api(`/schedules/${id}/proposals/${p.id}/apply`, "POST"); toast("Fix applied. Undo it from History if needed.", 6000); } catch (e) { toast(e.message, 6000); }
        await refreshHistory(); redraw();
      });
      on(".f-dismiss", async () => { await api(`/schedules/${id}/proposals/${p.id}/dismiss`, "POST"); redraw(); });
    }
    el.querySelector(".s-tog").onclick = async () => { try { await api(`/schedules/${id}/enabled`, "POST", { enabled: el.classList.contains("off") }); } catch (e) { toast(e.message, 6000); } loadSchedules(); };
    el.querySelector(".s-del").onclick = async () => { if (confirm(`Delete “${s.title}” for good? To stop it for a while, use Pause.`)) { await api(`/schedules/${id}`, "DELETE"); if (editing?.id === id) stopEditing(); loadSchedules(); } };
  });
}
async function trackTask(id) {
  if (tasks.has(id)) return;
  try { const r = await api(`/tasks/${id}/events`);
    const t = { id, instruction: r.instruction, device: r.device, events: r.events, lastId: r.events.length ? r.events[r.events.length - 1].id : 0, state: r.state, result: r.result, error: r.error, created: r.created, thread: r.thread || id };
    tasks.set(id, t); renderTask(t); } catch { }
}
// scheduled runs start on their own: pick them up in the Agent feed
setInterval(async () => { try { const all = await api("/tasks"); loadRecentList(all); for (const r of all.slice(0, 5)) if (!tasks.has(r.id) && !["Completed", "Failed", "Cancelled", "Incomplete"].includes(r.state)) trackTask(r.id); } catch { } }, 5000);

// ---------------------------------------------------------------- status + setup wizard
let updateDismissed = "", codeSeen = "", codeTold = "", staleTold = "";
$("#update-later").onclick = () => { updateDismissed = S.update?.version || ""; $("#update-bar").classList.add("hidden"); };
$("#update-now").onclick = async () => {
  if (!confirm("Update RAM AI now? A window opens, downloads the new version and restarts RAM AI. Finish running tasks first.")) return;
  try { await api("/update/run", "POST"); toast("Updating… follow the new window.", 8000); } catch (e) { toast(e.message, 6000); }
};
async function loadStatus() {
  try { S = await api("/status"); tokenBad = false; }
  catch (e) { if (!tokenBad) { tokenBad = true; showSystem("Cannot reach the agent (" + e.message + "). Close this window and re-open RAM AI from Start_RAM_AI.bat."); } return; }
  if (hf.on) hfUI(); else voiceChip();
  if (S.version) { $("#ver").textContent = "v" + S.version; }
  if (S.code && codeSeen && S.code !== codeSeen) {   // RAM AI restarted on newer code: load the matching window, but never lose typed text
    if (!$("#instr").value.trim() && !$("#view-main").classList.contains("hidden")) return location.reload();
    if (codeTold !== S.code) { codeTold = S.code; toast("RAM AI was updated to v" + S.version + ". Press F5 when you have finished typing.", 8000); }
  } else if (S.code) codeSeen = S.code;
  if (S.stale && S.stale !== staleTold) toast(`A newer RAM AI is ready, but ${S.stale}. Open RAM AI again afterwards to load it.`, 10000);
  staleTold = S.stale || "";
  const up = S.update && S.update.version !== updateDismissed ? S.update : null;
  $("#update-bar").classList.toggle("hidden", !up);
  if (up) $("#update-text").textContent = `RAM AI ${up.version} is available (you have ${S.version}).`;
  if (!S.configured) $("#wizard").classList.remove("hidden");
}
function showSystem(text) { const d = document.createElement("div"); d.className = "final err"; d.textContent = text; $("#ap-misc").appendChild(d); }
$("#w-prov").onchange = () => { const l = $("#w-prov").value === "local"; $("#w-ds").classList.toggle("hidden", l); $("#w-lo").classList.toggle("hidden", !l); $("#w-keylbl").firstChild.textContent = { openai: "OpenAI API key", sarvam: "Sarvam API subscription key" }[$("#w-prov").value] || "DeepSeek API key"; };
$("#w-go").onclick = async () => {
  const msg = $("#w-msg"), key = $("#w-key").value.trim(), prov = $("#w-prov").value, local = prov === "local";
  msg.className = "msg"; msg.textContent = "Saving…";
  try {
    if (!$("#w-user").value.trim()) { msg.className = "msg err"; msg.textContent = "Please enter your name."; return; }
    await api("/settings", "POST", { device_name: $("#w-name").value.trim() || "My PC", user_name: $("#w-user").value.trim(), llm_provider: prov,
      ...(local ? { local_base_url: $("#w-lurl").value.trim(), local_model: $("#w-lmodel").value.trim() } : {}) });
    if (!local) { await api("/secrets/" + ({ openai: "openai", sarvam: "sarvam" }[prov] || "deepseek"), "POST", { value: key }); $("#w-key").value = ""; }
    const r = await api("/llm/test", "POST", { provider: prov });
    if (!r.ok) { msg.className = "msg err"; msg.textContent = "Connection failed: " + r.error; return; }
    if (!r.selected_available && r.models.length) {
      const pick = local ? r.models[0] : (r.models.find(m => /chat|flash/i.test(m)) || r.models[0]);
      await api("/llm/select", "POST", { provider: prov, model: pick });
    }
    msg.className = "msg ok"; msg.textContent = "Connected. " + r.models.length + " model(s) available.";
    setTimeout(() => { $("#wizard").classList.add("hidden"); boot(); }, 900);
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
};

// ---------------------------------------------------------------- devices + model switch
async function loadDevices() {
  try { devices = await api("/devices"); } catch { return; }
  const sel = $("#device"), cur = sel.value;
  sel.innerHTML = devices.map(d => `<option value="${esc(d.id)}">${esc(d.name)}${d.this_pc ? " (this PC)" : ""}${d.online ? "" : " — offline"}</option>`).join("");
  if (devices.some(d => d.id === cur)) sel.value = cur;
  const d = devices.find(x => x.id === sel.value);
  const p = $("#devstate"); p.textContent = d ? (d.online ? "online" : "offline") : "…"; p.className = "pill " + (d && d.online ? "on" : "off");
  $("#pcname").textContent = d ? d.name : "This PC"; $("#devdot").className = "sdot " + (d && d.online ? "on" : "off"); $("#devdot").title = p.textContent;
}
$("#device").onchange = () => { loadDevices(); winlog.length = 0; renderWinlog(); syncWork(); };
async function loadModelSwitch() {
  try {
    const st = await api("/status"); const sel = $("#llm");
    // one entry per provider, or one per model when several models are listed for it (the first is in use)
    sel.innerHTML = st.settings.llm_providers.map(p => {
      const ms = p.ready && (p.models || []).length > 1 ? p.models : [p.model];
      return ms.map((m, i) => `<option value="${esc(p.id + "|" + (m || ""))}" ${p.active && i === 0 ? "selected" : ""} ${p.ready ? "" : "disabled"}>${esc(p.label)}${m ? " · " + esc(m) : ""}${p.ready ? "" : " (not set up)"}</option>`).join("");
    }).join("");
  } catch { }
}
$("#llm").onchange = async () => {
  const [provider, model] = $("#llm").value.split("|");
  try { const r = await api("/llm/select", "POST", { provider, model: model || undefined }); toast("AI model: " + r.model); } catch (e) { toast(e.message); }
  loadModelSwitch();
};

// ================================================================ RIGHT PANE: conversation timeline
const tasks = new Map();   // id -> {id, instruction, device, remote, events[], lastId, state, result, error, thinking_since, el}
let followBottom = true;
$("#timeline").addEventListener("scroll", e => { const t = e.target; followBottom = t.scrollHeight - t.scrollTop - t.clientHeight < 80; });
const scrollDown = () => { if (followBottom) $("#timeline").scrollTop = 1e9; };
const base = p => String(p || "").split(/[\\/]/).pop();
const short = (s, n = 60) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
const parse = d => { try { return JSON.parse(d); } catch { return {}; } };
const keysTxt = k => (k || []).map(x => x.length === 1 ? x.toUpperCase() : x[0].toUpperCase() + x.slice(1)).join("+");

function stepLabel(tool, a) {
  a = a || {};
  const L = {
    screenshot: () => "Looked at the screen", describe_screen: () => "Looked at a picture of the window",
    click: () => `${a.double ? "Double-clicked" : a.button === "right" ? "Right-clicked" : "Clicked"} at (${a.x}, ${a.y})`,
    mouse_move: () => `Moved the pointer to (${a.x}, ${a.y})`, type_text: () => `Typed “${short(a.text, 50)}”`,
    hotkey: () => `Pressed ${keysTxt(a.keys)}`, scroll: () => `Scrolled ${a.amount > 0 ? "up" : "down"}`, wait: () => `Waited ${a.seconds}s`,
    launch_app: () => `Opened ${a.name}${a.prefer_web ? " (web)" : ""}`, focus_window: () => `Switched to “${short(a.title_contains, 40)}”`,
    list_windows: () => "Checked open windows", screen_info: () => "Checked the displays",
    ui_elements: () => "Read the window's controls", read_screen_text: () => "Read the text on screen", click_text: () => `Clicked “${short(a.text, 40)}”`, ui_click: () => `Clicked “${short(a.name, 40)}”`, ui_type: () => `Typed into “${short(a.name, 30)}”`,
    open_url: () => `Opened ${short(a.url, 50)}`,
    whatsapp_send_message: () => `WhatsApp ${a.contact}: “${short(a.text, 50)}”`, whatsapp_prepare_message: () => `Prepared WhatsApp to ${a.contact}`,
    whatsapp_send_prepared: () => `Sent WhatsApp to ${a.contact}`, whatsapp_find_chat: () => `Searched WhatsApp for “${a.query}”`,
    whatsapp_read_chat: () => `Read WhatsApp chat ${a.contact}`, whatsapp_open: () => "Opened WhatsApp",
    send_email: () => `Email to ${(a.to || []).join(", ") || "reply"}: “${short(a.subject || a.body, 40)}”`,
    outlook_search: () => `Searched Outlook for “${a.query}”`, outlook_list_messages: () => `Listed mail ${a.since === "today" || !a.since ? "received today" : "since " + a.since}${a.sender ? " from " + a.sender : ""}`,
    outlook_read_many: () => `Read ${(a.ids || []).length} email${(a.ids || []).length === 1 ? "" : "s"}`, outlook_read: () => "Read an email", outlook_find_person: () => `Looked up ${a.name} in Outlook`,
    outlook_create_draft: () => "Drafted an email", send_email_draft: () => "Sent the email draft", outlook_download_attachment: () => "Downloaded an attachment",
    list_folder: () => `Looked in ${base(a.path) || a.path}`, search_files: () => `Searched files for “${a.query}”`, read_file: () => `Read ${base(a.path)}`,
    read_sheet: () => `Read sheet ${base(a.path)}`, create_folder: () => `Created folder ${base(a.path)}`, move_files: () => `Moved ${(a.moves || []).length} file(s)`,
    move_file: () => `Moved ${base(a.src)}`, copy_file: () => `Copied ${base(a.src)}`, delete_file: () => `Deleted ${base(a.path)} (Recycle Bin)`,
    write_text_file: () => `Wrote ${base(a.path)}`, create_workbook: () => `Created ${base(a.path)}`, calculate: () => `Calculated ${short(a.expression, 40)}`,
    weighted_average: () => "Calculated a weighted average", list_approved_folders: () => "Checked allowed folders",
    remember: () => `Remembered “${a.key}”`, create_document: () => `Created ${base(a.path)}`, edit_workbook: () => `Edited ${base(a.path)}`,
    web_search: () => `Searched the web for “${short(a.query, 50)}”`, web_fetch: () => `Read ${short((a.url || "").replace(/^https?:\/\//, ""), 50)}`, recall: () => "Checked saved preferences", forget: () => `Forgot “${a.key}”`,
    set_plan: () => `Planned ${(a.steps || []).length} steps`,
    ask_chatgpt: () => `Asked ChatGPT: “${short(a.prompt, 50)}”`,
    run_command: () => `Ran ${a.shell === "cmd" ? "cmd" : "PowerShell"}: ${short(a.command, 60)}`, run_python: () => `Ran a Python script${(a.packages || []).length ? " (+" + a.packages.join(", ") + ")" : ""}`,
    install_package: () => `Installed ${a.name} (${a.kind})`, list_skills: () => "Checked skills", load_skill: () => `Loaded skill “${a.name}”`, save_skill: () => `Saved skill “${a.name}”`, schedule_create: () => `Scheduled “${short(a.title, 40)}”`, schedule_list: () => "Checked schedules",
    schedule_delete: () => "Deleted a schedule", copy_window_text: () => `Copied the text of ${a.title_contains ? "“" + short(a.title_contains, 30) + "”" : "the window"}`, ask_user: () => "Asked you a question",
    list_devices: () => "Checked paired computers", transfer_file: () => `Sent ${base(a.path)} to ${a.peer}`,
  };
  return (L[tool] || (() => tool.replace(/_/g, " ")))();
}

function buildItems(t) {
  const items = [];
  const open = [];
  for (const e of t.events) {
    const d = parse(e.data);
    switch (e.event) {
      case "thought": items.push({ k: "thought", text: d.text, secs: d.secs }); break;
      case "tool_call": { const it = { k: "step", tool: e.tool, args: d.args || {}, st: "run", ts: e.ts }; items.push(it); open.push(it); break; }
      case "tool_result": { const it = open.find(x => x.tool === e.tool && x.st === "run"); if (it) { it.st = "ok"; it.ms = d.ms; open.splice(open.indexOf(it), 1); } break; }
      case "tool_denied": case "tool_error": case "tool_timeout": {
        const why = d.reason || d.error || "timed out";
        const it = open.find(x => x.tool === e.tool && x.st === "run");
        if (it) { it.st = "fail"; it.why = why; open.splice(open.indexOf(it), 1); } else items.push({ k: "step", tool: e.tool, args: {}, st: "fail", why });
        break;
      }
      case "tool_invalid_args": items.push({ k: "note", cls: "bad", text: `Retried a malformed ${e.tool} call` }); break;
      case "tool_not_approved": items.push({ k: "note", cls: "bad", text: `Not approved: ${stepLabel(e.tool, {})}` }); break;
      case "auto_approved": items.push({ k: "note", cls: "good", text: String(d.by || "").startsWith("routine") ? `✓ Routine step, ran without asking (${d.by.replace(/^routine: /, "")})`
        : `✓ Auto-approved ${e.tool === "control_session" ? "mouse & keyboard control" : e.tool.replace(/_/g, " ")}` }); break;
      case "approval_approved": items.push({ k: "note", cls: "good", text: "✓ You approved" }); break;
      case "approval_rejected": items.push(d.answer && d.answer !== "cancelled" ? { k: "note", text: "Held back: you asked for a change first" } : { k: "note", cls: "bad", text: "✗ You rejected" }); break;
      case "user_steer": items.push({ k: "you", text: d.text, spoken: d.spoken }); break;
      case "pre_approval_ended": items.push({ k: "note", text: "You spoke this change, so RAM AI asks before it sends or deletes anything in this task" }); break;
      case "question_approved": items.push({ k: "note", text: `↳ You answered: “${short(d.answer, 80)}”` }); break;
      case "authorization_granted": items.push({ k: "note", cls: "good", text: "Full access for this task: any folder, no approval prompts" }); break;
      case "task_pre_approved": items.push({ k: "note", cls: "good", text: "Pre-approved: actions in this task run without prompts" }); break;
      case "task_cancelled": items.push({ k: "note", cls: "bad", text: "Stopped" }); break;
      case "scheduled_run": items.push({ k: "note", cls: "good", text: `Scheduled run — may send without asking to: ${(d.allowed || []).join(", ") || "nobody"}` }); break;
    }
  }
  return items;
}

const fmtDur = sec => { sec = Math.max(0, Math.round(sec)); const m = Math.floor(sec / 60), s2 = sec % 60; return m ? `${m}m ${String(s2).padStart(2, "0")}s` : `${s2}s`; };
const nowSec = () => Date.now() / 1000;

// keep the conversation in time order, also when an older task is opened from the list
function placeTask(t) {
  t.away = false;
  const after = [...tasks.values()].filter(x => x !== t && x.el && x.el.isConnected && (x.created || 0) > (t.created || 0)).sort((a, b) => a.created - b.created)[0];
  $("#tasks-feed").insertBefore(t.el, after ? after.el : null); $("#empty-hint").classList.add("hidden");
  $("#conv-title").textContent = short(t.instruction, 90);
}
function renderTask(t) {
  if (!t.el) {
    t.el = document.createElement("div"); t.el.className = "task"; t.el.id = "task-" + t.id;
    t.el.innerHTML = `<div class="u"></div><div class="meta"></div><div class="worklog"><button class="wl-head" type="button"></button><div class="steps"></div></div><div class="aps"></div><div class="fin"></div>`;
    t.el.querySelector(".u").textContent = t.instruction;
    t.el.querySelector(".wl-head").onclick = () => { t.open = !t.open; t.showAll = t.open; renderTask(t); };
    placeTask(t);
  }
  const running = !["Completed", "Failed", "Cancelled", "Incomplete"].includes(t.state);
  t.el.querySelector(".meta").textContent = `${t.device || ""}${t.remote ? " (remote)" : ""} · ${new Date((t.created || nowSec()) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  const items = buildItems(t);
  const nSteps = items.filter(x => x.k === "step").length;
  const lastTs = t.events.length ? t.events[t.events.length - 1].ts : (t.created || nowSec());
  const dur = (running ? nowSec() + (t.skew || 0) : lastTs) - (t.created || lastTs);
  if (t.open === undefined) t.open = running;
  if (running) t.open = t.open || true;
  const head = t.el.querySelector(".wl-head");
  head.classList.toggle("live", running);
  head.innerHTML = running
    ? `<span class="spin"></span> Working · ${fmtDur(dur)} · ${nSteps} step${nSteps === 1 ? "" : "s"}`
    : `<span class="chev ${t.open ? "up" : ""}">›</span> Worked for ${fmtDur(dur)} · ${nSteps} step${nSteps === 1 ? "" : "s"}`;
  t.el.querySelector(".worklog").classList.toggle("hidden", !items.length && !running);
  const VISIBLE = 8;
  let shown = items, hiddenCount = 0;
  if (running && !t.showAll && items.length > VISIBLE) { hiddenCount = items.length - VISIBLE; shown = items.slice(-VISIBLE); }
  let html = hiddenCount ? `<button class="more" type="button">Show ${hiddenCount} earlier step${hiddenCount === 1 ? "" : "s"}</button>` : "";
  const lastThought = shown.map(x => x.k).lastIndexOf("thought");
  html += shown.map((it, idx) => {
    if (it.k === "thought") return `<div class="thought ${idx !== lastThought || !running ? "collapsed" : ""}"><span class="tt">${IC("brain")}Thought${it.secs ? " for " + it.secs + "s" : ""}</span><div class="tx">${esc(it.text)}</div></div>`;
    if (it.k === "you") return `<div class="you">${IC(it.spoken ? "mic" : "message-circle")}<span>${esc(it.text)}</span></div>`;
    if (it.k === "note") return `<div class="note ${it.cls || ""}">${esc(it.text)}</div>`;
    const t2 = it.ms != null ? (it.ms >= 1000 ? (it.ms / 1000).toFixed(1) + "s" : it.ms + "ms") : "";
    return `<div class="step ${it.st}"><span class="ic">${it.st === "ok" ? "✓" : it.st === "fail" ? "!" : ""}</span><span class="lbl">${esc(stepLabel(it.tool, it.args))}${it.why ? `<span class="why">${esc(short(it.why, 220))}</span>` : ""}</span><span class="t">${t2}</span></div>`;
  }).join("");
  if (running && t.thinking_since) html += `<div class="thinking"><span class="shimmer">${IC("sparkles")}Thinking… ${Math.max(0, Math.round(nowSec() - t.thinking_since + (t.skew || 0)))}s</span></div>`;
  else if (running && t.state === "Awaiting approval") html += `<div class="thinking"><span class="shimmer">Waiting for you…</span></div>`;
  else if (running && t.state === "Waiting for the screen") html += `<div class="thinking"><span class="shimmer">Waiting for another task to finish with the screen…</span></div>`;
  else if (running && !items.length) html += `<div class="thinking"><span class="shimmer">${IC("sparkles")}Starting…</span></div>`;
  const steps = t.el.querySelector(".steps");
  steps.classList.toggle("hidden", !t.open);
  if (steps._h !== html) {
    steps.innerHTML = html; steps._h = html;
    steps.querySelectorAll(".thought .tt").forEach(x => x.onclick = () => x.parentElement.classList.toggle("collapsed"));
    const more = steps.querySelector(".more"); if (more) more.onclick = () => { t.showAll = true; renderTask(t); };
  }
  const fin = t.el.querySelector(".fin");
  const fh = t.state === "Completed" ? `<div class="final"><div class="who">${IC("circle-check")}RAM AI</div>${md(t.result)}</div>`
    : t.state === "Incomplete" ? `<div class="final err"><div class="who">${IC("triangle-alert")}Not fully done</div>${md(t.result || t.error || "")}</div>`
    : t.state === "Failed" ? `<div class="final err">${esc(t.error || "Failed")}</div>` : t.state === "Cancelled" ? `<div class="final err">${esc(t.error || "Stopped.")}</div>` : "";
  if (fin._h !== fh) { fin.innerHTML = fh; fin._h = fh; wireAnswer(fin); loadRecentList(); if (fh && t._wasRunning) { t.open = false; renderTask(t); } }
  t._wasRunning = running;
  const cur = [...items].reverse().find(x => x.k === "step" && x.st === "run");
  if (running) setCaption(cur ? stepLabel(cur.tool, cur.args) + "…" : t.thinking_since ? "Thinking…" : t.state === "Awaiting approval" ? "Waiting for your approval" : "");
  syncWork();
  scrollDown();
}

// approvals: rendered in the owning task (or at the top) and only rebuilt when they change, so typed answers survive
const ASKS = { send_email: ["Send this mail?", "Send mail"], send_email_draft: ["Send this mail?", "Send mail"],
  whatsapp_send_message: ["Send this WhatsApp message?", "Send message"], whatsapp_send_prepared: ["Send this WhatsApp message?", "Send message"], whatsapp_send_extract: ["Send this WhatsApp message?", "Send message"],
  delete_file: ["Delete this file?", "Delete"], move_files: ["Move these files?", "Move files"], run_command: ["Run this command?", "Run it"], run_python: ["Run this script?", "Run it"],
  install_package: ["Install this?", "Install"], control_session: ["Let RAM AI use the mouse and keyboard?", "Allow for this task"], schedule_delete: ["Delete this schedule?", "Delete schedule"] };
const askFor = tool => ASKS[tool] || ["Approve this action?", "Approve"];
const SAY_ASK = { send_email: " to send this email", send_email_draft: " to send this email", whatsapp_send_message: " to send this WhatsApp message", whatsapp_send_prepared: " to send this WhatsApp message",
  whatsapp_send_extract: " to send this WhatsApp message", delete_file: " to delete this file", move_files: " to move these files", run_command: " to run this command", run_python: " to run this script",
  install_package: " to install this", control_session: " to use the mouse and keyboard", schedule_delete: " to delete this schedule" };
let apKey = "";
function renderApprovals(list, remote) {
  if (!remote) pendingAps = list;
  const key = JSON.stringify(list.map(a => [a.id, a.summary])) + (remote ? remote.id : "");
  if (key === apKey) return; apKey = key;
  document.querySelectorAll(".aps").forEach(x => x.innerHTML = ""); $("#ap-misc").querySelectorAll(".ap").forEach(x => x.remove());
  for (const a of list) {
    const el = document.createElement("div"); el.className = "ap"; el.dataset.id = a.id;
    const canAll = a.kind !== "question" && !["pair_device", "remember"].includes(a.tool);
    const [ask, yes] = a.kind === "question" ? ["Question for you", "Answer"] : askFor(a.tool);
    const final = /Reversible: NO/.test(a.summary), canChange = a.kind !== "question" && a.risk === "high" && !["pair_device", "schedule_delete"].includes(a.tool);
    el.innerHTML = `<div class="tag" role="alert">${IC(a.kind === "question" ? "message-circle-question" : "shield-alert")}${esc(ask)}${remote ? " · on " + esc(remote.name) : ""}</div>
      ${final ? '<p class="warnline">This can’t be undone.</p>' : ""}
      <pre>${esc(a.summary)}</pre>${a.kind === "question" ? '<input class="ans" aria-label="Your answer" placeholder="Type your answer">' : ""}
      <div class="row decide">${a.kind === "question" ? '<button data-d="approve">Answer</button>' : `<button data-d="approve">${esc(yes)}</button>`}
      <button class="ghost" data-d="reject">${a.kind === "question" ? "Skip" : "Don’t do it"}</button>
      ${canAll ? '<button class="ghost" data-d="approve" data-s="task">Approve all for this task</button>' : ""}</div>
      ${canChange ? '<div class="row change"><input class="chg" aria-label="What should change" placeholder="Change something first, e.g. copy the stores team"><button class="ghost" data-d="reject" data-s="change">Ask for this change</button></div>' : ""}`;
    $("#ap-dock").appendChild(el);       // its own place above the task box: never scrolled away or squeezed out
    el.querySelector(".chg")?.addEventListener("keydown", e => { if (e.key === "Enter") el.querySelector('[data-s="change"]').click(); });
    el.querySelector(".ans")?.addEventListener("keydown", e => { if (e.key === "Enter") el.querySelector('[data-d="approve"]').click(); });
    el.querySelectorAll("button").forEach(b => b.onclick = async () => {
      const body = { decision: b.dataset.d, answer: b.dataset.s === "change" ? el.querySelector(".chg").value : el.querySelector(".ans")?.value, scope: b.dataset.s || "once" };
      if (body.scope === "change" && !body.answer.trim()) { toast("Type what should change first"); el.querySelector(".chg").focus(); return; }
      if (el.querySelector(".ans") && b.dataset.d === "approve" && !body.answer.trim()) { toast("Type an answer first"); return; }
      if (body.scope === "task" && !confirm("Approve this action AND every remaining action in this task without asking again?")) return;
      try {
        if (remote) await api(`/peers/${remote.id}/rpc`, "POST", { method: "decide_approval", params: { id: el.dataset.id, ...body } });
        else await api("/approvals/" + el.dataset.id, "POST", body);
        el.remove(); apKey = "";
      } catch (e) { toast(e.message); }
    });
    el.querySelector(".ans")?.focus();
  }
  if (list.length) { closeRecent(); scrollDown(); }
  if (!remote) { hfApprovals(list); renderMiniAp(list); }
}

// ---------------------------------------------------------------- the small window while a task runs (Settings: work_view)
// The server shrinks the RAM AI window; any window this small shows only the mini layout: what the agent is doing, an
// approval card, Talk, Pause and Stop. Clicking the top line opens the full window again.
const isMini = () => window.innerWidth < 560 && window.innerHeight < 440;
let miniTall = null, miniApId = "";
function miniStatus() {
  const act = activeTasks(), t = act[act.length - 1];
  if (!t) return "RAM AI · nothing running";
  if (pendingAps.length) return "Waiting for you";
  const last = [...(t.events || [])].reverse().find(e => e.event === "tool_call");
  if (last) { try { return stepLabel(last.tool, parse(last.data).args); } catch { } }
  return "Working · " + short(t.instruction, 60);
}
function syncMini() {
  const on = isMini();
  document.body.classList.toggle("mini", on); $("#mini").hidden = !on;
  if (!on) return;
  const txt = miniStatus();
  if ($("#mini-text").textContent !== txt) { $("#mini-text").textContent = txt; $("#mini-top").title = "Open the full RAM AI window · " + txt; }
  $("#mini-hold").classList.toggle("on", $("#takectl").classList.contains("on"));
  $("#mini-hold span").textContent = $("#takectl").classList.contains("on") ? "Resume" : "Pause";
  $("#mini-stop").disabled = !activeTasks().length;
  voiceChip();
}
function renderMiniAp(list) {
  const a = list[0], box = $("#mini-ap");
  const tall = !!a;
  if (tall !== miniTall && (isMini() || miniTall === true)) { miniTall = tall; api("/view", "POST", { tall }).catch(() => { }); }
  if (!a) { box.hidden = true; box.innerHTML = ""; miniApId = ""; syncMini(); return; }
  if (miniApId === a.id + a.summary) return; miniApId = a.id + a.summary;
  const [ask, yes] = a.kind === "question" ? ["Question for you", "Answer"] : askFor(a.tool);
  const final = /Reversible: NO/.test(a.summary), inline = a.kind !== "question" && !final && !["pair_device", "remember"].includes(a.tool);
  box.innerHTML = `<div class="tag" role="alert">${IC(a.kind === "question" ? "message-circle-question" : "shield-alert")}${esc(ask)}${list.length > 1 ? ` (1 of ${list.length})` : ""}</div>
    <pre>${esc(a.summary)}</pre>
    <div class="row">${inline ? `<button data-d="approve">${esc(yes)}</button><button class="ghost" data-d="reject">Don’t do it</button>` : ""}
    <button class="ghost" data-open="1">${inline ? "More" : a.kind === "question" ? "Open to answer" : "Open to review"}</button></div>`;
  box.hidden = false;
  box.querySelectorAll("button").forEach(b => b.onclick = async () => {
    if (b.dataset.open) return openFull();
    try { await api("/approvals/" + a.id, "POST", { decision: b.dataset.d, scope: "once" }); box.hidden = true; miniApId = ""; apKey = ""; }
    catch (e) { toast(e.message); }
  });
  syncMini();
}
async function openFull() { try { await api("/view", "POST", { view: "full" }); } catch (e) { toast(e.message); } }
$("#mini-top").onclick = openFull;
$("#mini-stop").onclick = stopAll;
$("#mini-hold").onclick = () => $("#takectl").click();
$("#mini-mute").onclick = () => setMuted(!muted());
$("#tomini").onclick = async () => { try { await api("/view", "POST", { view: "mini" }); } catch (e) { toast(e.message); } };
window.addEventListener("resize", () => { syncMini(); if (isMini()) { miniApId = ""; renderMiniAp(pendingAps); } });
setInterval(syncMini, 1000);

// ---------------------------------------------------------------- what this ONE task may do without asking
const MODES = [["ask", "Ask before sending", "Reads freely in your allowed folders. Stops before it sends, deletes or overwrites."],
  ["pre", "Pre-approved, this task only", "Runs without asking, in your allowed folders."],
  ["full", "Full access, this task only", "Runs without asking, in any folder. Password stores and Windows folders stay blocked."]];
const PHRASE_RE = /authori[sz]ation\s+(is\s+)?(granted|given|approved)|permission\s+(is\s+)?granted|do\s+it\s+without\s+asking|full\s+access\s+granted|i\s+(hereby\s+)?authori[sz]e\b/i;
let mode = "ask", phraseSeen = "";
function setMode(m) {
  mode = m; $("#mode-name").textContent = MODES.find(x => x[0] === m)[1]; $("#mode").classList.toggle("loose", m !== "ask");
  $("#mode-menu").innerHTML = MODES.map(x => `<button type="button" data-m="${x[0]}" aria-pressed="${x[0] === m}"><b>${x[1]}</b><span>${x[2]}</span></button>`).join("");
  $("#mode-menu").querySelectorAll("button").forEach(b => b.onclick = () => { setMode(b.dataset.m); openModes(false); $("#instr").focus(); });
}
function openModes(on) { $("#mode-menu").hidden = !on; $("#mode").setAttribute("aria-expanded", String(on)); }
setMode("ask");
$("#mode").onclick = () => openModes($("#mode-menu").hidden);
document.addEventListener("pointerdown", e => { if (!e.target.closest("#mode-menu, #mode")) openModes(false); });
$("#form").addEventListener("keydown", e => { if (e.key === "Escape" && !$("#mode-menu").hidden) { openModes(false); $("#mode").focus(); } });
$("#folders").onclick = async () => { showView("set"); await renderSettings(); $("#set-folders")?.scrollIntoView({ block: "start" }); };

// buttons inside an answer: next steps fill the task box (you still press Send), tables can be saved
function ask(text) { $("#instr").value = text; $("#instr").focus(); }
function wireAnswer(root) {
  root.querySelectorAll(".act").forEach(b => b.onclick = () => ask(b.dataset.ask));
  root.querySelectorAll(".csv").forEach(b => b.onclick = () => {
    const cell = c => { let v = c.textContent.trim(); if (/^[=+\-@]/.test(v) && !/^[+-]?[\d.,]+%?$/.test(v)) v = "'" + v; return `"${v.replace(/"/g, '""')}"`; };   // never a live formula
    const csv = [...b.closest(".tbl").querySelectorAll("tr")].map(r => [...r.children].map(cell).join(",")).join("\r\n");
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv" })); a.download = "ram-ai-table.csv"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  });
}

// ---------------------------------------------------------------- window layout: live screen only while there is something to watch
let peek = false, panel = false;       // the computer panel ("Live view") is hidden until you open it
try { panel = localStorage.getItem("ramai-panel") === "on"; } catch { }
let recentOpen = false;                // so is the list of recent tasks
function syncRecent() { $("#recent-wrap").classList.toggle("open", recentOpen); $("#recentbtn").setAttribute("aria-expanded", String(recentOpen)); $("#recent").hidden = !recentOpen; }
$("#recentbtn").onclick = () => { recentOpen = !recentOpen; syncRecent(); };       // a menu over the chat: closes when you pick a chat or click elsewhere
const closeRecent = () => { if (recentOpen) { recentOpen = false; syncRecent(); } };
document.addEventListener("pointerdown", e => { if (!e.target.closest("#recent, #recentbtn")) closeRecent(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") closeRecent(); });
syncRecent();
function syncWork() {
  const act = activeTasks(), busy = act.length > 0, t = act[act.length - 1], held = $("#takectl").classList.contains("on");
  document.body.classList.toggle("working", busy); document.body.classList.toggle("watching", busy || peek || !!remoteSel());
  document.body.classList.toggle("nopanel", !panel);
  $("#stop").hidden = !busy; $("#takectl").hidden = !busy && !held; $("#tomini").hidden = !busy || isMini(); $("#nowbar").hidden = !busy; $("#conv-title").hidden = busy;
  if (busy) $("#now-text").textContent = (t.state === "Awaiting approval" ? "Waiting for you" : "Working") + " · " + short(t.instruction, 70);
  const can = !remoteSel() && act.some(steerable), tgt = steerTarget(), old = can ? null : chatLast(), next = can ? null : chatNext();
  $("#steerbar").hidden = !can && !old; $("#mode").hidden = $("#folders").hidden = !!tgt;
  const line = tgt ? "Changes the running task: " + short(tgt.instruction.replace(/\s+/g, " "), 70) : can ? "Starts a new task. The running one carries on."
    : next ? "Remembers this chat: " + chatTitle(next) : old ? "Starts a new task, without this chat." : "";
  if ($("#steer-text").textContent !== line) { $("#steer-text").textContent = $("#steer-text").title = line; $("#steer-sw").textContent = tgt || next ? "New task instead" : can ? "Change the running task" : "Continue this chat"; $("#instr").placeholder = tgt ? "Tell RAM AI what to change, e.g. make it Friday instead" : next ? "Ask a follow-up, or say what to do next" : "Give RAM AI a task"; }
  if (hf.on) hfUI();
  $("#pcbtn").setAttribute("aria-expanded", String(panel)); $("#peek").setAttribute("aria-pressed", String(peek)); $("#peek span").textContent = peek ? "Hide the screen" : "Show the screen now";
}
$("#pcbtn").onclick = () => { panel = !panel; try { localStorage.setItem("ramai-panel", panel ? "on" : "off"); } catch { } syncWork(); };
$("#peek").onclick = () => { peek = !peek; syncWork(); };
$("#newtask").onclick = () => {
  showView("main"); asNew = true; chat.id = null; clearDone();
  if (!activeTasks().length) { $("#empty-hint").classList.remove("hidden"); $("#conv-title").textContent = "New task"; }
  $("#ap-misc").querySelectorAll(".final").forEach(x => x.remove());
  setMode("ask"); syncWork(); $("#instr").focus();
};
const STATE_TXT = { Completed: "Done", Incomplete: "Not fully done", Failed: "Failed", Cancelled: "Stopped", "Awaiting approval": "Waiting for you" };
function checks(res) { const l = String(res || "").split("\n"), i = l.findIndex(x => CHECK_RE.test(x)); if (i < 0) return 0; let n = 0; for (const x of l.slice(i + 1)) { if (/^\s*([-*•]|\d+[.)])\s+/.test(x)) n++; else if (x.trim() || n) break; } return n; }
let recentKey = "";
async function loadRecentList(list) {
  try { list = list || await api("/tasks"); } catch { return; }
  const size = {}, seen = new Set(); for (const t of list) size[t.thread] = (size[t.thread] || 0) + 1;      // one row per chat: its first request, its latest state
  list = list.filter(t => !seen.has(t.thread) && seen.add(t.thread)).slice(0, 12);
  const key = JSON.stringify(list.map(t => [t.id, t.state, size[t.thread]])); if (key === recentKey) return; recentKey = key;
  $("#recent").innerHTML = list.map(t => { const more = size[t.thread] > 1 ? ` · ${size[t.thread]} requests` : ""; t = { ...t, instruction: t.chat || t.instruction }; const n = t.state === "Completed" ? checks(t.result) : 0, s = STATE_TXT[t.state] || "Working";
    return `<button type="button" class="rec ${n || ["Incomplete", "Awaiting approval"].includes(t.state) ? "warn" : ""}" data-id="${esc(t.thread)}" title="${esc(short(t.instruction, 300))}"><span class="rt">${esc(short(t.instruction.replace(/\s+/g, " "), 60))}</span><span class="rs">${s}${more}${n ? `, ${n} to check` : ""}</span></button>`; }).join("") || '<p class="rs none">Your tasks will be listed here.</p>';
  const attn = $("#recent").querySelectorAll(".rec.warn").length; $("#recent-n").hidden = !attn; $("#recent-n").textContent = attn; $("#recentbtn").title = "Show or hide your recent tasks" + (attn ? ` (${attn} to check)` : "");
  $("#recent").querySelectorAll(".rec").forEach(b => b.onclick = () => { closeRecent(); openChat(b.dataset.id); });
}

// ---------------------------------------------------------------- one task, one chat
// What you write next belongs to the chat on screen, and RAM AI is given all of it (also what was stopped). "New task" starts an empty one.
// A chat nobody touched for six hours is over, unless you open it again from Recent.
const CHAT_GAP = 6 * 3600, chat = { id: null, pinned: false };
const chatTasks = () => [...tasks.values()].filter(t => t.thread === chat.id && (t.remote?.id || null) === (remoteSel()?.id || null)).sort((a, b) => (a.created || 0) - (b.created || 0));
const chatLast = () => chat.id ? chatTasks().pop() || null : null;
const lastTouch = t => Math.max(t.created || 0, t.events.length ? t.events[t.events.length - 1].ts : 0);
const chatTitle = t => short(((chatTasks()[0] || t).instruction || "").replace(/^\[(Scheduled|Test of)[^\]]*\]\s*/, "").replace(/\s+/g, " "), 60);
function chatNext() { const t = asNew ? null : chatLast(); return t && (chat.pinned || nowSec() + (t.skew || 0) - lastTouch(t) < CHAT_GAP) ? t : null; }
function clearDone(keep) { for (const t of tasks.values()) if (DONE.includes(t.state) && t.el && t.thread !== keep) { t.el.remove(); t.away = true; } }
async function openChat(id, pinned = true) {
  if (pinned) showView("main");
  let list; try { list = (await api("/tasks?thread=" + encodeURIComponent(id))).slice(0, 12).reverse(); } catch { return; }
  for (const r of list) await trackTask(r.id);
  clearDone(id); chat.id = id; chat.pinned = pinned; asNew = false;
  for (const r of list) { const t = tasks.get(r.id); if (t && (t.away || !t.el.isConnected)) placeTask(t); }
  if (list.length) $("#conv-title").textContent = short(list[0].chat || list[0].instruction, 90);
  syncWork(); followBottom = true; scrollDown();
}

// ---------------------------------------------------------------- sending tasks
// While a task runs, what you write or say corrects THAT task, unless you choose "New task instead".
let asNew = false, spokenSubmit = false;
const steerable = t => !t.remote && !t.instruction.startsWith("[Scheduled");
function steerTarget() { if (asNew || remoteSel()) return null; return activeTasks().filter(steerable).sort((a, b) => (a.created || 0) - (b.created || 0)).pop() || null; }
$("#steer-sw").onclick = () => {
  if (!steerTarget() && !activeTasks().some(steerable)) { if (chatNext()) asNew = true; else { asNew = false; chat.pinned = true; } }
  else asNew = !asNew;
  syncWork(); $("#instr").focus(); };
async function dispatch(ins, { spoken = false, fresh = false, m = mode } = {}) {
  const tgt = fresh ? null : steerTarget(); followBottom = true;
  if (tgt) { const r = await api(`/tasks/${tgt.id}/steer`, "POST", { text: ins, spoken }); apKey = ""; return r.how; }
  const rd = remoteSel();
  if (rd && !rd.online) throw new Error("That computer is offline. The task was NOT queued.");
  const prev = fresh ? null : chatNext();
  const r = await api("/tasks", "POST", { instruction: ins, device_id: rd ? rd.id : undefined, after: prev ? prev.id : undefined, pre_approve: m === "pre", full_access: m === "full", allow_phrase: false });
  asNew = false; if (!prev) { clearDone(); chat.id = r.task_id; chat.pinned = false; }
  if (!tasks.has(r.task_id)) {
    const t = { id: r.task_id, thread: chat.id, instruction: ins, device: r.device, remote: rd || null, events: [], lastId: 0, state: "Planning", created: Date.now() / 1000 };
    tasks.set(t.id, t); renderTask(t);
  }
  return "new";
}
$("#form").onsubmit = async e => {
  e.preventDefault();
  const spoken = spokenSubmit; spokenSubmit = false;
  const ins = $("#instr").value.trim(); if (!ins) return;
  if (!steerTarget() && mode === "ask" && PHRASE_RE.test(ins) && phraseSeen !== ins) {   // pasted text can contain these words, so they do nothing here
    phraseSeen = ins; openModes(true); toast("Words in the task no longer lift limits. Pick Full access here if you want that, then press Send.", 8000); return;
  }
  $("#instr").value = "";
  try { if (await dispatch(ins, { spoken }) === "new") setMode("ask"); }   // a permission covers one task only
  catch (x) { $("#instr").value = ins; toast(x.message, 5000); }
};
// ---------------------------------------------------------------- hand-over: you fix something, the agent carries on
async function pollTakeover() {
  let st; try { st = await api("/takeover"); } catch { return; }
  $("#takectl").classList.toggle("on", st.paused);
  $("#takectl").innerHTML = st.paused ? IC("play") + "Resume" : IC("hand") + "Take control";
  const w = st.waiting, bar = $("#tkbar");
  if (w || st.paused) {
    $("#tkmsg").textContent = hf.held && !w ? "Paused while you speak. RAM AI continues when you finish." : w ? (w.paused ? "You have control. RAM AI is waiting - press Resume (or Ctrl+Alt+P) when you're done."
      : "You're using the mouse/keyboard, so RAM AI paused. It continues 3 s after you stop, and checks the screen first.")
      : "Take control is on: RAM AI will pause before its next screen action. Press Resume when you're done.";
    bar.hidden = false;
  } else bar.hidden = true;
  syncWork();
}
async function setTakeover(on) { try { await api("/takeover", "POST", { on }); } catch (e) { toast(e.message); } pollTakeover(); }
$("#takectl").onclick = () => setTakeover(!$("#takectl").classList.contains("on"));
$("#tkresume").onclick = () => setTakeover(false);
setInterval(() => { if (activeTasks().length || !$("#tkbar").hidden || $("#takectl").classList.contains("on")) pollTakeover(); }, 1000);

// ---------------------------------------------------------------- voice input: HOLD 🎤 (or Ctrl+M) while you speak, let go to send
// Edge speech recognition (no Windows setting needed); Windows speech as a fallback.
const voice = { rec: null, held: false, via: "", base: "", finalText: "", interim: "", failed: false, t0: 0 };
function micUI(on) { $("#mini-mic").classList.toggle("on", on); $("#mini-mic span").textContent = on ? "Listening" : "Talk"; $("#mic").classList.toggle("on", on); $("#instr").classList.toggle("listening", on); $("#mic").innerHTML = on ? "Listening" : IC("mic"); }
function showVoiceText() { $("#instr").value = (voice.base + " " + voice.finalText + voice.interim).replace(/\s+/g, " ").trim(); }
async function voiceServer() {   // Windows' own recognizer: one sentence, then sends
  micUI(true); toast("Listening… (Windows speech)", 6000);
  try { const r = await api("/voice/listen", "POST", { lang: S?.settings?.voice_lang }); micUI(false); $("#instr").value = (voice.base + " " + r.text).trim(); if (r.text) { spokenSubmit = true; $("#form").requestSubmit(); } }
  catch (e) { micUI(false); toast(e.message, 9000); }
}
function makeRec() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const r = new SR();
  r.lang = S?.settings?.voice_lang || "en-IN"; r.continuous = true; r.interimResults = true;
  r.onresult = e => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) { const t = e.results[i][0].transcript; if (e.results[i].isFinal) voice.finalText += t + " "; else interim += t; }
    voice.interim = interim; showVoiceText();
  };
  r.onerror = e => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") { voice.failed = true; toast("Microphone blocked. Allow it for RAM AI (Edge asks once) and in Windows Settings > Privacy > Microphone.", 9000); }
    else if (e.error === "network") { voice.failed = "network"; }
    else if (e.error !== "no-speech" && e.error !== "aborted") toast("Voice input: " + e.error, 4000);
  };
  r.onend = () => {
    if (voice.rec !== r) return;
    if (voice.held && !voice.failed) {          // Edge ends a session after a pause or ~1 min: keep listening while the button is held
      if (voice.interim) { voice.finalText += voice.interim + " "; voice.interim = ""; }
      try { voice.rec = makeRec(); voice.rec.start(); return; } catch { }
    }
    voice.rec = null; finishVoice();
  };
  return r;
}
function startHold(via) {
  if (voice.held || voice.rec) return;
  if (hf.on) { toast("Hands-free is on: just talk."); return; }
  Object.assign(voice, { held: true, via, base: $("#instr").value.trim(), finalText: "", interim: "", failed: false, t0: Date.now() });
  micUI(true);
  if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) { voice.held = false; return voiceServer(); }
  try { voice.rec = makeRec(); voice.rec.start(); } catch { voice.held = false; voice.rec = null; voiceServer(); }
}
function endHold() {
  if (!voice.held) return;
  voice.held = false;
  setTimeout(() => { try { voice.rec ? voice.rec.stop() : finishVoice(); } catch { finishVoice(); } }, 400);  // don't cut off the last word
}
function finishVoice() {
  micUI(false);
  if (voice.interim) { voice.finalText += voice.interim; voice.interim = ""; }
  showVoiceText();
  if (voice.failed === "network") { voice.failed = false; return voiceServer(); }
  if (!voice.finalText.trim()) {
    toast(Date.now() - voice.t0 < 800 ? "Hold the mic button (or Ctrl+M) while you speak, and let go to send." : "I didn't catch that - hold the button and speak a little closer to the microphone.", 5000);
    return;
  }
  if ($("#instr").value.trim()) { spokenSubmit = true; $("#form").requestSubmit(); }
}
const micBtn = $("#mic");
micBtn.addEventListener("pointerdown", e => { if (e.button !== 0) return; e.preventDefault(); try { micBtn.setPointerCapture(e.pointerId); } catch { } startHold("pointer"); });
for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) micBtn.addEventListener(ev, () => { if (voice.via === "pointer") endHold(); });
micBtn.addEventListener("contextmenu", e => e.preventDefault());
const miniMic = $("#mini-mic");   // the small window's Talk button: the same hold-to-speak as the big one
miniMic.addEventListener("pointerdown", e => { if (e.button !== 0) return; e.preventDefault(); try { miniMic.setPointerCapture(e.pointerId); } catch { } startHold("pointer"); });
for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) miniMic.addEventListener(ev, () => { if (voice.via === "pointer") endHold(); });
miniMic.addEventListener("contextmenu", e => e.preventDefault());
document.addEventListener("keydown", e => { if (e.ctrlKey && !e.altKey && (e.key === "m" || e.key === "M")) { e.preventDefault(); if (!e.repeat) startHold("key"); } });
document.addEventListener("keyup", e => { if (voice.via === "key" && voice.held && (e.key === "m" || e.key === "M" || e.key === "Control")) endHold(); });
window.addEventListener("blur", () => endHold());
$("#instr").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#form").requestSubmit(); } });
document.querySelectorAll(".hint-row").forEach(h => h.onclick = () => { if (h.dataset.mode) setMode(h.dataset.mode); ask(h.dataset.q); });
async function stopAll() {
  try {
    await api("/stop", "POST");
    for (const t of tasks.values()) if (t.remote && !["Completed", "Failed", "Cancelled", "Incomplete"].includes(t.state)) await api(`/peers/${t.remote.id}/rpc`, "POST", { method: "cancel_task", params: { id: t.id } });
  } catch { }
  toast("The task has been stopped.");
}
$("#stop").onclick = stopAll;

// ---------------------------------------------------------------- hands-free voice: keeps listening, talks back, works from any app (Ctrl+Alt+H)
// Words start and correct tasks. They never approve: sending, deleting and overwriting always need the button on the card.
// You can talk over it: speech while it speaks cuts the reply off, and speech while a task runs pauses the task until you finish.
const hf = { on: false, rec: null, text: "", interim: "", flushAt: 0, startAt: 0, idleAt: 0, speaking: false, speakEnd: 0, spokeAt: 0, over: "", heard: "", firstAt: 0, queue: [], told: new Set(), fails: 0, key: false, tick: null, unlock: null, held: false };
const HF_IDLE = 180000;
const hfPause = () => Math.round((Number(S?.settings?.voice_pause) || 2) * 1000);      // Settings > General: how long a pause ends a sentence
const hfBarge = () => S?.settings?.voice_barge_in !== false;
const SR = () => window.SpeechRecognition || window.webkitSpeechRecognition;
const hfNorm = s => s.toLowerCase().replace(/['’]/g, "").replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ").replace(/\s+/g, " ").trim().replace(/^(hey |ok |okay )?(ram ai|ramai) /, "");
const set = s => new Set(s.split("|"));
const HF_STOP = set("stop|stop it|stop now|stop that|stop everything|stop the task|cancel|cancel it|cancel that|cancel the task|रुको|रुक जाओ|बंद करो|ఆపు|ఆగు|ఆపండి");
const HF_OFF = set("stop listening|go to sleep|voice off|turn off voice|turn voice off|hands free off|turn off hands free");
const HF_MUTE = set("mute|mute yourself|mute voice|be quiet|stay quiet|dont talk|stop talking|silent mode");
const HF_UNMUTE = set("unmute|unmute yourself|unmute voice|speak|speak again|you can talk|talk to me|talk again");
const HF_PAUSE_W = set("pause|hold on|take control"), HF_RESUME = set("resume|continue|carry on");
const HF_NOT = set("no|nope|dont|not|reject|decline|नहीं|मत|వద్దు");
const HF_YES = set("yes|yeah|yep|ok|okay|sure|approve|approved|confirm|confirmed|send|go|ahead|do|it|please|now|that|this|the|mail|email|message|हाँ|हां|ठीक|है|भेजो|అవును|సరే|పంపు");
const hfIsCmd = n => HF_STOP.has(n) || HF_OFF.has(n) || HF_PAUSE_W.has(n) || HF_RESUME.has(n) || HF_MUTE.has(n) || HF_UNMUTE.has(n);
let pendingAps = [];

// a worker's clock keeps time when the window is minimised or covered; page timers are slowed down then
function hfClock(fn) {
  const w = new Worker(URL.createObjectURL(new Blob(["setInterval(()=>postMessage(0),200)"], { type: "text/javascript" })));
  w.onmessage = fn; return w;
}
// Mute = RAM AI does not speak; it keeps listening to you, shows what it would have said, and the cue below stays on screen.
const muted = () => S?.settings?.voice_replies === false;
function voiceChip() {
  const m = muted(), on = hf.on, off = micOff(), wake = !!S?.settings?.wake_word;
  $("#hfbar").classList.toggle("off", off); $("#hfbar .tki use").setAttribute("href", "icons.svg#" + (off ? "mic-off" : "mic"));
  const c = $("#hfstate"); c.hidden = !on; c.classList.toggle("off", off); c.classList.toggle("muted", m && !off); c.textContent = off ? "Not listening" : m ? "Voice on · muted" : "Voice on";
  const mc = $("#mini-voice"); mc.hidden = !on && !wake; mc.classList.toggle("off", off); mc.classList.toggle("muted", on && m && !off);
  mc.textContent = off ? "Not listening" : !on ? "Waiting for the wake phrase" : m ? "Muted · still listening to you" : "Voice on · listening";
  for (const b of [$("#hfear"), $("#mini-ear"), $("#wake-ear")]) {
    b.hidden = b.id === "hfear" ? !on : b.id === "wake-ear" ? on || !wake : !on && !wake;
    b.setAttribute("aria-pressed", String(off)); b.querySelector("span").textContent = off ? "Listen again" : "Stop listening";
    b.querySelector("use").setAttribute("href", "icons.svg#" + (off ? "mic" : "mic-off"));
    b.title = (off ? "Let RAM AI hear you again" : "RAM AI lets go of the microphone: it hears nothing, not even the wake phrase, until you press this again") + " (Ctrl+Alt+L, from any app)";
  }
  for (const b of [$("#hfmute"), $("#mini-mute")]) {
    if (b.id === "mini-mute") b.hidden = !on;
    b.classList.toggle("on", m); b.setAttribute("aria-pressed", String(m));
    b.querySelector("span").textContent = m ? "Unmute voice" : "Mute voice"; b.querySelector("use").setAttribute("href", "icons.svg#" + (m ? "volume-x" : "volume-2"));
    b.title = (m ? "Let RAM AI speak again" : "Mute RAM AI's voice. It keeps listening to you") + " (Ctrl+Alt+M)";
  }
}
// Stop listening = the microphone is let go, for hands-free voice and for the wake phrase, until you switch it back on yourself.
const micOff = () => !!S?.settings?.mic_off;
function micSync(off) {
  if (!S?.settings || off === micOff()) return;
  S.settings.mic_off = off; wakeNow = null;
  if (off) { hf.text = hf.interim = hf.over = ""; hf.flushAt = 0; hf.note = ""; hfDrop(); hf.rec = null; hfRelease(); } else { hf.startAt = 0; hf.idleAt = Date.now() + HF_IDLE; }
  hfUI();
}
async function setMic(off) {
  hf.micAt = Date.now() + 3000; micSync(off);
  try { await api("/voice/mic", "POST", { off }); } catch (x) { toast(x.message); }
}
async function setMuted(m, keepSpeaking) {
  if (S?.settings) S.settings.voice_replies = !m;
  if (m && !keepSpeaking) hfHush();
  hf.muteAt = Date.now() + 3000;      // do not let the next check of the server undo it
  hfUI();
  try { await api("/voice/mute", "POST", { muted: m }); } catch (x) { toast(x.message); }
}
function hfUI() {
  const b = $("#hf"), bar = $("#hfbar"); b.classList.toggle("on", hf.on); b.setAttribute("aria-pressed", String(hf.on)); b.querySelector("span").textContent = hf.on ? "Turn voice off" : "Hands-free";
  b.title = (hf.on ? "Turn hands-free voice off" : "Keep listening, so you can just talk") + (hf.key ? " (Ctrl+Alt+H, from any app)" : "");
  if (!hf.on) wakeChip();
  voiceChip();
  bar.hidden = !hf.on; bar.classList.toggle("talk", hf.speaking); bar.classList.toggle("muted", muted()); if (!hf.on) return;
  const said = (hf.text + " " + hf.interim).trim();
  $("#hfmsg").textContent = hf.speaking ? hf.saying : micOff() ? "Not listening. Press “Listen again” when you want to talk." : said || hf.note || (muted() ? "Muted, but still listening. Say what you need done." : steerTarget() ? "Listening. Say what to change, or “stop”." : "Listening. Say what you need done.");
  $("#hfhush").hidden = !hf.speaking;
}
async function hfStart() {
  if (hf.on) return;
  if (micOff()) await setMic(false);      // you switched voice on yourself, so you want to be heard (the wake phrase cannot do this: it is off too)
  hf.byWake = 0; hf.calledAt = Date.now();      // what is said straight after switching it on is meant for RAM AI
  if (!SR()) { toast("Hands-free voice needs Microsoft Edge. You can still hold the mic button to speak.", 7000); return; }
  if (navigator.locks) {    // two RAM AI windows must not both listen
    const got = await new Promise(res => navigator.locks.request("ramai-voice", { ifAvailable: true }, l => { if (!l) { res(false); return; } return new Promise(free => { hf.unlock = free; res(true); }); }));
    if (!got) { toast("Hands-free is already on in another RAM AI window.", 5000); return; }
  }
  endHold();
  Object.assign(hf, { on: true, text: "", interim: "", note: "", flushAt: 0, startAt: 0, fails: 0, speaking: false, queue: [], told: new Set(), idleAt: Date.now() + HF_IDLE });
  hf.tick = hfClock(hfTick); hfListen(); hfSay(RamVoice.line("on")); hfApprovals(pendingAps); hfUI();
  api("/voice/handsfree", "POST", { on: true }).catch(() => { });
}
function hfStop(why, unused) {
  if (!hf.on) return;
  hf.on = false; hf.tick?.terminate(); hf.unlock?.(); hf.unlock = null; hf.queue = []; hf.speaking = false;
  try { speechSynthesis.cancel(); } catch { }
  hfDrop(); hf.rec = null; hfRelease(); hfUI(); toast(why || "Hands-free voice is off.", why ? 8000 : 3000);
  api("/voice/handsfree", "POST", { on: false, unused: !!unused }).catch(() => { });
}
// While you talk during a task, the task waits (before its next screen action) so it doesn't run on with the old plan.
async function hfHold() {
  if (hf.held || !hfBarge() || !activeTasks().length || $("#takectl").classList.contains("on")) return;
  hf.held = Date.now();
  try { await api("/takeover", "POST", { on: true }); } catch { hf.held = false; }
}
async function hfRelease() {
  if (!hf.held) return;
  hf.held = false;
  try { await api("/takeover", "POST", { on: false }); } catch { }
}
function hfDrop() { const r = hf.rec; if (r) { r._dead = true; try { r.abort(); } catch { } } }    // what it still hears is thrown away
function hfListen() {
  if (!hf.on || micOff() || (hf.speaking && !hfBarge()) || hf.rec) return;
  const r = new (SR())(), born = Date.now(); hf.rec = r;
  r.lang = S?.settings?.voice_lang || "en-IN"; r.continuous = true; r.interimResults = true;
  r.onresult = e => {
    if (r._dead || !hf.on || micOff()) return;
    if (hf.speaking && !r._barged) {          // heard while RAM AI talks: its own voice, or you cutting in?
      let heard = ""; for (let i = e.resultIndex; i < e.results.length; i++) heard += " " + e.results[i][0].transcript;
      if (!hfIsCmd(hfNorm(heard)) && RamVoice.isEcho(heard, hf.saying)) { hf.heard = heard.trim(); return; }
      r._barged = true; hf.over = hf.saying; hfHush();
    }
    if (!hf.text && !hf.interim) hf.firstAt = Date.now();
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) { const t = e.results[i][0].transcript; if (e.results[i].isFinal) hf.text = (hf.text + " " + t).trim(); else interim += t; }
    hf.interim = interim; hf.note = ""; hf.fails = 0; hf.idleAt = Date.now() + HF_IDLE;
    const said = (hf.text + " " + interim).trim();
    if (said && hfYours(said)) hfHold();
    hf.flushAt = Date.now() + Math.max(interim ? 2500 : 0, RamVoice.endWait(said, hfPause(), hfIsCmd(hfNorm(said)))); hfUI();
  };
  r.onerror = e => {
    if (r._dead || !hf.on) return;
    if (e.error === "not-allowed" || e.error === "service-not-allowed") hfStop("The microphone is blocked. Allow it for RAM AI in Edge, and in Windows Settings > Privacy > Microphone.");
    else if (e.error === "audio-capture") hfStop("No microphone found. Connect one and try again.");
    else if (e.error === "network" && ++hf.fails > 3) hfStop("Speech recognition cannot reach its online service. Check the internet connection. Hands-free is off.");
  };
  r.onend = () => {
    if (hf.rec !== r) return;
    hf.rec = null;
    if (!hf.on) return;
    if (!r._dead && hf.interim) { hf.text = (hf.text + " " + hf.interim).trim(); hf.interim = ""; hf.flushAt = Date.now() + RamVoice.endWait(hf.text, hfPause(), hfIsCmd(hfNorm(hf.text))); }
    if (Date.now() - born < 500 && !r._dead) hf.startAt = Date.now() + 1000; else hfListen();    // Edge ends a session after a silence: start the next one
  };
  try { r.start(); } catch { hf.rec = null; hf.startAt = Date.now() + 1000; }
}
// Your words, without any of its own reply that the microphone picked up.
function hfYours(said) {
  if (hf.over) {
    const own = new Set(RamVoice.words(hf.over)), rest = RamVoice.words(said).filter(w => !own.has(w)).join(" ");
    return RamVoice.isCall(rest, S?.settings?.wake_phrase) ? rest : RamVoice.yours(said, hf.over);     // its name, said across the reply
  }
  return hf.firstAt - hf.spokeAt < 1200 && RamVoice.isTail(said, hf.saying) ? "" : said;
}
let hfPolling = false;
function hfTick() {
  if (!hf.on) return;
  const now = Date.now();
  if (now - (hf.toldAt || 0) > 15000) { hf.toldAt = now; api("/voice/handsfree", "POST", { on: true }).catch(() => { }); }    // still on: a closed window must not keep the wake phrase off
  if (activeTasks().length || micOff()) hf.idleAt = now + HF_IDLE;
  // The wake phrase switched voice on, but nobody asked for anything: it was a mistake, so stop listening again.
  if (hf.byWake && now - hf.byWake > 15000 && !hf.text && !hf.interim && !hf.speaking && !activeTasks().length && !pendingAps.length) { hfStop(`No request came, so I stopped listening. Say “${S?.settings?.wake_phrase || "hey ram ai"}” when you need me.`, true); return; }
  if (now - (hf.muteAt || 0) > 2000) {      // Ctrl+Alt+M mutes from outside this window
    hf.muteAt = now;
    api("/voice/state").then(v => { if (hf.on && v && v.muted !== muted()) { if (S?.settings) S.settings.voice_replies = !v.muted; if (v.muted) hfHush(); hfUI(); } if (v && now > (hf.micAt || 0)) micSync(!!v.mic_off); }).catch(() => { });
  }
  if (hf.speaking) { if (now > hf.speakEnd) { try { speechSynthesis.cancel(); } catch { } hfSpoken(); } else if (hfBarge() && !hf.rec && now >= hf.startAt) hfListen(); }
  else if (hf.flushAt && now >= hf.flushAt) hfFlush();
  else if (hf.queue.length && !hf.text && !hf.interim) hfSpeak();
  else if (!hf.rec && now >= hf.startAt) hfListen();
  if (hf.held && now - hf.held > 30000 && !hf.text && !hf.interim) hfRelease();      // never leave a task waiting on speech that went nowhere
  if (now > hf.idleAt) { hfStop("Hands-free voice turned itself off after 3 quiet minutes."); return; }
  if (document.hidden && !hfPolling) { hfPolling = true; Promise.all([pollTasks(), pollApprovals()]).finally(() => setTimeout(() => hfPolling = false, 0)); }
}
function hfFlush() {
  const said = hfYours((hf.text + " " + hf.interim).replace(/\s+/g, " ").trim()), cut = !!hf.interim;
  hf.text = hf.interim = hf.over = ""; hf.flushAt = 0;
  if (cut) hfDrop();      // its final version would repeat these words
  if (said) hfHeard(said); else hfRelease(); hfUI();
}
async function hfHeard(said) {
  const n = hfNorm(said), tgt = steerTarget(), words = n.split(" ").filter(Boolean);
  const ap = pendingAps.filter(a => !tgt || a.task_id === tgt.id).pop() || pendingAps[pendingAps.length - 1];
  hf.note = "Heard: “" + short(said, 90) + "”";
  try {
    if (hfIsCmd(n)) hf.byWake = 0;
    if (HF_OFF.has(n)) return hfStop();
    if (HF_MUTE.has(n)) { hfSay(RamVoice.line("muted")); return setMuted(true, true); }       // the sentence is queued first, so it still gets said
    if (HF_UNMUTE.has(n)) { await setMuted(false); return hfSay(RamVoice.line("unmuted")); }
    if (RamVoice.isCall(said, S?.settings?.wake_phrase)) { hf.calledAt = Date.now(); if (hf.byWake) hf.byWake = Date.now(); return hfSay(RamVoice.line("here")); }     // its name alone is not a task
    if (HF_STOP.has(n)) { await hfRelease(); if (!activeTasks().length) return hfSay(RamVoice.line("idle")); await stopAll(); return hfSay(RamVoice.line("stopped")); }
    if (activeTasks().length && HF_PAUSE_W.has(n)) { hf.held = false; await setTakeover(true); return hfSay(RamVoice.line("paused")); }
    if ($("#takectl").classList.contains("on") && HF_RESUME.has(n)) { hf.held = false; await setTakeover(false); return hfSay(RamVoice.line("resumed")); }
    if (ap && ap.kind !== "question") {
      // Approving by voice: it reads the action out and asks you to say "confirm". Only that word approves; a plain "yes" gets a reminder,
      // "no" always works, and the button-only kinds (pairing, running code, ...) never take a spoken answer.
      const vd = RamVoice.verdict(said, HF_YES, HF_NOT);
      if (vd === "no") { await api("/approvals/" + ap.id, "POST", { decision: "reject", scope: "once", via: "voice" }); apKey = ""; return hfSay(RamVoice.line("cancelled")); }
      if (vd === "yes" || vd === "confirm") {
        if (!ap.voice || S?.settings?.voice_approvals === false) return hfSay(RamVoice.line("button"));
        if (vd === "yes") { hfAsk(ap); return hfSay(RamVoice.line("sayConfirm")); }
        try { await api("/approvals/" + ap.id, "POST", { decision: "approve", scope: "once", via: "voice" }); apKey = ""; return hfSay(RamVoice.line("approved")); }
        catch (e) { hfAsk(ap); return hfSay(RamVoice.line("sayConfirm")); }       // it had not been read out yet: do that now, approve nothing
      }
    }
    const fresh = /^\s*(start a |a )?new task\b[\s:,.-]*/i, isNew = fresh.test(said), text = isNew ? said.replace(fresh, "") : said;
    const answers = ap && ap.kind === "question" && tgt && ap.task_id === tgt.id;
    const t0 = tgt ? null : chatNext(), goesOn = !isNew && !!t0 && nowSec() + (t0.skew || 0) - lastTouch(t0) < 180 && RamVoice.isFollowUp(text);     // "continue", right after an answer
    if (!answers && !goesOn && (hfNorm(text).split(" ").length < 2 || words.every(w => HF_YES.has(w)))) { hf.note += " (ignored)"; return; }    // a stray word is not a task
    // Talk nearby is not a request: it has to sound like one, unless it follows the name (or "new task") within a few seconds.
    const english = String(S?.settings?.voice_lang || "en").startsWith("en");
    if (!answers && !isNew && !goesOn && english && Date.now() - (hf.calledAt || 0) > 12000 && !RamVoice.isRequest(text, activeTasks().length > 0)) {
      hf.note += " (not a request, so ignored - say the name first if you meant it)"; return; }
    hf.calledAt = hf.byWake = 0;
    const how = await dispatch(text, { spoken: true, fresh: isNew, m: "ask" });
    hfSay(RamVoice.line({ new: "start", queued: "queued", changed: "changed", answered: "answered", waiting: "waiting" }[how] || "start"));
  } catch (e) { hfSay(e.message); toast(e.message, 5000); } finally { hfRelease(); hfUI(); }
}
// Spoken text: paths and links are read by name only ("C:\...\Nature_Lake_Bondhus_Norway.jpg" -> "Nature Lake Bondhus Norway",
// "https://commons.wikimedia.org/..." -> "a wikimedia link"). The screen keeps the full text.
const SAY_EXT = "jpe?g|png|gif|bmp|webp|svg|ico|xlsx|xlsm|xls|csv|docx?|pdf|pptx?|txt|md|json|xml|zip|rar|7z|mp3|mp4|wav|m4a|mov|avi|py|ps1|bat|cmd|exe|msi|html?|lnk|log|db|ini|cfg|yaml|yml";
function sayName(n) { return n.replace(new RegExp(`\\.(${SAY_EXT})$`, "i"), "").replace(/[_.]+/g, " ").replace(/\s*-\s*/g, " ").replace(/\s+/g, " ").trim(); }
function sayable(t) {
  return String(t || "")
    .replace(/\[([^\]]+)\]\((?:https?:\/\/|www\.)[^)]+\)/g, "$1")
    .replace(/\b(?:https?:\/\/|www\.)([^\s/?#)]+)(?:[^\s)]*[^\s).,;:!?'"])?/gi, (_, host) => {
      const parts = host.replace(/^www\./i, "").split(".").filter(Boolean);
      let name = parts.length > 2 && /^(co|com|org|net|gov|ac|edu)$/i.test(parts[parts.length - 2]) ? parts[parts.length - 3] : parts[parts.length - 2] || parts[0];
      name = name || "web";
      return `${/^[aeiou]/i.test(name) ? "an" : "a"} ${name} link`;
    })
    .replace(new RegExp(`(?:[A-Za-z]:|\\\\\\\\[^\\\\\\s]+|%\\w+%|~)?(?:\\\\[^\\\\\\n:*?"<>|]+)+\\.(?:${SAY_EXT})\\b`, "gi"), p => sayName(p.split("\\").pop()))
    .replace(/(?:[A-Za-z]:|%\w+%)\\(?:[^\\\n:*?"<>|]+\\)+(?=\s|$|[.,;)])|(?:[A-Za-z]:|%\w+%)\\(?:[^\\\s,;:()"']+\\?)*/g, p => { const n = p.replace(/\\+$/, "").split("\\").pop(); return /^([A-Za-z]:|%\w+%)$/.test(n) ? `the ${n.replace(/[:%]/g, "")} drive` : `${sayName(n)} folder`; })
    .replace(new RegExp(`\\b[\\w-]+(?:[._ -][\\w-]+)*\\.(?:${SAY_EXT})\\b`, "gi"), sayName)
    .replace(/_/g, " ").replace(/[ \t]{2,}/g, " ");
}
function hfSay(t) {
  t = RamVoice.humanise(sayable(t)); if (!hf.on || !t) return;
  if (muted()) { hf.note = "Muted · it would have said: " + short(t, 160); hfUI(); return; }
  hf.queue.push(t);
}
// The voice: the one chosen in Settings, else the most natural one for the language (Microsoft's "Natural" voices sound like a person,
// the built-in ones like a machine). Settings > Voice: "natural online voices" off = only voices installed on this PC.
const hfVoice = (lang, local) => RamVoice.pickVoice(speechSynthesis.getVoices(), { lang, name: S?.settings?.voice_name, natural: !local && S?.settings?.voice_natural !== false });
function hfSpeak() {
  const t = hf.queue.shift(); if (!("speechSynthesis" in window)) return;
  hf.speaking = true; hf.saying = t; hf.speakEnd = Date.now() + 4000 + t.length * 110; hf.over = hf.heard = "";
  hfDrop(); hf.rec = null; hf.startAt = 0; hfUI();    // a fresh ear for every reply: one you already talked over no longer tells its voice from yours
  const pref = S?.settings?.voice_lang || "en-IN", lang = /[^\u0000-ɏ -⯿]/.test(t) ? pref : pref.startsWith("en") ? pref : "en-IN";
  const say = local => {
    const u = new SpeechSynthesisUtterance(t), v = hfVoice(lang, local); u.lang = lang;
    if (v) { u.voice = v; u.rate = /natural|neural/i.test(v.name) ? 1 : 0.95; }
    u.onend = () => { if (hf.utter === u) hfSpoken(); };
    u.onerror = () => {
      if (hf.utter !== u) return;
      if (!local && v && v.localService === false) { try { speechSynthesis.cancel(); } catch { } return say(true); }     // offline: a voice on this PC
      hfSpoken();
    };
    hf.utter = u;
    try { speechSynthesis.speak(u); } catch { hfSpoken(); }
  };
  say(false);
}
function hfSpoken() {
  hf.utter = null; hf.speaking = false; hf.spokeAt = Date.now(); hf.startAt = Date.now() + 300; hf.idleAt = Date.now() + HF_IDLE;
  if (hf.rec && !hf.rec._barged) {
    if (RamVoice.begun(hf.heard, hf.saying)) {      // you started talking over its last words: keep listening to your sentence
      hf.rec._barged = true; hf.over = hf.saying; hf.interim = hf.heard; hf.flushAt = Date.now() + RamVoice.endWait(hf.heard, hfPause(), false);
    } else { hfDrop(); hf.rec = null; }      // the tail of its own reply must not become your next task
  }
  hfUI();
}
function hfHush() { hf.queue = []; const was = hf.speaking; try { speechSynthesis.cancel(); } catch { } if (was) hfSpoken(); }
function hfBrief(res) {      // the outcome in a sentence or two; details stay on the screen
  const lines = String(res || "").split("\n").map(l => l.trim()).filter(l => l && !/^(\||```|[-*_]{3,}$)/.test(l) && !CHECK_RE.test(l));
  let s = RamVoice.humanise(sayable((lines[0] || "").replace(/^#+\s*|^[-*•]\s+/, "")).replace(/[*_`]/g, ""));
  if (s.length > 240) s = s.slice(0, 240).replace(/\s\S*$/, "") + "…";
  const c = checks(res);
  return s + (c ? ` ${c === 1 ? "One thing needs" : c + " things need"} your check on screen.` : lines.length > 1 ? " The details are on screen." : "");
}
function hfTaskDone(t) {
  if (!hf.on || t.instruction.startsWith("[Scheduled")) return;
  const lead = (k, b) => /^(all done|done|finished|sorry|i couldn't|i only|only part)/i.test(b) ? b : RamVoice.line(k) + " " + b;     // the answer often starts that way itself
  if (t.state === "Completed") hfSay(lead("done", hfBrief(t.result))); else if (t.state === "Incomplete") hfSay(lead("partly", hfBrief(t.result || t.error))); else if (t.state === "Failed") hfSay(lead("failed", hfBrief(t.error)));
}
const hfAsk = a => api("/approvals/" + a.id + "/voice_ask", "POST").catch(() => { });      // tell the server a spoken confirm was asked for (it checks)
function hfApprovals(list) {
  if (!hf.on) return;
  for (const a of list) { if (hf.told.has(a.id)) continue; hf.told.add(a.id);
    if (a.kind === "question") { hfSay(RamVoice.line("question") + " " + short(sayable(a.summary), 260)); continue; }
    const ask = "I need your okay" + (SAY_ASK[a.tool] || " for this one") + ". ";
    if (a.voice && S?.settings?.voice_approvals !== false && !micOff()) { hfAsk(a); hfSay(ask + RamVoice.gist(a.summary) + ". Say confirm to go ahead, or no to leave it. You can also press the button."); }
    else hfSay(ask + "Have a look at the screen and press the button, or tell me what to change."); }
}
$("#hf").onclick = () => hf.on ? hfStop() : hfStart();
$("#hfhush").onclick = hfHush;
$("#hfmute").onclick = () => setMuted(!muted());
for (const b of [$("#hfear"), $("#mini-ear"), $("#wake-ear")]) b.onclick = () => setMic(!micOff());
document.addEventListener("keydown", e => { if (e.key === "Escape" && hf.on) { if (hf.speaking) hfHush(); else if (hf.text || hf.interim) { hf.text = hf.interim = ""; hf.flushAt = 0; hfDrop(); hf.note = "Discarded. Listening."; hfRelease(); hfUI(); } } });
let wakeTimer = 0;
// On the main screen: is the wake phrase really being listened for? (so a silent failure can never go unnoticed)
let wakeNow = null;
function wakeChip() {
  const c = $("#wakechip"), w = wakeNow; if (!c) return;
  c.hidden = hf.on || !w || !w.enabled || micOff(); if (c.hidden) return;
  const bad = w.error || w.problem;
  c.classList.toggle("bad", !!bad); c.textContent = bad ? (w.stuck ? "Microphone stuck" : "Can’t hear you") : w.listening ? `Say “${w.phrase}”` : "Getting ready…";
  c.title = bad ? "Wake phrase: " + bad + " Click for details." : w.listening ? "RAM AI is listening for the wake phrase. " + wakeHeard(w) : "";
}
async function wakePoll() {
  for (;;) {
    if (!document.hidden && S?.settings?.wake_word && !hf.on) { try { wakeNow = await api("/voice/wake"); } catch { } } else if (!S?.settings?.wake_word) wakeNow = null;
    wakeChip(); await sleep(4000);
  }
}
wakePoll();
function wakeHeard(w) {      // what the wake phrase listener last made of the sound
  const h = w.heard[w.heard.length - 1], ago = s => s < 2 ? "just now" : s < 90 ? s + " s ago" : Math.round(s / 60) + " min ago";
  const ear = w.problem ? ` Windows reports: ${w.problem}.` : "";
  if (!h) return (w.sound_ago === null ? "No sound from the microphone yet." : `Sound heard ${ago(w.sound_ago)}, but no known phrase yet.`) + ear;
  return `Last heard “${h.text}” ${ago(h.ago)}` + ({ woke: ": that switched voice on.", unclear: S.settings.wake_strict ? ", but not clearly enough for “Only when very clear”." : ", not clearly enough. Say it once more and it counts." }[h.result] || ": not the wake phrase.") + ear;
}
async function hfKeyLoop() {     // Ctrl+Alt+H, pressed in any app
  let n = -1;
  for (;;) {
    try {
      const r = await api("/voice/hotkey?after=" + n); n = r.n; hf.key = r.ok;
      if (Date.now() > (hf.micAt || 0)) micSync(!!r.mic_off);      // Ctrl+Alt+L or the badge on the screen
      if (r.pressed && r.wake) { if (!hf.on) { await hfStart(); hf.byWake = Date.now(); } else if (hf.speaking) hfHush(); }     // "Hey RAM AI" only ever switches voice on
      else if (r.pressed) { if (hf.on && hf.speaking) hfHush(); else if (hf.on) hfStop(); else await hfStart(); }
      hfUI();
    } catch { await sleep(3000); }
  }
}
if (navigator.locks) navigator.locks.request("ramai-hotkey", hfKeyLoop); else hfKeyLoop();    // one window answers the shortcut

const DONE = ["Completed", "Failed", "Cancelled", "Incomplete"];
const activeTasks = () => [...tasks.values()].filter(t => !DONE.includes(t.state));

async function pollTasks() {
  for (const t of activeTasks()) {
    try {
      if (t.remote) {
        const st = await api(`/peers/${t.remote.id}/rpc`, "POST", { method: "state" });
        const r = st.tasks.find(x => x.id === t.id); if (r) Object.assign(t, { state: r.state, result: r.result, error: r.error });
        renderApprovals(st.approvals, t.remote);
      } else {
        const r = await api(`/tasks/${t.id}/events?after=${t.lastId}`);
        if (r.events.length) { t.events.push(...r.events); t.lastId = r.events[r.events.length - 1].id; onNewEvents(r.events); }
        Object.assign(t, { state: r.state, result: r.result, error: r.error, thinking_since: r.thinking_since, skew: r.now - Date.now() / 1000 });
      }
      renderTask(t);
      if (DONE.includes(t.state) && !t.told) { t.told = true; hfTaskDone(t); }
      if (!activeTasks().length) setCaption("");
    } catch { }
  }
}
async function pollApprovals() { if (remoteSel()) return; try { renderApprovals(await api("/approvals"), null); } catch { } }

// the last chat, so the panel isn't empty after a restart and you can carry on where you stopped
async function loadRecent() {
  try { const r = (await api("/tasks")).find(t => !/^\[(Scheduled|Test of)/.test(t.instruction)); if (r) await openChat(r.thread, false); } catch { }
}

// ================================================================ LEFT PANE: live screen
const winlog = [];
let screenSize = null, lastCaption = "";
function setCaption(t) {
  const c = $("#action-cap");
  if (t === lastCaption) return; lastCaption = t;
  c.textContent = t ? t : ""; c.classList.toggle("hidden", !t);
}
function mapPoint(x, y) {
  const img = $("#screen"), wrap = $("#screen-wrap");
  if (!screenSize || !img.naturalWidth) return null;
  const ir = img.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
  return { left: ir.left - wr.left + x * ir.width / screenSize.w, top: ir.top - wr.top + y * ir.height / screenSize.h };
}
function ripple(x, y) {
  const p = mapPoint(x, y); if (!p) return;
  const r = document.createElement("div"); r.className = "ripple"; r.style.left = p.left + "px"; r.style.top = p.top + "px";
  $("#ripples").appendChild(r); setTimeout(() => r.remove(), 1000);
}
function onNewEvents(evs) {
  for (const e of evs) {
    if (e.event !== "tool_call") continue;
    const a = parse(e.data).args || {};
    if ((e.tool === "click" || e.tool === "mouse_move") && a.x != null) ripple(a.x, a.y);
  }
}
function renderWinlog() {
  $("#winlog").innerHTML = winlog.length ? '<span class="lab">Windows:</span>' + winlog.map(w => `<span class="w" title="${esc(w.t)}"><b>${esc(short(w.t, 34))}</b> ${w.at}</span>`).join("") : '<span class="lab">Window changes will appear here</span>';
}
let lastUrl = null;
async function screenLoop() {
  for (;;) {
    const on = $("#live-on").checked && !document.hidden && $("#screen-wrap").offsetParent !== null;
    const busy = activeTasks().length > 0;
    if (on) {
      try {
        const rd = remoteSel();
        let blobUrl = null, w = null, h = null, cx = null, cy = null, title = "", ctl = false;
        if (rd) {
          const r = await api(`/peers/${rd.id}/rpc`, "POST", { method: "screenshot" });
          blobUrl = "data:image/png;base64," + r.png_b64; w = r.width; h = r.height; title = rd.name;
        } else {
          const r = await api("/screenshot?view=" + $("#view-mode").value, "GET", undefined, true);
          if (r.status === 403) { $("#screen-empty").textContent = "A private window is in front — not shown"; $("#screen").classList.add("hidden"); }
          else if (r.ok) {
            blobUrl = URL.createObjectURL(await r.blob());
            w = +r.headers.get("X-Screen-W"); h = +r.headers.get("X-Screen-H");
            cx = +r.headers.get("X-Cursor-X"); cy = +r.headers.get("X-Cursor-Y");
            title = decodeURIComponent(r.headers.get("X-Window") || ""); ctl = r.headers.get("X-Control") === "1";
          }
        }
        if (blobUrl && !rd && title === "RAM AI" && $("#view-mode").value === "agent") {      // only RAM AI itself is in front: nothing to watch yet
          URL.revokeObjectURL(blobUrl); blobUrl = null; $("#screen").classList.add("hidden"); $("#cursor").classList.add("hidden");
          $("#screen-empty").textContent = "The app will show here when RAM AI starts working in it."; $("#win-chip").textContent = "Live view"; $("#win-chip").title = "";
        }
        if (blobUrl) {
          const img = $("#screen"); img.classList.remove("hidden"); $("#screen-empty").textContent = "";
          await new Promise(res => { img.onload = res; img.onerror = res; img.src = blobUrl; });
          if (lastUrl && lastUrl.startsWith("blob:")) URL.revokeObjectURL(lastUrl); lastUrl = blobUrl;
          screenSize = { w, h };
          const cur = $("#cursor");
          if (cx != null && cx >= 0 && cy >= 0 && cx <= w && cy <= h) { const p = mapPoint(cx, cy); if (p) { cur.style.left = p.left + "px"; cur.style.top = p.top + "px"; cur.classList.remove("hidden"); } }
          else cur.classList.add("hidden");
          $("#win-chip").textContent = title || "—"; $("#win-chip").title = title;
          if (title && (!winlog.length || winlog[winlog.length - 1].t !== title)) {
            winlog.push({ t: title, at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) });
            if (winlog.length > 8) winlog.shift(); renderWinlog();
          }
          img.classList.toggle("ctl", ctl);
          $("#live-dot").className = "dot " + (ctl ? "ctl" : busy ? "work" : "idle");
          $("#live-status").textContent = ctl ? "Controlling mouse & keyboard" : busy ? "Agent is working" : (rd ? "Watching " + rd.name : "Idle");
        }
      } catch (e) { $("#screen-empty").textContent = remoteSel() ? "Remote screen not available (enable 'allow remote screenshots' on that PC)" : "Live view unavailable"; }
    } else {
      $("#live-dot").className = "dot " + (busy ? "work" : "idle");
      $("#live-status").textContent = busy ? "Agent is working (live view off)" : "Live view off";
    }
    await sleep(busy ? +$("#fps").value : 1500);
  }
}
window.addEventListener("resize", () => { $("#cursor").classList.add("hidden"); });
renderWinlog();

// ---------------------------------------------------------------- history
async function loadHistory() {
  const ts = await api("/tasks");
  $("#tasks").innerHTML = ts.map(t => `<div class="t" data-id="${esc(t.id)}"><b>${esc(t.state)}</b> · ${esc(t.device)} · ${esc(t.instruction.slice(0, 110))}</div>`).join("") || '<p class="muted">No tasks yet.</p>';
  document.querySelectorAll("#tasks .t").forEach(el => el.onclick = async () => {
    const a = await api("/audit?limit=300&task_id=" + el.dataset.id);
    $("#audit").textContent = a.reverse().map(x => `${new Date(x.ts * 1000).toLocaleTimeString()}  ${x.event}  ${x.tool || ""}  ${x.data || ""}`).join("\n");
  });
  const a = await api("/audit?limit=100");
  $("#audit").textContent = a.map(x => `${new Date(x.ts * 1000).toLocaleTimeString()}  ${x.event}  ${x.tool || ""}  ${x.data || ""}`).join("\n");
}
$("#clearhist").onclick = async () => { if (confirm("Delete all task history and audit logs on this PC?")) { await api("/history", "DELETE"); loadHistory(); } };
$("#export").onclick = async () => { const d = await api("/export"); const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })); a.download = "ramai-export.json"; a.click(); };

// ---------------------------------------------------------------- settings
async function renderSettings() {
  await loadStatus(); const s = S.settings, el = $("#settings");
  const tg = await api("/telegram").catch(() => ({}));
  el.innerHTML = `
  <section><h3>AI model (reasoning)</h3>
    <p class="muted">Pick which AI plans and runs your tasks. You can switch any time here or in the computer panel of the Agent page. Keys are stored encrypted on this PC (Windows DPAPI).</p>
    ${s.llm_providers.map(p => `<div class="prov ${p.active ? "on" : ""}" data-p="${esc(p.id)}">
      <div class="row"><b>${esc(p.label)}</b>${p.active ? '<span class="pill on">in use</span>' : ""}<span class="muted">${p.ready ? "ready" : (p.needs_key && !p.key_set ? "needs API key" : "not set up")}</span></div>
      ${p.id === "custom" ? `<div class="row"><input class="p-label" placeholder="Name shown in the app" value="${esc(s.custom_label)}"></div>` : ""}
      <div class="row"><input class="p-url" placeholder="Base URL (OpenAI-compatible)" value="${esc(p.base_url)}"><input class="p-model" list="ml-${esc(p.id)}" title="One model, or several separated by commas: the first is used, switch between them in the computer panel" placeholder="Model, e.g. ${p.id === "openai" ? "gpt-6-luna" : p.id === "deepseek" ? "deepseek-flash, deepseek-v4-pro" : p.id === "sarvam" ? "deepseekv4.1-flash-1017" : "model"} (several: comma-separated)" value="${esc(p.models_text || p.model)}"><datalist id="ml-${esc(p.id)}"></datalist></div>
      <div class="row"><input class="p-key" type="password" placeholder="${p.key_set ? "•••••• key saved (type a new one to replace)" : (p.needs_key ? "API key" : "API key (optional)")}">
        <button class="p-save">Save</button><button class="ghost p-test">Test &amp; list models</button><button class="ghost p-use">Use this</button>${p.key_set ? '<button class="ghost p-del">Delete key</button>' : ""}</div>
      <div class="msg p-out"></div></div>`).join("")}
    <p class="muted">Tokens used this session: ${S.usage.prompt_tokens} in / ${S.usage.completion_tokens} out (${S.usage.calls} calls). The model must support tool/function calling.</p></section>
  <section><h3>Pictures of the screen</h3>
    <p class="muted">RAM AI reads the text on your screen on this PC. When that is not enough, it can send a picture of the window it is working in to an AI model that can see. Other apps are blacked out, windows matching the list below are never sent, and every picture is noted in the task.</p>
    <label class="inline"><input type="checkbox" id="v-main" ${s.vision.main ? "checked" : ""}> Use my main AI for this (${esc((s.llm_providers.find(p => p.active) || {}).label || "")}), with the key it already has</label>
    <p class="muted" id="v-state">${S.vision_ready ? "Pictures are on." : "Pictures are off" + (S.vision_why ? ": " + esc(S.vision_why) : "") + "."}</p>
    <label class="inline"><input type="checkbox" id="v-en" ${s.vision.enabled ? "checked" : ""}> Allow pictures</label>
    <label class="inline"><input type="checkbox" id="v-co" ${s.vision.consent ? "checked" : ""}> I understand these pictures leave this PC and can show what is in that window</label>
    <div class="row" id="v-own"><input id="v-url" placeholder="Or a separate model: base URL, e.g. https://…/v1" value="${esc(s.vision.base_url)}"><input id="v-model" placeholder="Vision model name" value="${esc(s.vision.model)}"></div>
    <div class="row"><input id="v-key" type="password" placeholder="${s.secrets_set.vision ? "•••••• saved" : "Vision API key"}"><button id="v-save">Save</button><button class="ghost" id="v-test">Test</button></div>
    <div class="row"><label class="inline"><input type="checkbox" id="v-pause" ${S.screenshot_sharing ? "" : "checked"}> Pause pictures for now</label></div>
    <label>Excluded apps / window-title words (never captured or controlled), one per line<textarea id="s-ex" rows="3">${esc(s.excluded_apps.join("\n"))}</textarea></label>
    <button id="v-ex">Save exclusions</button><div id="v-out" class="msg"></div></section>
  <section><h3>Web search (Tavily)</h3>
    <p class="muted">For reliable live web search, add your free Tavily key (sign up at tavily.com, then copy the key that starts with tvly-). It is stored encrypted on this PC. Your search questions are sent to Tavily. Without a key, RAM AI uses a basic built-in search and drops results that do not match the question.</p>
    <div class="row"><input id="tv-key" type="password" autocomplete="off" placeholder="${s.secrets_set.tavily ? "•••••• key saved (type a new one to replace)" : "Tavily API key (tvly-…)"}"><button id="tv-save">Save</button><button class="ghost" id="tv-test">Test</button>${s.secrets_set.tavily ? '<button class="ghost" id="tv-del">Delete key</button>' : ""}</div>
    <div id="tv-out" class="msg"></div></section>
  <section><h3>Capabilities</h3>
    <div class="row"><span>Web search &amp; reading web pages</span><label class="inline"><input type="checkbox" id="c-web" ${s.web_access !== false ? "checked" : ""}> enabled</label></div>
    <div class="row"><span>Read my Desktop, Documents, Downloads and OneDrive (read-only)</span><button id="c-quick">Grant read access</button></div>
    <p class="muted">Sending, deleting and overwriting always ask first, unless you pick another permission under the task box. That choice covers one task and then switches back. Memory is saved automatically and listed below.</p></section>
  <section id="set-folders"><h3>Folders RAM AI may access</h3>
    <p class="muted">Read-only unless write is ticked. System folders, browser profiles and credential stores are always blocked. Output folder (always writable): ${esc(s.output_dir)}</p>
    <div id="roots">${s.roots.map(r => `<div class="row"><span>${esc(r.path)} — ${r.write ? "read/write" : "read-only"}</span><button class="ghost" data-rm="${esc(r.path)}">Remove</button></div>`).join("")}</div>
    <div class="row"><input id="r-path" placeholder="C:\\Users\\you\\Documents\\Quotes"><button class="ghost" id="r-pick">Browse…</button><label class="inline"><input type="checkbox" id="r-w"> write</label><button id="r-add">Add</button></div></section>
  <section><h3>Outlook (Microsoft Graph)</h3>
    <p class="muted">Needs your own Entra app registration (see docs/GUIDES.md (section 3)). Status: ${esc(S.outlook.account || S.outlook.status)}${S.outlook.error ? " — " + esc(S.outlook.error) : ""}</p>
    <div class="row"><input id="o-id" placeholder="Application (client) ID" value="${esc(s.ms_client_id)}"><input id="o-tenant" placeholder="Tenant (common / your tenant id)" value="${esc(s.ms_tenant)}"><button id="o-save">Save</button></div>
    <div class="row"><button id="o-in">Sign in with Microsoft</button><button class="ghost" id="o-out">Sign out</button></div></section>
  <section><h3>WhatsApp Web (experimental)</h3>
    <p class="muted">Opens WhatsApp Web in a RAM AI-owned Edge profile. You scan the QR code yourself. Unofficial automation can break or breach WhatsApp terms; messages are only sent after your approval.</p>
    <button id="w-open">Open WhatsApp Web</button><span id="w-st" class="muted"></span></section>
  <section><h3>Phone (Telegram)</h3>
    <p class="muted">Give RAM AI instructions from your phone and tap Approve or Decline there. It uses your own private Telegram bot: RAM AI only calls out to Telegram, nothing is opened on this PC. Only the phone you pair can use it. Messages pass through Telegram's servers, so turn on Two-step verification in Telegram.</p>
    ${!tg.enabled ? `<p class="muted">1. In Telegram open <b>@BotFather</b>, send <b>/newbot</b>, pick a name, and copy the token it gives you. 2. Paste it here.</p>
      <div class="row"><input id="tg-token" type="password" placeholder="Bot token, like 123456789:AAH…"><button id="tg-connect">Connect</button></div>`
    : `<p class="muted">Bot: <b>@${esc(tg.bot)}</b> · ${tg.connected ? "connected to Telegram" : "not connected yet"}${tg.error ? " — " + esc(tg.error) : ""}${tg.paired ? " · Paired with <b>" + esc(tg.who) + "</b>" : " · no phone paired yet"}</p>
      ${tg.paired ? `<div class="row"><label class="tog"><input type="checkbox" id="tg-hr" ${tg.phone_high_risk ? "checked" : ""}> Let my phone approve high-risk actions (sending mail or messages, deleting). Off = those must be approved on the PC</label></div>
        <div class="row"><label class="tog"><input type="checkbox" id="tg-ss" ${tg.allow_screenshot ? "checked" : ""}> Allow /screenshot (the picture passes through Telegram)</label></div>
        <div class="row"><button id="tg-test">Send a test message</button><button class="ghost" id="tg-unpair">Unpair this phone</button><button class="ghost" id="tg-disc">Remove bot</button></div>`
      : `<div class="row"><button id="tg-pair">Pair my phone</button><button class="ghost" id="tg-disc">Remove bot</button></div>`}`}
    <div id="tg-out" class="msg"></div></section>
  <section><h3>Two-PC connection (over Tailscale / private VPN)</h3>
    <p class="muted">Paired: ${s.peers.map(p => esc(p.name) + ` <a href="#" data-unpair="${esc(p.id)}">revoke</a>`).join(", ") || "none"}. Listening: ${esc(s.remote.enabled ? s.remote.bind + ":" + s.remote.port : "off")}</p>
    <div class="row"><input id="p-bind" placeholder="This PC's Tailscale IP (100.x.y.z)" value="${esc(s.remote.bind)}"><input id="p-port" value="${esc(s.remote.port)}"><label class="inline"><input type="checkbox" id="p-ss" ${s.remote.allow_screenshot ? "checked" : ""}> allow remote screenshots</label></div>
    <div class="row"><button id="p-on">Start listening</button><button class="ghost" id="p-off">Stop</button><button id="p-code">Generate pairing code</button></div>
    <div class="row"><input id="p-url" placeholder="Other PC's URL, e.g. https://100.64.0.2:8766"><input id="p-c" placeholder="Pairing code"><button id="p-join">Pair</button></div>
    <div id="p-out" class="msg"></div></section>
  <section><h3>Memory (user-approved preferences)</h3><div id="mem"></div></section>
  <section><h3>What RAM AI has learned</h3><p class="muted">Short notes it writes for itself when a task only worked after something failed. They are about operating apps, never about approvals. Delete any that are wrong.</p><div id="lessons"></div></section>
  <section><h3>General</h3><div class="row"><input id="g-user" value="${esc(s.user_name || "")}" placeholder="Your name"><button id="g-usave">Save my name</button></div>
    <div class="row"><input id="g-name" value="${esc(s.device_name)}"><button id="g-save">Rename this PC</button></div>
    <div class="row"><label class="muted" style="flex:0 0 auto">Voice language</label><select id="g-vlang">${[["en-IN", "English (India)"], ["en-US", "English (US)"], ["en-GB", "English (UK)"], ["hi-IN", "Hindi"], ["te-IN", "Telugu"], ["ta-IN", "Tamil"], ["kn-IN", "Kannada"], ["ml-IN", "Malayalam"], ["mr-IN", "Marathi"], ["bn-IN", "Bengali"], ["gu-IN", "Gujarati"]].map(([v, n]) => `<option value="${v}" ${v === (s.voice_lang || "en-IN") ? "selected" : ""}>${n}</option>`).join("")}</select>
      <span class="muted small" style="flex:0 0 auto">Hold the mic button (or Ctrl+M) while you speak, let go to send</span></div>
    <p class="muted small">Hands-free: press Hands-free under the task box, or Ctrl+Alt+H in any app, and just talk. Say “stop” to stop the task and “stop listening” to turn it off. Approving by voice: RAM AI reads the action out and you say “confirm” (a plain “yes” is not enough); “no” always works. Pairing, running code and installing stay button-only. Edge turns your speech into text online. Replies use the most natural voice available (see Voice below). Two different switches: <b>Mute voice</b> (Ctrl+Alt+M) stops RAM AI from speaking while it keeps listening; <b>Stop listening</b> (Ctrl+Alt+L, or the badge on the screen while a task runs) lets go of the microphone, also for the wake phrase, until you switch it back on.</p>
    <div class="row"><label class="tog"><input type="checkbox" id="g-wake" ${s.wake_word ? "checked" : ""}> Listen for a wake phrase: say it and hands-free voice switches on</label>
      <input id="g-wphrase" value="${esc(s.wake_phrase || "hey ram ai")}" style="max-width:12em" aria-label="Wake phrase"><button class="ghost" id="g-wsave">Save phrase</button>
      <select id="g-wstrict" aria-label="How easily the wake phrase is accepted"><option value="" ${s.wake_strict ? "" : "selected"}>Normal (recommended)</option><option value="1" ${s.wake_strict ? "selected" : ""}>Only when very clear</option></select></div>
    <p class="muted small" id="g-wstat">The wake phrase is recognised by Windows on this PC; nothing is sent anywhere. The microphone stays on in the background while this is switched on (Windows shows the microphone icon).</p><button id="g-wsound" class="ghost" hidden>Restart Windows sound</button>
    <div class="row"><label for="g-vpause">Hands-free waits</label><select id="g-vpause">${[[1.5, "1.5 seconds"], [2, "2 seconds (recommended)"], [2.5, "2.5 seconds"], [3, "3 seconds"], [4, "4 seconds"]].map(([v, n]) => `<option value="${v}" ${Number(s.voice_pause || 2) === v ? "selected" : ""}>${n}</option>`).join("")}</select>
      <span class="muted small" style="flex:0 0 auto">of silence before your sentence counts as finished (twice as long after “and”, “um”)</span></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-barge" ${s.voice_barge_in !== false ? "checked" : ""}> Let me interrupt: talking while RAM AI speaks stops its reply, and talking during a task pauses the task until I finish</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-ctl" ${s.always_allow_control !== false ? "checked" : ""}> Always let RAM AI use the mouse and keyboard during a task, without asking each time. Sending, deleting and overwriting still ask you</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-vappr" ${s.voice_approvals !== false ? "checked" : ""}> Let me approve by voice: RAM AI reads the action out (who it goes to, what it does) and I say “confirm”. Off = I always press the button</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-vmute" ${s.voice_replies === false ? "checked" : ""}> Mute: RAM AI does not speak, but keeps listening (Ctrl+Alt+M)</label></div>
    <div class="row"><label for="g-vname">Voice</label><select id="g-vname"></select><button class="ghost" id="g-vtry" type="button">Hear it</button></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-vnat" ${s.voice_natural !== false ? "checked" : ""}> Use Microsoft's natural online voices: they sound like a person. The words it says are sent to Microsoft to be spoken. Off = only voices installed on this PC</label></div>
    <div class="row"><label for="g-dock">While a task runs</label><select id="g-dock">
      <option value="hide" ${s.dock_while_working !== false && !["mini", "side"].includes(s.work_view) ? "selected" : ""}>RAM AI minimises, so you see only the window of the task. It comes back when it needs you</option>
      <option value="mini" ${s.dock_while_working !== false && s.work_view === "mini" ? "selected" : ""}>RAM AI becomes a small window you can move (Talk, approvals, Stop); click it to open the full window</option>
      <option value="side" ${s.dock_while_working !== false && s.work_view === "side" ? "selected" : ""}>RAM AI on the right edge, the apps it works in on the left</option>
      <option value="off" ${s.dock_while_working === false ? "selected" : ""}>Leave the RAM AI window as it is</option></select></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-show" ${s.show_work !== false ? "checked" : ""}> Show every step on the screen: the mouse opens the app, Outlook shows the search and each mail (off = in the background, faster)</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-typed" ${s.type_on_screen !== false ? "checked" : ""}> Type what RAM AI wants to tell me on the screen, over the app it is working in: what it is doing, questions, and the result</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-route" ${s.tool_routing !== false ? "checked" : ""}> Send the AI only the tools each task needs (faster and cheaper). Turn off to send all tools every time</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-routine" ${s.auto_routine !== false ? "checked" : ""}> Don't ask for routine steps: commands that only look (date, running programs, memory, which files exist) and opening a document from your folders. Changing, deleting, sending and reading inside files still ask</label></div>
    <div class="row"><label class="tog"><input type="checkbox" id="g-upd" ${s.update_check !== false ? "checked" : ""}> Tell me when a new version of RAM AI is available</label><button class="ghost" id="g-updnow">Check now</button></div>
    <div class="row" id="g-rb"></div>
    <p class="muted">Version ${esc(S.version)} · Emergency stop: Ctrl+Alt+Q · Take control: Ctrl+Alt+P · Voice: hold Ctrl+M · Retention: ${esc(s.retention_days)} days</p></section>`;
  const out = (id, ok, m) => { const o = $(id); o.className = "msg " + (ok ? "ok" : "err"); o.textContent = m; };
  const guard = fn => async () => { try { await fn(); } catch (e) { toast(e.message, 5000); } };
  const secretOf = { deepseek: "deepseek", openai: "openai", sarvam: "sarvam", local: "local_llm", custom: "custom_llm" };
  const fieldOf = { deepseek: ["deepseek_base_url", "deepseek_model"], openai: ["openai_base_url", "openai_model"], sarvam: ["sarvam_base_url", "sarvam_model"], local: ["local_base_url", "local_model"], custom: ["custom_base_url", "custom_model"] };
  el.querySelectorAll(".prov").forEach(card => {
    const pid = card.dataset.p, q = c => card.querySelector(c), msg = (ok, t) => { const o = q(".p-out"); o.className = "msg p-out " + (ok ? "ok" : "err"); o.textContent = t; };
    const save = async () => {
      const [u, m] = fieldOf[pid]; const body = { [u]: q(".p-url").value.trim(), [m]: q(".p-model").value.trim() };
      if (q(".p-label")) body.custom_label = q(".p-label").value.trim() || "Other provider";
      await api("/settings", "POST", body);
      if (q(".p-key").value.trim()) { await api("/secrets/" + secretOf[pid], "POST", { value: q(".p-key").value.trim() }); q(".p-key").value = ""; }
    };
    q(".p-save").onclick = guard(async () => { await save(); toast("Saved"); renderSettings(); loadModelSwitch(); });
    q(".p-test").onclick = guard(async () => {
      await save(); msg(true, "Testing…");
      const r = await api("/llm/test", "POST", { provider: pid });
      if (!r.ok) { msg(false, r.error); return; }
      q("datalist").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
      if (!q(".p-model").value && r.models.length) q(".p-model").value = r.models[0];
      msg(true, `Connected. ${r.models.length} model(s) available${r.hint ? " — " + r.hint : ""}. Pick one in the model box (or list several, comma-separated, to switch between them in the computer panel), then Save / Use this.`);
    });
    q(".p-use").onclick = guard(async () => { await save(); const r = await api("/llm/select", "POST", { provider: pid, model: q(".p-model").value.trim() }); toast(r.ready ? "Now using " + pid + " · " + r.model : "Selected, but not ready yet (key/model missing)"); renderSettings(); loadModelSwitch(); });
    if (q(".p-del")) q(".p-del").onclick = guard(async () => { await api("/secrets/" + secretOf[pid], "DELETE"); renderSettings(); loadModelSwitch(); });
  });
  $("#v-save").onclick = guard(async () => {
    await api("/settings", "POST", { vision: { enabled: $("#v-en").checked, consent: $("#v-co").checked, base_url: $("#v-url").value, model: $("#v-model").value, main: $("#v-main").checked ? (s.llm_providers.find(p => p.active) || {}).id || "" : "" } });
    if ($("#v-key").value) await api("/secrets/vision", "POST", { value: $("#v-key").value }); toast("Saved"); renderSettings();
  });
  $("#v-test").onclick = guard(async () => { const r = await api("/vision/test", "POST"); out("#v-out", r.ok, r.ok ? "Pictures work. It saw: " + r.reply : r.error); });
  $("#v-pause").onchange = guard(async () => api("/screenshot_sharing", "POST", { enabled: !$("#v-pause").checked }));
  $("#v-ex").onclick = guard(async () => { await api("/settings", "POST", { excluded_apps: $("#s-ex").value.split("\n").map(x => x.trim()).filter(Boolean) }); toast("Saved"); });
  $("#tv-save").onclick = guard(async () => { const v = $("#tv-key").value.trim(); if (!v) { out("#tv-out", false, "Paste the key first."); return; } await api("/secrets/tavily", "POST", { value: v }); $("#tv-key").value = ""; out("#tv-out", true, "Saved. Testing…"); const r = await api("/web/test", "POST"); out("#tv-out", r.ok, r.ok ? `Tavily works: ${r.results} live results (e.g. “${r.first}”).` : r.error); });
  $("#tv-test").onclick = guard(async () => { out("#tv-out", true, "Testing…"); const r = await api("/web/test", "POST"); out("#tv-out", r.ok, r.ok ? `Tavily works: ${r.results} live results (e.g. “${r.first}”).` : r.error); });
  if ($("#tv-del")) $("#tv-del").onclick = guard(async () => { if (confirm("Delete the Tavily key from this PC?")) { await api("/secrets/tavily", "DELETE"); renderSettings(); } });
  $("#c-web").onchange = guard(async () => { await api("/settings", "POST", { web_access: $("#c-web").checked }); toast("Saved"); });
  $("#c-quick").onclick = guard(async () => { const r = await api("/roots/quick", "POST", { write: false }); toast(r.added.length ? "Read access granted: " + r.added.length + " folders" : "Already granted"); renderSettings(); });
  $("#r-pick").onclick = guard(async () => { const r = await api("/roots/pick", "POST"); if (r.path) $("#r-path").value = r.path.replace(/\//g, "\\"); });
  $("#r-add").onclick = guard(async () => { await api("/roots", "POST", { path: $("#r-path").value, write: $("#r-w").checked }); renderSettings(); });
  el.querySelectorAll("[data-rm]").forEach(b => b.onclick = guard(async () => { await api("/roots", "DELETE", { path: b.dataset.rm }); renderSettings(); }));
  $("#o-save").onclick = guard(async () => { await api("/settings", "POST", { ms_client_id: $("#o-id").value.trim(), ms_tenant: $("#o-tenant").value.trim() || "common" }); toast("Saved"); });
  $("#o-in").onclick = guard(async () => { await api("/outlook/login", "POST"); toast("Complete sign-in in the browser window that opened."); });
  $("#o-out").onclick = guard(async () => { await api("/outlook/logout", "POST"); renderSettings(); });
  $("#w-open").onclick = guard(async () => { $("#w-st").textContent = " opening…"; const r = await api("/whatsapp/open", "POST"); $("#w-st").textContent = " " + r.status + (r.error ? ": " + r.error : ""); });
  const tgBind = (id, fn) => { const b = $(id); if (b) b.onclick = guard(fn); };
  tgBind("#tg-connect", async () => { out("#tg-out", true, "Connecting…"); await api("/telegram/connect", "POST", { token: $("#tg-token").value }); renderSettings(); });
  tgBind("#tg-pair", async () => {
    const r = await api("/telegram/pair", "POST");
    const o = $("#tg-out"); o.className = "msg ok";
    o.innerHTML = `On your phone open <a href="${esc(r.link)}" target="_blank" rel="noopener">${esc(r.link)}</a> and press Start. Or send this code to @${esc(r.bot)}: <b>${esc(r.code)}</b> (valid 10 minutes, one use).`;
    const t = setInterval(async () => { if (!$("#tg-out")) return clearInterval(t); try { if ((await api("/telegram")).paired) { clearInterval(t); renderSettings(); } } catch { } }, 2000);
  });
  tgBind("#tg-test", async () => { await api("/telegram/test", "POST"); out("#tg-out", true, "Sent. Check your phone."); });
  tgBind("#tg-unpair", async () => { if (confirm("Disconnect this phone? You can pair it again later.")) { await api("/telegram/unpair", "POST"); renderSettings(); } });
  tgBind("#tg-disc", async () => { if (confirm("Remove the bot from RAM AI? The phone will stop working until you set it up again.")) { await api("/telegram/disconnect", "POST"); renderSettings(); } });
  if ($("#tg-hr")) $("#tg-hr").onchange = guard(async () => { await api("/telegram/options", "POST", { phone_high_risk: $("#tg-hr").checked }); toast("Saved"); });
  if ($("#tg-ss")) $("#tg-ss").onchange = guard(async () => { await api("/telegram/options", "POST", { allow_screenshot: $("#tg-ss").checked }); toast("Saved"); });
  $("#p-on").onclick = guard(async () => { const r = await api("/remote/enable", "POST", { bind: $("#p-bind").value, port: +$("#p-port").value, allow_screenshot: $("#p-ss").checked }); out("#p-out", true, "Listening on " + r.listening + " (TLS fingerprint " + r.fingerprint.slice(0, 16) + "…)"); });
  $("#p-off").onclick = guard(async () => { await api("/remote/disable", "POST"); renderSettings(); });
  $("#p-code").onclick = guard(async () => { const r = await api("/pairing/start", "POST"); out("#p-out", true, "Pairing code (valid 10 min, single use): " + r.code + " — enter it on the other PC together with this PC's URL " + (r.url || "(start listening first)")); });
  $("#p-join").onclick = guard(async () => { out("#p-out", true, "Waiting for the other PC's user to approve…"); const r = await api("/pairing/join", "POST", { url: $("#p-url").value, code: $("#p-c").value }); out("#p-out", true, "Paired with " + r.paired); loadDevices(); });
  el.querySelectorAll("[data-unpair]").forEach(a => a.onclick = guard(async e => { e?.preventDefault?.(); await api("/peers/" + a.dataset.unpair, "DELETE"); renderSettings(); loadDevices(); }));
  $("#g-usave").onclick = guard(async () => { await api("/settings", "POST", { user_name: $("#g-user").value.trim() }); toast("Saved"); });
  $("#g-save").onclick = guard(async () => { await api("/settings", "POST", { device_name: $("#g-name").value }); renderSettings(); });
  $("#g-ctl").onchange = guard(async () => { await api("/settings", "POST", { always_allow_control: $("#g-ctl").checked }); S.settings.always_allow_control = $("#g-ctl").checked; toast("Saved"); });
  $("#g-vappr").onchange = guard(async () => { await api("/settings", "POST", { voice_approvals: $("#g-vappr").checked }); S.settings.voice_approvals = $("#g-vappr").checked; toast("Saved"); });
  $("#g-vmute").onchange = guard(async () => { await setMuted($("#g-vmute").checked); toast($("#g-vmute").checked ? "Muted. It keeps listening." : "RAM AI will speak again."); });
  const voiceLang = () => S.settings.voice_lang || "en-IN";
  const fillVoices = () => {
    if (!$("#g-vname")) return;
    const base = voiceLang().slice(0, 2), nat = $("#g-vnat").checked, cur = S.settings.voice_name || "";
    const vs = speechSynthesis.getVoices().filter(v => v.lang.replace("_", "-").slice(0, 2) === base && (nat || v.localService));
    vs.sort((a, b) => (/natural/i.test(b.name) - /natural/i.test(a.name)) || a.name.localeCompare(b.name));
    $("#g-vname").innerHTML = `<option value="">Best available (automatic)</option>` + vs.map(v => `<option value="${esc(v.name)}" ${v.name === cur ? "selected" : ""}>${esc(v.name.replace(/^Microsoft /, ""))} · ${v.localService ? "on this PC" : "online"}</option>`).join("");
  };
  try { speechSynthesis.onvoiceschanged = fillVoices; } catch { }
  fillVoices();
  $("#g-vname").onchange = guard(async () => { await api("/settings", "POST", { voice_name: $("#g-vname").value }); S.settings.voice_name = $("#g-vname").value; toast("Voice saved"); });
  $("#g-vnat").onchange = guard(async () => { const v = $("#g-vnat").checked; await api("/settings", "POST", { voice_natural: v }); S.settings.voice_natural = v; fillVoices(); toast("Saved"); });
  $("#g-vtry").onclick = () => {
    try { speechSynthesis.cancel(); } catch { }
    const u = new SpeechSynthesisUtterance("Hi, I'm RAM AI. This is how I sound when I talk to you."), nat = $("#g-vnat").checked;
    u.lang = voiceLang(); const v = RamVoice.pickVoice(speechSynthesis.getVoices(), { lang: u.lang, name: $("#g-vname").value, natural: nat });
    if (v) u.voice = v;
    try { speechSynthesis.speak(u); } catch { }
  };
  $("#g-show").onchange = guard(async () => { await api("/settings", "POST", { show_work: $("#g-show").checked }); toast("Saved. It applies from the next task."); });
  $("#g-typed").onchange = guard(async () => { await api("/settings", "POST", { type_on_screen: $("#g-typed").checked }); toast("Saved."); });
  $("#g-dock").onchange = guard(async () => { const v = $("#g-dock").value; await api("/settings", "POST", v === "off" ? { dock_while_working: false } : { dock_while_working: true, work_view: v }); toast("Saved. It applies from the next task."); });
  $("#g-vlang").onchange = guard(async () => { await api("/settings", "POST", { voice_lang: $("#g-vlang").value }); S.settings.voice_lang = $("#g-vlang").value; toast("Voice language saved"); });
  const wakeStat = () => api("/voice/wake").then(w => { $("#g-wsound").hidden = !w.stuck; $("#g-wstat").textContent = w.enabled && w.mic_off ? "You told RAM AI to stop listening, so the wake phrase is off too. Press “Listen again” or Ctrl+Alt+L." : !w.enabled ? "Off. When on, the phrase is recognised by Windows on this PC and nothing is sent anywhere; the microphone stays on in the background (Windows shows its icon)."
    : w.error ? "Wake phrase not working: " + w.error : w.paused_for_hands_free ? "Hands-free is on now; the wake phrase is listened for again when it turns off." : w.listening ? `Listening. Say “${w.phrase}”${w.name ? ` or just “${w.name}”` : ""}. ` + wakeHeard(w) : "Starting…"; }).catch(() => { });
  $("#g-wsound").onclick = guard(async () => { const r = await api("/voice/restart_sound", "POST", {}); toast(r.started ? "Windows is restarting its sound service. Listening starts again by itself." : "Nothing was changed: Windows did not get your permission.", 7000); });
  wakeStat(); clearInterval(wakeTimer);
  wakeTimer = setInterval(() => { if (!$("#view-set").classList.contains("hidden") && !document.hidden) wakeStat(); }, 1500);     // live, so you can try the phrase here
  $("#g-wake").onchange = guard(async () => { const on = $("#g-wake").checked; await api("/settings", "POST", { wake_word: on }); S.settings.wake_word = on; toast(on ? `Say “${$("#g-wphrase").value.trim() || "hey ram ai"}” to start hands-free voice.` : "Wake phrase off."); setTimeout(wakeStat, 2500); });
  $("#g-wsave").onclick = guard(async () => { const v = $("#g-wphrase").value.replace(/\s+/g, " ").trim().toLowerCase(); if (v.split(" ").length < 2) { toast("Use at least two words, for example “hey ram ai”.", 5000); return; } await api("/settings", "POST", { wake_phrase: v }); S.settings.wake_phrase = v; toast("Wake phrase saved"); setTimeout(wakeStat, 2500); });
  $("#g-wstrict").onchange = guard(async () => { const v = !!$("#g-wstrict").value; await api("/settings", "POST", { wake_strict: v }); S.settings.wake_strict = v; toast("Saved"); wakeStat(); });
  $("#g-vpause").onchange = guard(async () => { const v = Number($("#g-vpause").value); await api("/settings", "POST", { voice_pause: v }); S.settings.voice_pause = v; toast("Saved"); });
  $("#g-barge").onchange = guard(async () => { const v = $("#g-barge").checked; await api("/settings", "POST", { voice_barge_in: v }); S.settings.voice_barge_in = v; toast("Saved"); });
  $("#g-route").onchange = guard(async () => { await api("/settings", "POST", { tool_routing: $("#g-route").checked }); toast("Saved"); });
  $("#g-routine").onchange = guard(async () => { await api("/settings", "POST", { auto_routine: $("#g-routine").checked }); toast("Saved"); });
  $("#g-upd").onchange = guard(async () => { await api("/settings", "POST", { update_check: $("#g-upd").checked }); toast("Saved"); });
  $("#g-updnow").onclick = guard(async () => { const r = await api("/update/check", "POST"); toast(r.available ? `Version ${r.available.version} is available` : `You have the latest version (${r.current})`, 5000); loadStatus(); });
  api("/update/backups").then(r => {
    const el = $("#g-rb"); if (!el) return;
    const b = r.backups[0];
    el.innerHTML = r.dev ? '<span class="muted small">This is a development copy: updates and going back are switched off here.</span>'
      : b ? `<span class="muted small">Saved before the last update: RAM AI ${esc(b.version)}, ${esc(b.made_text)}</span><button class="ghost" id="g-rollback">${IC("history")}Go back to it</button>`
      : '<span class="muted small">Before each update a copy of RAM AI is saved, so you can go back if the new version misbehaves.</span>';
    const btn = $("#g-rollback");
    if (btn) btn.onclick = guard(async () => {
      if (!confirm(`Go back to RAM AI ${b.version}? Your history and settings stay as they are. A window opens to confirm.`)) return;
      await api("/update/rollback", "POST"); toast("Follow the new window.", 8000);
    });
  }).catch(() => { });
  const learned = await api("/lessons").catch(() => []);
  $("#lessons").innerHTML = learned.map(l => `<div class="row"><span>${esc(l.text)}</span><button class="ghost" data-ls="${l.id}">Delete</button></div>`).join("") || '<p class="muted">Nothing yet.</p>';
  el.querySelectorAll("[data-ls]").forEach(b => b.onclick = guard(async () => { await api("/lessons/" + b.dataset.ls, "DELETE"); renderSettings(); }));
  const mem = await api("/memory");
  $("#mem").innerHTML = mem.map(m => `<div class="row"><span>${esc(m.key)} = ${esc(m.value)}</span><button class="ghost" data-mk="${esc(m.key)}">Delete</button></div>`).join("") || '<p class="muted">Empty.</p>';
  el.querySelectorAll("[data-mk]").forEach(b => b.onclick = guard(async () => { await api("/memory/" + encodeURIComponent(b.dataset.mk), "DELETE"); renderSettings(); }));
}


async function boot() { syncWork(); await loadStatus(); await loadDevices(); loadModelSwitch(); await loadRecent(); loadRecentList(); syncWork(); }
boot().then(() => { screenLoop(); });
(function loop() { Promise.all([pollTasks(), pollApprovals()]).finally(() => setTimeout(loop, activeTasks().length ? 450 : 1500)); })();
setInterval(loadDevices, 15000); setInterval(loadStatus, 10000);
setInterval(() => { for (const t of activeTasks()) renderTask(t); syncWork(); }, 1000);

// ---------------------------------------------------------------- light / dark colours (remembered on this PC)
(function themeChooser() {
  const sel = $("#theme"); if (!sel) return;
  let pref = "dark";
  try { pref = localStorage.getItem("ramai-theme") || "dark"; } catch { }
  const apply = t => { if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
  sel.value = ["auto", "light", "dark"].includes(pref) ? pref : "auto";
  apply(sel.value);
  sel.onchange = () => { try { localStorage.setItem("ramai-theme", sel.value); } catch { } apply(sel.value); };
})();
