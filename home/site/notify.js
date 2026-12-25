// The bells of the cards whose news a phone can follow: a new One Piece scan (the KPIECE
// card), tomes that came in (the Ohara card). The devices service says the topics and the ones
// this device follows (GET /devices/api/topics) and takes the choice (POST); the bells only show
// on a device that gets notifications, the d-mediaserver-mobile app once it gave its token.
// A bell sits on its card's link: a tap on it changes the choice and does not open the app.
(async () => {
  // a topic's card, when its id is not the topic's
  const CARDS = { onepiece: "kpiece" };

  let s;
  try {
    const r = await fetch("/devices/api/topics", { cache: "no-store" });
    if (!r.ok) return;
    s = await r.json();
  } catch {
    return;
  }
  if (!s.push) return;

  const bell = (topic) => {
    let on = topic.on;
    const b = document.createElement("span");
    b.className = "notify-bell";
    b.setAttribute("role", "button");
    b.tabIndex = 0;
    Object.assign(b.style, { position: "absolute", top: "8px", right: "8px", zIndex: "5", fontSize: "20px", lineHeight: "1", cursor: "pointer" });
    const show = () => {
      b.textContent = on ? "🔔" : "🔕";
      b.title = (on ? "Ne plus recevoir : " : "Recevoir : ") + topic.name;
      b.setAttribute("aria-pressed", String(on));
    };
    const toggle = async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const r = await fetch("/devices/api/topics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic: topic.id, on: !on }),
      }).catch(() => null);
      if (r?.ok) {
        on = !on;
        show();
      }
    };
    b.addEventListener("click", toggle);
    b.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && toggle(e));
    show();
    return b;
  };

  for (const topic of s.topics || []) {
    const card = document.getElementById(CARDS[topic.id] || topic.id);
    if (!card) continue;
    // the bell sits in the card's corner; the looks already place their cards
    if (globalThis.getComputedStyle?.(card).position === "static") card.style.position = "relative";
    card.append(bell(topic));
  }
})();
