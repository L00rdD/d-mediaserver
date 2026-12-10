// Fills the Log Pose card and shows it. Log Pose (the One Piece card collection and its Cardmarket value) serves its
// state on port 8590 of the same host (CORS open); when it does not answer, the card stays hidden. The list shows
// each place the cards are kept in, the dearest first.
(async () => {
  const card = document.getElementById("logpose");
  if (!card) return;

  let s;
  try {
    const r = await fetch(`http://${location.hostname}:8590/api/status.json`, { cache: "no-store" });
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
    const e = card.querySelector(`[data-lp="${key}"]`);
    if (e) e.textContent = text;
  };
  const euros = (n) => n.toFixed(2).replace(".", ",") + " €";
  const cards = (n) => (n === 1 ? "1 card" : n + " cards");
  const PLACES = { classeur: "Binder", pochettes: "Top loaders", communes: "Commons" };
  const placeName = (p) => (p.startsWith("deck:") ? "Deck " + p.slice(5) : PLACES[p] || p);

  set("state", euros(s.value));
  set("cards", s.cards);
  set("value", euros(s.value));
  set("week", s.week == null ? "–" : (s.week > 0 ? "+" : "") + s.week.toFixed(1).replace(".", ",") + " %");

  const list = card.querySelector('[data-lp="list"]');
  list.textContent = "";
  for (const place of s.places) {
    const li = el("li");
    li.append(el("span", placeName(place.place)), el("span", cards(place.cards)), el("span"), el("span", euros(place.value)));
    list.append(li);
  }
  card.hidden = false;
})();
