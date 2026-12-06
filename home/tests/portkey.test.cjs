// Tests of the Portkey card (home/site/portkey.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { page, run } = require("./cards-page.cjs");

const URL = "http://dpi.lan:8589/api/status.json";
const cells = (li) => li.children.map((c) => c.textContent);
const inHours = (h) => Date.now() / 1000 + h * 3600 + 30;

test("the links still alive", async () => {
  const links = [
    { film: "Avatar (2009)", expires: inHours(0.5), downloads: 2 },
    { film: "Dune (2021)", expires: inHours(20), downloads: 0 },
    { film: "Heat (1995)", expires: inHours(24 * 6), downloads: 1 },
  ];
  const { card, text, part } = page({ id: "portkey", answers: { [URL]: { tunnel: true, films: 30, downloads: 3, links } } });
  await run("portkey.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "3 links");
  assert.equal(text("links"), "3");
  assert.equal(text("downloads"), "3");
  assert.equal(text("films"), "30");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["Avatar (2009)", "30 min left", "", "2 ↓"]);
  assert.deepEqual(cells(rows[1]), ["Dune (2021)", "20 h left", "", "0 ↓"]);
  assert.deepEqual(cells(rows[2]), ["Heat (1995)", "6 days left", "", "1 ↓"]);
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
  assert.equal(hint.textContent, "Pick a film in Portkey to send a link that downloads it.");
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
