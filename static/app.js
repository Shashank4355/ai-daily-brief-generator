const $ = (s) => document.querySelector(s);
const state = { interests: ["AI", "Real estate"], tone: "professional", briefId: null };
const SAMPLE_EVENTS = [
  { start: "09:00", end: "09:15", title: "Team standup", location: "Zoom" },
  { start: "11:30", end: "12:00", title: "1:1 with manager" },
  { start: "14:00", end: "15:00", title: "Property walkthrough - Building C", location: "Lehi campus", notes: "Bring inspection checklist" },
  { start: "14:30", end: "15:30", title: "Quarterly planning review", location: "Conf Room 2" },
  { start: "18:00", end: "19:00", title: "Gym" },
];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// --- interests -------------------------------------------------------------
function renderChips() {
  const box = $("#interestBox"), input = $("#interestInput");
  box.querySelectorAll(".chip").forEach((c) => c.remove());
  state.interests.forEach((t, i) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = `${esc(t)}<button type="button" aria-label="Remove ${esc(t)}">×</button>`;
    chip.querySelector("button").onclick = () => { state.interests.splice(i, 1); renderChips(); };
    box.insertBefore(chip, input);
  });
}
$("#interestInput").addEventListener("keydown", (e) => {
  const v = e.target.value.trim().replace(/,$/, "");
  if ((e.key === "Enter" || e.key === ",") && v) {
    e.preventDefault();
    if (!state.interests.some((x) => x.toLowerCase() === v.toLowerCase()) && state.interests.length < 8) state.interests.push(v);
    e.target.value = ""; renderChips();
  } else if (e.key === "Backspace" && !e.target.value && state.interests.length) {
    state.interests.pop(); renderChips();
  }
});

// --- tone --------------------------------------------------------------------
$("#tone").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  state.tone = b.dataset.v;
  $("#tone").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
});

// --- calendar ------------------------------------------------------------------
function addEventRow(ev = { start: "", end: "", title: "" }) {
  const row = document.createElement("div");
  row.className = "event";
  row.innerHTML = `<input type="time" class="s" value="${esc(ev.start)}" aria-label="Start">
    <input type="time" class="e" value="${esc(ev.end || "")}" aria-label="End">
    <input class="t" value="${esc(ev.title)}" placeholder="Event title" aria-label="Title">
    <button type="button" aria-label="Remove event">×</button>`;
  row.dataset.location = ev.location || "";
  row.dataset.notes = ev.notes || "";
  row.querySelector("button").onclick = () => row.remove();
  $("#events").appendChild(row);
}
$("#addEvent").onclick = () => addEventRow();
$("#calOn").onchange = (e) => $("#events").classList.toggle("off", !e.target.checked);
function readCalendar() {
  if (!$("#calOn").checked) return [];
  return [...document.querySelectorAll(".event")]
    .map((r) => ({
      start: r.querySelector(".s").value, end: r.querySelector(".e").value || null,
      title: r.querySelector(".t").value.trim(),
      location: r.dataset.location || null, notes: r.dataset.notes || null,
    }))
    .filter((e) => e.start && e.title);
}

// --- brief -----------------------------------------------------------------------
function renderBriefText(text) {
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  const lines = text.split(/\n+/).map((l) => l.trim()).filter(Boolean);
  let html = "", list = false;
  for (const l of lines) {
    const m = l.match(/^[-•*]\s+(.*)/);
    if (m) { if (!list) { html += "<ul>"; list = true; } html += `<li>${inline(m[1])}</li>`; }
    else { if (list) { html += "</ul>"; list = false; } html += `<p>${inline(l)}</p>`; }
  }
  return html + (list ? "</ul>" : "");
}

function setLoading(on) {
  $("#go").disabled = on;
  $("#placeholder").hidden = true;
  $("#loading").hidden = !on;
  if (on) {
    $("#result").hidden = true;
    const steps = ["Fetching weather, news and calendar…", "Scoring what matters today…", "Asking Gemini to rank and write…"];
    let i = 0; $("#loadingText").textContent = steps[0];
    setLoading.t = setInterval(() => { i = Math.min(i + 1, steps.length - 1); $("#loadingText").textContent = steps[i]; }, 1600);
  } else clearInterval(setLoading.t);
}

