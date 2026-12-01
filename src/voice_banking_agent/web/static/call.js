const $ = (id) => document.getElementById(id);
const select = $("caller"), button = $("call"), statusEl = $("status");
let room = null;

function idle(message) {
  room = null;
  button.textContent = "Call Gyaan Bank";
  button.setAttribute("aria-label", "Call Gyaan Bank");
  button.disabled = false;
  select.disabled = false;
  statusEl.textContent = message;
}

async function loadCallers() {
  try {
    const callers = await (await fetch("/callers")).json();
    for (const c of callers) select.add(new Option(`${c.name} (${c.phone})`, c.phone));
    select.selectedIndex = 0;
  } catch {
    statusEl.textContent = "Could not load callers";
  }
}

async function call() {
  button.disabled = select.disabled = true;
  statusEl.textContent = "Connecting…";
  try {
    const res = await fetch("/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: select.value }),
    });
    if (!res.ok) throw new Error("token");
    const { url, token } = await res.json();
    const r = new LivekitClient.Room();
    room = r;
    let mic = "pending"; // pending | on | failed
    const show = () => {
      if (room !== r) return;
      const agent = r.remoteParticipants.size > 0;
      statusEl.textContent = !agent
        ? "Waiting for Vaani…"
        : mic === "failed"
          ? "In call. Microphone unavailable or blocked: you can hear Vaani, but she can't hear you. Allow the microphone and call again."
          : mic === "pending"
            ? "In call (allow the microphone so Vaani can hear you)"
            : "In call";
    };
    r.on(LivekitClient.RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === LivekitClient.Track.Kind.Audio) document.body.appendChild(track.attach());
    });
    r.on(LivekitClient.RoomEvent.ParticipantConnected, show);
    r.on(LivekitClient.RoomEvent.ParticipantDisconnected, show);
    r.on(LivekitClient.RoomEvent.Disconnected, () => room === r && idle("Call ended"));
    await r.connect(url, token);
    button.textContent = "Hang up";
    button.setAttribute("aria-label", "Hang up");
    button.disabled = false;
    show();
    r.startAudio().catch(() => {});
    // The microphone prompt may never resolve; it must not hold up or end the call.
    r.localParticipant.setMicrophoneEnabled(true).then(
      () => { mic = "on"; show(); },
      () => { mic = "failed"; show(); },
    );
  } catch (e) {
    if (room) room.disconnect();
    idle("Could not start the call. Try again in a moment.");
  }
}

button.addEventListener("click", () => (room ? room.disconnect() : call()));
loadCallers();
