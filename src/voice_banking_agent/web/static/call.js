"use strict";
const $ = (id) => document.getElementById(id);
const select = $("caller"), button = $("call"), callText = $("call-text"), statusEl = $("status"),
  timerEl = $("timer"), alertEl = $("alert"), codeField = $("code-field"), codeInput = $("code"),
  transcriptEl = $("transcript"), transcriptEmpty = $("transcript-empty"), resultsEl = $("results");

const T = {
  idle: "Ready to call",
  connecting: "Connecting…",
  waiting: "Waiting for Vaani…",
  listening: "Vaani is listening",
  thinking: "Vaani is thinking",
  speaking: "Vaani is speaking",
  micPending: "Allow the microphone so Vaani can hear you",
  micDenied: "Microphone blocked. You can hear Vaani, but she can't hear you. Allow the microphone in your browser and call again.",
  ended: "Call ended",
  endedByVaani: "Vaani ended the call",
  code: "Enter the access code",
  error: "Could not start the call. Try again in a moment.",
};
const AGENT_TEXT = { listening: T.listening, thinking: T.thinking, speaking: T.speaking };
const MAX_LINES = 200;
const LANG = { en: "English", hi: "Hindi", hinglish: "Hindi and English" };

let room = null;
let mic = "pending"; // pending | on | denied
let phase = "idle"; // idle | connecting | incall | ended | limited
let callers = [];
let endTimer = 0, limitTimer = 0, tick = 0, t0 = 0;
let audioEls = [];
let vaaniEnded = false;
const segments = new Map();
const shown = new Set();

// ---- state and controls ----

function setStatus(text, ...cls) {
  statusEl.textContent = text;
  statusEl.className = cls.filter(Boolean).join(" ");
}
function setAlert(text) { alertEl.textContent = text || ""; }
function setButton(inCall, disabled) {
  const label = inCall ? "Hang up" : "Call Gyaan Bank";
  callText.textContent = label;
  button.setAttribute("aria-label", label);
  button.classList.toggle("hangup", inCall);
  button.disabled = disabled;
}
function stopTimer() { clearInterval(tick); tick = 0; }
function startTimer() {
  stopTimer();
  t0 = Date.now();
  timerEl.textContent = "00:00";
  tick = setInterval(() => {
    const s = Math.floor((Date.now() - t0) / 1000);
    timerEl.textContent = String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
  }, 1000);
}
function dropAudio() {
  for (const el of audioEls) { try { el.pause(); } catch {} el.remove(); }
  audioEls = [];
}
function toIdle() {
  clearTimeout(endTimer);
  clearTimeout(limitTimer);
  stopTimer();
  dropAudio();
  room = null;
  phase = "idle";
  setButton(false, false);
  select.disabled = false;
  setStatus(T.idle);
  setAlert("");
}
function fail() {
  toIdle();
  setStatus(T.error, "s-error");
  setAlert(T.error);
}
function ended(r) {
  if (room !== r) return;
  stopTimer();
  dropAudio();
  room = null;
  phase = "ended";
  setButton(false, false);
  select.disabled = false;
  setStatus(vaaniEnded ? T.endedByVaani : T.ended);
  setAlert("");
  endTimer = setTimeout(() => { if (phase === "ended") toIdle(); }, 3000);
}
function rateLimited(res, body) {
  const secs = Math.min(Math.max(Math.ceil(Number(res.headers.get("Retry-After"))) || 60, 1), 86400);
  const detail = typeof body.detail === "string" && body.detail ? body.detail.slice(0, 200) : "Too many calls. Try again in a minute.";
  toIdle();
  phase = "limited";
  setButton(false, true);
  setStatus(detail, "s-error");
  setAlert(detail);
  limitTimer = setTimeout(() => { if (phase === "limited") toIdle(); }, secs * 1000);
}

// In-call status comes from three inputs: is the agent here, microphone state, agent state.
function render() {
  if (!room || phase !== "incall") return;
  const agent = room.remoteParticipants.values().next().value;
  const state = agent && agent.attributes ? agent.attributes["lk.agent.state"] : undefined;
  const pulse = state === "speaking" ? "s-speaking" : "";
  if (!agent) setStatus(T.waiting);
  else if (mic === "denied") setStatus(T.micDenied, "s-error", pulse);
  else if (mic === "pending") setStatus(T.micPending, pulse);
  else if (AGENT_TEXT[state]) setStatus(AGENT_TEXT[state], "s-" + state);
  else setStatus(T.waiting);
}

// ---- callers ----

