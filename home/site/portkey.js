// Fills the Portkey card and shows it. Portkey (the optional links that send a film, a
// series, a game or an app of the server to anyone) serves its state on port 8589 of the same host (CORS open); when it
// does not answer, the card stays hidden. The list shows the links still alive.
(async () => {
  const card = document.getElementById("portkey");
  if (!card) return;

  let s;
  try {
    const r = await fetch(`http://${location.hostname}:8589/api/status.json`, { cache: "no-store" });
    if (!r.ok) return;
    s = await r.json();
  } catch {
    return;
  }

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
