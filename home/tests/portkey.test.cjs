// Tests of the Portkey card (home/site/portkey.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { element, page, run } = require("./cards-page.cjs");

const URL = "http://dpi.lan:8589/api/status.json";
const cells = (li) => li.children.map((c) => c.textContent);
const inHours = (h) => Date.now() / 1000 + h * 3600 + 30;

test("the links still alive", async () => {
  const links = [
    { kind: "film", title: "Avatar (2009)", expires: inHours(0.5), downloads: 2 },
    { kind: "film", title: "Dune (2021)", expires: inHours(20), downloads: 0 },
    { kind: "app", title: "Jellyfin", expires: inHours(24 * 6), downloads: 1 },
  ];
  const { card, text, part } = page({ id: "portkey", answers: { [URL]: { tunnel: true, apps: 12, downloads: 3, links } } });
  await run("portkey.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "3 links");
  assert.equal(text("links"), "3");
  assert.equal(text("downloads"), "3");
  assert.equal(text("apps"), "12");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["Avatar (2009)", "30 min left", "", "2 ↓"]);
  assert.deepEqual(cells(rows[1]), ["Dune (2021)", "20 h left", "", "0 ↓"]);
  assert.deepEqual(cells(rows[2]), ["Jellyfin", "6 days left", "", "1 ⇢"]);
});

test("one link, and a tunnel down", async () => {
  const one = [{ film: "Avatar (2009)", expires: inHours(2), downloads: 0 }];
  let p = page({ id: "portkey", answers: { [URL]: { tunnel: true, films: 1, downloads: 0, links: one } } });
  await run("portkey.js");
  assert.equal(p.text("state"), "1 link");
  p = page({ id: "portkey", answers: { [URL]: { tunnel: false, films: 1, downloads: 0, links: one } } });
  await run("portkey.js");
  assert.equal(p.text("state"), "tunnel down");
});

test("no link says how to make one", async () => {
  const { card, text, part } = page({ id: "portkey", answers: { [URL]: { tunnel: true, films: 4, downloads: 0, links: [] } } });
  await run("portkey.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "no link");
  const hint = part("list").children[0].children[0];
  assert.equal(hint.textContent, "Pick a film, a series, a game or an app in Portkey to send a link to it.");
  assert.equal(hint.style.gridColumn, "1 / -1");
});

test("a past link shows nothing left", async () => {
  const gone = [{ film: "Old", expires: Date.now() / 1000 - 100, downloads: 0 }];
  const { part } = page({ id: "portkey", answers: { [URL]: { tunnel: true, films: 1, downloads: 0, links: gone } } });
  await run("portkey.js");
  assert.equal(cells(part("list").children[0])[1], "0 min left");
});

test("missing parts are skipped", async () => {
  const { card } = page({ id: "portkey", missing: ["state", "links", "downloads", "films"], answers: { [URL]: { tunnel: true, films: 0, downloads: 0, links: [] } } });
  await run("portkey.js");
  assert.equal(card.hidden, false);
});

test("the card stays hidden when Portkey does not answer", async () => {
  for (const answer of [500, new Error("down")]) {
    const { card } = page({ id: "portkey", answers: { [URL]: answer } });
    await run("portkey.js");
    assert.equal(card.hidden, true);
  }
});

test("no card, nothing to do", async () => {
  page({ id: "other", answers: {} });
  await run("portkey.js");
});

// a page with a body, Portkey's answer and the devices service's one
function withBody(status, devices) {
  const body = element("body");
  const p = page({ id: "portkey", answers: { [URL]: { tunnel: true, apps: 1, downloads: 0, links: [], ...status }, "/devices/api/status.json": devices }, html: { body } });
  return { ...p, body, banner: () => body.children.find((c) => c.className === "pk-waiting") };
}

test("an admin sees who waits for the app and where its build stands", async () => {
  const waiting = [{ name: "Gil", build: "" }, { name: "Léa", build: "running" }];
  const { banner, card } = withBody({ waiting }, { role: "admin", devices: [] });
  await run("portkey.js");
  assert.equal(card.hidden, false);
  const [text, link] = banner().children;
  assert.equal(text.textContent, "Gil's iPhone is waiting for the app · Léa's iPhone is getting the app: it is being built — ");
  assert.equal(link.href, "http://dpi.lan:8589/");
  assert.equal(link.textContent, "Send it in Portkey");
});

test("a build under way only is seen, a failed one is sent again", async () => {
  let p = withBody({ waiting: [{ name: "Léa", build: "running" }] }, { role: "admin" });
  await run("portkey.js");
  assert.equal(p.banner().children[1].textContent, "See it in Portkey");
  p = withBody({ waiting: [{ name: "Léa", build: "failed" }] }, { role: "admin" });
  await run("portkey.js");
  assert.equal(p.banner().children[0].textContent, "Léa's iPhone is waiting: the build failed — ");
  assert.equal(p.banner().children[1].textContent, "Send it in Portkey");
});

test("no banner for a member, nor when nobody waits", async () => {
  let p = withBody({ waiting: [{ name: "Gil", build: "" }] }, { role: "member" });
  await run("portkey.js");
  assert.equal(p.banner(), undefined);
  p = withBody({ waiting: [{ name: "Gil", build: "" }] }, { admin: false });
  await run("portkey.js");
  assert.equal(p.banner(), undefined);
  p = withBody({ waiting: [] }, { role: "admin" });
  await run("portkey.js");
  assert.equal(p.banner(), undefined);
  p = withBody({}, { role: "admin" });
  await run("portkey.js");
  assert.equal(p.banner(), undefined, "an older Portkey says nothing of it");
});

test("with no devices service every device sees the banner", async () => {
  for (const devices of [502, new Error("down")]) {
    const p = withBody({ waiting: [{ name: "Gil", build: "" }] }, devices);
    await run("portkey.js");
    assert.ok(p.banner());
  }
});
