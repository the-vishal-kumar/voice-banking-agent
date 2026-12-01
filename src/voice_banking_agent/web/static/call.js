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
    r.on(LivekitClient.RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === LivekitClient.Track.Kind.Audio) document.body.appendChild(track.attach());
    });
    r.on(LivekitClient.RoomEvent.Disconnected, () => idle("Call ended"));
    await r.connect(url, token);
    await r.startAudio();
    await r.localParticipant.setMicrophoneEnabled(true);
    button.textContent = "Hang up";
    button.setAttribute("aria-label", "Hang up");
    button.disabled = false;
    statusEl.textContent = "In call";
  } catch (e) {
    if (room) room.disconnect();
    idle("Could not start the call. Check the microphone and try again.");
  }
}

button.addEventListener("click", () => (room ? room.disconnect() : call()));
loadCallers();
