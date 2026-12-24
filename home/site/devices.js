// Fills the Devices card: the members of the ZeroTier network the server is on, the ones
// waiting for authorization first (the optional devices service, /devices/ through Caddy,
// routes in contracts/mobile.json). A waiting device is let in with one click; the others
// can be renamed, made admins or no longer, or removed for good (they no longer show, even
// when still asking to join), but the server itself; renaming and removing open in the
// card itself. Only on an admin device: elsewhere the card is a list. In the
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

  // What can be done with a device: let it in, or rename it, make it an admin, take it away
  const choices = (d) => {
    if (!d.authorized) return [button("Let in", () => ask("authorize", { node: d.node }))];
    const all = [local("Rename", { node: d.node, act: "rename" })];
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
    else span.append(...choices(d));
    return span;
  };

  // the name, then what the device is: server, admin, this device, app, waiting
  const who = (d) => {
    const span = el("span");
    span.className = "dv-who";
    span.append(el("b", d.name || d.node));
    const tags = [d.server && "server", d.admin && !d.server && "admin", d.self && "this device", d.app && "app", !d.authorized && "waiting"];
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

  const paint = (s) => {
    const waiting = s.devices.filter((d) => !d.authorized).length;
    const n = s.devices.length - waiting;
    set("state", waiting ? `${waiting} waiting` : n === 1 ? "1 device" : `${n} devices`);
    card.classList.toggle("waiting", waiting > 0);
    const list = card.querySelector('[data-dv="list"]');
    list.textContent = "";
    for (const d of s.devices) {
      const li = el("li");
      li.className = "dv-row";
      li.classList.toggle("waiting", !d.authorized);
      // a device waiting has no address yet; its node is already its name, unless it has one
      const addr = d.authorized ? d.ip : d.name ? d.node : "asks to join";
      li.append(who(d), cell("dv-addr", addr), cell("dv-seen", ago(d.lastSeen)));
      // an older service says nothing of admins: any device may
      if (s.admin !== false) li.append(actions(d));
      list.append(li);
    }
  };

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