function render(b) {
  state.briefId = b.brief_id;
  $("#meta").innerHTML = [`${b.local_time} (local)`, b.location, `${b.word_count} words`, b.tone, `${(b.timings_ms.total / 1000).toFixed(1)}s`]
    .map((x) => `<span>${esc(x)}</span>`).join("");
  $("#headline").textContent = b.headline;
  $("#briefText").innerHTML = renderBriefText(b.brief);
  $("#sources").innerHTML = b.sources.map((s) =>
    `<span class="pill ${esc(s.status)}" title="${esc(s.detail || "")}">${esc(s.source)}: ${esc(s.status)}${s.items ? ` · ${s.items}` : ""}${s.latency_ms != null ? ` · ${s.latency_ms}ms` : ""}</span>`).join("")
    + `<span class="pill" title="Items the rules engine passed to the model">${b.considered_items} items considered</span>`;
  $("#warnings").hidden = !b.warnings.length;
  $("#warnings").textContent = b.warnings.join(" · ");
  $("#why").innerHTML = b.priorities.map((p) => {
    const it = p.item, title = it.url ? `<a href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.title)}</a>` : esc(it.title);
    return `<li><span class="rank">${p.rank}</span>
      <div><div class="t"><span class="tag ${esc(it.source)}">${esc(it.source)}</span>${title}</div>
      <div class="r">${esc(p.reason)}</div></div>
      <div class="score" title="${esc(it.score_reasons.join(", "))}">pre-score ${Math.round(it.score)}</div></li>`;
  }).join("");
  $("#result").hidden = false; $("#whyCard").hidden = false; $("#askCard").hidden = false;
  $("#answers").innerHTML = "";
  $("#briefCard").classList.remove("empty");
}

$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pending = $("#interestInput").value.trim();
  if (pending) { state.interests.push(pending); $("#interestInput").value = ""; renderChips(); }
  $("#formError").hidden = true;
  setLoading(true);
  try {
    const body = {
      location: $("#location").value.trim(), interests: state.interests, tone: state.tone,
      calendar: readCalendar(),
      rss_urls: $("#rss").value.split(/\s+/).map((s) => s.trim()).filter(Boolean),
    };
    const r = await fetch("/api/brief", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json();
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    render(data);
  } catch (err) {
    $("#formError").textContent = err.message; $("#formError").hidden = false;
    if ($("#result").hidden) $("#placeholder").hidden = false;
  } finally { setLoading(false); }
});

// --- Q&A ---------------------------------------------------------------------------
async function ask(question) {
  if (!state.briefId || !question) return;
  const node = document.createElement("div");
  node.className = "qa";
  node.innerHTML = `<div class="q">${esc(question)}</div><div class="a muted">Thinking…</div>`;
  $("#answers").prepend(node);
  try {
    const r = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ brief_id: state.briefId, question }) });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "Request failed");
    const a = node.querySelector(".a");
    a.className = "a" + (d.answerable ? "" : " na");
    a.textContent = d.answer;
    if (d.citations.length) {
      node.insertAdjacentHTML("beforeend", `<div class="cites">${d.citations.map((c) =>
        c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.source)}: ${esc(c.title.slice(0, 60))}</a>`
              : `<span>${esc(c.source)}: ${esc(c.title.slice(0, 60))}</span>`).join("")}</div>`);
    }
  } catch (err) {
    node.querySelector(".a").textContent = "Error: " + err.message;
  }
}
$("#askForm").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#question").value.trim(); $("#question").value = ""; ask(q); });
$("#suggest").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) ask(b.textContent); });

// --- init ----------------------------------------------------------------------------
renderChips();
SAMPLE_EVENTS.forEach(addEventRow);
fetch("/api/health").then((r) => r.json()).then((h) => {
  $("#modelName").textContent = h.model;
  const el = $("#health");
  el.textContent = !h.llm_configured ? "No GEMINI_API_KEY" : h.mock_data ? `${h.model} · mock data` : `${h.model} · live data`;
  el.className = "pill " + (!h.llm_configured ? "error" : h.mock_data ? "mock" : "live");
}).catch(() => { $("#health").textContent = "API offline"; });
