// Fills the Dressrosa card and shows it. Dressrosa (the optional wardrobe, outfits
// matched from photos) serves its state on port 8686 of the same host (CORS open);
// when it does not answer, the card stays hidden. The list shows each wardrobe.
(async () => {
  const card = document.getElementById("dressrosa");
  if (!card) return;

  let s;
  try {
    const r = await fetch(`http://${location.hostname}:8686/api/status.json`, { cache: "no-store" });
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
    const e = card.querySelector(`[data-dr="${key}"]`);
    if (e) e.textContent = text;
  };
  const garments = (n) => (n === 1 ? "1 garment" : n + " garments");

  set("state", garments(s.garments));
  set("shops", s.shops.length);
  set("garments", s.garments);

  const list = card.querySelector('[data-dr="list"]');
  list.textContent = "";
  for (const shop of s.shops) {
    const li = el("li");
    li.append(el("span", shop.name), el("span", "wardrobe"), el("span"), el("span", garments(shop.garments)));
    list.append(li);
  }
  if (!s.shops.length) {
    const li = el("li");
    const hint = el("span", "Open Dressrosa to make the first wardrobe.");
    hint.style.gridColumn = "1 / -1";
    hint.style.textAlign = "left";
    li.append(hint);
    list.append(li);
  }
  card.hidden = false;
})();
