// Fills the Devices card: the members of the ZeroTier network the server is on, the ones
// waiting for authorization first (the optional devices service, /devices/ through Caddy,
// routes in contracts/mobile.json). A waiting device is let in with one click; the others
// can be renamed, made admins or no longer, or removed for good (they no longer show, even
// when still asking to join), but the server itself. Only on an admin device: elsewhere the
// card is a list. In the
// d-mediaserver-mobile app (its user agent), a button opens the app's own settings through
// its bridge. When the service does not answer, the card stays hidden.
(async () => {
  const card = document.getElementById("devices");
  if (!card) return;

  const API = "/devices/api";
  // contracts/mobile.json: the app's user agent prefix, and its bridge
  const inApp = navigator.userAgent.includes("d-mediaserver-mobile/") && window.mediaserverApp;

  const el = (tag, text) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const set = (key, text) => {
    const e = card.querySelector(`[data-dv="${key}"]`);
    if (e) e.textContent = text;
  };

  const ask = async (path, body) => {
    const options = body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const r = await fetch(`${API}/${path}`, options);
    if (!r.ok) throw new Error(r.status);
    return r.status === 204 ? null : r.json();
  };

  // "just now", "5 min ago", "3 h ago", "2 days ago", "never"
  const ago = (seconds) => {
    if (!seconds) return "never seen";
    const m = Math.max(0, Math.round((Date.now() / 1000 - seconds) / 60));
    if (m < 2) return "just now";
    if (m < 60) return `${m} min ago`;
    if (m < 2880) return `${Math.floor(m / 60)} h ago`;
    return `${Math.floor(m / 1440)} days ago`;
  };

  const button = (label, act) => {
    const b = el("button", label);
    b.type = "button";
    b.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        await act();
      } catch {}
      await refresh();
    });
    return b;
  };

  // What can be done with a device: let it in, or rename it and take it away
  const actions = (d) => {
    const span = el("span");
    span.className = "errol-looks";
    if (!d.authorized) {
      span.append(button("Let in", () => ask("authorize", { node: d.node })));
      return span;
    }
    span.append(
      button("Rename", async () => {
        const name = window.prompt(`Name of ${d.name || d.node}`, d.name);
        if (name && name.trim()) await ask("rename", { node: d.node, name: name.trim() });
      }),
    );
    if (!d.server && !(d.admin && d.self)) {
      // an admin cannot drop itself: there is always one left
      span.append(button(d.admin ? "Drop admin" : "Make admin", () => ask("admin", { node: d.node, admin: !d.admin })));
    }
    if (!d.server) {
      span.append(
        button("Remove", async () => {
          if (window.confirm(`Remove ${d.name || d.node} for good? It will not come back as waiting.`)) await ask("forget", { node: d.node });
        }),
      );
    }
    return span;
  };

  const label = (d) => {
    const name = d.name || d.node;
    const role = d.admin ? " · admin" : "";
    if (d.server) return `${name} · server`;
    if (d.self) return `${name}${role} · this device`;
    return name + role;
  };

  const paint = (s) => {
    const waiting = s.devices.filter((d) => !d.authorized).length;
    const n = s.devices.length - waiting;
    set("state", waiting ? `${waiting} waiting` : n === 1 ? "1 device" : `${n} devices`);
    card.classList.toggle("waiting", waiting > 0);
    const list = card.querySelector('[data-dv="list"]');
    list.textContent = "";
    for (const d of s.devices) {
      const li = el("li");
      li.classList.toggle("waiting", !d.authorized);
      // an older service says nothing of admins: any device may
      li.append(el("span", label(d)), el("span", d.authorized ? d.ip : `${d.node} · waiting`), el("span", d.app ? `app · ${ago(d.lastSeen)}` : ago(d.lastSeen)), s.admin === false ? el("span") : actions(d));
      list.append(li);
    }
  };

  const refresh = async () => {
    try {
      paint(await ask("status.json"));
    } catch {}
  };

  try {
    paint(await ask("status.json"));
  } catch {
    return;
  }
  const settings = card.querySelector('[data-dv="app"]');
  if (settings && inApp) {
    settings.hidden = false;
    settings.addEventListener("click", (event) => {
      event.preventDefault();
      window.mediaserverApp.postMessage(JSON.stringify({ type: "settings" }));
    });
  }
  // a phone just installed waits to be let in: look again every 20 s
  setInterval(refresh, 20000);
  card.hidden = false;
})();
