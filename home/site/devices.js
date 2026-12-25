// Fills the Devices card: the members of the ZeroTier network the server is on, the ones
// waiting for authorization first (the optional devices service, /devices/ through Caddy,
// routes in contracts/mobile.json). The card only shows how many there are, how many are
// online or waiting, and this device's role; a click opens the list. There a waiting device
// is let in with one click; the others can be renamed, given their own apps, made admins or
// no longer, or removed for good (they no longer show, even when still asking to join), but
// the server itself; renaming, choosing the apps and removing open in the card itself. Only on an admin device: elsewhere the card is a list. In the
// d-mediaserver-mobile app (its user agent), a button opens the app's own settings through
// its bridge. When the service does not answer, the card stays hidden.
//
// Every app of the page (its data-app) shows to everyone until an admin hides it from the
// members, or from one of them, in the open card: this device hides the ones status.json says, remembered for the
// next opening so that they do not flash in. Only the page hides them, not their ports.
(async () => {
  const card = document.getElementById("devices");
  if (!card) return;

  const API = "/devices/api";
  const ONLINE = 600; // seconds since last seen
  const LABELS = {
    jellyfin: "Jellyfin", radarr: "Radarr", sonarr: "Sonarr", transmission: "Transmission", prowlarr: "Prowlarr",
    storage: "Storage", quiet: "Turtle", "trading-bot": "Trading bot", mandrake: "Mandrake", kpiece: "One Piece",
    ohara: "Ohara", kirby: "Kirby", dressrosa: "Dressrosa", portkey: "Portkey", logpose: "Log Pose",
    bifrost: "Bifrost", errol: "Errol", cerebro: "Cerebro", printer: "Printer",
  };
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

  // The apps of the page, and the ones this device does not show
  const appElements = () => [...(document.querySelectorAll?.("[data-app]") ?? [])];
  const apps = () => [...new Set(appElements().map((e) => e.dataset.app))];
  const store = (() => {
    try {
      return window.localStorage;
    } catch {}
  })();
  const hide = (hidden) => {
    for (const e of appElements()) e.classList.toggle("role-off", hidden.includes(e.dataset.app));
    try {
      store?.setItem("dv-hidden", JSON.stringify(hidden));
    } catch {}
  };
  try {
    const remembered = JSON.parse(store?.getItem("dv-hidden") || "[]");
    if (Array.isArray(remembered)) hide(remembered);
  } catch {}

  // "just now", "5 min ago", "3 h ago", "2 days ago", "never"
  const ago = (seconds) => {
    if (!seconds) return "never seen";
    const m = Math.max(0, Math.round((Date.now() / 1000 - seconds) / 60));
    if (m < 2) return "just now";
    if (m < 60) return `${m} min ago`;
    if (m < 2880) return `${Math.floor(m / 60)} h ago`;
    return `${Math.floor(m / 1440)} days ago`;
  };

  // What the card shows between two looks at the service, and the device being renamed or
  // removed: it waits for Save or Remove, so the 20 s look leaves it alone
  let last = null;
  let pending = null;
  const show = () => last && paint(last);
  const refresh = async () => {
    try {
      last = await ask("status.json");
    } catch {}
    show();
  };

  // a button that asks the service, then reads the list again
  const button = (label, act) => {
    const b = el("button", label);
    b.type = "button";
    b.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        await act();
      } catch {}
      pending = null;
      await refresh();
    });
    return b;
  };
  // a button that only changes what the card shows
  const local = (label, next) => {
    const b = el("button", label);
    b.type = "button";
    b.addEventListener("click", (event) => {
      event.preventDefault();
      pending = next;
      show();
    });
    return b;
  };

  // Renaming and removing are asked in the card: the app's web view has no prompt() nor confirm()
  const renaming = (d) => {
    const form = el("form");
    form.className = "dv-edit";
    const input = el("input");
    input.value = d.name;
    input.maxLength = 64;
    input.setAttribute("aria-label", `Name of ${d.name || d.node}`);
    const save = el("button", "Save");
    save.type = "submit";
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = input.value.trim();
      try {
        if (name) await ask("rename", { node: d.node, name });
      } catch {}
      pending = null;
      await refresh();
    });
    form.append(input, save, local("Cancel", null));
    setTimeout(() => input.focus?.());
    return form;
  };
  const removing = (d) => {
    const remove = button("Remove", () => ask("forget", { node: d.node }));
    remove.className = "dv-danger";
    return [el("span", "Remove for good?"), remove, local("Cancel", null)];
  };

  // The apps of the page as boxes to tick, ticked when shown; who: {role} or {node}. Those
  // hidden from every member stay unticked in a device's list, and cannot be ticked there.
  const checklist = (list, hidden, who, locked = []) => {
    for (const app of apps()) {
      const label = el("label");
      const input = el("input");
      input.type = "checkbox";
      input.checked = !hidden.includes(app) && !locked.includes(app);
      input.disabled = locked.includes(app);
      input.addEventListener("change", async () => {
        try {
          await ask("views", { app, ...who, shown: input.checked });
        } catch {}
        await refresh();
      });
      label.append(input, LABELS[app] || app);
      const li = el("li");
      li.append(label);
      list.append(li);
    }
    return list;
  };
  const hiddenFrom = (d) => (last?.views?.devices || {})[d.node] || [];
  // a member's own apps, opened in its row until Done
  const choosing = (d) => {
    const list = el("ul");
    list.className = "dv-apps";
    checklist(list, hiddenFrom(d), { node: d.node }, last.views.member || []);
    return [list, local("Done", null)];
  };

  // What can be done with a device: let it in, or rename it, choose its apps, make it an
  // admin, take it away. An admin sees every app: no apps to choose for it.
  const choices = (d) => {
    if (!d.authorized) return [button("Let in", () => ask("authorize", { node: d.node }))];
    const all = [local("Rename", { node: d.node, act: "rename" })];
    if (last?.views && !d.admin && !d.server) all.push(local("Apps", { node: d.node, act: "apps" }));
    // an admin cannot drop itself: there is always one left
    if (!d.server && !(d.admin && d.self)) all.push(button(d.admin ? "Drop admin" : "Make admin", () => ask("admin", { node: d.node, admin: !d.admin })));
    if (!d.server) all.push(local("Remove", { node: d.node, act: "forget" }));
    return all;
  };
  const actions = (d) => {
    const span = el("span");
    span.className = "errol-looks dv-acts";
    const act = pending && pending.node === d.node ? pending.act : "";
    if (act === "rename") span.append(renaming(d));
    else if (act === "forget") span.append(...removing(d));
    else if (act === "apps") span.append(...choosing(d));
    else span.append(...choices(d));
    return span;
  };

  // the name, then what the device is: server, admin, this device, app, waiting
  const who = (d) => {
    const span = el("span");
    span.className = "dv-who";
    span.append(el("b", d.name || d.node));
    const own = hiddenFrom(d).length;
    const tags = [d.server && "server", d.admin && !d.server && "admin", d.self && "this device", d.app && "app", !d.authorized && "waiting",
      own && !d.admin && `${own} app${own > 1 ? "s" : ""} hidden`];
    for (const tag of tags.filter(Boolean)) {
      const em = el("em", tag);
      em.className = "dv-tag";
      span.append(em);
    }
    return span;
  };
  const cell = (cls, text) => {
    const span = el("span", text);
    span.className = cls;
    return span;
  };

  // An admin chooses the apps all the members see: all of them until one is unticked
  const views = (s) => {
    const box = card.querySelector('[data-dv="views"]');
    const list = card.querySelector('[data-dv="apps"]');
    if (!box || !list) return;
    box.hidden = !s.views;
    list.textContent = "";
    if (s.views) checklist(list, s.views.member || [], { role: "member" });
  };

  // what the closed card shows: how many, online, waiting, and who this device is
  const face = (s) => {
    const waiting = s.devices.filter((d) => !d.authorized).length;
    const n = s.devices.length - waiting;
    const online = s.devices.filter((d) => d.authorized && Date.now() / 1000 - d.lastSeen < ONLINE).length;
    set("state", waiting ? `${waiting} waiting` : n === 1 ? "1 device" : `${n} devices`);
    set("count", String(n));
    set("online", String(online));
    set("waiting", String(waiting));
    const box = card.querySelector('[data-dv="waiting"]')?.parentElement;
    if (box) box.hidden = !waiting;
    card.classList.toggle("waiting", waiting > 0);
    const me = s.devices.find((d) => d.self);
    // an older service says nothing of roles: any device may
    const role = s.role || (s.admin === false ? "member" : "admin");
    set("me", `${me ? me.name || me.node : "This browser"} · ${role}`);
  };

  const paint = (s) => {
    face(s);
    hide(Array.isArray(s.hidden) ? s.hidden : []);
    views(s);
    const list = card.querySelector('[data-dv="list"]');
    list.textContent = "";
    for (const d of s.devices) {
      const li = el("li");
      li.className = "dv-row";
      li.classList.toggle("waiting", !d.authorized);
      // a device waiting has no address yet; a named device shows its node beside its
      // address, an unnamed one already shows it as its name
      const addr = !d.authorized && !d.name ? "asks to join" : [d.authorized && d.ip, d.name && d.node].filter(Boolean).join(" · ");
      li.append(who(d), cell("dv-addr", addr), cell("dv-seen", ago(d.lastSeen)));
      // an older service says nothing of admins: any device may
      if (s.admin !== false) li.append(actions(d));
      list.append(li);
    }
  };

  // a click on the card's face opens the list, another closes it
  const foldable = () => {
    const open = card.querySelector('[data-dv="open"]');
    const details = card.querySelector('[data-dv="details"]');
    const toggle = (event) => {
      event.preventDefault?.();
      const opened = !card.classList.contains("open");
      if (details) details.hidden = !opened;
      card.classList.toggle("open", opened);
      open?.setAttribute("aria-expanded", String(opened));
      set("more", opened ? "Close ↑" : "Details →");
    };
    open?.addEventListener("click", toggle);
    open?.addEventListener("keydown", (event) => (event.key === "Enter" || event.key === " ") && toggle(event));
  };
  foldable();

  try {
    last = await ask("status.json");
  } catch {
    return;
  }
  paint(last);
  const settings = card.querySelector('[data-dv="app"]');
  if (settings && inApp) {
    settings.hidden = false;
    settings.addEventListener("click", (event) => {
      event.preventDefault();
      window.mediaserverApp.postMessage(JSON.stringify({ type: "settings" }));
    });
  }
  // a phone just installed waits to be let in: look again every 20 s
  setInterval(() => (pending ? undefined : refresh()), 20000);
  card.hidden = false;
})();
