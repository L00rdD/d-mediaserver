// Fills the Portkey card and shows it. Portkey (the optional links that send a film, a
// series, a game or an app of the server to anyone) serves its state on port 8589 of the same host (CORS open); when it
// does not answer, the card stays hidden. The list shows the links still alive.
// On an admin device, a banner at the top of the page names the invitations whose iPhone
// waits for its app (Portkey's "waiting") and where its build stands.
(async () => {
  const card = document.getElementById("portkey");

  let s;
  try {
    const r = await fetch(`http://${location.hostname}:8589/api/status.json`, { cache: "no-store" });
    if (!r.ok) return;
    s = await r.json();
  } catch {
    return;
  }
  await waitingBanner(s.waiting || []);
  if (!card) return;

  const el = (tag, text) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const set = (key, text) => {
    const e = card.querySelector(`[data-pk="${key}"]`);
    if (e) e.textContent = text;
  };
  const row = (...cells) => {
    const li = el("li");
    li.append(...cells);
    return li;
  };
  // what is left of a link: "40 min", "5 h", "3 days"
  const left = (expires) => {
    const m = Math.max(0, Math.round((expires * 1000 - Date.now()) / 60000));
    if (m < 60) return `${m} min left`;
    if (m < 2880) return `${Math.floor(m / 60)} h left`;
    return `${Math.floor(m / 1440)} days left`;
  };
  const n = s.links.length;

  set("state", !s.tunnel ? "tunnel down" : n === 1 ? "1 link" : n ? `${n} links` : "no link");
  set("links", n);
  set("downloads", s.downloads);
  set("apps", s.apps);

  const list = card.querySelector('[data-pk="list"]');
  list.textContent = "";
  for (const l of s.links) list.append(row(el("span", l.title), el("span", left(l.expires)), el("span"), el("span", l.kind === "app" ? `${l.downloads} ⇢` : `${l.downloads} ↓`)));
  if (!n) {
    const hint = el("span", "Pick a film, a series, a game or an app in Portkey to send a link to it.");
    hint.style.gridColumn = "1 / -1";
    hint.style.textAlign = "left";
    list.append(row(hint));
  }
  card.hidden = false;
})();

// Whether this device is an admin, as the Devices card tells it (devices.js); with no devices
// service every device is
async function isAdmin() {
  try {
    const r = await fetch("/devices/api/status.json", { cache: "no-store" });
    if (!r.ok) return true;
    const d = await r.json();
    return (d.role || (d.admin === false ? "member" : "admin")) === "admin";
  } catch {
    return true;
  }
}

const WAITING = { "": "is waiting for the app", running: "is getting the app: it is being built", failed: "is waiting: the build failed" };

async function waitingBanner(waiting) {
  if (!waiting.length || !(await isAdmin())) return;
  const bar = document.createElement("div");
  bar.className = "pk-waiting";
  Object.assign(bar.style, {
    position: "fixed", top: "0", left: "0", right: "0", zIndex: "1000", padding: "10px 16px",
    background: "rgba(2, 7, 13, 0.92)", color: "#e6f6ff", font: "15px/1.4 system-ui, sans-serif",
    textAlign: "center", borderBottom: "1px solid #73e3ff",
  });
  const text = document.createElement("span");
  text.textContent = waiting.map((w) => `${w.name}'s iPhone ${WAITING[w.build] || WAITING[""]}`).join(" · ") + " — ";
  const open = document.createElement("a");
  open.href = `http://${location.hostname}:8589/`;
  open.textContent = waiting.some((w) => !w.build || w.build === "failed") ? "Send it in Portkey" : "See it in Portkey";
  open.style.color = "#73e3ff";
  bar.append(text, open);
  document.body.append(bar);
}