function showFacts() {
  const c = callers[select.selectedIndex];
  $("f-phone").textContent = c ? c.phone : "";
  $("f-scenario").textContent = c ? c.scenario : "";
  $("f-language").textContent = c ? (LANG[c.language] || c.language) : "";
  $("f-dob").textContent = c ? c.dob : "";
  $("f-dob").parentElement.hidden = !(c && c.dob);
  $("f-scenario").parentElement.hidden = !(c && c.scenario);
  $("f-language").parentElement.hidden = !(c && c.language);
}
const fmtDate = (iso) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).replace("Sept", "Sep");
async function loadCallers() {
  try {
    const res = await fetch("/callers");
    if (!res.ok) throw new Error("callers");
    const list = await res.json();
    callers = list.filter((c) => c && typeof c.name === "string" && typeof c.phone === "string")
      .map((c) => ({
        name: c.name, phone: c.phone,
        scenario: typeof c.scenario === "string" ? c.scenario : "",
        language: typeof c.language === "string" ? c.language : "",
        dob: typeof c.dob === "string" && /^\d{4}-\d{2}-\d{2}$/.test(c.dob) ? fmtDate(c.dob) : "",
      }));
    if (!callers.length) throw new Error("callers");
    for (const c of callers) select.add(new Option(c.scenario ? `${c.name}, ${c.scenario}` : c.name, c.phone));
    select.selectedIndex = 0;
    showFacts();
  } catch {
    setButton(false, true);
    setStatus("Could not load the demo callers. Reload the page.", "s-error");
    setAlert("Could not load the demo callers. Reload the page.");
  }
}

// ---- transcript ----

function nearBottom() {
  return transcriptEl.scrollHeight - transcriptEl.scrollTop - transcriptEl.clientHeight < 32;
}
function putLine(key, mine, text, interim) {
  const stick = nearBottom();
  let s = segments.get(key);
  if (!s) {
    const el = document.createElement("div");
    el.className = "line " + (mine ? "caller" : "vaani");
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = mine ? "You" : "Vaani";
    const body = document.createElement("span");
    body.className = "text";
    el.append(who, body);
    transcriptEl.append(el);
    transcriptEmpty.hidden = true;
    s = { el, body };
    segments.set(key, s);
    while (segments.size > MAX_LINES) {
      const [oldKey, old] = segments.entries().next().value;
      old.el.remove();
      segments.delete(oldKey);
    }
  }
  s.body.textContent = text.slice(0, 4000);
  s.el.classList.toggle("interim", interim);
  if (stick) transcriptEl.scrollTop = transcriptEl.scrollHeight;
}
async function onTranscription(reader, from) {
  const a = (reader.info && reader.info.attributes) || {};
  // both sides carry lk.transcribed_track_id (Vaani's names her own audio track): the sender tells them apart,
  // since the agent publishes the caller's words under the caller's identity
  const mine = !!(from && room && room.localParticipant && from.identity === room.localParticipant.identity);
  const key = a["lk.segment_id"] || (reader.info && reader.info.id) || String(Math.random());
  const interim = a["lk.transcription_final"] === "false";
  let text = "";
  try {
    for await (const chunk of reader) {
      text += chunk;
      putLine(key, mine, text, interim);
    }
  } catch { /* stream aborted: keep what arrived */ }
}
function clearConversation() {
  segments.clear();
  shown.clear();
  transcriptEl.replaceChildren();
  transcriptEmpty.hidden = false;
  resultsEl.replaceChildren(emptyResults());
  timerEl.textContent = "00:00";
}

// ---- results ----

