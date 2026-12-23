// Fills the Devices card: the members of the ZeroTier network the server is on, the ones
// waiting for authorization first (the optional devices service, /devices/ through Caddy,
// routes in contracts/mobile.json). A waiting device is let in with one click; the others
// can be renamed or have their authorization taken away, but the server itself. In the
// d-mediaserver-mobile app (its user agent), a button opens the app's own settings through
// its bridge. For someone far away, "Arrival link" makes a link to send them; their app
// leaves a request (name, mail) that shows here, and "Send code" mails them the code that
// lets their phone in. When the service does not answer, the card stays hidden.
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
    if (!d.server) {
      span.append(
        button("Remove", async () => {
          if (window.confirm(`Take ${d.name || d.node} off the network?`)) await ask("forget", { node: d.node });
        }),
      );
    }
    return span;
  };

  const label = (d) => {
    const name = d.name || d.node;
    if (d.server) return `${name} · server`;
    if (d.self) return `${name} · this device`;
    return name;
  };

  // "in 5 h", "in 40 min"
  const until = (seconds) => {
    const m = Math.max(0, Math.round((seconds - Date.now() / 1000) / 60));
    return m < 60 ? `${m} min left` : `${Math.floor(m / 60)} h left`;
  };

  const copier = (url) =>
    button("Copy", async () => {
      await navigator.clipboard.writeText(url);
    });

  // The arrivals: the requests waiting for a code, then the links waiting for someone
  const paintArrivals = (s) => {
    const list = card.querySelector('[data-dv="arrivals"]');
    if (!list) return;
    list.textContent = "";
    for (const r of s.requests || []) {
      const li = el("li");
      li.classList.add("waiting");
      const act = el("span");
      act.className = "errol-looks";
      if (s.mail) act.append(button(r.sent ? "Resend" : "Send code", () => ask("send-code", { node: r.node })));
      else act.append(el("span", "no mail account"));
      li.append(el("span", r.name), el("span", r.email), el("span", r.sent ? `${r.node} · code sent` : `${r.node} · asks to join`), act);
      list.append(li);
    }
    for (const l of s.links || []) {
      const li = el("li");
      const act = el("span");
      act.className = "errol-looks";
      if (l.url) act.append(copier(l.url));
      li.append(el("span", "Arrival link"), el("span", l.url ? l.url.replace(/^https:\/\//, "") : "tunnel down"), el("span", until(l.expires)), act);
      list.append(li);
    }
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
      li.append(el("span", label(d)), el("span", d.authorized ? d.ip : `${d.node} · waiting`), el("span", d.app ? `app · ${ago(d.lastSeen)}` : ago(d.lastSeen)), actions(d));
      list.append(li);
    }
    paintArrivals(s);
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
  const invite = card.querySelector('[data-dv="invite"]');
  if (invite) {
    invite.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        const made = await ask("invite", {});
        if (made && made.url) await navigator.clipboard.writeText(made.url);
      } catch {}
      await refresh();
    });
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