function emptyResults() {
  const p = document.createElement("p");
  p.className = "empty";
  p.textContent = "Verification, card, ticket and source details show up here during the call.";
  return p;
}
const isStr = (v, max) => typeof v === "string" && v.length > 0 && v.length <= max;
function card(cls, title, body, key) {
  if (key) {
    if (shown.has(key)) return;
    shown.add(key);
  }
  const el = document.createElement("div");
  el.className = "res " + cls;
  const b = document.createElement("b");
  b.textContent = title;
  el.append(b);
  if (body) {
    const span = document.createElement("span");
    span.textContent = body;
    el.append(span);
  }
  const first = resultsEl.querySelector(".empty");
  if (first) first.remove();
  resultsEl.append(el);
  return el;
}
function addResult(d) {
  if (!d || typeof d !== "object" || typeof d.kind !== "string") return;
  switch (d.kind) {
    case "verified":
      card("ok", "Verified", "Vaani has confirmed who you are.", "verified");
      break;
    case "card_blocked":
      if (isStr(d.card, 20) && /^[A-Za-z ]+$/.test(d.card) && typeof d.last4 === "string" && /^\d{4}$/.test(d.last4)) {
        card("block", `Card blocked, ending ${d.last4}`, d.card.charAt(0).toUpperCase() + d.card.slice(1).toLowerCase() + " card", "card:" + d.card + d.last4);
      }
      break;
    case "ticket":
      if ((d.purpose === "dispute" || d.purpose === "handoff") && isStr(d.ticket_no, 40) && /^GBT-[A-Z0-9-]+$/.test(d.ticket_no)) {
        card("ticket", `Ticket ${d.ticket_no}`, "Purpose: " + d.purpose, "ticket:" + d.ticket_no);
      }
      break;
    case "source":
      if (isStr(d.source, 80) && /^[A-Za-z0-9][A-Za-z0-9#._-]*$/.test(d.source) && isStr(d.title, 120)) {
        card("source", "Source: " + d.title, d.source, "source:" + d.source);
      }
      break;
    case "call_end":
      if (d.reason === "caller_closed" || d.reason === "idle" || d.reason === "abuse") vaaniEnded = true;
      break;
    case "call_limit":
      if (typeof d.seconds_left === "number" && Number.isFinite(d.seconds_left) && d.seconds_left >= 0 && d.seconds_left <= 3600) {
        const old = shown.has("limit") && resultsEl.querySelector(".res.warn");
        if (old) old.remove();
        shown.delete("limit");
        card("warn", "Call time limit", `This demo call ends in about ${Math.round(d.seconds_left)} seconds.`, "limit");
      }
      break;
  }
}
async function onResult(reader) {
  try {
    const raw = await reader.readAll();
    if (typeof raw === "string" && raw.length <= 1000) addResult(JSON.parse(raw));
  } catch { /* malformed or aborted: ignore */ }
}

// ---- the call ----

async function call() {
  if (phase !== "idle" && phase !== "ended") return;
  clearTimeout(endTimer);
  phase = "connecting";
  vaaniEnded = false;
  button.disabled = select.disabled = true;
  setAlert("");
  setStatus(T.connecting);
  const payload = { phone: select.value };
  if (!codeField.hidden && codeInput.value.trim()) payload.code = codeInput.value.trim();
  let r = null;
  try {
    const res = await fetch("/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.status === 401) {
      toIdle();
      codeField.hidden = false;
      setStatus(T.code);
      codeInput.focus();
      return;
    }
    if (res.status === 429) return rateLimited(res, await res.json().catch(() => ({})));
    if (!res.ok) throw new Error("token " + res.status);
    const { url, token } = await res.json();
    if (typeof url !== "string" || typeof token !== "string") throw new Error("token body");

    clearConversation();
    r = new LivekitClient.Room();
    room = r;
    mic = "pending";
    const RE = LivekitClient.RoomEvent;
    r.on(RE.TrackSubscribed, (track) => {
      if (track.kind === LivekitClient.Track.Kind.Audio) {
        const el = track.attach();
        audioEls.push(el);
        document.body.appendChild(el);
      }
    });
    r.on(RE.ParticipantConnected, render);
    r.on(RE.ParticipantAttributesChanged, render);
    // The agent leaving (call cap, crash) ends the call on the page too.
    r.on(RE.ParticipantDisconnected, () => { if (room === r) r.disconnect(); });
    r.on(RE.Disconnected, () => ended(r));
    r.registerTextStreamHandler("lk.transcription", onTranscription);
    r.registerTextStreamHandler("vba.result", onResult);

    await r.connect(url, token);
    if (room !== r) return;
    phase = "incall";
    setButton(true, false);
    startTimer();
    render();
    r.startAudio().catch(() => {});
    // The microphone prompt may never resolve; it must not hold up or end the call.
    r.localParticipant.setMicrophoneEnabled(true).then(
      () => { if (room === r) { mic = "on"; render(); } },
      () => { if (room === r) { mic = "denied"; setAlert(T.micDenied); render(); } },
    );
  } catch {
    if (r) { room = null; r.disconnect(); }
    fail();
  }
}

button.addEventListener("click", () => (room && phase === "incall" ? room.disconnect() : call()));
codeInput.addEventListener("keydown", (e) => { if (e.key === "Enter" && !button.disabled) call(); });
select.addEventListener("change", showFacts);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && room && phase === "incall") room.disconnect();
});
loadCallers();
